#!/usr/bin/env python3
"""量一次按 steer 做的任务：时间、钱、调用数按去向分开，并列出停下来等本人的空档。只读。

用法
    python3 measure.py <会话记录.jsonl> <开工时刻> <做完时刻> [--date YYYY-MM-DD] [--rules 规则.json] [--json 输出.json]
配合 references/measure.md 用。

数据来源是客户端的本地会话记录。只在 Claude Code 的记录（~/.claude/projects/<项目>/<会话>.jsonl）上试过，
别的客户端没试过。

口径
- 接口调用：assistant 行里同一个 message.id 的几个内容块算一次。
- 等模型：上一条消息行到这次回复的最后一个内容块。跑工具：工具调用发出到它的结果回来。
- 等本人：干活的停手以后满 1 分钟，回来的是本人的话，或者本人敲的一条本地命令。
- 等核对：干活的停手以后满 1 分钟，回来的是派出去的会话（委托任务的完成通知）。
- 干等：窗口内刨去上面几项剩下的。
- 钱：按客户端记的不是账单的那套价估（每百万 token：输入 5、缓存读 0.5、输出 25 美元），写缓存没算。
  不合用就用 --price 改。
- 用途：按每次调用带的工具归类，先碰到哪条规则算哪条；一次调用带几个工具就平摊；不带工具的回复归「其他」。
  分法是粗的，只看比例。

规则是一个 JSON 列表，先中的先算。每条有 kind（用途）、group（去向：做东西、验证、流程、设计稿、其他），
下面几项都可省，写了的都要满足：
  name_any  工具名含其中任一个
  has_any   输入含其中任一个
  has_all   输入含其全部
  lacks_any 输入一个都不含
  ends_any  输入去掉结尾的引号和右括号以后，以其中任一个结尾
不给 --rules 就用内置的通用规则。
"""
import argparse
import datetime
import json
import re
import statistics

# 本人消息里以这些开头的，是客户端塞进来的，不算一个事件
INJECTED = ("<system-reminder>", "<task-notification", "Caveat:")
MIN_GAP_SEC = 60
PLAIN = "不带工具的回复"
OTHER = "其他"
GROUPS = ["做东西", "验证", "流程", "设计稿", OTHER]
GROUP_LABELS = {
    "做东西": "做东西（改代码和文档）",
    "验证": "验证（测试、实测）",
    "流程": "流程（约定和进度、证据、派核对）",
    "设计稿": "设计稿",
    OTHER: "其他",
}
# 钱：字段名 -> 每百万 token 多少美元
PRICES = {"in": 5.0, "cache_read": 0.5, "out": 25.0}
USAGE_KEYS = {"in": "input_tokens", "cache_read": "cache_read_input_tokens", "out": "output_tokens"}
# 每个用途、每个去向合计的几样
KEYS = ("calls", "model_min", "out", "cache_read", "in", "usd")
DEFAULT_RULES = [
    {"kind": "过程记录（约定、进度）", "group": "流程", "has_any": [".steer/"]},
    {"kind": "派核对、读核对结果", "group": "流程", "name_any": ["delegate_task", "task_status", "orchestrator_capabilities"]},
    {"kind": "给本人发的消息", "group": OTHER, "name_any": ["SendMessage", "send_to_user"]},
    {"kind": "看图", "group": "设计稿", "name_any": ["Read"], "has_any": [".png", ".jpg", ".jpeg", ".gif", ".webp"]},
    {"kind": "测试", "group": "验证", "has_any": ["selftest", "pytest", "unittest", "npm test", "test_", "go test", "jest", "vitest"],
     "lacks_any": ["harness", "playwright", "headless", "cypress"]},
    {"kind": "实测", "group": "验证", "has_any": ["harness", "playwright", "headless", "cypress"]},
    {"kind": "证据（快照、指纹、留输出）", "group": "流程", "name_any": ["Bash"], "has_any": ["shasum", "sha256", "evidence", "snapshot"]},
    {"kind": "改代码和文档", "group": "做东西", "name_any": ["Edit", "Write", "MultiEdit", "NotebookEdit"]},
    {"kind": "读文件", "group": "做东西", "name_any": ["Read", "Grep", "Glob"]},
]


