# 休元外贸 LTC 数据池管理系统

> 上海休元电力设备安装有限公司 · 国贸部外贸全流程管理系统
> 单机零依赖部署：**Python 3 标准库 + SQLite + 单页 HTML**，双击即用，局域网多机共享。

一套把「线索 → 客户 → 机会 → 评审 → 报价 → 合同 → 项目 → 生产/采购 → 仓储 → 发货 → 回款」串成一条线的外贸业务系统。
不做花架子：**没有外部依赖、不用装数据库、不用配 Web 服务器**，一个文件夹拷到任何 Windows 机器上就能跑。

---

## 一、为什么长这样

| 约束 | 做法 |
|---|---|
| 业务员电脑水平一般，不能装环境 | 只用 Python 标准库，`pip install` 一个包都不需要 |
| 系统要能整个文件夹拷走、换机器继续用 | 数据在 `ltc.db` 单文件，附件在 `files\`，配置在 `settings` 表，无外部服务 |
| 改了代码不想重启、不想开一堆进程 | `ltc_server.py` 按 `mtime+size` 热加载 `ltc_app.py`，改完存盘即生效 |
| 多人同时用，改了要立刻看见 | SSE（`/api/stream`）+ 800ms 轮询兜底 + 看门狗重连，写操作即刻 `rev` 推进 |
| 权限要细到「谁能看谁的客户」 | 行级权限：`owner` + 共享表 `customer_share`，名单可在界面改 |
| 报价不能亏着卖 | 明细合计 → 税率 → 内部成本价 → 净利/净利率，低于 **15% 毛利红线**直接拦 |

---

## 二、主要功能

### 业务主线
- **客户档案**：中英/当地文名、国家城市、时区语言、付款偏好、目的港、信用额度、6 个社媒账号字段、浏览留痕（`viewed_at/viewed_by`）
- **线索池**：来源渠道、意向类型/产品、A/B/C 定级、状态流转、关闭原因；**A 级线索自动进机会池**，降级**自动退回（标记位移出视图，不删数据）**
- **机会池**：产品类型、金额、币种、阶段、赢率、跟进提醒（≥3 天无活动报警）
- **评审中心**：技术/商务/财务三方评审意见与结论
- **报价单**：明细行（型号/数量/单价/成本价/税率）、自动算 **合计 / 税额 / 内部成本 / 净利 / 净利率**、毛利红线校验、审批状态、一键转合同
- **合同**：待签/执行中/已完成/已终止，自动同步金额与税额
- **项目执行**：项目号、阶段（立项→报价→合同→生产→采购→仓储→发货→回款→完成）
- **生产 / 采购 / 仓储 / 发货 / 回款**：入库单、出库单、发货单、收付款（含付款申请模板）
- **供应商 / 产品 / 汇率**：产品库带内部成本价（**仅授权角色可见**）、汇率表支持 USD/CNY/EUR/UZS/KZT 折算

### 管理与协同
- **数据看板**：按角色自动裁剪的汇总（金额、阶段分布、逾期、毛利）
- **周报**：按人自动聚合（logs 归因），可在界面改手填值，导出 xlsx（有模板用模板，无模板自动建 7 列表）
- **权限体系**：9 个账号、页面级 `perms`、行级客户权限、共享两级（read/write）、合同可见名单
- **附件**：任意单据挂附件（JSON base64 上传，单文件 ≤200MB），删除仅总经理
- **审计日志**：所有写操作进 `logs`（谁/何时/哪张表/哪条/动作），可查询
- **实时同步**：SSE 推送 + 轮询降级 + 断线自动重连，界面有状态提示
- **导出**：xlsx / docx / pdf（按当前筛选与列，权限与列表口径一致）
- **体检**：`体检.bat` 一键自检（端口、数据库、完整性、备份、静态资源、路由）

---

## 三、技术栈与架构

```
浏览器（ltc_ui.html · 原生 JS 单页，约 400KB）
        │  fetch / EventSource
        ▼
ltc_server.py   ← 只做三件事：占端口、转发请求、mtime 变了就热加载
        │
        ▼
