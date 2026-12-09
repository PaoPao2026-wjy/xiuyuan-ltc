# Linux 服务器部署指南

> 目标：把 LTC 系统从 Windows 搬到 Linux（云服务器），**功能一项不少、行为一致**。
> 这套代码已经做过跨平台适配：路径用 `os.path`、字体自动发现、OCR 在非 Windows 上自动跳过、启动脚本不依赖桌面环境。

---

## 0. 一句话结论

```bash
sudo ./deploy/install.sh          # Debian/Ubuntu 一键装（含字体、venv、systemd）
sudo cp deploy/nginx-ltc.conf /etc/nginx/conf.d/ltc.conf   # 改域名/证书后
sudo nginx -t && sudo systemctl reload nginx
```

装完访问 `https://你的域名/`，用张伟账号登录即可。

---

## 1. 系统要求

| 项 | 要求 |
|---|---|
| 系统 | Debian 11+ / Ubuntu 20.04+ / CentOS 7+ / Alma 8+ |
| Python | **3.8+**（推荐 3.10/3.11/3.12） |
| 内存 | ≥1 GB（2 GB 更稳，导出大报表吃内存） |
| 磁盘 | ≥10 GB（附件和每小时备份会涨） |
| 端口 | 内网 8911（只对 nginx 开放，不要直接暴露公网） |
| 时区 | `Asia/Shanghai`（否则时间戳差 8 小时） |

---

## 2. 装依赖

```bash
# Debian / Ubuntu
sudo apt update
sudo apt install -y python3 python3-venv python3-pip fonts-noto-cjk nginx

# CentOS / Alma / Rocky
sudo dnf install -y python3 python3-pip google-noto-sans-cjk-fonts nginx
```

> **中文字体必须装**（`fonts-noto-cjk`）。不装也能启动，PDF 导出会自动退到 reportlab 自带的 STSong-Light（能用但字形单薄）；装了就用 Noto，和 Windows 观感一致。

---

## 3. 放代码 + 装 Python 包

```bash
sudo mkdir -p /opt/xiuyuan-ltc
sudo useradd -r -m -d /opt/xiuyuan-ltc -s /usr/sbin/nologin ltc || true

# 把整个 xiuyuan-ltc 目录传上去（scp / rsync / git clone 都行）
sudo rsync -av ./xiuyuan-ltc/ /opt/xiuyuan-ltc/

cd /opt/xiuyuan-ltc
sudo python3 -m venv .venv
sudo .venv/bin/pip install --upgrade pip
sudo .venv/bin/pip install -r requirements.txt

sudo chown -R ltc:ltc /opt/xiuyuan-ltc
sudo mkdir -p /opt/xiuyuan-ltc/files /opt/xiuyuan-ltc/backups
sudo chmod +x start.sh deploy/*.sh
```

`requirements.txt`：`openpyxl`（xlsx）、`python-docx`（docx）、`reportlab`（pdf）、`PyMuPDF`（读 pdf）。
主程序本身**不用装任何第三方包**，这四个只服务「导入 / 导出」。

---

## 4. 启动（systemd）

```bash
sudo sed -i 's#/usr/bin/python3#/opt/xiuyuan-ltc/.venv/bin/python3#' deploy/ltc.service
sudo cp deploy/ltc.service /etc/systemd/system/ltc.service
sudo systemctl daemon-reload
sudo systemctl enable --now ltc
sudo systemctl status ltc --no-pager
journalctl -u ltc -f          # 看实时日志
```

### 环境变量（都在 `deploy/ltc.service` 里改）

| 变量 | 默认 | 作用 |
|---|---|---|
| `LTC_PORT` | `8911` | 监听端口 |
| `TZ` | `Asia/Shanghai` | 时间戳时区，**必须设** |
| `LTC_FONT` | 自动找 | 指定 PDF 中文字体文件（如 Noto TTC） |
| `LTC_WK_TPL` | 程序目录 | 周报模板 xlsx 路径；找不到会退化为自建 7 列 |
| `PYTHONUNBUFFERED` | `1` | 日志实时进 journalctl |

> 手动前台跑（排障用）：`sudo -u ltc LTC_PORT=8911 ./start.sh`

---

## 5. Nginx + HTTPS

```bash
sudo cp deploy/nginx-ltc.conf /etc/nginx/conf.d/ltc.conf
sudo vim /etc/nginx/conf.d/ltc.conf      # 改 server_name 和证书路径
sudo nginx -t && sudo systemctl reload nginx
```

