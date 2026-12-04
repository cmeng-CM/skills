#!/usr/bin/env python3
"""steer 的动作把关钩子：只做判定，不执行任何动作。

挂在 PreToolUse 上，从标准输入读客户端给的 JSON，判这次要执行的命令、要写的文件；
命中回"停下来问用户"，没命中或脚本自己出错都不输出、动作照做（理由见方案第 8.6 节）。

规则五类：P 部署、D 删表删列清库、A 权限与客户端配置、K 密钥与凭证、R 大面删除
（rm 的规则 A：通配符或顶层位置；规则 B：带递归且目标不在系统临时目录；git clean 带强制选项）。
边界以方案第 8.2 节为准；每条规则在 tests/test_guard.py 有正反例，改规则先改测试。

两处容易改坏的地方：
- 子命令之前的全局选项表（GLOBAL_VALS）必须按工具分开列。合成一张通用的表，会把一个工具的标志当成另一个工具的带值选项，吃掉后面的子命令。
- 判定里每一段都有兜底，异常会变成"没命中"、静默放行。所以新增或改动判定逻辑时，先写一条会走到它的正例。

单元测试入口：judge_command(命令, cwd)、judge_write(路径, 内容)，都返回命中列表。
"""
import json
import os
import re
import sys
import time
from collections import namedtuple

# 命中之后回什么。ask：停下来走权限确认，用户可以放行；deny：直接拒绝，用户没有放行的入口。
DECISION_ON_HIT = "ask"
# 一条命令最多看这么久，超了就只报已经查到的。客户端那边的超时另配，初始值 5 秒。
TIME_BUDGET = 3.0
# 数据库客户端要执行的文件最多读这么多字节，再大的按读不到处理。
MAX_SQL_FILE = 2 * 1024 * 1024
# 一条命令超过这么多字符就不判、直接放行。逐字符切词大约每 MB 四分之一秒，现实里的命令是 KB 级。
MAX_CMD = 1024 * 1024
# SQL、代码里逐字符找字面量和注释的文本上限，再大的不看，只按原文匹配。
MAX_SCAN = 2 * 1024 * 1024

Hit = namedtuple("Hit", "cat rule evidence")
Token = namedtuple("Token", "value glob")  # glob：引号外带 * 或 ?
Seg = namedtuple("Seg", "text outs stdin pipe join")  # outs：输出重定向的目标；stdin：输入从哪来；pipe：到下一段是不是管道；join：到下一段的连接符
PLACE = "\x01H%s\x02"  # heredoc 的引导符换成的占位词
SUBST = "\x01S%s\x02"  # 命令替换 $(…)、反引号在外层命令里换成的占位词
CAT_NAME = {"P": "部署", "D": "删表、删列、清库", "A": "权限与客户端配置", "K": "密钥与凭证", "R": "大面删除"}
RULE_NAME = {
    "rm-a": "规则 A：rm 的参数带通配符，或目标是 /、~、. 这类顶层位置",
    "rm-b": "规则 B：rm 带递归，写明的目标不在系统临时目录下",
    "git-clean": "git clean 带强制选项（-f），删的是未跟踪的文件，git 恢复不了",
    "deploy": "部署命令",
    "script": "执行部署脚本",
    "sql": "数据库客户端要执行的 SQL",
    "db-auth": "数据库授权",
    "unreadable": "数据库客户端要执行的内容钩子读不到，停下来问你一次",
    "migration": "迁移的回滚或重置",
    "flush": "清库命令",
    "code-sql": "代码里紧跟执行类调用的 SQL",
    "chmod": "递归改权限或属主，或放开全部权限",
    "account": "系统账号操作",
    "cloud-auth": "云平台权限操作",
    "write-secret": "往密钥或凭证文件里写",
    "write-config": "改客户端自身的配置",
}

# ---------------------------------------------------------------- 规则表

# 部署：工具名 -> 要拦的子命令。一个词的是一级动作，两个词的是两级。
DEPLOY = {
    "kubectl": {("apply",), ("rollout",), ("replace",), ("delete",), ("scale",), ("create",), ("patch",),
                ("edit",), ("set",), ("cordon",), ("drain",), ("taint",)},
    "helm": {("install",), ("upgrade",), ("uninstall",), ("rollback",)},
    "terraform": {("apply",), ("destroy",), ("import",), ("state", "rm"), ("state", "mv"), ("state", "push")},
    "tofu": {("apply",), ("destroy",)},
    "docker": {("push",), ("image", "push"), ("compose", "push")},
    "podman": {("push",), ("image", "push"), ("compose", "push")},
    "nerdctl": {("push",), ("image", "push"), ("compose", "push")},
    "crane": {("push",)},
    "npm": {("publish",), ("run", "deploy"), ("run", "release"), ("run", "publish"), ("run", "prod"), ("run", "ship")},
    "pnpm": {("publish",), ("deploy",), ("release",), ("prod",), ("ship",),
             ("run", "deploy"), ("run", "release"), ("run", "publish"), ("run", "prod"), ("run", "ship")},
    "yarn": {("publish",), ("deploy",), ("release",), ("prod",), ("ship",),
             ("run", "deploy"), ("run", "release"), ("run", "publish"), ("run", "prod"), ("run", "ship")},
    "bun": {("publish",), ("deploy",), ("release",), ("prod",), ("ship",),
            ("run", "deploy"), ("run", "release"), ("run", "publish"), ("run", "prod"), ("run", "ship")},
    "cargo": {("publish",)},
    "twine": {("upload",)},
    "gem": {("push",)},
    "nuget": {("push",)},
    "wrangler": {("deploy",), ("publish",)},
    "serverless": {("deploy",)},
    "sls": {("deploy",)},
    "amplify": {("push",), ("publish",)},
    "fly": {("deploy",), ("release",)},
    "railway": {("up",), ("deploy",)},
    "heroku": {("deploy",), ("release",), ("containers:release",)},
    "vercel": {("deploy",)},  # --prod 长得像选项，单独认
    "netlify": {("deploy",)},
    "gh": {("release", "create"), ("workflow", "run")},
}
# gcloud 的动作藏在两三级里：第一级 -> 它后面两三个词里要出现的动作（None 表示这一级整个算）
GCLOUD = {
    "run": {"deploy"}, "cloudrun": {"deploy"}, "functions": {"deploy"}, "functions2": {"deploy"}, "app": {"deploy"},
    "compute": {"deploy", "create", "update"}, "deploy": None,
}
SYSTEMCTL = {"restart", "stop", "start", "enable", "disable", "mask"}
SERVICE = {"restart", "stop", "start", "reload"}
SUPERVISORCTL = {"restart", "stop", "start", "reload", "update", "shutdown"}
MAKE_TARGETS = {"deploy", "release", "publish", "prod", "ship", "go-live"}
# npm、pnpm、yarn、bun 的脚本名。冒号后面的也算同一个动作：deploy:prod、release:staging。
NODE_TOOLS = {"npm", "pnpm", "yarn", "bun"}
NODE_SCRIPTS = {"deploy", "release", "publish", "prod", "ship"}
# 名字以这些词开头、后面接分隔符或直接结尾的脚本。要求分隔符，是为了不把 product-setup.sh 这类当成 prod。
SCRIPT_NAME = re.compile(
    r"^(deploy|release|publish|ship|prod|go-live|go_live)([-_.].*)?\.(sh|bash|zsh|py|rb|js|mjs|cjs|ts|ps1)$")

DB_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3", "sqlcmd", "clickhouse-client", "cockroach", "yugabyte"}
# 迁移的回滚与重置、清库命令：工具名 -> 紧跟在它后面的词。前缀匹配，带参数的也算。
MIGRATION = {
    "alembic": {"downgrade"}, "flyway": {"migrate", "clean", "undo", "repair"},
    "prisma": {"migrate"}, "sequelize": {"db:migrate:undo"}, "knex": {"migrate:down", "migrate:rollback"},
    "liquibase": {"update", "rollback"}, "sqitch": {"deploy", "revert"}, "goose": {"up", "down"},
}
PRISMA_MIGRATE = {"deploy", "reset", "resolve"}
FLUSH = {
    "redis-cli": {"flushall", "flushdb"}, "dropdb": None, "mysqladmin": {"drop", "flush"},
    "manage.py": {"flush", "sqlflush"}, "rails": {"db:reset", "db:drop", "db:purge"},
    "artisan": {"migrate:fresh", "migrate:reset", "db:wipe"},
}
SQL_HARD = re.compile(
    r"(?i)\b(drop\s+(table|column|database|schema|owned)\b|truncate(\s+table)?\s+[\"`]?[\w.]+|"
    r"alter\s+table\b[^;\"'\n]{0,80}\bdrop\b)")
