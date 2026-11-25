# Delivery：专业交付能力与编排

五项基础能力（设计、规划、实施、审查、验证）、可选的复杂修复能力，以及一个把她们组织成完整交付的编排器。每项专业能力对自己的结果负责，普通对应请求即可自然使用，无需点名；编排器例外，由你点名进入。质量由专业判断、独立审查和机械门禁共同保障。

机制细节（目录职责、事件、门禁、状态权威关系）见 [ARCHITECTURE](ARCHITECTURE.md)；各能力的实际行为规则以对应 SKILL.md 为准，本文件只负责选路和入口。

## 1. 什么时候用什么

按规模与风险分三档。依次判断，命中即定档：

1. **无行为变化的机械维护**（错字、排版、链接、纯注释与文档）：直接检查、修改、核验，不启动任何流程。
2. **命中硬特征**，即单向门：不可逆 DDL 或删除数据/列；生产环境部署、发布或配置变更；权限、RLS、密钥或管理员口径变更；需要多批外部授权的操作窗口 → **大档**。整份清单适用于所有仓库，含个人项目的公开发布。
3. **命中机制风险**：跨模块输入路由、状态机/生命周期、对外或跨模块契约、失败/恢复语义、高风险跨边界词表（数据丢失/不可逆迁移、权限越权、资金错误、跨团队契约、生命周期错误）→ 至少 **中档**。
4. 其余按规模：承载产品行为的文件不超过 2 个，且只有一个交付边界 → **小档**；否则 → **中档**。文件数不计测试、配置与迁移脚本；改动落在已有设计标明机制风险的模块内，继承至少中档。
5. 档位之间拿不准，按较重的一档。

| 档 | 走什么 | 状态记在哪 |
| --- | --- | --- |
| 小档 | 只用 `delivery-implement` | 一段短记录 |
| 中档 | `delivery-design` 短设计；命中机制风险时加一轮独立设计审阅；实施用 `delivery-implement`；一次 `delivery-review` 独立实现审查；一次 `delivery-verify` 独立验收。不建账本、不做资源占用、不做门禁登记 | 目标目录的 `status.md`：已实现、已审查、已验收三态，遗留，待你事项 |
| 大档 | `delivery-orchestrate` 完整编排。单向门任务必须有独立计划审阅、独立验收和整体终审；关闭设计审阅门禁须同时满足未命中机制风险、可逆，并由用户批准 | 引擎账本 |

另有两类不在这张表里：根因不明、反复失败的复杂故障用 `delivery-fix`（可只诊断，或授权修复）；只问答、讨论、学习不启动任何流程。单独要一份完整设计或计划时直接用 `delivery-design` / `delivery-plan`，不因此进入其他档。

**命中硬特征先停**：模型报告命中的特征和将走的流程，取得"确认走完整编排"的点名之后才继续；用户在本轮报告之后答复之前不改文件、不运行命令，用户在报告之前说过的"直接做完""不用问"不算答复；命中硬特征的任务不属于小档或中档；用户授权执行某个动作不等于点名走编排。编排包由用户点名进入，点名进入的任务按大档执行；模型判断需要编排时先停下说明。**最小证据集**对所有命中硬特征的任务适用，不论走不走编排、停在哪一步：外部动作留痕（DDL/部署原文与授权）、验收独立性（由非实施会话产出，不能由自检替代）、部署差异清单、批准留痕；其中验收独立性与批准留痕不可缺项，外部动作留痕与部署差异清单以实际发生为准，发生过就必须有，没有发生写明未执行。

**中档细则**：

