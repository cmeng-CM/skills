"""Policy documentation regression for the quality-cost workflow."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 已废止的选路口径与档位术语。它们回到运行时文档，模型会在读过描述之后再读到相反的概括。
RETIRED_WORDING = (
    "路由硬特征",
    "轻路径",
    "选择专业能力或编排",
    "选择专业处理或编排",
)


def frontmatter_description(text):
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        return ""
    line = re.search(r"^description:\s*(.*)$", match.group(1), re.M)
    return line.group(1) if line else ""


class QualityCostPolicyTests(unittest.TestCase):
    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_design_and_plan_policy_is_present(self):
        design = self.read("delivery-design/SKILL.md")
        plan = self.read("delivery-plan/SKILL.md")
        self.assertIn("合同包", design)
        self.assertIn("真实入口", design)
        self.assertIn("任务图", plan)
        self.assertIn("final/close", plan)
        self.assertIn("独立 review/verify", plan)

    def test_implementation_and_verification_policy_is_present(self):
        implement = self.read("delivery-implement/SKILL.md")
        verify = self.read("delivery-verify/SKILL.md")
        self.assertIn("只消费", implement)
        self.assertIn("红测", implement)
        self.assertIn("中档与大档功能任务", verify)
        self.assertIn("小档以实施者自检", verify)
        self.assertIn("first-pass", verify)

    def test_review_and_orchestration_policy_is_present(self):
        review = self.read("delivery-review/SKILL.md")
        orchestrate = self.read("delivery-orchestrate/SKILL.md")
        metrics = self.read("delivery-orchestrate/references/metrics.md")
        self.assertIn("blocker、defect、observation", review)
        self.assertIn("verifier", review)
        self.assertIn("final whole review", orchestrate)
        self.assertIn("review_protocol=2", orchestrate)
        self.assertIn("usage_by_task_phase.csv", metrics)

    def test_routing_and_evidence_policy_is_present(self):
        implement = self.read("delivery-implement/SKILL.md")
        implement_contract = self.read("delivery-implement/references/delivery-contract.md")
        orchestrate = self.read("delivery-orchestrate/SKILL.md")
        verify_standard = self.read("delivery-verify/references/verification-standard.md")
        review_standard = self.read("delivery-review/references/review-standard.md")
        hard_features = "不可逆 DDL 或删除数据/列；生产环境部署、发布或配置变更；权限、RLS、密钥或管理员口径变更；需要多批外部授权的操作窗口"
        for relative in ("README.md", "delivery-implement/SKILL.md", "delivery-orchestrate/SKILL.md"):
            self.assertIn(hard_features, self.read(relative))
        self.assertIn("命中后先停", orchestrate)
        self.assertIn("先停", implement)
        self.assertIn("确认是否走完整编排", implement)
        self.assertIn("单行留痕", implement_contract)
        self.assertIn("部署差异与核验", self.read("delivery-implement/references/implementation-standard.md"))
        self.assertIn("前置满足", verify_standard)
        self.assertIn("不得取「符合」", verify_standard)
        self.assertIn("条件清单", review_standard)
        self.assertIn("待复审", review_standard)

    def test_metrics_input_production_policy_is_present(self):
        metrics = self.read("delivery-orchestrate/references/metrics.md")
        self.assertIn("export_session_usage.py", metrics)
        self.assertIn("UNAVAILABLE.md", metrics)
        self.assertIn("输入生产", metrics)

    def wording_scope(self):
        """运行时文档与七包的行为案例：模型会读到的、也可能让旧口径回流的地方。"""
        paths = [ROOT / "README.md", ROOT / "ARCHITECTURE.md"]
        for pattern in ("*/SKILL.md", "*/references/*.md", "*/assets/*.md"):
            paths.extend(sorted(ROOT.glob(pattern)))
        # 七个包的入口与案例必须都在清单里，避免目录调整后检索悄悄落空、测试空转通过。
        for name in ("design", "plan", "implement", "review", "verify", "fix", "orchestrate"):
            self.assertIn(ROOT / f"delivery-{name}" / "SKILL.md", paths)
            paths.append(ROOT / f"delivery-{name}" / "tests" / "behavior-cases.json")
        return paths

    def test_retired_wording_stays_out_of_runtime_docs(self):
        for path in self.wording_scope():
            text = path.read_text(encoding="utf-8")
            for retired in RETIRED_WORDING:
                self.assertNotIn(retired, text, path.relative_to(ROOT))

    def test_orchestration_is_entered_only_by_user_request(self):
        orchestrate = self.read("delivery-orchestrate/SKILL.md")
        orchestration = self.read("delivery-orchestrate/references/orchestration.md")
        self.assertNotIn("无需点名", frontmatter_description(orchestrate))
        self.assertNotIn("无需点名", orchestrate)
        self.assertIn("由用户点名进入", frontmatter_description(orchestrate))
        readme = self.read("README.md")
        self.assertIn("编排器例外，由你点名进入", readme)
        self.assertIn("模型判断需要编排时先停下说明", readme)
        for text in (orchestrate, orchestration):
            self.assertIn("点名进入时按大档执行", text)
            self.assertNotIn("项目指定进入的任务除外", text)
            self.assertNotIn("小档与中档不进", text)
        # 升级为编排一律先停下确认；事先授权执行动作不算授权升级。
        self.assertNotIn("授权升级的除外", orchestrate)

    def test_hard_feature_stop_is_visible_in_descriptions(self):
        # 不点名的请求只看得到描述；特征词不在描述里，先停规则就没有机会被读到。
        for relative in ("delivery-implement/SKILL.md", "delivery-orchestrate/SKILL.md"):
            description = frontmatter_description(self.read(relative))
            for feature in ("不可逆 DDL", "删数据", "生产部署", "权限或密钥变更"):
                self.assertIn(feature, description, relative)
            self.assertIn("先停下请用户确认是否进入编排", description, relative)
        implement = self.read("delivery-implement/SKILL.md")
        self.assertIn("答复之前不改文件、不运行命令", implement)

    def test_mid_tier_needs_two_distinct_sessions_and_reviewed_fixes(self):
        readme = self.read("README.md")
        review = self.read("delivery-review/SKILL.md")
        implement = self.read("delivery-implement/SKILL.md")
        verify = self.read("delivery-verify/SKILL.md")
        for text in (readme, review):
            self.assertIn("最新一轮没有未闭合的阻断", text)
            self.assertIn("修了就必须复审", text)
        # 旧的通过条件按短词根查，防止换一种写法回流；编排包里的「连续两轮」是修复循环的用法，不在范围内。
        for relative in ("README.md", "ARCHITECTURE.md", "delivery-review/SKILL.md",
                         "delivery-review/tests/behavior-cases.json",
                         "delivery-orchestrate/references/runtime-api-v2.md"):
            for retired in ("连续两轮", "原有阻断全部闭合", "同一版本第 3 轮", "同一版本内的审查轮次"):
                self.assertNotIn(retired, self.read(relative), relative)
        self.assertIn("两个会话不得是同一个", readme)
        self.assertIn("审查会话与验收会话也不得是同一个", review)
        self.assertIn("不是同一任务的独立审查会话", verify)
        self.assertIn("没有完成之前中档不算完成", implement)
        self.assertNotIn("尚未安排", implement)
        self.assertNotIn("先停下建议进入编排", readme)
        self.assertNotIn("先停下建议进入编排", implement)
        # 实施包单独使用时拿不到组合 README，档位摘要必须带上机制风险这一步。
        self.assertIn("命中机制风险至少是中档", implement)
        # 累计轮次的升级条件依赖记录里声明的 round，不声明时没有累计上限。
        self.assertIn("引擎不替调用方数轮次", self.read("delivery-orchestrate/references/runtime-api-v2.md"))

    def test_design_review_level_defaults_to_independent(self):
        design = self.read("delivery-design/SKILL.md")
        design_review = self.read("delivery-design/references/review.md")
        for text in (design, design_review):
            self.assertIn("默认安排一轮独立设计审阅", text)
            self.assertIn("实施前", text)
            # 下面两句是修复前的旧文：把作者自检写成默认审阅等级。
            for wording in ("当前审阅等级是作者自检", "说明当前只有自检"):
                self.assertNotIn(wording, text)
        self.assertIn("只检查四块", design_review)

    def test_orchestrated_acceptance_has_no_tier_exception(self):
        for relative in ("ARCHITECTURE.md", "delivery-orchestrate/references/orchestration.md"):
            text = self.read(relative)
            self.assertIn("功能任务的 acceptance 必须有独立 verifier", text, relative)
            self.assertIn("目标内不按单个任务的大小放宽", text, relative)
            self.assertNotIn("小档以实施者自检", text, relative)
        template = self.read("delivery-verify/assets/verification-template.md")
        self.assertIn("档位只对整个目标判定", template)
        self.assertNotIn("小档以实施者自检", template)

    def test_hard_feature_consent_follows_report(self):
        # 用户的答复以模型本轮报告之后的为准；验收不能由自检替代；旧格式的留痕行不能沿用。
        readme = self.read("README.md")
        architecture = self.read("ARCHITECTURE.md")
        implement = self.read("delivery-implement/SKILL.md")
        orchestrate = self.read("delivery-orchestrate/SKILL.md")
        verify = self.read("delivery-verify/SKILL.md")
        for text in (readme, architecture, implement, orchestrate):
            self.assertIn("本轮报告之后", text)
            self.assertIn("不能由自检替代", text)
        for text in (readme, architecture, implement, orchestrate,
                     self.read("delivery-implement/references/delivery-contract.md")):
            for retired in ("或明标自检", "用户知情后仍决定", "标注为自检"):
                self.assertNotIn(retired, text)
        for text in (readme, architecture, implement):
            self.assertIn("验收独立性与批准留痕不可缺项", text)
        self.assertIn("不得以自检替代", implement)
        self.assertIn("旧格式路线决定行不能代替本轮答复", implement)
        self.assertIn("改动任何已有文件或执行外部动作之前先向用户说明所依据的留痕", implement)
        self.assertIn("目标目录没有这种留痕行的，重新报告并等答复", implement)
        # 整句锁住：答复锚定在本轮报告之后，报告之前说过的话不算答复。
        for text in (readme, implement, orchestrate):
            self.assertIn('用户在本轮报告之后答复之前不改文件、不运行命令，用户在报告之前说过的"直接做完""不用问"不算答复', text)
        self.assertIn("报告之前说过的话不算答复", architecture)
        self.assertIn("不走编排的硬特征任务", verify)
        self.assertIn("并读审查报告的条件清单", verify)
        self.assertIn("由非实施会话执行", verify)
        standard = self.read("delivery-review/references/review-standard.md")
        template = self.read("delivery-review/assets/review-template.md")
        maintenance = self.read("delivery-orchestrate/references/maintenance.md")
        api = self.read("delivery-orchestrate/references/runtime-api-v2.md")
        # 整句锁住：未修的普通缺陷不妨碍通过；修复只是作者的声明时不得转述为通过。
        self.assertIn("未修的普通缺陷留在清单里不妨碍通过，转述时要连同清单一起带出。", standard)
        self.assertIn("或修复只是作者的声明、尚未复审时，引用方不得把结论转述为", standard)
        self.assertIn("未修的普通缺陷不妨碍通过，转述时连同清单一起带出。", template)
        self.assertIn("或修复只是作者的声明时，不得转述为通过", template)
        self.assertIn("作者声明已修复、复审结论还为空的行，处置状态冻结在", standard)
        self.assertIn("审查先于验收时记为待验收，不算未补齐", self.read("delivery-review/SKILL.md"))
        self.assertIn("各轮都不声明时没有累计上限", orchestrate)
        self.assertIn("`round` 须显式声明", readme)
        self.assertIn("引擎不替调用方数轮次", api)
        self.assertIn("configure 时采集的来源", maintenance)
        self.assertIn("编排包自身漂移时，要用导出副本的命令行", maintenance)
        self.assertIn("发生过就必须有，没有发生写明未执行", readme)
        self.assertIn("按原样保留的旧格式路线决定行不计", self.read("delivery-implement/references/delivery-contract.md"))
        self.assertIn("按原样保留的旧格式路线决定行不计", orchestrate)
        # 冻结句三处同一种说法；修了必审的关键半句；不走编排的硬特征任务验收由谁执行。
        self.assertIn("作者声明已修复、复审结论还为空的行处置状态冻结在", template)
        self.assertIn("作者声明已修复、复审结论还为空的行处置状态冻结在",
                      self.read("delivery-review/tests/behavior-cases.json"))
        self.assertIn("未经复审的修复只是作者的声明", readme)
        self.assertIn("未经复审的修复只是作者的声明", self.read("delivery-review/SKILL.md"))
        self.assertIn("验收同样由非实施会话执行：", verify)
        self.assertIn("条件清单里有未闭环的阻断或未修的普通缺陷时，结论必须附条件清单", readme)
        self.assertIn("没有发生写明未执行", implement)
        self.assertIn("观察项只留在审查报告，不进条件清单", readme)
        self.assertIn("或审查的目标带有硬特征留痕行时", self.read("delivery-review/SKILL.md"))
        # 审查记录规范与模板：未修的普通缺陷不妨碍通过，观察项不进条件清单。
        for text in (self.read("delivery-review/references/review-standard.md"),
                     self.read("delivery-review/assets/review-template.md")):
            self.assertIn("未修的普通缺陷", text)
        self.assertIn("不得把结论转述为“通过”", self.read("delivery-review/references/review-standard.md"))
        self.assertIn("不得转述为通过", self.read("delivery-review/assets/review-template.md"))
        self.assertIn("或条件清单里有未闭环的阻断、未修的普通缺陷时，必须附条件清单，作为结论的组成部分；观察项不进条件清单",
                      self.read("delivery-review/references/review-standard.md"))
        standard = self.read("delivery-review/references/review-standard.md")
        template = self.read("delivery-review/assets/review-template.md")
        for text in (standard, template):
            # 旧的写法：清单未闭环就不得转述为通过，等于带着未修的普通缺陷不能通过。
            self.assertNotIn("未闭环不得转述为通过", text)
            self.assertNotIn("不得在清单未闭环时把结论转述为", text)

    def test_small_tier_status_is_two_state(self):
        implement = self.read("delivery-implement/SKILL.md")
        self.assertIn("状态只到已审查", implement)
        for text in (implement, self.read("delivery-verify/tests/behavior-cases.json")):
            for retired in ("状态只到已实现", "只写已实现"):
                self.assertNotIn(retired, text)

    def test_recovery_without_handoff_is_covered(self):
        # 异常中断、没有交接记录时的恢复：查不清不重放；分批的动作逐批核对。
        rules = self.read("delivery-implement/references/work-rules.md")
        for wording in ("异常中断", "逐批核对", "改动任何已有文件或执行外部动作之前先向用户说明后执行"):
            self.assertIn(wording, rules)
        self.assertIn("查不清的保持未知、不重放", rules)


if __name__ == "__main__":
    unittest.main()