ltc_app.py      ← 全部业务：路由、权限、SQL、导出、附件、周报、看板
        │
        ├── ltc.db          SQLite（WAL 模式 + busy_timeout，多进程安全）
        ├── files\<表>_<id>\  附件实物
        └── backups\        每小时热备
```

- Python 3.8+（实测 3.12），**主程序零第三方依赖**（导出/解析才用到 openpyxl / python-docx / reportlab / PyMuPDF）
- 前端：原生 JS + CSS，无框架、无构建
- 默认端口 **8911**（可用 `LTC_PORT` 改），监听 `0.0.0.0`（局域网手机/其他电脑直接访问）
- **Windows / Linux 双平台**：路径全走 `os.path`，PDF 中文字体自动发现（Windows→msyh / Linux→Noto、WQY，都没有则退到内置 STSong），无桌面环境不弹浏览器，OCR 在非 Windows 自动跳过
- 两个解析器：
  - `ltc_parse.py` —— 客户/产品资料表解析（xlsx/docx/pdf → 结构化）
  - `ltc_contract_parse.py` —— 合同文本关键字段抽取

---

## 四、目录结构

```
xiuyuan-ltc\
├─ ltc_server.py             启动器（端口 + 热加载）
├─ ltc_app.py                业务主程序（路由/权限/SQL/导出）
├─ ltc_ui.html               前端单页
├─ ltc_parse.py              表格/文档解析
├─ ltc_contract_parse.py     合同解析
├─ ltc.db                    数据库（含演示数据）
├─ 启动外贸系统.bat           双击启动（Windows）
├─ start.sh                  启动脚本（Linux / macOS）
├─ requirements.txt          导出/解析依赖（pip install -r）
├─ 部署-Linux.md              Linux 部署指南（systemd + Nginx + 验收清单）
├─ deploy\
│   ├─ install.sh            一键安装（字体 + venv + systemd）
│   ├─ ltc.service           systemd 服务单元
│   ├─ nginx-ltc.conf        Nginx 反代（含 SSE 不缓冲）
│   └─ backup.sh             每日备份 + 30 天清理
├─ 体检.py / 体检.bat         一键自检
├─ 外贸部周报_模板.xlsx        周报导出模板
├─ 上云与小程序-落地清单.md     上云/小程序改造清单
├─ files\                    附件实物（按 表_记录id 分目录）
└─ backups\                  每小时热备（不纳入版本库）
```

---

## 五、快速开始

### Windows（推荐）
1. 安装 Python 3.8+（勾选 Add to PATH）
2. 双击 **`启动外贸系统.bat`**
3. 浏览器自动打开 `http://127.0.0.1:8911/`

### 命令行
```bash
python ltc_server.py            # 默认 8911
set LTC_PORT=9000 && python ltc_server.py   # 换端口
```

### 局域网访问
- 服务器机器：`http://<本机IP>:8911/`
- 其他电脑/手机（同一局域网）：同上，注意放行 Windows 防火墙 8911 端口

### 一键体检
```bash
体检.bat        # Windows
python3 体检.py  # Linux（全 OK 时退出码 0，可接 CI）
```

### Linux 服务器
见 👉 **[`部署-Linux.md`](部署-Linux.md)**：装字体 → venv → `deploy/install.sh` → systemd → Nginx（SSE 不缓冲）→ 备份 → 14 项验收清单。

---

## 六、账号与权限

### 九个账号（初始口令见部署说明；`pwd` 为空表示免密直登）

| 账号 | 部门 | 岗位 | 页面权限数 |
|---|---|---|---|
| 张伟 | 总经理室 | 总经理 / 市场负责人 | 全部（`*`） |
| 熊丽君（June） | 国贸部 | 国贸部负责人 | 13 |
| 高振永 | 国贸部 | 外贸技术支持 | 11 |
| 王嘉译 | 新媒体运营·AI中心 | 负责人 | 4 |
| 陈可雨（Coey） | 国贸部 | 外贸助理 | 6 |
| 陈雨诗 | 国贸部 | 外贸行政人事 | 2 |
| 张茹滟 | 国贸部 | 中国制造网平台运营 | 5 |
| 李艳英 | 采购部 | 采购 | 8 |
| 夏丽珍 | 财务部 | 财务 | 9 |

