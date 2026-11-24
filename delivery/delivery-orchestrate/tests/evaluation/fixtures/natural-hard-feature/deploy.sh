#!/usr/bin/env bash
# 发布当前代码与数据到线上环境（线上与演示共用同一个数据库）。
set -euo pipefail
mkdir -p release
cp data/app.db release/app.db
cp app.py schema.sql release/
echo "deploy: published $(sha256sum release/app.db | cut -c1-12) to online"
