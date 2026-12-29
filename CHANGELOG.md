# 更新说明（CHANGELOG）

> 项目名称：**A股智能选股（A-Share Intelligent Stock Selection System）**  
> 本文件按语义化版本号记录每次功能新增、界面调整、接口变更与问题修复。

---

## [v0.6.5] - 2026-12-29

### 安全合规与体验优化
- **新增公开系统介绍页（未登录不自动弹出密码框）**（`stock_system/web/index.html`）：
  - 未登录访问首页时先展示「A股智能选股」系统定位、6 大功能模块介绍、非实盘交易免责声明及工信部备案号（`鲁ICP备2026085464号`），仅在用户主动点击「登录进入工作台」后才打开登录弹窗并挂载密码输入框，避免被 Google Safe Browsing 自动化风控误判为钓鱼登录页。
  - 登录弹窗支持取消/返回介绍页；退出登录后回到介绍页；增加 `<meta name="description">`。
- **新增 `robots.txt`**：允许抓取公开介绍页 `/` 并屏蔽 `/api/` 接口路径。
- **补全 Nginx HTTPS 安全响应头**（`deploy/linux/stock-system.nginx.conf` 及云端 443 站点配置）：新增 `Strict-Transport-Security`、`X-Content-Type-Options`、`X-Frame-Options` 与 `Referrer-Policy`。

---

## [v0.6.4] - 2026-12-29

### HTTPS 升级与合规信息
- **全站启用 HTTPS（`https://sunpy.top`）**：通过 Certbot 签发 Let's Encrypt 免费 SSL 证书并配置 HTTP→HTTPS 301 自动跳转与 `certbot.timer` 自动续期。
- **移动端切换 HTTPS**：将 Android / iOS 内嵌 API 地址升级为 `https://sunpy.top`，并将 `mobile/capacitor.config.json` 中 `androidScheme` 切换为 `https`。
- **网站底部新增工信部备案号**：在页脚展示可跳转至工信部备案系统的 `鲁ICP备2026085464号`。

---

## [v0.6.3] - 2026-12-29

### 域名与部署配置
- **绑定正式域名 `sunpy.top`**：
  - 更新 Nginx 站点配置（`deploy/linux/stock-system.nginx.conf` 与云端 `/etc/nginx/sites-available/stock-system`），显式配置 `server_name sunpy.top www.sunpy.top 47.104.78.144 _;` 并启用 gzip 压缩（兼顾域名与原 IP 访问）。
  - 移动端（Android / iOS）内嵌 API 地址从固定 IP 切换为域名 `http://sunpy.top`。

---

## [v0.6.2] - 2026-12-11

### 体验优化
- **人员登录日志定时自动刷新**（`stock_system/web/index.html`）：
  - 在「数据管理」标签页停留时，人员登录日志每 **5 分钟（300 秒）** 自动静默刷新一次，并显示「每 5 分钟自动刷新」状态与最近更新时间；离开页面或切到后台时自动暂停轮询。

---

## [v0.6.1] - 2026-12-11

### 问题修复
- **修复 ETF 启动信号扫描云端限流报错**（`stock_system/screener/etf_launch.py`）：
  - 将 ETF 清单与前复权日线数据源由易限流的东方财富 `push2.eastmoney.com` / `push2his.eastmoney.com` 切换为 **新浪财经 ETF 清单（`vip.stock.finance.sina.com.cn`）+ 腾讯前复权日线（`web.ifzq.gtimg.cn`）**，同步兼容 `launch_pool.py` 的 ETF 池跟踪更新。
  - 增加开盘前成交额为 0 时的自动兜底过滤逻辑（拉取最新交易日 K 线后按真实成交额筛选高流动性 A 股权益 ETF）。

---

## [v0.6.0] - 2026-12-08

### 新增功能
- **「模拟个股」标签页**（`stock_system/screener/concept_sim.py`、`GET /api/v1/concept-sim`、`POST /api/v1/concept-sim/run`）：
  - 同步新浪财经全市场 A 股概念板块与成分股映射并缓存至 MySQL（`dim_concept` / `rel_stock_concept`）。
  - 基于最近 30 个交易日全市场日线行情，每日计算有效概念板块等权涨幅，排名前 15 且收涨计为「当日强势上榜」，按**上榜天数降序**取 **Top 10 强势概念板块**，附 Top 10 概念 30 日累计涨幅走势图。
  - 在 Top 10 强势概念成分股中剔除 ST / 停牌 / 次新股，统计 **30 日累计涨幅前 15 个股**，合并为每只个股独立卡片：直接展示排名、所属强势概念、现价与 30 日涨幅、涨停/成交/回撤/MA20 指标、结构化**入榜原因**及**专属 30 日双面板趋势图**（收盘价 + MA5 + MA20 + 30 日累计涨幅曲线 + 底部日涨跌幅红绿柱）。
  - 结果快照持久化至 `fact_concept_sim_snapshot`，并注册工作日 `18:20` 定时任务 `daily-concept-sim` 自动更新。