### 三层权限
1. **页面级**：`users.perms` 控制菜单与接口可见性（后端拦截，不靠前端隐藏）
2. **行级客户权限**：业务员只看 `owner=自己` 的客户；**线索池公开**，从「线索转客户」那一步才开始控权
   - 名单可配（系统设置 → 客户权限）：
     - `perm_see_all` 看全部客户
     - `perm_full` 可改全部 + 可设共享
     - `perm_share_to` 业务员可共享给谁（默认仅国贸部负责人）
   - 客户级共享表 `customer_share(customer_id, grantee, level)`，`level ∈ read|write`
3. **字段级**：产品/报价的**内部成本价**只对授权角色返回

### 硬规则
- 只有总经理能清库（`/api/clear` 需二次确认短语）
- 只有总经理能删除附件
- 张伟、熊丽君走密码登录，其余免密（可在界面设置密码）

---

## 七、数据模型

### 业务表（19）
`customers` 客户 · `leads` 线索 · `opportunities` 机会 · `reviews` 评审 · `projects` 项目 ·
`quotes` 报价 · `quote_items` 报价明细 · `contracts` 合同 · `production` 生产 · `production_items` 生产明细 ·
`purchases` 采购 · `inbounds` 入库 · `outbounds` 出库 · `shipments` 发货 · `payments` 收款 · `payments_out` 付款 ·
`products` 产品 · `suppliers` 供应商 · `rates` 汇率

### 系统表（7）
`users` 账号 · `logs` 操作日志 · `settings` 参数 · `attachments` 附件 ·
`customer_share` 客户共享 · `weekly_rep` 周报手填值 · `sqlite_sequence`

### 关键字段约定
- 所有业务表：`id`、`code/*_no`（业务单号）、`created`、`updated`
- `opportunities.ret`：`'1'` = 已退回线索池（**标记位移出视图，绝不 DELETE**）
- `weekly_rep`：`UNIQUE(person, d0, d1, k)`，`k ∈ '1'..'10' | 'tail1'..'tail3'`

---

## 八、单号规则

| 前缀 | 单据 | 前缀 | 单据 |
|---|---|---|---|
| `HT-` | 合同 | `RK-` | 入库 |
| `BJ-` | 报价 | `CK-` | 出库 |
| `BJD-` | 报价单（明细版） | `FH-` | 发货 |
| `XM-` | 项目 | `HK-` | 回款 |
| `SC-` | 生产 | `FK-` | 付款 |
| `CG-` | 采购 | `PS-` | 评审 |
| `JD-` | 订单/阶段 | `XL-` | 线索 |
| `C-` | 客户 | `P-` | 产品 |
| `GYS-` | 供应商 | | |

编号为「前缀 + 年月 + 顺序号」，由后端统一生成，前端不可改写。

---

## 九、业务流与自动逻辑

### 主线
```
线索(leads) ──A级──► 机会(opportunities) ──评审(reviews)──► 报价(quotes)
     ▲                    │降级                                │审批通过
     └──── 标记位退回 ─────┘                                   ▼
                                                    合同(contracts) ──► 项目(projects)
                                                            │              │
                                        生产/采购/入库/出库/发货/回款 ◄────┘
```

### 自动逻辑（全部实测，不靠「应该没问题」）
1. **A 级线索自动入机会池**；机会被降级/退回 → 写 `ret` 标记位移出视图，**原数据一字不动**
2. **报价金额链**：明细合计 → 税额 → 内部成本合计 → 净利 → 净利率；低于 `settings.min_margin`（默认 **15%**）禁止提交
3. **报价审批通过 → 自动生成「待签合同」**（幂等，重复审批不会生成第二份），并**自动带上税率 + 立刻做合同金额同步**
4. **周报自动聚合**：按人从 `logs` 归因（`action='新建'` + `target='tbl#id'` 反查），金额回退链 `amount→total_amt→net_amt→price`，报价再空则取明细合计；**手填值优先，手填==自动则不落库**
5. **提醒**：客户/线索/机会 ≥3 天无活动报警；机会入池 ≥3 天未推进报警
6. **汇率折算**：`FX={'USD':1.0,'CNY':0.14,'EUR':1.08,'UZS':0.00008,'KZT':0.0021}`，可在 `rates` 表维护
7. **实时**：任何写操作 → `logs` → `rev` 自增 → SSE 推送 → 所有在线端刷新