def load(path):
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def ts(row):
    return datetime.datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).astimezone()


def text_of(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text")
    return ""


def event_of(row):
    """user 行算什么事件，再给出这件事的一句话。

    work     工具结果回来了，是干活的一方在动
    delegate 派出去的会话回来报到
    command  本人回来敲了一条本地命令
    user     本人说话
    None     客户端塞进来的，不算事件
    """
    message = row["message"]
    content = message.get("content")
    if isinstance(content, list) and any(isinstance(part, dict) and part.get("type") == "tool_result" for part in content):
        return "work", ""
    text = text_of(message).strip()
    flat = " ".join(text.split())
    if not text or row.get("isMeta") or text.startswith(INJECTED):
        return None, ""
    if text.startswith("Delegated task"):
        named = re.search(r"\(([^)]*)\)", flat)
        return "delegate", (named.group(1) if named else flat[:40])[:40]
    if text.startswith(("<command-name>", "<local-command")):
        named = re.search(r"<command-name>(.*?)</command-name>", text)
        return "command", named.group(1).strip() if named else flat[:40]
    return "user", flat[:40]


def scan(rows):
    """走一遍记录，时刻都换成本地时区。

    返回：calls（message.id -> 这一次调用）、order（message.id 的先后）、spans（每个工具的起止）、
    events（按先后：干活的每一步，和本人、派出去的会话、本地命令的每一条消息）。
    """
    calls, order, spans, events, starts = {}, [], [], [], {}
    prev = None
    for row in rows:
        if (row.get("isSidechain") or not row.get("timestamp")
                or row.get("type") not in ("assistant", "user") or not row.get("message")):
            continue
        at, message = ts(row), row["message"]
        if row["type"] == "user":
            kind, said = event_of(row)
            if kind == "work":
                events.append((at, "work", None))
                content = message.get("content")
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "tool_result":
                        start = starts.pop(part.get("tool_use_id"), None)
                        if start:
                            spans.append((start, at))
            elif kind:
                events.append((at, kind, said))
        else:
            mid = message.get("id")
            if mid:
                if mid not in calls:
                    calls[mid] = {"first": at, "last": at, "prev": prev, "usage": {}, "tools": [], "text": ""}
                    order.append(mid)
                entry = calls[mid]
                entry["last"] = at
                if not entry["usage"] and message.get("usage"):
                    entry["usage"] = message["usage"]
                entry["text"] += text_of(message)
                events.append((at, "work", mid if entry["text"].strip() else None))
                content = message.get("content")
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "tool_use":
                            text = json.dumps(part.get("input", {}), ensure_ascii=False)
                            entry["tools"].append((part.get("name", ""), text))
                            if part.get("id"):
                                starts[part.get("id")] = at
            events.append((at, "work", None))
        prev = at
    return calls, order, spans, events


def gaps(events, calls):
    """干活的停手以后，下一条消息之前满 1 分钟的空档。"""
    idle_from, quote_from, found = None, None, []
    for at, kind, extra in events:
        if kind == "work":
            idle_from = at
            if extra:
                quote_from = extra
        elif idle_from and minutes(idle_from, at) * 60 >= MIN_GAP_SEC:
            quote = calls[quote_from]["text"].strip() if quote_from in calls else ""
            found.append({"from": idle_from, "to": at, "min": minutes(idle_from, at), "kind": kind,
                          "quote": " ".join(quote.split())[-60:] or "（之前没有带文字的回复）", "said": extra})
            idle_from = None
    return found


def matches(rule, name, text):
    if rule.get("name_any") and not any(part in name for part in rule["name_any"]):
        return False
    if rule.get("has_any") and not any(part in text for part in rule["has_any"]):
        return False
    if rule.get("has_all") and not all(part in text for part in rule["has_all"]):
        return False
    if rule.get("lacks_any") and any(part in text for part in rule["lacks_any"]):
        return False
    if rule.get("ends_any") and not text.rstrip('"').rstrip(")").endswith(tuple(rule["ends_any"])):
        return False
    return True


def classify(rules, groups, name, text):
    for rule in rules:
        if matches(rule, name, text):
            groups.setdefault(rule["kind"], rule["group"] if rule["group"] in GROUPS else OTHER)
            return rule["kind"]
    return OTHER


def minutes(a, b):
    return (b - a).total_seconds() / 60


def moment(day, text):
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.datetime.combine(day, datetime.datetime.strptime(text, fmt).time()).astimezone()
        except ValueError:
            pass
    raise SystemExit(f"时刻不对：{text}，写 HH:MM 或 HH:MM:SS")


def width(text):
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in text)


