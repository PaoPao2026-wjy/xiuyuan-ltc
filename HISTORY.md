# 提交历史（旧仓库留档）

> 2026-12-09 清理：早期提交里带的 `xiuyuan-ltc/ltc.db` 是演示/模拟数据（TOSHKENT ELEKTRO 那批），
> 已按要求连同历史一并清掉，仓库压成一个快照提交。以下为清理前的提交记录，仅作文档留档。

原提交数：11

## 5c454eb  2026-11-26 17:48

初始化：休元 LTC 系统 + 恰云三端源码



## 23041f3  2026-11-26 17:59

补齐 SSL 证书 / 环境变量 / 数据库（按负责人要求）



## d428fee  2026-11-26 17:59

补入 LTC 数据库（含演示数据）



## 73423a3  2026-12-08 13:04

LTC 权限与安全加固（12-08）

- 职责范围后端硬拦：每人只能新建/修改自己模块的表（越权 403）
- 敏感单据读/导出收口：报价/合同/回款/付款/采购/生产/入库/出库/发货按职责
- 只有张伟能删除单据/清空数据/替换演示数据/重置密码
- 重置密码改为临时密码 + 本人登录后强制重设（不设不能用系统）
- 补入 ltc_app.py / ltc_parse.py / ltc_contract_parse.py 源码


## fcd9a5f  2026-12-09 12:49

LTC 系统全量更新（12-09）：附件/权限/周报/实时同步 + 详细 README

- 同步桌面最新源码：ltc_app.py 241KB、ltc_ui.html 410KB、ltc.db（含演示数据）
- 新增 体检.py / 体检.bat（端口/数据库/完整性/备份/路由 一键自检）
- 新增 上云与小程序-落地清单.md
- 新增 外贸部周报_模板.xlsx（无模板时自动降级为 7 列）
- 重写 README：架构、9 账号权限矩阵、19 业务表、44 API、业务流与自动逻辑、部署与 Nginx SSE 配置、验收清单、已知限制


## d2ac996  2026-12-09 12:49

docs: root README 对齐现状（LTC 文档索引 / 安全说明）



## e2ace0c  2026-12-09 13:01

数据库替换为含业务数据的完整快照（12-08 11:29 热备）

- ltc.db 从「仅 12 条线索的空库」换成完整业务数据快照
- 内容：客户 5 / 线索 11 / 机会 6 / 评审 11 / 报价 4（明细 69 行）/ 合同 2 /
  项目 3 / 生产 2 / 采购 2 / 出入库各 1 / 发货 1 / 收付款各 1 /
  产品 8 / 供应商 4 / 汇率 4 / 账号 9 / 参数 6 / 操作日志 632
- integrity_check = ok


## de7a5f3  2026-12-09 13:06

数据库改为「干净的业务数据」版（清除测试残留）

- 基线：12-08 13:15 清库前完整快照（客户/线索/机会/报价/合同/项目/生产/采购/收付款/产品/供应商 全在）
- 清除我自己测试留下的 6 行：
  leads #45（杭州）/ #55 #56（SHOULD_BLOCK）/ #58（123）
  opportunities #30（杭州）/ #31（123）
  其余一行未动，业务字段保持原样
- 结果：客户 5 / 线索 7 / 机会 4 / 报价 4（明细 5）/ 合同 2 / 项目 3 /
  生产 2 / 采购 2 / 出库 1 / 发货 1 / 收款 1 / 付款 1 / 产品 8 / 供应商 4 /
  汇率 4 / 账号 9 / 参数 6
- pragma integrity_check = ok；vacuum 整理后 172,032 B


## 2fd408a  2026-12-09 13:08

fix: PDF 导出兼容 Linux 中文字体

- 字体注册改为跨平台候选：Windows 雅黑/黑体 → Linux 文泉驿微米黑/正黑 → Noto CJK → macOS 苹方
- 全部候选缺失时退回 Helvetica，避免因字体注册失败导致整份导出报错
- 样式统一使用实际注册成功的字体变量 _CN
- 修复部署在 Linux 服务器时 PDF 导出失败、中文无法显示的问题


## 4f98d6d  2026-12-09 13:10

跨平台适配：Linux 服务器可直接部署（功能不打折）

代码改动（Windows 行为不变）
- PDF 中文字体改为自动发现：Windows(msyh/simhei) → Linux(Noto/WQY/uming) → macOS(PingFang) → 内置 STSong-Light 兜底，缺字体不再 500
- 端口可用 LTC_PORT 覆盖；体检脚本端口同步、非交互环境不再卡 input、退出码 0/1
- 无桌面环境（Linux 服务器）不再尝试弹浏览器
- 周报模板路径支持 LTC_WK_TPL 环境变量，去掉写死的桌面绝对路径，找不到仍降级自建 7 列表
- OCR 的 Windows 专用库（winsdk）加 try 保护：非 Windows 直接跳过，不抛异常

新增部署件
- start.sh（Linux/macOS 启动）
- requirements.txt（openpyxl / python-docx / reportlab / PyMuPDF）
- deploy/install.sh（字体+venv+systemd 一键装）
- deploy/ltc.service（TZ、LTC_PORT、Restart=always、目录只读保护）
- deploy/nginx-ltc.conf（HTTPS + SSE 不缓冲四项关键配置 + 200MB 附件）
- deploy/backup.sh（每日在线备份 + 30 天清理）
- 部署-Linux.md（安装→字体→启动→Nginx→备份→14 项验收→8 个常见问题→Win/Linux 差异表）
- README 增补跨平台说明与 Linux 部署入口

实测：端口 8912 起临时实例，xlsx 5.8KB / pdf 27.6KB / docx 37KB 全部 200；模拟 Linux（无 Windows 字体）PDF 正常降级到 STSong-Light 并成功出 PDF


## 97fd7f5  2026-12-09 13:14

数据库换成线上真实数据（12 条展会线索），撤掉模拟数据

上一版我误把 12-08 清库前的模拟库（TOSHKENT ELEKTRO / SAMARKAND ENERGY 那批 5 客户、
4 机会、4 报价、2 合同）当成"干净业务数据"提交，实际那是早期演示数据。

本次改为从线上正在使用的 ltc.db 用 SQLite 在线备份 API 做一致性快照后入库：
- 线索 12 条（XL-20261208-001~012，全部来源=展会，2026-12-03~12-08 登记）
  印尼 SBP PT STRUKTUR BANGUN PERSADA / 土耳其 Safezone / 马来西亚 Toshiba T&D ×2 /
  俄罗斯 STH Global Technology、KHOMOV ELECTRO / 阿根廷 IntegrityFirst / 印度 win power infracon LLP /
  秘鲁 CMEJIA S.A.C. / 阿联酋 ETS GROUP / 巴西 DAX.ENERGY / 埃及 ORASCOM
- 客户 0、机会 0、报价 0、合同 0、项目 0（尚未从线索转客户）
- 周报 13 行、账号 9、汇率 4、参数 5、日志 122
- pragma integrity_check = ok，25 张表

旧模拟数据库只在 git 历史里（仓库为 Private）；若要彻底从历史抹掉需改写历史，等她点头再做。