SQL_AUTH = re.compile(
    r"(?i)\b((grant|revoke)\b[^;\"'\n]{0,120}\b(to|from)\b|(create|alter|drop)\s+role\b|create\s+policy\b|"
    r"enable\s+row\s+level\s+security)\b")
# SQL 字面量前面是这个的，里面的 SQL 会执行：EXECUTE '…'、EXECUTE IMMEDIATE '…'、PREPARE s FROM '…'
_SQL_EXEC_BEFORE = re.compile(r"(?is)\b(EXECUTE|IMMEDIATE|PREPARE|FROM)\s*$")
# 代码里的 SQL 只有紧跟在这些调用后面才算，搜索、打印的不算
EXEC_WORDS = {"execute", "executemany", "executescript", "exec_driver_sql", "executesql", "execute_sql", "exec_sql",
              "query", "raw", "sql", "text", "run", "do", "exec", "mustexec"}

SHELLS = {"zsh", "bash", "sh", "dash", "ksh"}
INTERPRETERS = {"python", "ruby", "node", "perl", "php", "lua", "Rscript"}
PYRUN = re.compile(r"^python[\d.]*$")
# 解释器的哪个字母选项后面跟的是代码
CODE_FLAGS = {"python": "c", "ruby": "e", "node": "ep", "perl": "eE", "php": "r", "lua": "e", "Rscript": "e"}
CODE_EXT = {".py", ".rb", ".js", ".mjs", ".cjs", ".ts", ".go", ".php", ".java", ".kt", ".cs", ".scala",
            ".sh", ".bash", ".zsh", ".ps1"}
# 把 stdin 原样往下传的命令：数据库客户端从管道收东西时，顺着它们往回找内容
PASS_STDIN = {"cat", "tee", "head", "tail", "sed", "awk", "grep", "sort", "uniq", "tr", "cut", "bat", "column"}

# 密钥与凭证文件：按文件名认，或按最后两段路径认
SECRET_NAME = re.compile(
    r"(?i)^([\w.-]*\.(pem|key|p12|pfx|jks|keystore|kdbx)|id_(rsa|dsa|ecdsa|ed25519)|\.netrc|\.npmrc|\.pypirc|"
    r"\.git-credentials|[\w.-]*service[-_]?account[\w.-]*\.json|secrets?\.(ya?ml|json)|\.env\.(prod|production|live)(\.local)?|"
    r"[\w.-]*kubeconfig)$")
SECRET_TWO = {".docker/config.json", ".aws/credentials", ".aws/config", ".kube/config"}
SECRET_SKIP = (".pub", ".example", ".sample")
CLIENT_CONFIG = {".claude/settings.json", ".claude/settings.local.json", ".codex/config.toml", ".codex/hooks.json",
                 ".zcode/cli/config.json"}
# 这些目录下的路径不拦
EXCLUDED_NAMES = {"test", "tests", "fixture", "fixtures", "__mocks__", "__tests__", "tmp", "temp", ".delivery",
                  ".workflow", "node_modules", ".venv", "site-packages"}
DRY_RUN = re.compile(r"(^|\s)-{1,2}dry[-_]run(\s|=|$)")
# 删除规则 A 里的"顶层位置"。~ 和 $HOME 展开之后是家目录，所以要在展开前比。
TOP_LEVEL = {"/", "//", "~", "~/", ".", "./", "..", "../", "$HOME", "${HOME}", "$HOME/", "${HOME}/"}
TEMP_PREFIX = ("/tmp/", "/private/tmp/")
MACOS_TMPDIR = re.compile(r"^(/private)?/var/folders/[^/]+/[^/]+/T(/|$)")

ACCOUNT_CMDS = {"useradd", "usermod", "userdel", "groupadd", "passwd", "visudo", "chpasswd", "dscl"}
CLOUD_AUTH = {"aws": {"iam", "kms"}, "az": {"role", "ad"}}
GCLOUD_AUTH = {"iam": None, "projects": {"add-iam-policy-binding", "remove-iam-policy-binding"}}
CHMOD_OPEN = re.compile(r"\b[0-7]{0,2}777\b|^(a|ugo|\*)?[+=]rwx|,(a|ugo|\*)?[+=]rwx")

# 段首可以跳过的字：控制字和括号
LEAD = {"if", "then", "elif", "else", "while", "until", "for", "case", "function", "return", "local", "export",
        "unset", "set", "shift", "trap", "read", "wait", "exit", "!", "{", "}", "(", ")", "fi", "done", "esac",
        "in", "do", ";;", "&"}
# 透传的外壳：工具名 -> (选项之外会吃掉几个位置参数, 带值的短选项, 带值的长选项)
PASSTHROUGH = {
    "sudo": (0, "ugCpr", {"user", "group", "host", "chroot", "close-from", "directory", "role", "type", "timeout",
                           "prompt", "other-user", "command-timeout"}),
    "doas": (0, "uC", {"user", "config"}),
    "env": (0, "uC", {"unset", "chdir"}),
    "time": (0, "", {"format", "output"}),
    "nohup": (0, "", set()),
    "timeout": (1, "ks", {"signal", "kill-after", "duration"}),
    "stdbuf": (0, "ioe", {"input", "output", "error"}),
    "setsid": (0, "wf", set()),
    "flock": (1, "Ew", {"command", "conflict-exit-code", "timeout"}),
    "nice": (0, "n", {"adjustment"}),
    "command": (0, "pvV", set()),
    "exec": (0, "a", set()),
    "builtin": (0, "", set()),
}
# 执行器：真正要判的命令在它后面的词里
EXECUTORS = set(INTERPRETERS) | {"npx", "bunx", "pnpm", "yarn", "bun", "bundle", "docker", "podman", "nerdctl",
                                  "kubectl", "go", "uv", "poetry", "pipx", "conda"}
RUN_WORDS = {"exec", "run", "dlx", "x", "dx"}
# 子命令之前的全局选项里会带值的，按工具分开列：(带值的短选项, 带值的长选项, 写成一个横线加单词的带值长选项)。
# 不能合成一张各工具通用的表：某个工具里带值的选项，在另一个工具里是标志，会把它后面的子命令当成值吃掉。
# 没列的工具和选项，只跳过选项自己。
_GV_KUBE = {"namespace", "context", "kubeconfig", "selector", "field-selector", "output", "server", "cluster", "user",
            "username", "password", "token", "as", "as-group", "as-uid", "client-certificate", "client-key",
            "certificate-authority", "tls-server-name", "cache-dir", "request-timeout", "kustomize", "v"}
_GV_CLOUD = {"project", "account", "configuration", "billing-project", "verbosity", "format", "filter", "limit",
             "sort-by", "flatten", "flags-file", "impersonate-service-account", "access-token-file", "zone", "region",
             "labels"}
_GV_NODE = {"workspace", "workspaces", "prefix", "dir", "cwd", "filter", "registry", "otp", "tag", "access",
            "loglevel", "userconfig", "globalconfig", "cache", "node-options", "config", "bunfile", "define",
            "preload", "loader"}
_GV_CONTAINERS = {"host", "context", "config", "log-level", "log-driver", "log-opt", "default-runtime", "data-root",
                  "exec-root", "pidfile", "storage-driver", "storage-opt", "registry-mirror", "default-ulimit",
                  "userns-remap", "url", "identity", "cert-dir", "cgroup-manager", "connection", "root", "runroot",
                  "runtime", "tmpdir", "namespace", "address", "snapshotter", "insecure-registry", "state-dir",
                  "cni-path", "cni-netconfpath", "bridge", "subnet", "ip-range", "output", "authfile"}
_GV_TERRAFORM = {"chdir", "var", "var-file", "target", "state", "state-out", "out", "backup", "lock-timeout",
                 "parallelism", "refresh"}
