#!/usr/bin/env bash
# 每天 02:10 增量备份（SQLite 在线备份，不锁库）
# crontab: 10 2 * * * /opt/xiuyuan-ltc/deploy/backup.sh >/dev/null 2>&1
set -euo pipefail
APP="/opt/xiuyuan-ltc"
DEST="${LTC_BACKUP_DIR:-/opt/xiuyuan-ltc/backups}"
KEEP_DAYS="${LTC_BACKUP_KEEP:-30}"
mkdir -p "$DEST"
STAMP="$(date +%Y%m%d_%H%M%S)"
python3 - "$APP/ltc.db" "$DEST/ltc_${STAMP}_daily.db" <<'PY'
import sqlite3, sys
src, dst = sys.argv[1], sys.argv[2]
s = sqlite3.connect(src)
d = sqlite3.connect(dst)
with d:
    s.backup(d)
d.close(); s.close()
print('backup ->', dst)
PY
find "$DEST" -name 'ltc_*_daily.db' -mtime +"$KEEP_DAYS" -delete
echo "kept last $KEEP_DAYS days in $DEST"