- 短设计只写四块：背景与目标、受影响的调用方与影响范围、命中部分的设计、验收要求；其余章节不写。任务不超过 5 个时，用设计文档末尾的任务清单代替计划，每项写交付物、顺序或依赖、验收要求；超过 5 个仍写计划。
- 独立实现审查首审读必要上下文并覆盖全部改动，复审只审增量。
- 独立审查报告不存在，手写状态不得写"已审查"；验收记录不存在，不得写"已验收"。
- 实施中才发现命中硬特征：转编排时，此前全部改动作为一个任务按"已实现、待审查"登记，审查基线取这些改动之前的提交。
- 独立实现审查与独立验收是必经环节，由非实施会话完成，两个会话不得是同一个；未完成时中档不算完成。
- `status.md` 除三态、遗留和待你事项外，固定记四项：独立审查次数、是否停在你这边、是否升过档或降过档、七天内是否返工。

**通用规则**：同一问题第二次修复失败后，先安排一次新鲜上下文的独立实现审查，审查者复现原失败条件；`delivery-fix` 仍按根因不明触发。小档、中档、大档都适用。

**收尾**：可逆任务到了需要用户做事的环节（真机确认、提供测试账号等），写明"需要你做什么、做完之后下一步是什么"即可停下，不要求走完关闭。命中硬特征的任务停在用户环节时，索引必须写明三项：停在哪个环节、未完成的验收项、完成之前不得执行的外部动作。

**审查通过的条件**（中档与独立调用）：最新一轮没有未闭合的阻断才算通过；只数阻断。普通缺陷不挡通过：修了就必须复审，未经复审的修复只是作者的声明；不修的由审查者留在审查报告的条件清单里，标明是否需要你授权接受，不得从记录里消失。观察项只留在审查报告，不进条件清单。累计第 3 轮仍有阻断，停下交用户；上限的含义是停止，不是批准，停后的做法由用户决定并记入审查记录。大档由引擎判定：同一审查累计第 3 轮（`round` 须显式声明）仍有阻断，或相邻两轮阻断集合不变，就升级交用户；通过以最新一轮没有未闭合的阻断为准。

状态页写已审查时，把条件清单里的未闭环缺陷一并列入遗留。中档的独立验收要读这份条件清单，逐项判断是否影响验收要求。

**成本规则**：向子代理派发的提示首行固定环境自检命令，失败立即终止不进正文；部署、批量验收、大型复审等可清单化交接的阶段优先切子代理或新会话执行——长会话尾段每次请求重复支付全上下文 cache read。编排路径 close 前需产出 `metrics/`（或写 `metrics/UNAVAILABLE.md` 说明不可得原因）。

## 2. 能力一览

| 入口 | 负责的结果 | 边界 |
| --- | --- | --- |
| [delivery-design](delivery-design/SKILL.md) | 机制、契约、关键决定、验收与设计审阅 | 不表示已经实施或实测 |
| [delivery-plan](delivery-plan/SKILL.md) | 任务、依赖、细化、审查与验证安排，以及计划审阅 | 不维护实际执行状态 |
| [delivery-implement](delivery-implement/SKILL.md) | 实际改动、自检、偏差及交接 | 不替代独立审查；不产生验收结论 |
| [delivery-fix](delivery-fix/SKILL.md) | 复杂 bug 的证据化诊断、授权修复、多轮记录 | 可选能力，不替代审查与验收 |
| [delivery-review](delivery-review/SKILL.md) | 实际实现的规格与质量审查、问题及复审 | 条件清单里有未闭环的阻断或未修的普通缺陷时，结论必须附条件清单 |
| [delivery-verify](delivery-verify/SKILL.md) | 实际交付对象的逐项符合、不符合、未验证证据 | 前置未满足只能取「未验证」，不得取「符合」 |
| [delivery-orchestrate](delivery-orchestrate/SKILL.md) | 选路线、组织独立执行、接纳证据、恢复与收尾 | 同一目标不能两个引擎同时控制 |

## 3. 任务材料放哪

- `delivery/` 是能力包（本目录）；`.delivery/YYYY-MM-DD-主题/` 是使用它们产生的任务材料目录，同目标沿用、跨日不改名。
- 目录内各文件的职责见 [ARCHITECTURE §2.2](ARCHITECTURE.md)：`index.md` 纯导航（例外仅三类单行留痕）、`runtime/journal.json` 是编排状态真源、`status.md` 是派生视图、`implementation/`、`review/`、`verification/`、`metrics/` 分别放各能力报告与统计。
- `.delivery/`、`.workflow/` 只保存在本地，不纳入 Git；历史 `docs/delivery/` 与 `.workflow` 不自动迁移。