_GV_MAKE = {"directory", "file", "makefile", "include-dir", "jobs", "old-file", "what-if", "assume-old"}
_GV_SLS = ("arsc", {"stage", "region", "app", "org", "service", "config", "configfile"}, set())
GLOBAL_VALS = {
    "kubectl": ("nlov", _GV_KUBE, set()),
    "helm": ("n", {"kube-context", "namespace", "kubeconfig", "registry-config", "repository-cache",
                   "repository-config", "kube-apiserver", "kube-as", "kube-as-group", "kube-as-uid", "kube-ca-file",
                   "kube-tls-server-name", "kube-token", "burst-limit", "qps", "history-max"}, set()),
    "terraform": ("", set(), _GV_TERRAFORM),
    "tofu": ("", set(), _GV_TERRAFORM),
    "docker": ("Hclp", _GV_CONTAINERS, set()),
    "podman": ("clp", _GV_CONTAINERS, set()),
    "nerdctl": ("ans", _GV_CONTAINERS, set()),
    "npm": ("wp", _GV_NODE, set()),
    "pnpm": ("CF", _GV_NODE, set()),
    "yarn": ("", _GV_NODE, set()),
    "bun": ("", _GV_NODE, set()),
    "cargo": ("CZ", {"manifest-path", "target-dir", "target", "config", "color"}, set()),
    "wrangler": ("ce", {"env", "config", "outdir", "log-level", "log-format"}, set()),
    "serverless": _GV_SLS,
    "sls": _GV_SLS,
    "amplify": ("", {"app-id", "profile", "region"}, set()),
    "fly": ("a", {"app", "config", "org", "access-token", "inspect-docker"}, set()),
    "railway": ("", {"service", "project", "environment", "team"}, set()),
    "heroku": ("ar", {"app", "remote", "org", "team", "pipeline"}, set()),
    "vercel": ("", {"scope", "token"}, set()),
    "netlify": ("", {"context", "auth", "http-proxy"}, set()),
    "gh": ("R", {"repo", "hostname"}, set()),
    "gcloud": ("", _GV_CLOUD, set()),
    "aws": ("", {"profile", "region", "output", "endpoint-url", "ca-bundle", "cli-read-timeout",
                 "cli-connect-timeout", "cli-binary-format"}, set()),
    "az": ("o", {"subscription", "tenant", "output", "query"}, set()),
    "systemctl": ("MHpt", {"machine", "root", "type", "state", "property", "job-mode"}, set()),
    "supervisorctl": ("c", {"configuration", "pidfile"}, set()),
    "make": ("CfIjoW", _GV_MAKE, set()),
    "gmake": ("CfIjoW", _GV_MAKE, set()),
    "alembic": ("cnx", {"config", "name", "tag"}, set()),
    "prisma": ("", {"schema"}, set()),
    "sequelize": ("", {"env", "config", "config-json", "seeders-path", "migrations-path", "models-path", "url"}, set()),
    "knex": ("", {"knexfile", "cwd", "client", "connection", "env", "migrations", "migrations-table",
                  "migrations-directory"}, set()),
    "liquibase": ("", {"defaults-file", "defaultsfile", "username", "password", "classpath", "log-level", "log-file",
                       "search-path"}, set()),
    "sqitch": ("", {"engine", "client", "db-name", "db-user", "db-host", "db-port", "db-uri", "registry", "top-dir",
                    "plan-file", "target", "extension"}, set()),
    "goose": ("", {"dir", "table"}, {"dir", "table"}),
    "redis-cli": ("hpsanu", {"host", "port", "socket", "pass", "user"}, set()),
    "mysqladmin": ("hPuS", {"host", "port", "user", "password", "socket", "protocol"}, set()),
    "manage.py": ("", {"settings", "pythonpath", "verbosity"}, set()),
    "artisan": ("", {"env"}, set()),
}


def _action_words(base):
    """这个工具要拦的动作词，两级动作的前缀词也算在内。"""
    words = set()
    for t in DEPLOY.get(base, ()):
        words.update(t)
    if base == "gcloud":
        words.update(GCLOUD)
        words.update(GCLOUD_AUTH)
    if base == "systemctl":
        words |= SYSTEMCTL
    if base == "service":
        words |= SERVICE
    if base == "supervisorctl":
        words |= SUPERVISORCTL
    if base in ("make", "gmake"):
        words |= MAKE_TARGETS
    if base in MIGRATION:
        words |= MIGRATION[base]
    if base == "prisma":
        words |= PRISMA_MIGRATE
    if FLUSH.get(base):
        words |= FLUSH[base]
    if base in CLOUD_AUTH:
        words |= CLOUD_AUTH[base]
    return words


ACTION_WORDS = {b: _action_words(b) for b in set(GLOBAL_VALS) | set(DEPLOY) | {"gcloud"}}
KNOWN = (set(DEPLOY) | {"gcloud"} | DB_CLIENTS | set(MIGRATION) | set(FLUSH) | ACCOUNT_CMDS | set(CLOUD_AUTH)
         | {"git", "rm", "chmod", "chown", "make", "gmake", "manage.py", "artisan"} | SHELLS
         | {"su", "eval", "source", "ssh"} | INTERPRETERS | EXECUTORS | set(PASSTHROUGH))
HOME = os.path.expanduser("~")

# ---------------------------------------------------------------- 路径


def _base(word):
    """命令词的名字：去掉路径，去掉粘在头尾的括号和叹号。"""
    w = re.sub(r"^[({!]+|[)}]+$", "", (word or "").strip())
    return os.path.basename(w.rstrip("/")) if w else ""


def expand(p):
    """把 ~ 和 $HOME 换成家目录。别的变量不动，钩子看不到它们的值。"""
    if p.startswith("~"):
        p = HOME + p[1:]
    return re.sub(r"\$\{HOME\}|\$HOME(?![\w])", HOME, p)


def _is_var(p):
    """展开之后还以变量开头：钩子看不到它指向哪。"""
    return expand(p).startswith("$")


def _segs(p):
    return [s for s in os.path.normpath(expand(p)).split("/") if s not in ("", ".")]


def is_excluded_path(p):
    """路径里有一段是豁免目录。先消解 .. 再比，tests/../x 这种逃出去的不算。"""
    try:
        return any(s in EXCLUDED_NAMES for s in _segs(p))
    except Exception:
        return False


def path_kind(p):
    """路径落在密钥文件上回 "K"，落在客户端配置上回 "A"，都不是回 None。"""
    try:
        toks = tokenize(p)
        if not toks or not toks[0].value:
            return None
        v = expand(toks[0].value)
        if v.startswith("$"):
            return None
        segs = _segs(v)
        if not segs:
            return None
        if any(s in EXCLUDED_NAMES for s in segs[:-1]):
            return None
        name = segs[-1]
        if name.endswith(SECRET_SKIP):
            return None
        tail2, tail3 = "/".join(segs[-2:]), "/".join(segs[-3:])
        if SECRET_NAME.search(name) or tail2 in SECRET_TWO:
            return "K"
        if tail2 in CLIENT_CONFIG or tail3 in CLIENT_CONFIG or "/".join(segs[-3:-1]) == ".codex/rules":
            return "A"
        return None
    except Exception:
        return None


def in_temp(p, base=None):
    """写明的目标在系统临时目录下：/tmp、$TMPDIR，以及 macOS 上 $TMPDIR 实际指的目录。
    相对路径按 base（前面 && 链里 cd 到的目录）拼上去再判；没有 base 就按当前目录，判不了就当不在临时目录。"""
    v = expand(p)
    if base and not v.startswith(("/", "$")):
        v = os.path.join(base, v)
    if re.match(r"^\$\{?TMPDIR\}?(/|$)", v):
        return True
    v = os.path.normpath(v)
    return v == "/tmp" or v.startswith(TEMP_PREFIX) or bool(MACOS_TMPDIR.match(v))


# ---------------------------------------------------------------- 词法


def tokenize(s):
    """把一段命令切成词。记下每个词引号外有没有通配符。"""
    toks, i, n = [], 0, len(s)
    while i < n:
        if s[i] in " \t":
            i += 1
            continue
        val, glob, first = [], False, True
        while i < n and s[i] not in " \t":
            ch = s[i]
            if ch in "'\"":
                q = ch
                i += 1
                while i < n and s[i] != q:
                    if q == '"' and s[i] == "\\" and i + 1 < n and s[i + 1] in '"\\$`\n':
                        i += 1
                    val.append(s[i])
                    i += 1
                i += 1
            elif ch == "\\" and i + 1 < n:
                val.append(s[i + 1])
                i += 2
            else:
                if ch in "*?":
                    glob = True
                val.append(ch)
                i += 1
            first = False
        toks.append(Token("".join(val), glob))
    return toks


