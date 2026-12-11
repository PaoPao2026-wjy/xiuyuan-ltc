#!/usr/bin/env bash
# 一键装到 /opt/xiuyuan-ltc（Debian/Ubuntu）；CentOS 把 apt 换成 dnf 即可
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/xiuyuan-ltc

apt-get update
apt-get install -y python3 python3-venv python3-pip fonts-noto-cjk nginx

id -u ltc >/dev/null 2>&1 || useradd -r -m -d /opt/xiuyuan-ltc -s /usr/sbin/nologin ltc
mkdir -p "$APP"
cp -a "$SRC"/. "$APP"/
cd "$APP"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

chown -R ltc:ltc "$APP"
chmod +x start.sh deploy/*.sh
mkdir -p "$APP/files" "$APP/backups"

sed -i "s#/usr/bin/python3#$APP/.venv/bin/python3#" deploy/ltc.service
cp deploy/ltc.service /etc/systemd/system/ltc.service
systemctl daemon-reload
systemctl enable --now ltc
systemctl --no-pager status ltc | head -20

echo
echo "下一步：改 deploy/nginx-ltc.conf 的域名与证书 → cp 到 /etc/nginx/conf.d/ltc.conf → nginx -t && systemctl reload nginx"

echo
echo "===== 自检（装完必须全 OK）====="
.venv/bin/python - <<'PYEOF'
import sys
print("Python:", sys.executable)
ok = True
for m in ("openpyxl", "docx", "reportlab", "fitz", "rapidocr_onnxruntime", "onnxruntime"):
    try:
        __import__(m); print("  [OK]", m)
    except Exception as e:
        ok = False; print("  [NG]", m, "->", e)
try:
    import ltc_parse
    print("  [OK] OCR 可用" if ltc_parse.ocr_engine_ok() else "  [NG] OCR 不可用")
except Exception as e:
    ok = False; print("  [NG] ltc_parse:", e)
sys.exit(0 if ok else 3)
PYEOF
echo "自检退出码：$?（0 = 全部通过）"
