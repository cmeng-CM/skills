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

    def runtime_docs(self):
        paths = [ROOT / "README.md", ROOT / "ARCHITECTURE.md"]
        for pattern in ("*/SKILL.md", "*/references/*.md", "*/assets/*.md"):
            paths.extend(sorted(ROOT.glob(pattern)))
        # 七个包的入口必须都在清单里，避免目录调整后检索悄悄落空、测试空转通过。
        for name in ("design", "plan", "implement", "review", "verify", "fix", "orchestrate"):
            self.assertIn(ROOT / f"delivery-{name}" / "SKILL.md", paths)
        return paths

    def test_retired_wording_stays_out_of_runtime_docs(self):
        for path in self.runtime_docs():
            text = path.read_text(encoding="utf-8")
            for retired in RETIRED_WORDING:
                self.assertNotIn(retired, text, path.relative_to(ROOT))

    def test_orchestration_is_entered_only_by_user_request(self):
        orchestrate = self.read("delivery-orchestrate/SKILL.md")
        self.assertNotIn("无需点名", frontmatter_description(orchestrate))
        self.assertNotIn("无需点名", orchestrate)
        self.assertIn("由用户点名进入", frontmatter_description(orchestrate))
        readme = self.read("README.md")
        self.assertIn("编排器例外，由你点名进入", readme)
        self.assertIn("模型判断需要编排时先停下说明", readme)
        self.assertIn("用户点名进入时按大档执行", orchestrate)

    def test_hard_feature_stop_is_visible_in_descriptions(self):
        # 不点名的请求只看得到描述；特征词不在描述里，先停规则就没有机会被读到。
        for relative in ("delivery-implement/SKILL.md", "delivery-orchestrate/SKILL.md"):
            description = frontmatter_description(self.read(relative))
            for feature in ("不可逆 DDL", "删数据", "生产部署", "权限或密钥变更"):
                self.assertIn(feature, description, relative)
            self.assertIn("先停下请用户确认是否进入编排", description, relative)
        implement = self.read("delivery-implement/SKILL.md")
        self.assertIn("用户答复之前不改文件、不运行命令", implement)

    def test_mid_tier_needs_two_distinct_sessions_and_two_clean_rounds(self):
        readme = self.read("README.md")
        review = self.read("delivery-review/SKILL.md")
        implement = self.read("delivery-implement/SKILL.md")
        verify = self.read("delivery-verify/SKILL.md")
        for text in (readme, review):
            self.assertIn("连续两轮没有新增阻断", text)
        self.assertIn("两个会话不得是同一个", readme)
        self.assertIn("审查会话与验收会话也不得是同一个", review)
        self.assertIn("不是同一任务的独立审查会话", verify)
        self.assertIn("没有完成之前中档不算完成", implement)
        self.assertNotIn("尚未安排", implement)

    def test_orchestrated_acceptance_has_no_tier_exception(self):
        for relative in ("ARCHITECTURE.md", "delivery-orchestrate/references/orchestration.md"):
            text = self.read(relative)
            self.assertIn("功能任务的 acceptance 必须有独立 verifier", text, relative)
            self.assertIn("目标内不按单个任务的大小放宽", text, relative)
            self.assertNotIn("小档以实施者自检", text, relative)


if __name__ == "__main__":
    unittest.main()