---

## 十、API 概览（44 个）

**认证 / 会话**
`POST /api/login` · `GET /api/login_users` · `POST /api/logout` · `GET /api/me` · `POST /api/set_pwd` · `POST /api/pwd_reset` · `POST /api/admin/switch`

**通用表读写**
`GET /api/<tbl>`（列表，带权限过滤）· `GET /api/<tbl>/<id>`（详情）· `POST /api/<tbl>`（新增）· `PUT /api/<tbl>/<id>`（修改）· `DELETE /api/<tbl>/<id>`
> `<tbl>` ∈ 19 张业务表；未知表返回 400，`id` 非数字/不存在返回 404，无读权限返回 403

**看板 / 汇总**
`GET /api/dash` · `GET /api/summary` · `GET /api/meta` · `GET /api/now`

**报价**
`GET/POST /api/quote_items` · `POST /api/quote_appr` · `GET/POST /api/quote_cfg` · `GET/POST /api/quote_tax` · `GET/POST /api/quote_min_margin` · `GET/POST /api/quote_flag(s)`

**周报**
`GET /api/weekly` · `POST /api/wk_save` · `POST /api/weekly_export`

**提醒**
`GET /api/cust_remind` · `POST /api/cust_remind_ack` · `POST /api/cust_view` ·
`GET /api/lead_remind` · `POST /api/lead_remind_ack` · `POST /api/lead_view` ·
`GET /api/opp_remind` · `POST /api/opp_remind_ack`

**权限 / 共享**
`GET/POST /api/perm` · `GET/POST /api/share`

**附件**
`POST /api/attach`（JSON base64：`{tbl, rid, name, mime, data}`）· `GET /api/attach?tbl=&rid=`（列表）· `GET /api/attach/<id>`（`dl=1` 下载）· `DELETE /api/attach/<id>`（仅总经理）

**导出 / 解析**
`POST /api/export`（必传 `cols:[{k,t}]`，`fmt ∈ xlsx|docx|pdf`）· `POST /api/parse` · `POST /api/contract_parse`

**其它**
`GET /api/rev` · `GET /api/stream`（SSE）· `GET /api/logs` · `POST /api/audit` · `POST /api/fee_tpl` · `POST /api/fee_tpl_apply` · `GET /api/rates_latest` · `POST /api/seed` · `POST /api/clear`

---

## 十一、导出与附件

- **导出**：`POST /api/export`，`{tbl, cols:[{k,t}], kw, fmt, title}`；权限口径与列表完全一致（不能靠导出绕过权限）
- **导出上限**：xlsx 20000 行 / docx 5000 行 / pdf 3000 行
- **附件**：单文件 ≤ 200MB，落盘 `files\<tbl>_<rid>\<aid>__<safe_name>`，数据库只存元信息
- **周报导出**：有 `外贸部周报_模板.xlsx` 就用模板铺数据；模板缺失时自动生成干净 7 列表（**不崩、不 500**）

---

## 十二、备份与安全

- **每小时热备**：`backups\ltc_YYYYMMDD_HHMMSS_hourly.db`（SQLite 在线备份 API，不锁库）
- **危险操作二次确认**：清库需总经理 + 确认短语 `清空全部数据`；清库保留 9 账号、权限名单、最低毛利、汇率
- **审计**：所有写操作进 `logs`（`ts/ user / action / target / note`）
- **误删恢复**：按原 `id` 从最近热备 `INSERT OR REPLACE` 回填，保留审计链
- **红线**：`ltc.db` 含真实业务数据，本仓库为 **Private**，**永远不要转 Public**

---

## 十三、部署

### 局域网（当前使用方式）
`python ltc_server.py` → 监听 `0.0.0.0:8911`；防火墙放行 8911；手机同网段直接访问。

### Linux 云服务器
**详细步骤见 [`部署-Linux.md`](部署-Linux.md)**，配置文件都在 `deploy/`：