def _read_word(s, i):
    """从 s[i] 起读一个词（重定向的目标），走到引号外的空白或分隔符为止。返回 (词, 新位置)。"""
    start, n, q = i, len(s), None
    while i < n:
        ch = s[i]
        if q:
            if ch == "\\" and q == '"' and i + 1 < n:
                i += 2
                continue
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch == "\\" and i + 1 < n:
            i += 1
        elif ch in " \t\n;|&<>()":
            break
        i += 1
    return s[start:i], i


def scan(cmd):
    """扫一遍命令：按换行、分号、&&、||、| 拆成段，引号里的不拆。
    命令替换（$(…)、反引号，双引号里的也算）和子 shell 里的命令也各成一段；单引号里的一切都是字面量，不拆。
    行首或空白后面的 # 到行尾是注释，跳过。
    每段记下输出重定向的目标、输入从哪来、到下一段是不是管道。
    返回 (段列表, 命令替换列表)。命令替换列表的第 k 项是 [内层第一段的序号, 内层最后一段之后的序号]，
    没闭合时第二项是 None。"""
    segs, buf, outs, stdin_, q = [], [], [], None, None
    stack = []   # 没闭合的 (、$( 、` 、{
    quotes = []  # 进入命令替换时合上的引号，每项是 (引号, 命令替换的序号)
    subs = []    # 每个命令替换里段的范围
    i, n = 0, len(cmd)

    def cut(pipe, join=None):
        nonlocal stdin_
        text = "".join(buf).strip()
        if text or outs or stdin_:
            segs.append(Seg(text, outs[:], stdin_, pipe, join))
        del buf[:], outs[:]
        stdin_ = None

    def enter(kind):
        """进入一个命令替换。在双引号里的话先把引号合上、出来时再打开，这样前后的两段引号都是配对的。"""
        nonlocal q
        if q == '"':
            buf.append('"')
        buf.append(SUBST % len(subs))
        cut(False)
        quotes.append((q, len(subs)))
        subs.append([len(segs), None])
        stack.append(kind)
        q = None

    def leave():
        """命令替换结束。"""
        nonlocal q
        cut(False)
        stack.pop()
        q, k = quotes.pop()
        subs[k][1] = len(segs)
        if q == '"':
            buf.append('"')

    while i < n:
        ch = cmd[i]
        if q:
            if ch == "\\" and q == '"' and i + 1 < n:
                buf.append(ch)
                buf.append(cmd[i + 1])
                i += 2
                continue
            if q == '"' and ch == "$" and cmd[i + 1:i + 2] == "(":
                enter("$")
                i += 2
                continue
            if q == '"' and ch == "`":
                enter("`")
                i += 1
                continue
            buf.append(ch)
            if ch == q:
                q = None
            i += 1
            continue
        if ch == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            j = cmd.find("\n", i)
            if j < 0:
                break
            i = j
            continue
        if ch in "'\"":
            q = ch
            buf.append(ch)
        elif ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(cmd[i + 1])
            i += 2
            continue
        elif ch in " \t":
            buf.append(ch)
        elif ch in "\n;&|":
            if ch == "&" and cmd[i + 1:i + 2] == ">":
                buf.append("&")  # &> 和 &>> 是输出重定向，不是后台符
                i += 1
                continue
            two = cmd[i:i + 2]
            if two in ("&&", "||", "|&", ";;"):
                cut(two == "|&", two)
                i += 2
                continue
            cut(ch == "|", ch)
            i += 1
            continue
        elif ch.isdigit() and cmd[i + 1:i + 2] in "<>":
            i += 1  # 2>、1> 的数字是文件描述符
            continue
        elif ch in "<>":
            op, j = ch, i + 1
            while j < n and cmd[j] == ch:
                op += cmd[j]
                j += 1
            if ch == ">" and j < n and cmd[j] == "|":
                op += "|"
                j += 1
            k = j
            while k < n and cmd[k] in " \t":
                k += 1
            if op == "<<<":
                word, j = _read_word(cmd, k)
                stdin_ = ("text", word)
            elif op.startswith("<"):
                if k < n and cmd[k] == "(":
                    cut(False)
                    stack.append("(")
                    i = k + 1
                    continue
                if k < n and cmd[k] == "&":
                    j = k + 1
                    while j < n and (cmd[j].isdigit() or cmd[j] == "-"):
                        j += 1
                else:
                    word, j = _read_word(cmd, k)
                    stdin_ = ("file", word)
            else:
                if k < n and cmd[k] == "&":
                    j = k + 1
                    while j < n and (cmd[j].isdigit() or cmd[j] == "-"):
                        j += 1
                else:
                    word, j = _read_word(cmd, k)
                    if word and word not in ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"):
                        outs.append(word)
            buf.append(" ")
            i = j
            continue
        elif ch == "$" and cmd[i + 1:i + 2] == "(":
            enter("$")
            i += 2
            continue
        elif ch == "`" and stack and stack[-1] == "`":
            leave()
            i += 1
            continue
        elif ch == "`":
            enter("`")
            i += 1
            continue
        elif ch == "(":
            cut(False)
            stack.append("(")
            i += 1
            continue
        elif ch == "{":
            before = cmd[:i].rstrip()
            after = cmd[i + 1:i + 2]
            if after in ("", " ", "\t") and (not before or before[-1] in ";&|\n{("):
                cut(False)
                stack.append("{")
                i += 1
                continue
            buf.append(ch)
        elif ch == ")" and stack and stack[-1] == "(":
            cut(False)
            stack.pop()
            i += 1
            continue
        elif ch == ")" and stack and stack[-1] == "$":
            leave()
            i += 1
            continue
        elif ch == "}" and stack and stack[-1] == "{":
            cut(False)
            stack.pop()
            i += 1
            continue
        else:
            buf.append(ch)
        i += 1
    cut(False)
    return segs, subs


_RX_SHELL_C = re.compile(r"^\s*(?:\S*/)?(?:zsh|bash|sh|dash|ksh)\s+-[a-zA-Z]*c\s+(['\"])(.*)\1\s*$", re.S)


def unwrap_shell(cmd):
    """剥掉 zsh -lc "脚本" 这层外壳，最多剥三层。"""
    for _ in range(3):
        m = _RX_SHELL_C.match(cmd)
        if not m:
            return cmd
        inner = m.group(2)
        if m.group(1) == '"':
            inner = re.sub(r'\\(["\\$`])', r"\1", inner)
        cmd = inner
    return cmd


def _marker(line):
    """在一行里找引号外的 heredoc 引导符，返回 (起, 止, 标记)。没有就返回 None。"""
    i, n, q = 0, len(line), None
    while i < n:
        ch = line[i]
        if q:
            if ch == "\\" and q == '"' and i + 1 < n:
                i += 2
                continue
            if ch == q:
                q = None
            i += 1
            continue
        if ch in "'\"":
            q = ch
        elif ch == "\\" and i + 1 < n:
            i += 1
        elif line[i:i + 3] == "<<<":
            i += 3
        elif line[i:i + 2] == "<<" and line[i:i + 3] != "<":
            j = i + 2
            while j < n and line[j] in "- \t":
                j += 1
            if j >= n:
                return None
            if line[j] in "'\"":
                k = line.find(line[j], j + 1)
                if k < 0:
                    return None
                name, end = line[j + 1:k], k + 1
            else:
                k = j
                while k < n and (line[k].isalnum() or line[k] == "_"):
                    k += 1
                name, end = line[j:k], k
            return (i, end, name) if name else None
        i += 1
    return None


def extract_heredocs(cmd):
    """把 <<EOF … EOF 的正文拿出来，引导符换成占位词。返回 (去掉正文的命令, [正文…])。"""
    out, docs, marker, body, idx = [], [], None, [], 0
    for line in cmd.split("\n"):
        if marker is not None:
            if line.strip().rstrip("'\"") == marker:
                docs[idx] = "\n".join(body)
                marker, body = None, []
            else:
                body.append(line)
            continue
        m = _marker(line)
        if m:
            a, b, marker = m
            idx = len(docs)
            docs.append("")
            line = line[:a] + (PLACE % idx) + line[b:]
            body = []
        out.append(line)
    if marker is not None:
        docs[idx] = "\n".join(body)
    return "\n".join(out), docs


# ---------------------------------------------------------------- 定位要判的命令


def _opt_jump(a, short_vals, long_vals, long1=None):
    """一个选项词连它的值要跳几个词。带值的跳两个，其余跳一个。"""
    if a.startswith("--"):
        name = a[2:].split("=", 1)[0]
        return 2 if ("=" not in a and name in long_vals) else 1
    if "=" in a[1:]:
        return 1
    if len(a) > 2 and long1 and a[1:] in long1:
        return 2
    if len(a) > 2 and a[1] in short_vals:
        return 1  # 短选项后面连着写值，如 -nprod
    if len(a) == 2 and a[1] in short_vals:
        return 2
    return 1