证书（Let's Encrypt 免费）：

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d ltc.example.com
```

**四条必须的配置**（文件里已写好，别删）：

```nginx
proxy_buffering    off;              # 不关 → SSE 被缓冲 → 实时同步「没反应」
proxy_cache        off;
proxy_read_timeout 3600s;
add_header         X-Accel-Buffering no always;
client_max_body_size 210m;           # 附件单文件上限 200MB
```

---

## 6. 备份

```bash
sudo crontab -u ltc -e
# 每天 02:10 在线备份，保留 30 天
10 2 * * * /opt/xiuyuan-ltc/deploy/backup.sh >/dev/null 2>&1
```

- 程序自身**每小时热备**到 `backups/`（在跑的时候就有），`deploy/backup.sh` 是每日归档 + 清理。
- 备份是 SQLite 在线备份 API，**不锁库**，业务不停。

---

## 7. 上线验收（照这个清单逐条打勾）

| # | 验收项 | 通过标准 |
|---|---|---|
| 1 | 首页 | `https://域名/` 正常出登录页，证书锁正常 |
| 2 | 九个账号 | 免密 7 人直接进；张伟/熊丽君密码登录正常 |
| 3 | 列表/详情 | 客户、线索、机会、报价、合同、项目都能开 |
| 4 | **实时同步** | 两个浏览器同时开 → 一边改一边看，**≤0.3 秒**变化；自己保存不闪自己 |
| 5 | 断线重连 | `systemctl restart ltc` → 页面自动恢复，有状态提示 |
| 6 | **导出 xlsx** | 200，Excel 打开中文正常 |
| 7 | **导出 PDF** | 200，中文不是方块/乱码（验证字体） |
| 8 | 导出 docx | 200，Word/WPS 打开正常 |
| 9 | 附件 | 上传 200 → 列表有 → 下载一致 → 删除仅张伟可删 |
| 10 | 周报 | 每人不报错、10 行指标、能导出 xlsx |
| 11 | 权限 | 业务员看不到别人客户；越权 403 |
| 12 | 热加载 | 改 `ltc_app.py` 保存 → 日志出现「热加载已生效」，不重启 |
| 13 | 体检 | `python3 体检.py` 全 OK，退出码 0 |
| 14 | 备份 | `backups/` 每小时有新文件 |

---

## 8. 常见问题

**① PDF 中文是方块 / 乱码**
装字体：`sudo apt install fonts-noto-cjk` → `systemctl restart ltc`。还想指定具体字体就设 `LTC_FONT=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc`。

**② 实时同步不动（要手动刷新）**
99% 是 nginx 缓冲了 SSE：确认 `proxy_buffering off;` 和 `X-Accel-Buffering no`，且**不要**在中间再加一层 CDN。

**③ 上传附件报 413**
`client_max_body_size` 太小，改成 `210m` 并 reload nginx。

**④ 时间差 8 小时**
`deploy/ltc.service` 里 `Environment=TZ=Asia/Shanghai`，改完 `systemctl daemon-reload && systemctl restart ltc`。

**⑤ 启动报 Permission denied（ltc.db / files / backups）**
`sudo chown -R ltc:ltc /opt/xiuyuan-ltc`。

**⑥ 端口被占**
`LTC_PORT=9000` 改端口（systemd 里改），nginx upstream 同步改。

**⑦ 中文文件名乱码（上传的附件）**
Linux 侧统一 UTF-8，正常不会有问题；若是从 Windows 传过来的老文件，用 `convmv -f gbk -t utf8 --notest -r files/` 转一次。

**⑧ 想换机器/扩容**
整目录打包走：`ltc_app.py` `ltc_ui.html` `ltc.db` `files/` `外贸部周报_模板.xlsx`，加 `.env` 里的端口/时区即可，其余不用改。

---

## 9. Windows ↔ Linux 差异对照

| 事项 | Windows（现状） | Linux | 代码是否已处理 |
|---|---|---|---|
| 启动 | 双击 `启动外贸系统.bat` | `./start.sh` 或 systemd | ✅ 已提供 |
| 自动开浏览器 | `webbrowser.open` | 无桌面 → 自动跳过 | ✅ 已加 `DISPLAY` 判断 |
| PDF 字体 | `C:\Windows\Fonts\msyh.ttc` | Noto / WQY / 内置 STSong | ✅ 自动发现 + 兜底 |
| 路径分隔符 | `\` | `/` | ✅ 全用 `os.path.join` |
| 照片 OCR | 系统 OCR（winsdk） | 用 rapidocr，没装则跳过 | ✅ 已 try 包裹 |
| 时区 | 系统本地 | 必须设 `TZ` | ✅ systemd 已写 |
| 周报模板 | 桌面路径 | 程序目录 / 环境变量 | ✅ 已改为相对路径 |
| 文件权限 | 无 | `chown ltc:ltc` | ✅ install.sh 已做 |
| 每分钟热备 | 有 | 有 | ✅ 同一套代码 |

---

## 10. 小程序 / 手机端

- 手机浏览器：直接访问 HTTPS 域名即可（响应式，390 宽已验证）
- 微信小程序：`web-view` 内嵌该域名，**必须 HTTPS + 已备案域名**，不能用 IP
- 不要做微信免登（当前账号体系与权限模型是基于 9 个真实岗位的，免登会破坏权限边界）