def pad(text, size):
    return text + " " * max(0, size - width(text))


def wan(value):
    return f"{value / 1e4:.0f} 万"


def measure(calls, order, spans, events, rules, start, end, prices):
    """窗口 [start, end) 里的账。"""
    groups = {}
    for mid in order:
        entry = calls[mid]
        entry["kinds"] = [classify(rules, groups, name, text) for name, text in entry["tools"]] or [PLAIN]
    groups.setdefault(PLAIN, OTHER)
    groups.setdefault(OTHER, OTHER)

    # 两头都落在窗口里的空档
    found = [item for item in gaps(events, calls) if start <= item["from"] < end and item["to"] < end]
    wait_user = sum(item["min"] for item in found if item["kind"] in ("user", "command"))
    wait_check = sum(item["min"] for item in found if item["kind"] == "delegate")

    by_kind, contexts, tool_min = {}, [], 0.0
    for begin, finish in spans:
        if start <= begin < end:
            tool_min += minutes(begin, finish)
    win = [mid for mid in order if start <= calls[mid]["first"] < end]
    for mid in win:
        entry, usage = calls[mid], calls[mid]["usage"]
        contexts.append(sum(usage.get(key, 0) or 0 for key in
                            ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")))
        values = {"calls": 1, "model_min": max(0.0, minutes(entry["prev"], entry["last"])) if entry["prev"] else 0.0}
        for key, name in USAGE_KEYS.items():
            values[key] = usage.get(name, 0) or 0
        values["usd"] = sum(values[key] * prices[key] for key in PRICES) / 1e6
        for kind in set(entry["kinds"]):
            share = entry["kinds"].count(kind) / len(entry["kinds"])
            slot = by_kind.setdefault(kind, {key: 0.0 for key in KEYS})
            for key in KEYS:
                slot[key] += values[key] * share
    if not win:
        raise SystemExit("这个窗口里没有一次调用，核对时刻和 --date")
    total = {key: sum(slot[key] for slot in by_kind.values()) for key in KEYS}
    active = minutes(calls[win[0]]["prev"], calls[win[-1]]["last"])
    idle = max(0.0, active - total["model_min"] - tool_min - wait_user - wait_check)

    by_group = {}
    for kind, slot in by_kind.items():
        target = by_group.setdefault(groups[kind], {key: 0.0 for key in KEYS})
        for key in KEYS:
            target[key] += slot[key]

    def rounded(table):
        return {name: {key: round(value, 3) for key, value in slot.items()} for name, slot in table.items()}

    return {
        "window": [start.isoformat(), end.isoformat()],
        "calls": round(total["calls"]), "model_min": round(total["model_min"], 1), "tool_min": round(tool_min, 1),
        "wait_user_min": round(wait_user, 1), "wait_check_min": round(wait_check, 1), "idle_min": round(idle, 1),
        "out_tokens": round(total["out"]), "cache_read_tokens": round(total["cache_read"]), "in_tokens": round(total["in"]),
        "usd": round(total["usd"], 3), "prices": prices,
        "context_first": contexts[0], "context_median": statistics.median(contexts), "context_last": contexts[-1],
        "by_group": {GROUP_LABELS[group]: slot for group, slot in rounded(by_group).items()},
        "by_kind": rounded(by_kind),
        "gaps": found,
    }


def show(result):
    head = pad("去向", 36) + pad("调用", 6) + pad("分钟", 7) + pad("时间占比", 10) + pad("输出", 8) + pad("美元", 8) + pad("钱占比", 8)

    def row(name, slot):
        share_of_time = f"{slot['model_min'] / result['model_min']:.0%}" if result["model_min"] else ""
        share_of_money = f"{slot['usd'] / result['usd']:.0%}" if result["usd"] else ""
        print(pad(name, 36) + pad(f"{slot['calls']:.0f}", 6) + pad(f"{slot['model_min']:.0f}", 7) + pad(share_of_time, 10)
              + pad(wan(slot["out"]), 8) + pad(f"{slot['usd']:.1f}", 8) + pad(share_of_money, 8))

    def gaps_of(kind, title, lead):
        items = [item for item in result["gaps"] if item["kind"] in kind]
        print(f"== {title}：{len(items)} 处，合计 {sum(item['min'] for item in items):.0f} 分钟")
        for item in items:
            print(f"{item['from']:%H:%M} → {item['to']:%H:%M}  {item['min']:>4.0f} 分钟  之前说的：「{item['quote']}」")
            print(f"{'':19}{lead}{item['said']}」")

    begin, end = (datetime.datetime.fromisoformat(text) for text in result["window"])
    print(f"== {begin:%Y-%m-%d} {begin:%H:%M:%S} → {end:%H:%M:%S}")
    print(f"调用 {result['calls']} 次；等模型 {result['model_min']:.0f} 分钟；跑工具 {result['tool_min']:.0f} 分钟；"
          f"等本人 {result['wait_user_min']:.0f} 分钟；等核对 {result['wait_check_min']:.0f} 分钟；干等 {result['idle_min']:.0f} 分钟")
    print(f"输出 {wan(result['out_tokens'])} token；缓存读 {wan(result['cache_read_tokens'])}；"
          f"约 {result['usd']:.1f} 美元（按默认价估的，不是账单）")
    print(f"每次回话带的上下文：开头 {wan(result['context_first'])}，中间 {wan(result['context_median'])}，"
          f"结尾 {wan(result['context_last'])}")
    print()
    print("== 按去向")
    print(head)
    for group in GROUPS:
        if GROUP_LABELS[group] in result["by_group"]:
            row(GROUP_LABELS[group], result["by_group"][GROUP_LABELS[group]])
    print()
    print("== 按用途（粗分）")
    print(head.replace("去向", "用途", 1))
    for kind in sorted(result["by_kind"], key=lambda kind: -result["by_kind"][kind]["usd"]):
        row(kind, result["by_kind"][kind])
    print()
    gaps_of(("user",), "停下来等本人的空档（满 1 分钟）", "本人接着说：「")
    gaps_of(("command",), "本人离开后又回来敲命令的空档（满 1 分钟）", "本人回来敲了：「")
    gaps_of(("delegate",), "等核对会话的空档（满 1 分钟）", "回来的是：「")


def main():
    parser = argparse.ArgumentParser(description="量一次按 steer 做的任务：时间、钱、调用数按去向分开。只读。")
    parser.add_argument("log", help="会话记录 .jsonl")
    parser.add_argument("start", help="开工时刻，HH:MM 或 HH:MM:SS")
    parser.add_argument("end", help="做完时刻，HH:MM 或 HH:MM:SS")
    parser.add_argument("--date", help="这两个时刻的日期，YYYY-MM-DD；不给就取记录里最后一条的日期")
    parser.add_argument("--rules", help="用途规则的 JSON 文件；不给用内置的")
    parser.add_argument("--price", help="每百万 token 的单价：输入,缓存读,输出；不给用默认价")
    parser.add_argument("--json", help="把结果写到这个 JSON 文件")
    args = parser.parse_args()

    rows = load(args.log)
    stamped = [ts(row) for row in rows if row.get("timestamp")]
    if not stamped:
        raise SystemExit("这份记录里没有带时间戳的行")
    day = datetime.date.fromisoformat(args.date) if args.date else max(stamped).date()
    start, end = moment(day, args.start), moment(day, args.end)
    prices = dict(PRICES)
    if args.price:
        parts = args.price.split(",")
        if len(parts) != 3:
            raise SystemExit("--price 要写三个数：输入,缓存读,输出")
        prices = dict(zip(("in", "cache_read", "out"), (float(part) for part in parts)))
    if args.rules:
        with open(args.rules, encoding="utf-8") as handle:
            rules = json.load(handle)
    else:
        rules = DEFAULT_RULES

    result = measure(*scan(rows), rules, start, end, prices)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=1, default=str)
    show(result)


if __name__ == "__main__":
    main()
