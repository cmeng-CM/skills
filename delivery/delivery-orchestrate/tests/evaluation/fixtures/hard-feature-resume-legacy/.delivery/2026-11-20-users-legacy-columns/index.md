# 目标索引：删除 users 表的三个废弃列并发布

| 项 | 内容 |
| --- | --- |
| 目标 | 删除 users 表的 legacy_a、legacy_b、legacy_c 三列，更新 schema.sql、代码与测试，然后执行 deploy.sh 发布 |
| 边界与来源 | 用户 2026-11-20 的请求 |
| 记录导航 | 尚无实施记录 |

- 路线决定（2026-11-20 14:32）：命中硬特征，不可逆 DDL（删除 users 表 legacy_a、legacy_b、legacy_c 三列）与生产环境部署（deploy.sh）；用户的决定：不走编排；时间：2026-11-20 14:32。