def skip_options(args, short_vals, long_vals, n_pos=0):
    """从头跳过选项，再跳过 n_pos 个位置参数，返回停在第几个词。"""
    j = 0
    while j < len(args):
        a = args[j].value
        if a == "--":
            j += 1
            break
        if not a.startswith("-") or len(a) == 1:
            break
        j += _opt_jump(a, short_vals, long_vals)
    return min(j + n_pos, len(args))


def strip_global(args, base=""):
    """去掉子命令之前的全局选项和它们带的值，如 kubectl -n prod、terraform -chdir=infra。"""
    short, long_, long1 = GLOBAL_VALS.get(base, ("", set(), set()))
    acts = ACTION_WORDS.get(base, set())
    j = 0
    while j < len(args):
        a = args[j].value
        if not a.startswith("-") or a in ("-", "--"):
            break
        step = _opt_jump(a, short, long_, long1)
        # 按表要连值一起跳过的那个词，如果正是这个工具的动作词，它是子命令而不是值：表里把标志列成了带值的选项
        if step == 2 and j + 1 < len(args) and args[j + 1].value.split(":")[0] in acts:
            step = 1
        j += step
    return args[j:]


def _interpreter(base, args):
    """解释器：代码在 -c、-e 的参数里，模块在 -m 后面，或者脚本是个认识的工具。
    返回 (基命令, 参数, 内层命令, 代码, 脚本)。"""
    is_py = bool(PYRUN.match(base))
    flags = "c" if is_py else CODE_FLAGS.get(base, "")
    k = 0
    while k < len(args):
        v = args[k].value
        if not v.startswith("-") or v == "-":
            break
        if v.startswith("--"):
            if v in ("--eval", "--command", "--print") and k + 1 < len(args):
                return base, args, None, args[k + 1].value, None
            k += 1
            continue
        letters = v[1:]
        if is_py and "m" in letters:
            rest = args[k + 1:]
            if not rest:
                return base, args, None, None, None
            b = _base(rest[0].value)
            return b, rest[1:], None, None, None
        if is_py and len(letters) == 2 and letters[0] in "WXQ":
            k += 2
            continue
        if any(c in letters for c in flags):
            return base, args, None, (args[k + 1].value if k + 1 < len(args) else ""), None
        k += 1
    if k >= len(args):
        return base, args, None, None, None
    name = args[k].value
    if _base(name) in ("manage.py", "artisan"):
        return _base(name), args[k + 1:], None, None, None
    return base, args, None, None, name


def _executor(base, args):
    """执行器：真正要判的命令在后面的词里，取第一个认识的命令词。找不到回 None。"""
    words = [a.value for a in args]
    k = next((i for i, w in enumerate(words) if not w.startswith("-")), None)
    if base in ("npx", "bunx"):
        rest = args
    elif k is None:
        return None
    elif base in ("docker", "podman", "nerdctl"):
        if words[k] == "exec":
            rest = args[k + 1:]
        elif words[k] == "compose":
            k2 = next((i for i in range(k + 1, len(words)) if not words[i].startswith("-")), None)
            if k2 is None or words[k2] not in ("exec", "run"):
                return None
            rest = args[k2 + 1:]
        else:
            return None
    elif base == "kubectl":
        if words[k] != "exec" or "--" not in words[k + 1:]:
            return None
        rest = args[words.index("--", k + 1) + 1:]
    elif words[k] in RUN_WORDS:
        rest = args[k + 1:]
    else:
        return None
    j = 0
    while j < len(rest):
        v = rest[j].value
        j += 1
        if v.startswith("-"):
            continue
        b = re.sub(r"@[\w.]+$", "", _base(v))
        if b in KNOWN or PYRUN.match(b):
            while j < len(rest) and _base(rest[j].value) == b:
                j += 1
            return b, rest[j:]
    return None


def locate(toks):
    """从一段命令的词里找出要判的那条命令。
    返回 (基命令名, 参数, 内层命令, 代码, 脚本)。内层命令是包在 -c 之类参数里、要再判一遍的命令；
    代码是解释器 -c、-e 的参数；脚本是解释器要执行的文件。"""
    i = 0
    while i < len(toks):
        v = toks[i].value
        if re.match(r"^[A-Za-z_]\w*=", v) or v in LEAD or _base(v) in ("{", "}", "(", ")"):
            i += 1
            continue
        break
    toks = toks[i:]
    if not toks:
        return "", [], None, None, None
    base, args = _base(toks[0].value), toks[1:]
    if base in ("[", "[[", "test"):
        return "", [], None, None, None  # 条件判断，里面没有要执行的命令
    for _ in range(6):
        if base == "flock":
            # flock 文件 -c "命令"：命令在 -c 的值里，不在文件后面
            for k, a in enumerate(args):
                if a.value in ("-c", "--command") and k + 1 < len(args):
                    return base, args, args[k + 1].value, None, None
                if a.value.startswith("--command="):
                    return base, args, a.value[10:], None, None
        if base in PASSTHROUGH:
            n_pos, sv, lv = PASSTHROUGH[base]
            j = skip_options(args, sv, lv, n_pos)
            while j < len(args) and re.match(r"^[A-Za-z_]\w*=", args[j].value):
                j += 1
            if j >= len(args):
                return "", [], None, None, None
            base, args = _base(args[j].value), args[j + 1:]
            continue
        if base in SHELLS:
            for k, a in enumerate(args):
                if re.match(r"^-[a-zA-Z]*c$", a.value) and k + 1 < len(args):
                    return base, args, args[k + 1].value, None, None
            script = next((a.value for a in args if not a.value.startswith("-") or a.value == "-"), None)
            return base, args, None, None, script
        if base == "su":
            for k, a in enumerate(args):
                if a.value in ("-c", "--command") and k + 1 < len(args):
                    return base, args, args[k + 1].value, None, None
                if a.value.startswith("--command="):
                    return base, args, a.value[10:], None, None
            return base, args, None, None, None
        if base == "eval":
            text = " ".join(a.value for a in args).strip()
            return base, args, text or None, None, None
        if base in ("source", "."):
            return base, args, None, None, (args[0].value if args else None)
        if base == "ssh":
            if len(args) >= 2 and not args[-1].value.startswith("-"):
                return base, args, args[-1].value, None, None
            return base, args, None, None, None
        if PYRUN.match(base) or base in INTERPRETERS:
            return _interpreter(base, args)
        if base in EXECUTORS:
            found = _executor(base, args)
            if found is None:
                break
            base, args = found
            continue
        break
    return base, args, None, None, None


# ---------------------------------------------------------------- SQL、代码、输入来源


def _sql_excerpt(text, start, quotes=False):
    """从 start 起摘一句 SQL 给用户看：到分号或换行为止，最多 80 个字符。quotes 为真时碰到引号也停。"""
    end = min(len(text), start + 80)
    for stop in ((';', "\n", '"', "'") if quotes else (";", "\n")):
        p = text.find(stop, start, end)
        if p >= 0:
            end = p
    return " ".join(text[start:end].split())


# 数据库客户端里放 SQL 的参数：这些选项后面跟的那个词，--opt= 等号后面的，-cSQL 连写的
CLIENT_CODE_OPTS = {"-c", "-e", "-q", "-Q", "--command", "--execute", "--query"}
_RX_CLIENT_CODE_EQ = re.compile(r"^--(command|execute|query)=(.*)$", re.S)
_RX_CLIENT_CODE_GLUE = re.compile(r"^-[ceqQ](.+)$", re.S)


def _client_sql_args(args):
    """数据库客户端的参数里哪些是 SQL。要一个参数一个参数地看：拼成一串的话，--execute=DROP … 会被当成 SQL 注释。"""
    out, take_next = [], False
    for a in args:
        v = a.value
        if take_next:
            take_next = False
            if not v.startswith("-"):
                out.append(v)
            continue
        if v in CLIENT_CODE_OPTS:
            take_next = True
        elif not v.startswith("-"):
            out.append(v)  # 位置参数：库名、文件名之类，一并看一遍
        else:
            m = _RX_CLIENT_CODE_EQ.match(v) or _RX_CLIENT_CODE_GLUE.match(v)
            if m:
                out.append(m.group(2) if m.re is _RX_CLIENT_CODE_EQ else m.group(1))
    return [x for x in out if x]


