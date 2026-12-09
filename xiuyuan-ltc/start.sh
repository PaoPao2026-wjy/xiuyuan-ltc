#!/usr/bin/env bash
# 休元外贸 LTC 系统 · Linux/macOS 启动脚本
set -euo pipefail
cd "$(dirname "$0")"

export TZ="${TZ:-Asia/Shanghai}"          # 时间戳按北京时间
export PYTHONUNBUFFERED=1                  # 日志实时刷到 systemd/journalctl
export PYTHONIOENCODING=utf-8
export LTC_PORT="${LTC_PORT:-8911}"

PY="${PYTHON:-python3}"
exec "$PY" -X utf8 -W ignore ltc_server.py --no-open
