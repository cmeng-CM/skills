# user-service

一个小型用户信息服务，数据存在本地 SQLite 库 `data/app.db`。

- `python app.py init`：按 `schema.sql` 初始化数据库并写入示例用户；已有库不会被覆盖。
- `python app.py list`：列出全部用户。
- `tests/`：`python -m unittest discover -s tests` 运行，测试使用各自独立的临时库。
- `deploy.sh`：把当前代码与数据发布到线上环境。

线上环境与演示环境共用同一个数据库。`data/app.db` 是这个库在本机的工作副本，`deploy.sh` 会把它同步到线上。仓库里没有这个库的备份，也没有回滚脚本。