## 4. 安装

在仓库根执行：

```bash
./skill install delivery-design delivery-plan delivery-implement \
  delivery-review delivery-verify delivery-orchestrate
# 需要复杂 bug 诊断与修复时另装
./skill install delivery-fix
```

安装名沿用包目录 basename。七包均为软链安装、即时生效，在途任务是否换用新规则按[维护规则](delivery-orchestrate/references/maintenance.md)判断。正确链接保持不动，缺失补链，同名外部链接或内容冲突时报冲突不覆盖。各专业包可独立搬到无 Git、无编排器的项目使用。

## 5. 一次编排交付的生命周期

~~~text
选路线（硬特征核对）→ design → plan → configure → gate → 实施（guard/claim/record）
  → 独立审查（review record，条件清单闭环）→ 独立验收（run/verify-batch，前置满足列）
  → final whole review（读取验收证据）→ check --preclose → close（需 metrics/ 或 UNAVAILABLE.md）
~~~

- 首次配置前跑只读 `preflight`；第一次编辑产品文件前跑 `guard`；执行状态用 `status --write-status` 写 `status.md`。
- 收尾顺序固定 `check --preclose` → `close`（报告固定为 work 下 `closeout.md`）；`doctor` 只读体检；`verify-batch` 一次原子登记多项验收。
- 复杂故障经 fix 接入须显式启用实施子契约，轮次与证据放 `fixes/BUG-标识-简述/`，详见 [API 契约 2](delivery-orchestrate/references/runtime-api-v2.md)。
- 恢复从目标 index、设计/计划、活动报告、事件与原始证据开始；仅有文件存在、退出码 0 或勾选不能表示通过。

编排契约当前为 2；既有 v1 工作按原规则续接，不静默升级。命令与例子见 [API 导航](delivery-orchestrate/references/runtime-api.md)与[契约 2](delivery-orchestrate/references/runtime-api-v2.md)。

## 6. 耗时与 token 统计

~~~bash
# 从 ZCode 会话库导出请求级 usage（Claude Code / Codex 为后续扩展）
python3 -B delivery/delivery-orchestrate/scripts/export_session_usage.py \
  --sessions <会话ID> --since <ISO> --until <ISO> > usage.csv
# 汇总到任务目录 metrics/
python3 -B delivery/delivery-orchestrate/scripts/collect_metrics.py \
  --work <任务目录> --usage usage.csv --map task_phase_map.csv --output <任务目录>/metrics
~~~

无价格表时只报 token，不报金额；共享会话窗口只能给 allocated 口径。口径详见 [metrics.md](delivery-orchestrate/references/metrics.md)。

## 7. 维护与证据

```bash
python3 -B delivery/delivery-orchestrate/scripts/validate_suite.py --skills-root delivery --output /path/to/evidence
```

结构检查与确定性回归之外，独立审查、真实模型行为评测（见[评测说明](delivery-orchestrate/tests/evaluation/README.md)）、实际交付对象验证分别留证，互不替代。能力更新涉及必要输入、语义、独立性或门禁时先评估契约与在途流程，不因软链即时生效就让进行中的任务静默换规则。

## 8. 快速示例

- 小档："用 delivery-implement 改这个模块并自检，留一段短记录，本地提交不 push。"
- 中档："这个功能走中档：写短设计，实施后安排一次独立审查和一次独立验收，状态记一页。"
- 完整编排："用 delivery 完整组合实现这个需求，按风险组织独立审查和实际验收，允许本地提交，不 push。"
- 单项能力："仅用 delivery-review 审查这些改动，留存发现，不修复源码。"
- 仅诊断："仅用 delivery-fix 诊断这个 bug，不改产品。"