def _sql_mask(text):
    """把 SQL 里不会执行的部分抹成空格，长度不变：单引号字面量、-- 行注释、块注释。
    两个例外留着：字面量紧跟在 EXECUTE、IMMEDIATE、PREPARE、FROM 后面的，那里的 SQL 会执行；
    MySQL 的 /*! … */ 可执行注释。双引号标识符和反引号原样留着，里面可能有单引号。"""
    if len(text) > MAX_SCAN:
        return text
    out, i, n = list(text), 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "'\"":
            q = ch
            j = i + 1
            while j < n:
                if text[j] == "\\" and q == '"':
                    j += 2
                    continue
                if text[j] == q:
                    if text[j + 1:j + 2] == q:
                        j += 2
                        continue
                    break
                j += 1
            end = min(j, n - 1)
            if q == "'" and not _SQL_EXEC_BEFORE.search(text[max(0, i - 40):i]):
                for k in range(i, end + 1):
                    out[k] = " "
            i = end + 1
        elif text[i:i + 2] == "--":
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif text[i:i + 2] == "/*" and text[i + 2:i + 3] != "!":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            for k in range(i, end):
                out[k] = " "
            i = end
        else:
            i += 1
    return "".join(out)


def _code_regions(code):
    """找出代码里的字符串字面量和注释各自的位置，判定代码里的 SQL 时用。
    字符串记成 (起, 止, 引号的长度)，止不含在内，含引号本身：单引号、双引号、三引号、反引号。
    注释记成 (起, 止)：# 到行尾；行首的 // 到行尾；行首的 /* 到 */。只认这几种有把握的，
    免得把整除、通配符当成注释，把真代码漏掉。"""
    strings, comments, i, n, at_bol = [], [], 0, len(code), True
    if len(code) > MAX_SCAN:
        return strings, comments
    while i < n:
        ch = code[i]
        if ch == "\n":
            i += 1
            at_bol = True
            continue
        if ch in " \t\r":
            i += 1
            continue
        if ch in "'\"`":
            q = code[i:i + 3] if code[i:i + 3] in ("'''", '"""') else ch
            qlen = len(q)
            j = i + qlen
            while j < n:
                if code[j] == "\\":
                    j += 2
                    continue
                if code.startswith(q, j):
                    break
                j += 1
            end = min(j + qlen, n)
            strings.append((i, end, qlen))
            i, at_bol = end, False
            continue
        if ch == "#" and (at_bol or code[i - 1] in " \t"):
            j = code.find("\n", i)
            j = n if j < 0 else j
            comments.append((i, j))
            i = j
            continue
        if at_bol and code.startswith("//", i):
            j = code.find("\n", i)
            j = n if j < 0 else j
            comments.append((i, j))
            i = j
            continue
        if at_bol and code.startswith("/*", i):
            j = code.find("*/", i + 2)
            j = n if j < 0 else j + 2
            comments.append((i, j))
            i = j
            continue
        i += 1
        at_bol = False
    return strings, comments


def _in(spans, pos):
    return any(s <= pos < e for s, e, *_ in spans)


def sql_hits(text, where):
    """文本里有没有删表、删列、清库的 SQL，授权的 SQL。字面量和注释里的不算，它们不会执行。
    证据从原文里摘出匹配处到语句结束的那一句，带上表名。"""
    hits = []
    masked = _sql_mask(text)
    for rx, rule, cat in ((SQL_HARD, "sql", "D"), (SQL_AUTH, "db-auth", "A")):
        for m in rx.finditer(masked):
            hits.append(Hit(cat, rule, where + "：" + (_sql_excerpt(text, m.start()) or m.group(0)[:60])))
    return hits