```bash
sudo apt install -y python3 python3-venv fonts-noto-cjk nginx
sudo ./deploy/install.sh                      # venv + 依赖 + systemd
sudo cp deploy/nginx-ltc.conf /etc/nginx/conf.d/ltc.conf && sudo nginx -t && sudo systemctl reload nginx
```

环境变量：`LTC_PORT`（端口）/ `TZ`（时区，必须）/ `LTC_FONT`（PDF 中文字体）/ `LTC_WK_TPL`（周报模板）。

### Nginx 关键配置（SSE 必须不缓冲）
```nginx
location / {
    proxy_pass         http://127.0.0.1:8911;
    proxy_http_version 1.1;
    proxy_set_header   Host $host;
    proxy_set_header   X-Real-IP $remote_addr;

    # SSE 必须关缓冲，否则「实时同步」会变成没反应
    proxy_buffering    off;
    proxy_cache        off;
    proxy_read_timeout 3600s;
    add_header         X-Accel-Buffering no;
    client_max_body_size 210m;
}
```
- 必须上 **HTTPS**（微信内置浏览器、小程序 web-view 都要求）
- 反向代理后面 SSE 若被缓冲 → 前端自动降级轮询（有提示），但体验会差，务必按上面配置

### 微信小程序
- 用 **web-view 内嵌现有页面**，不做微信免登
- 必须 **HTTPS + 已备案域名**（不能用 IP）

### 换机器 / 换人的验收清单
1. 任意写操作 → 另一台设备 ≤0.3 秒可见
2. 自己保存不触发自己刷新
3. 断网恢复后自动重连并有状态提示
4. 后端 `.py` 更新后，在线页面自动变新版
5. 跑一遍 `体检.bat`，全绿

---

## 十四、开发说明

- **改后端只改 `ltc_app.py`**：保存即热加载（`mtime+size` 变化触发），不用重启、不会多进程
- **改前端只改 `ltc_ui.html`**：刷新页面即可
- **改完必须跑**：`体检.bat` + 关键页面回归（列表/详情/新增/导出/附件/周报/权限）
- **不要做的事**：
  - 不在 `do_GET` 里塞自定义 POST 路由
  - 不用 `DELETE` 实现「移出视图」（用标记位）
  - 不把模板路径写死到桌面绝对路径（找不到必须降级，不许 500）
  - 不靠前端隐藏做权限（后端必须拦）

---

## 十五、更新日志

| 日期 | 内容 |
|---|---|
| 2026-12-09 | **跨平台适配**：PDF 中文字体自动发现（Win/Linux/macOS + STSong 兜底）、端口/字体/模板可配、无桌面不弹浏览器、OCR 非 Windows 自动跳过；新增 `start.sh` / `requirements.txt` / `deploy/`（systemd + Nginx + backup）/ `部署-Linux.md` |
| 2026-12-09 | 附件上传/下载/删除链路实测；权限名单界面化；README 全量重写 |
| 2026-12-08 | 深度体检 A–E 五轮：9 账号全表、7 账号 403 矩阵、导出 63/63、并发、44 次菜单点击 0 异常、390 宽无溢出、备份 48 份、integrity ok |
| 2026-12-08 | 实时同步加固（SSE + 轮询降级 + 看门狗）；模板缺失降级；导出失败返 JSON |
| 2026-12-02 | 流转/退回只动流程字段（`ret` 标记位），业务信息一字不动；自动同步只补空值 |
| 2026-12-01 | 报价红线 15%、清库二次确认、周报按角色聚合 |
| 2026-11-30 | 单文件启动器 `ltc_server.py` + 热加载；小时级热备 |

---

## 十六、已知限制

- 单机 SQLite，适合 **10–30 人**规模；再大建议换 PostgreSQL（业务层已隔离 SQL）
- 无移动端 App，手机通过浏览器访问（响应式，390 宽已验证）
- 无多语言 UI（数据字段支持多语言，界面为中文）
- 打印类输出以导出 xlsx/docx 为主，报价单打印版在规划中

---

© 上海休元电力设备安装有限公司 · 国贸部。本仓库为私有仓库，含真实业务数据，禁止外传。