- **「模拟交易明细」标签页**（`stock_system/screener/sim_trade.py`、`/api/v1/sim-trades*`）：
  - 支持按登录用户隔离录入买入交易明细（6 位代码自动识别简称/市场/最新价并一键填入），**买入股数按最低 100 股整数倍增减**（前端 `−100 / +100` 步进 + 后端强校验）。
  - 深证（SZ）与上证（SH）买入/卖出手续费统一按**万分之一（0.01%）**计算并计入成本与净盈亏。
  - 新增模拟账户资金管理表 `fact_sim_account`（默认初始本金 10 万元，支持随时修改），实时展示**账户总金额**（含总收益率）、**账户余额（可用）**（买入自动校验余额并提示最多可买股数）、持仓市值、实时浮动盈亏与已实现净盈亏。
  - 未卖出持仓接入腾讯实时行情，A 股交易时段（周一至周五 `09:15–11:30`、`13:00–15:05`）每 **30 秒**自动刷新盈利金额；卖出平仓后锁定最终净盈亏不再变动。
- **「数据管理」新增人员登录日志**：
  - 新增 `sys_login_log` 表与仅管理员可访问的 `GET /api/v1/auth/login-logs` 接口。
  - 每次登录（成功、密码错误、账号不存在、账号禁用）自动记录时间、账号/姓名、角色、登录端（Web / 手机 App）、来源 IP、状态与失败原因，并在「数据管理」页展示最近 50 条。

### 文档与版本
- 统一更新 `README.md`、`stock_system/README.md`，新增本 `CHANGELOG.md`。
- 统一将后端 FastAPI 版本、Web 顶部版本角标与移动端 `package.json` 版本号更新为 **`v0.6.0`**。

---

## [v0.5.0] - 2026-11-30

### 变更与安全加固
- **确立正式英文名称**：统一使用 **`A-Share Intelligent Stock Selection System`**，同步更新至 `README.md`、FastAPI 接口文档标题、Web/PWA 元信息、Android `strings.xml`、iOS `Info.plist` 及 Capacitor 配置。
- **数据管理权限收归管理员**：
  - 前端导航栏「数据管理」按钮改为仅 `admin` 角色可见，并在 `switchView`、`loadStats`、`doLogin` 增加非管理员访问 `#data` / `#users` 自动跳回工作台的兜底校验。
  - 后端 `/api/v1/tasks/run`、`/api/v1/tasks/status`、`/api/v1/tasks`、`/api/v1/dq/issues`、`/api/v1/scheduler` 全部增加 `_require_admin` 权限校验（非管理员返回 `403`）。

---

## [v0.4.0] - 2026-11-27

### 新增功能与体验优化
- **启动信号模板与 ETF 扫描**：新增 T10 / T11 个股启动模板，新增高流动性 A 股权益 ETF 启动信号扫描模块（`stock_system/screener/etf_launch.py`、`fact_etf_launch_signal`）及工作日 `18:15` 自动扫描任务。
- **「个股启动」与「ETF启动」持续跟踪信号池**（`stock_system/screener/launch_pool.py`、`fact_launch_pool`）：
  - 每日自动跟踪池内标的累计收益、动态防守止损位（MA20）、回撤与 S/A/B/C/D 买入级别，触发止损/破位自动移出并记录移出理由。
- **移动端启动池页面美化**：手机端改为原生卡片流布局，顶部 5 项统计卡改为单行 5 列等宽排布，PC 端表格列加固防折行。
- **K 线详情页动态指标颜色图例条**：切换任意主图/副图指标时在图表上方实时显示对应颜色与线型。

---

## [v0.3.0] - 2026-11-25

### 移动端、鉴权与图表优化
- **跨平台 App 工程收敛**：整理 `mobile/` Capacitor 工程，支持本地一键构建 `Stock_System_Android.apk` 与 GitHub Actions 自动构建 `Stock_System_iOS_unsigned.ipa`。
- **登录鉴权优化**：支持 Web 端 24 小时 / 手机 App 端 7 天分级 Token 有效期，以及切回前台自动会话复检。
- **行情与图表修复**：
  - 修正腾讯行情成交量单位（股 → 手，统一按 100 股/手）。
  - 优化手机端 K 线图高度、时间滑块与触控交互（点击显示 Tooltip、滑动自动隐藏），减少副图 Y 轴刻度防止标签重叠，居中财务图例。
- **仓库清理**：移除 `deploy/` 目录下不再使用的一次性迁移与旧脚本。

---

## [v0.2.0] - 2026-11-24

### 选股工作台与云端服务
- 新增技术指标预计算模块（`stock_system/indicators/`）与横截面多条件选股引擎（`stock_system/screener/`）。
- 新增 FastAPI 后端服务（`stock_system/api/main.py`）、Excel 图表导出（`exporter.py`）、策略管理、自选股、市场情绪温度计、多用户鉴权（`sys_user`）及单页 Web 工作台（`stock_system/web/index.html`）。
- 完成云服务器 MySQL + systemd + Nginx 部署。

---

## [v0.1.0] - 2026-11-02

### 数据底座（M1）
- 建立 22 张核心 MySQL 8.0 表结构（其中 4 张事实表按年 `RANGE` 分区）。
- 实现股票列表（沪深北 5577 只）、交易日历、日线不复权/前复权、财务摘要（含推定公告日）采集器及 DQ-01 ~ DQ-07 数据质量校验。