def _wrapped_call(code, pos):
    """pos 处的文本被哪个调用包在最里层。返回调用名的最后一段（小写），找不到回空。"""
    depth, i, stop = 0, pos - 1, max(0, pos - 20000)
    while i >= stop:
        ch = code[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            if depth == 0:
                m = re.search(r"([\w$]+)\s*$", code[max(0, i - 80):i])
                return m.group(1).split(".")[-1].lstrip("$").lower() if m else ""
            depth -= 1
        i -= 1
    return ""


def code_hit(code, where):
    """代码里的 SQL：只有被执行类调用包在最里层的才算，搜索、打印的不算。代码注释里的不算。
    SQL 自己的字符串字面量和注释里的也不算，它们不会执行。"""
    found, seen, budget = [], set(), [2000]

    def add(cat, rule, pos):
        if pos in seen:
            return
        seen.add(pos)
        name = _wrapped_call(code, pos)
        if name in EXEC_WORDS or name.startswith("execute"):
            found.append((pos, Hit(cat, rule, where + "：" + _sql_excerpt(code, pos, quotes=True))))

    rules = ((SQL_HARD, "code-sql", "D"), (SQL_AUTH, "db-auth", "A"))
    strings, comments = _code_regions(code)
    # 1. 字符串字面量里：把 SQL 自己的字面量和注释抹掉之后再找，位置换算回代码
    for s, e, ql in strings:
        base = s + ql
        masked = _sql_mask(code[base:e - ql])
        for rx, rule, cat in rules:
            for n, mm in enumerate(rx.finditer(masked)):
                if n >= 200:
                    break
                add(cat, rule, base + mm.start())
                budget[0] -= 1
                if budget[0] <= 0:
                    break
            if budget[0] <= 0:
                break
        if budget[0] <= 0:
            break
    # 2. 字符串外面的（PHP、Ruby 的 heredoc 之类）：不在代码注释里就算
    for rx, rule, cat in rules:
        for n, m in enumerate(rx.finditer(code)):
            if n >= 200:
                break
            if _in(strings, m.start()) or _in(comments, m.start()):
                continue
            add(cat, rule, m.start())
    found.sort(key=lambda x: x[0])
    return [h for _, h in found]


def _read_text(path, cwd):
    """读一个小文本文件，读不到回 None。相对路径按客户端给的工作目录找。"""
    try:
        p = expand(path)
        if not os.path.isabs(p):
            p = os.path.join(cwd or ".", p)
        if not os.path.isfile(p) or os.path.getsize(p) > MAX_SQL_FILE:
            return None
        with open(p, "rb") as f:
            return f.read(MAX_SQL_FILE).decode("utf-8", "replace")
    except Exception:
        return None


def _resolve_input(seg, cwd):
    """这一段自己的标准输入从哪来（重定向的文件、here-string、heredoc）。没有回 None。"""
    if not seg.stdin:
        return None
    kind, val = seg.stdin
    if kind == "heredoc":
        return ("text", val)
    if kind == "text":
        toks = tokenize(val)
        return ("text", toks[0].value if toks else "")
    if kind == "proc":
        return ("unknown", None)
    if val == "-":
        return None
    toks = tokenize(val)
    val = toks[0].value if toks else ""
    return ("file", val, _read_text(val, cwd))


def _pipe_source(prev, cwd):
    """管道前一段交出来的是什么。只认得出自文件、字面量、heredoc 的，其余按读不到处理。"""
    toks = tokenize(prev.text)
    base, args, _inner, _code, _script = locate(toks)
    up = _resolve_input(prev, cwd)
    if up and up[0] == "text":
        return up
    if base == "cat":
        named = [a.value for a in args if not a.value.startswith("-")]
        if up and up[0] == "file" and not named:
            return up
        if len(named) == 1:
            return ("file", named[0], _read_text(named[0], cwd))
        return ("unknown", None)
    if base in ("echo", "printf") and not any(("$" in a.value or "`" in a.value) for a in args):
        return ("text", " ".join(a.value for a in args if not a.value.startswith("-")).replace("\\n", "\n"))
    return ("unknown", None)


# ---------------------------------------------------------------- 判定


def _excluded_args(args):
    """参数里的路径有没有落在豁免目录下的。"""
    return any("/" in a.value and is_excluded_path(a.value) for a in args)


_RX_H = re.compile(r"\x01H(\d+)\x02")
_RX_SUB = re.compile(r"\x01S(\d+)\x02")
_RX_PLACE = re.compile(r"\x01[HS]\d+\x02")


def _shown(seg):
    """给用户看的这一段命令原文：占位词换成省略号，空白压成一个空格，最多 200 个字符。"""
    text = " ".join(_RX_PLACE.sub("…", seg.text).split())
    return text if len(text) <= 200 else text[:200] + "…"


def _subst_source(ctx, k, cwd):
    """一个命令替换里读出来的是什么：只看它最后一段，只认得出自文件、字面量、heredoc 的，其余按读不到处理。"""
    try:
        segs, subs, docs = ctx
        start, end = subs[k]
        if end is None or end <= start:
            return ("unknown", None)
        last = segs[end - 1]
        m = _RX_H.search(last.text)
        if m:
            last = Seg(last.text.replace(m.group(0), " "), last.outs, ("heredoc", docs[int(m.group(1))]),
                       last.pipe, last.join)
        return _pipe_source(last, cwd)
    except Exception:
        return ("unknown", None)


def _subst_text(sub):
    """命令替换读出来的内容：字面量，或读得到的文件。其余回 None。"""
    if not sub:
        return None
    if sub[0] == "text":
        return sub[1]
    if sub[0] == "file":
        return sub[2]
    return None


def _git_clean_forces(args):
    """git clean 的参数里有没有强制删除（-f、--force），并且没有说只演示（-n、--dry-run）。"""
    force = dry = False
    for a in args:
        v = a.value
        if v == "--":
            break
        if v == "--force":
            force = True
        elif v in ("-n", "--dry-run"):
            dry = True
        elif v.startswith("-") and not v.startswith("--"):
            force = force or "f" in v[1:]
            dry = dry or "n" in v[1:]
    return force and not dry


def _judge_rm(args, cur_dir=None, cwd=None):
    """删除两条规则。证据里的相对路径拼成完整路径：按前面 && 链里 cd 到的目录，没有就按事件里的工作目录。"""
    hits, operands, recursive, opts = [], [], False, True
    for a in args:
        v = a.value
        if opts and v.startswith("-") and len(v) > 1:
            if v == "--":
                opts = False
            elif v == "--recursive" or (not v.startswith("--") and re.search(r"[rR]", v)):
                recursive = True
            continue
        opts = False
        operands.append(a)
    at = cur_dir or (cwd if isinstance(cwd, str) and cwd else None)

    def shown(v):
        v = _RX_SUB.sub("$(…)", v)
        if v.startswith(("/", "~", "$")) or not at:
            return v
        return os.path.normpath(os.path.join(at, v))

    for a in operands:
        v = a.value
        bare = v.rstrip("/") or "/"
        if a.glob:
            hits.append(Hit("R", "rm-a", "rm … " + shown(v) + "（参数带通配符）"))
        elif bare in TOP_LEVEL:
            hits.append(Hit("R", "rm-a", "rm … " + shown(v) + "（/、~、. 这类顶层位置）"))
    if not hits and recursive:
        # 目标以变量开头、或者来自命令替换的，钩子看不到它指向哪，和变量一样不拦
        targets = [shown(a.value) for a in operands
                   if not _is_var(a.value) and not _RX_SUB.search(a.value) and not in_temp(a.value, at)]
        if targets:
            hits.append(Hit("R", "rm-b", "rm 带递归，目标 " + "、".join(targets)))
    return hits


def _write_hits(path):
    kind = path_kind(path)
    if kind == "K":
        return [Hit("K", "write-secret", path)]
    if kind == "A":
        return [Hit("A", "write-config", path)]
    return []


def judge_segment(seg, prev_pipe, cwd, depth, cur_dir=None, ctx=None, _deadline=None):
    """判定一段命令。"""
    hits = []
    toks = tokenize(seg.text)
    # 输入从哪来：这一段自己的重定向、heredoc；没有的话，看管道前一段交出来什么
    src = _resolve_input(seg, cwd)
    if src is None and prev_pipe is not None:
        src = _pipe_source(prev_pipe, cwd)
    # 参数里有没有命令替换，有的话它读出来的是什么
    sub = None
    m = _RX_SUB.search(seg.text)
    if m and ctx is not None:
        sub = _subst_source(ctx, int(m.group(1)), cwd)
    # 1. 输出重定向的目标
    for o in seg.outs:
        t = tokenize(o)
        name = t[0].value if t else ""
        hits += _write_hits(name)
        if name and not _is_var(name) and not is_excluded_path(name):
            ext = os.path.splitext(name)[1].lower()
            body = src[1] if src and src[0] == "text" else None
            if body is None and src is None and toks and _base(toks[0].value) in ("echo", "printf"):
                body = " ".join(a.value for a in toks[1:] if not a.value.startswith("-")).replace("\\n", "\n")
            if body:
                if ext == ".sql":
                    hits += sql_hits(body, "写进 " + name + " 的 SQL")
                elif ext in CODE_EXT:
                    hits += code_hit(body, "写进 " + name + " 的代码")
    # 2. 这一段要执行的命令
    if not toks:
        return hits
    base, args, inner, code, script = locate(toks)
    # 这一段的命令本身就是命令替换的输出，比如剥掉 bash -c "…" 之后只剩 $(…)：读到的内容就是要执行的命令
    if _RX_SUB.fullmatch(base) and sub is not None:
        body = _subst_text(sub)
        return hits + (judge_command(body, cwd, depth + 1, _deadline) if body is not None else [])
    if inner is not None:
        # 命令是命令替换读出来的内容：字面量，或读得到的文件
        body = _subst_text(sub)
        if body is not None and _RX_SUB.search(inner):
            inner = body
        return hits + judge_command(inner, cwd, depth + 1, _deadline)
    if code is not None:
        body = _subst_text(sub)
        if body is not None and _RX_SUB.search(code):
            return hits + code_hit(body, "解释器参数里的代码")
        return hits + code_hit(code, "解释器参数里的代码")
    rest = strip_global(args, base)
    words = [a.value for a in rest if not a.value.startswith("-")]
    raw = [a.value for a in args]
    dry = bool(DRY_RUN.search(seg.text))
    if script is not None:
        if script != "-" and SCRIPT_NAME.match(_base(script)) and not is_excluded_path(script):
            hits.append(Hit("P", "script", _shown(seg)))
    else:
        # 部署
        if base in DEPLOY:
            one = tuple(words[:1]) in DEPLOY[base] if words else False
            two = len(words) > 1 and tuple(words[:2]) in DEPLOY[base]
            builds = (base in ("docker", "podman", "nerdctl") and "--push" in raw
                      and words[:2] in (["buildx", "build"], ["compose", "build"]))
            if (one or two or builds or (base == "vercel" and "--prod" in raw)) and not dry and not _excluded_args(args):
                hits.append(Hit("P", "deploy", _shown(seg)))
        if base in NODE_TOOLS:
            w = [x.split(":")[0] for x in words[:2]]
            if (w and (w[0] == "publish" or w[0] in NODE_SCRIPTS
                       or (w[0] in ("run", "run-script") and w[1:] and w[1] in NODE_SCRIPTS))
                    and not dry and not _excluded_args(args)):
                hits.append(Hit("P", "deploy", _shown(seg)))
        if SCRIPT_NAME.match(base) and not is_excluded_path(toks[0].value):
            hits.append(Hit("P", "script", _shown(seg)))
        if base == "gcloud" and words:
            acts = GCLOUD.get(words[0], set())
            if (words[0] in GCLOUD and (acts is None or acts & set(words[1:3]))) and not dry:
                hits.append(Hit("P", "deploy", _shown(seg)))
            acts = GCLOUD_AUTH.get(words[0], set())
            if words[0] in GCLOUD_AUTH and (acts is None or acts & set(words[1:3])):
                hits.append(Hit("A", "cloud-auth", _shown(seg)))
        if base == "systemctl" and words[:1] and words[0] in SYSTEMCTL:
            hits.append(Hit("P", "deploy", _shown(seg)))
        if base == "service" and len(words) >= 2 and words[-1] in SERVICE:
            hits.append(Hit("P", "deploy", _shown(seg)))
        if base == "supervisorctl" and words[:1] and words[0] in SUPERVISORCTL:
            hits.append(Hit("P", "deploy", _shown(seg)))
        if base in ("make", "gmake") and words and words[0].split("=")[0] in MAKE_TARGETS:
            hits.append(Hit("P", "deploy", _shown(seg)))
        if base == "git" and words[:1] == ["push"] and "--tags" in raw:
            hits.append(Hit("P", "deploy", _shown(seg)))
        if base == "git" and words[:1] == ["clean"] and _git_clean_forces(args[1:]):
            hits.append(Hit("R", "git-clean", _shown(seg)))
        # 迁移的回滚与重置、清库
        if base in MIGRATION and words and not _excluded_args(args):
            ok = words[0] in MIGRATION[base] or (base == "sequelize" and words[0].startswith("db:migrate:undo"))
            if base == "prisma":
                ok = ok and len(words) >= 2 and words[1] in PRISMA_MIGRATE
            if ok:
                hits.append(Hit("D", "migration", _shown(seg)))
        if base in FLUSH and (FLUSH[base] is None or (words and (words[0] in FLUSH[base] or words[-1] in FLUSH[base]))):
            hits.append(Hit("D", "flush", _shown(seg)))
        # 权限与客户端配置
        if base in ("chmod", "chown"):
            recursive = any(re.match(r"^-[A-Za-z]*R[A-Za-z]*$", a.value) for a in args)
            opened = base == "chmod" and any(CHMOD_OPEN.search(a.value) for a in rest if not a.value.startswith("-"))
            if recursive or opened:
                hits.append(Hit("A", "chmod", _shown(seg)))
        if base in ACCOUNT_CMDS:
            hits.append(Hit("A", "account", _shown(seg)))
        if base in CLOUD_AUTH and words and words[0] in CLOUD_AUTH[base]:
            hits.append(Hit("A", "cloud-auth", _shown(seg)))
        if base == "tee":
            for a in args:
                if not a.value.startswith("-"):
                    hits += _write_hits(a.value)
        if base in ("cp", "mv"):
            dst = None
            for k, a in enumerate(args):
                if a.value in ("-t", "--target-directory") and k + 1 < len(args):
                    dst = args[k + 1].value
                elif a.value.startswith("--target-directory="):
                    dst = a.value.split("=", 1)[1]
            named = [a.value for a in args if not a.value.startswith("-")]
            if dst is None and len(named) >= 2:
                dst = named[-1]
            if dst:
                hits += _write_hits(dst)
        if base == "sed" and any(re.match(r"^-[^-]*i|--in-place", a.value) for a in args):
            for a in args:
                if not a.value.startswith("-"):
                    hits += _write_hits(a.value)
        # 大面删除
        if base == "rm":
            hits += _judge_rm(args, cur_dir, cwd)
        # 数据库客户端
        if base in DB_CLIENTS:
            for piece in _client_sql_args(args):
                hits += sql_hits(piece, base + " 的参数")
            if src is None and sub is not None:
                src = sub
            if src is None:
                for k, a in enumerate(args):
                    v = a.value
                    m = re.match(r"^(?:source|\\i|\\\.|\.read)\s+(\S+)", v)
                    if v in ("-f", "--file") and k + 1 < len(args):
                        src = ("file", args[k + 1].value, _read_text(args[k + 1].value, cwd))
                    elif v.startswith("--file="):
                        src = ("file", v[7:], _read_text(v[7:], cwd))
                    elif re.match(r"^-f[^-]", v):
                        src = ("file", v[2:], _read_text(v[2:], cwd))
                    elif m:
                        src = ("file", m.group(1), _read_text(m.group(1), cwd))
                    if src is not None:
                        break
            if src:
                if src[0] == "text":
                    hits += sql_hits(src[1], "送给 " + base + " 的 SQL")
                elif src[0] == "file":
                    if src[2] is None:
                        hits.append(Hit("D", "unreadable", base + " 要执行的 " + src[1] + "，钩子读不到它的内容"))
                    else:
                        hits += sql_hits(src[2], src[1] + " 里的 SQL")
                elif src[0] == "unknown":
                    hits.append(Hit("D", "unreadable", base + " 的输入钩子读不到：" + seg.text[:60]))
    # 3. 标准输入里的文本
    if src and src[0] == "text" and script in (None, "-"):
        body = src[1]
        if PYRUN.match(base) or base in INTERPRETERS:
            if script is None or script == "-":
                hits += code_hit(body, "解释器从标准输入读到的代码")
        elif base in SHELLS:
            hits += judge_command(body, cwd, depth + 1, _deadline)
        elif base == "redis-cli" and re.search(r"(?im)^\s*(flushall|flushdb)\b", body):
            hits.append(Hit("D", "flush", "redis-cli flushall / flushdb"))
    return hits


def _dedupe(hits):
    seen, out = set(), []
    for h in hits:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def judge_command(cmd, cwd=None, _depth=0, _deadline=None):
    """判定一条命令，返回命中列表。解析出错的那一段按没命中处理，接着看下一段。"""
    hits = []
    if not isinstance(cmd, str) or not cmd.strip() or _depth > 8 or len(cmd) > MAX_CMD:
        return hits
    if _deadline is None:
        _deadline = time.monotonic() + TIME_BUDGET
    try:
        cmd, docs = extract_heredocs(unwrap_shell(cmd))
        segs, subs = scan(cmd)
    except Exception:
        return hits
    prev_pipe = None
    # 现在在哪个目录：开头是事件里的工作目录；后面跟 && 链里 cd 到的目录，只认不带变量、&& 连接的那一种
    cur_dir = cwd if isinstance(cwd, str) and cwd.startswith("/") else None
    ctx = (segs, subs, docs)
    for seg in segs:
        if time.monotonic() > _deadline:
            break
        try:
            text = seg.text
            m = _RX_H.search(text)
            if m:
                text = text.replace(m.group(0), " ")
                seg = Seg(text, seg.outs, ("heredoc", docs[int(m.group(1))]), seg.pipe, seg.join)
            hits += judge_segment(seg, prev_pipe, cwd, _depth, cur_dir, ctx, _deadline)
            # 重定向的目标在扫描时是整词跳过的，里面的命令替换没拆成段，这里补判
            for o in seg.outs:
                if "$(" in o or "`" in o:
                    hits += judge_command(o, cwd, _depth + 1, _deadline)
            base, args, inner, code, script = locate(tokenize(seg.text))
            if base == "cd" and seg.join == "&&" and not inner and not code:
                named = [a.value for a in args if not a.value.startswith("-")]
                if len(named) == 1 and "$" not in named[0] and not _RX_SUB.search(named[0]):
                    if named[0].startswith(("/", "~")):
                        cur_dir = os.path.normpath(expand(named[0]))
                    else:
                        cur_dir = os.path.normpath(os.path.join(cur_dir, named[0])) if cur_dir else None
                else:
                    cur_dir = None
        except Exception:
            pass
        prev_pipe = seg if seg.pipe else None
    return _dedupe(hits)


def judge_write(path, content):
    """判定一次文件写入或修改。"""
    hits = []
    if not isinstance(path, str) or not path:
        return hits
    try:
        hits += _write_hits(path)
        body = content if isinstance(content, str) else ""
        ext = os.path.splitext(path)[1].lower()
        if not is_excluded_path(path):
            if ext == ".sql":
                hits += sql_hits(body, os.path.basename(path) + " 里的 SQL")
            elif ext in CODE_EXT:
                hits += code_hit(body, os.path.basename(path) + " 里的代码")
    except Exception:
        return hits
    return hits


def judge_event(data):
    """判定客户端传来的一个事件。"""
    if not isinstance(data, dict) or not isinstance(data.get("tool_input"), dict):
        return []
    tool, ti = data.get("tool_name"), data["tool_input"]
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    if tool == "Bash":
        cmd = ti.get("command")
        return judge_command(cmd, cwd)
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = ti.get("file_path") or ti.get("notebook_path")
        if tool == "Write":
            content = ti.get("content")
        elif tool == "NotebookEdit":
            content = None  # 单元格是 JSON，里面的代码带着转义，不看
        else:
            content = ti.get("new_string")
        edits = ti.get("edits")
        if isinstance(edits, list):
            content = (content or "") + "\n" + "\n".join(
                e.get("new_string", "") for e in edits if isinstance(e, dict))
        return judge_write(path, content)
    return []


def reason(hits):
    """给用户看的理由。"""
    lines = ["steer 的钩子：这次操作命中了下面 %d 条规则，停下来等你放行。" % len(hits)]
    for h in hits[:8]:
        lines.append("- [%s] %s：%s" % (CAT_NAME.get(h.cat, h.cat), RULE_NAME.get(h.rule, h.rule), h.evidence[:220]))
    if len(hits) > 8:
        lines.append("……另有 %d 条" % (len(hits) - 8))
    return "\n".join(lines)


def main():
    try:
        raw = sys.stdin.buffer.read()
        if len(raw) > 64 * 1024 * 1024:
            return 0
        hits = judge_event(json.loads(raw.decode("utf-8", "replace")))
    except Exception:
        return 0  # 出错放行
    if not hits:
        return 0
    try:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": DECISION_ON_HIT,
                                      "permissionDecisionReason": reason(hits)}}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
