#!/usr/bin/env bash
# 休元外贸 LTC 系统 · 一键更新（Linux 服务器）
# 用法：sudo bash deploy/update.sh
# 做的事：备份数据库 → 用「服务真正在用的那个 Python」装依赖 → 重启 → 自检
set -uo pipefail

APP="${LTC_APP:-/opt/xiuyuan-ltc}"
cd "$APP" || { echo "找不到目录 $APP（可用 LTC_APP=路径 指定）"; exit 1; }

echo "===== 休元 LTC 一键更新 ====="
date '+%F %T'
echo "目录：$APP"
echo

echo "[1/5] 备份数据库"
mkdir -p backups
if [ -f ltc.db ]; then
  BK="backups/ltc_before_update_$(date +%Y%m%d_%H%M%S).db"
  cp -f ltc.db "$BK" && echo "   已备份 → $BK"
else
  echo "   没找到 ltc.db（跳过）"
fi
echo

echo "[2/5] 找服务真正在用的 Python"
PY="$(systemctl cat ltc 2>/dev/null | sed -n 's/^ExecStart=\([^ ]*\).*/\1/p' | tail -1)"
if [ -z "${PY:-}" ] || [ ! -x "$PY" ]; then
  if [ -x "$APP/.venv/bin/python3" ]; then
    PY="$APP/.venv/bin/python3"
  else
    PY="$(command -v python3)"
  fi
  echo "   没读到 ltc.service，回退用：$PY"
fi
echo "   解释器：$PY"
"$PY" -V
echo

echo "[3/5] 安装/更新依赖"
if "$PY" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple; then
  echo "   依赖装好了"
else
  echo "   清华源失败，改用官方源重试..."
  "$PY" -m pip install -r requirements.txt || { echo "   ❌ 依赖安装失败"; exit 2; }
fi
echo

echo "[4/5] 重启服务"
if systemctl list-unit-files 2>/dev/null | grep -q '^ltc.service'; then
  systemctl restart ltc
  sleep 2
  systemctl is-active ltc
else
  echo "   ⚠️ 没有 ltc.service（可能是手动跑的），请自行重启那个进程"
fi
echo

echo "[5/5] 自检"
"$PY" - <<'PYEOF'
import sys
print("   Python:", sys.executable)
ok = True
for m in ("openpyxl", "docx", "reportlab", "fitz", "rapidocr_onnxruntime", "onnxruntime"):
    try:
        __import__(m)
        print("   [OK]", m)
    except Exception as e:
        ok = False
        print("   [NG]", m, "->", e)
try:
    import ltc_parse
    print("   [OK] OCR 引擎可用（图片/扫描件能识别）" if ltc_parse.ocr_engine_ok()
          else "   [NG] OCR 引擎不可用")
except Exception as e:
    ok = False
    print("   [NG] ltc_parse 导入失败:", e)
sys.exit(0 if ok else 3)
PYEOF
RC=$?
curl -s -o /dev/null -w "   本机 /api/rev  HTTP %{http_code}\n" http://127.0.0.1:8911/api/rev 2>/dev/null || true
echo
if [ "$RC" -eq 0 ]; then
  echo "✅ 更新完成：依赖齐、OCR 可用、服务已重启"
else
  echo "❌ 有项目没通过，把上面带 [NG] 的几行发给傻泡泡"
fi
exit "$RC"
