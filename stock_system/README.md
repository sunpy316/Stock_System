# A股智能选股（A-Share Intelligent Stock Selection System）· 内部包说明

> **当前版本**：`v0.6.0`（2026-12-08）  
> 系统总览请见根目录 [../README.md](../README.md)，完整版本变更记录请见 [../CHANGELOG.md](../CHANGELOG.md)。

## 一、核心模块概览

除下方保留的 M1 数据底座原始设计细节外，当前 `stock_system` 包已完整包含以下业务子模块：
- `api/`：FastAPI 服务（`main.py`）、Excel 导出（`exporter.py`）、JWT/HMAC 鉴权、人员管理（`sys_user`）与登录日志（`sys_login_log`）
- `indicators/`：技术指标批量计算与扩展列管理
- `screener/`：多条件筛选引擎（`engine.py`）、横截面缓存（`cross_section.py`）、T10/T11 模板（`templates.py`）、ETF 启动扫描（`etf_launch.py`）、个股/ETF 持续跟踪信号池（`launch_pool.py`）、30 日强势概念模拟个股（`concept_sim.py`）、模拟交易明细与账户核算（`sim_trade.py`）
- `web/`：Vue 3 + ECharts 单页工作台（PC 与移动端自适应）

---

## 附：数据底座（M1）原始目录与设计文档

对应《A股智能选股系统需求说明书》V1.2 的 M1 交付内容：数据模型、采集适配层、调度任务、质量校验。

## 一、目录结构

```
stock_system/
├── config.py                   # 数据库与采集参数
├── db.py                       # 连接池、批量 upsert、任务日志
├── datasource/
│   ├── base.py                 # 数据源抽象接口（换 Tushare 只需新增实现）
│   └── akshare_source.py       # akshare 实现：限频、重试退避、字段标准化
├── collectors/
│   ├── stock_list.py           # 股票列表（沪主板/科创板/深主板/创业板/北交所）
│   ├── calendar.py             # 交易日历
│   ├── daily_quote.py          # 日线（不复权 + 复权 + 涨跌停判定）
│   ├── financial.py            # 财务摘要（宽表转长表 + 公告日推定）
│   └── stock_info.py           # 个股概况补采
├── quality/checks.py           # DQ-01 ~ DQ-07 校验
├── scripts/
│   ├── build_schema.py         # 生成并执行 22 张表
│   ├── sync.py                 # 采集任务 CLI
│   └── probe_akshare.py        # 接口连通性探测
├── sql/01_schema.sql           # 建表脚本（自动生成）
└── logs/
```

## 二、环境

- Python 3.13 + pandas 3.1、akshare 1.20.22、PyMySQL 2.2.8、SQLAlchemy 2.1.6
- MySQL 8.0.29，库 `stock_system`

## 三、使用

```bash
# 建表（22 张，幂等）
python stock_system/scripts/build_schema.py

# 股票列表 + 交易日历
python -m stock_system.scripts.sync --task base

# 日线（首次全量约 60 分钟；增量自动从最大交易日续跑）
python -m stock_system.scripts.sync --task quote

# 财务（首次全量约 100 分钟）
python -m stock_system.scripts.sync --task financial

# 质量校验
python -m stock_system.scripts.sync --task check --date 2026-11-02
```

调试参数：`--limit 30` 限制股票数，`--codes 600519,000001` 指定标的，`--start 20240101` 指定起始日。

## 四、已验证结果（2026-11-02）

| 项目   | 结果                                                 |
| ---- | -------------------------------------------------- |
| 表结构  | 22 张，其中 4 张事实表按年 RANGE 分区（2005—2027 + pmax）        |
| 股票列表 | 5577 只：主板 3194、创业板 1411、科创板 618、北交所 354            |
| 交易日历 | 8797 个交易日（1990-12-19 起）                            |
| 日线   | 30 只 × 2024-01-02 至 2026-11-02，20513 行，两表各 20513 行 |
| 财务   | 30 只 × 3560 行，最早报告期 1989-12-31                     |
| 数据质量 | DQ-01/02/03/06 均为 0 异常；重复执行幂等                      |

## 五、三个必须知道的数据口径问题

### 1. 复权用前复权序列，不用后复权

东财返回的 hfq 序列不是"原始价 × 固定因子"，其单位因子逐日漂移，日涨跌幅与原始价对不上（实测 0.87% vs 0.66%），长周期累积失真。qfq 序列满足 `qfq_t = raw_t × (F_t / F_T)`，等价于归一化到最新日的后复权序列，日收益率与真实收益一致。

验证：000034 于 2026-05-19 实施 10 转 4 派 0.73，原始价从 41.57 跌到 30.96（显示 -25.52%），复权后实际涨幅 **+4.45%**，与除权参考价 29.64 的计算结果一致。

**限制**：qfq 会随新的除权整体平移，除权后需对该股全历史重算（M2 实现除权检测）。

### 2. 除权日的原始涨跌幅不可用

`fact_daily_quote.pct_chg` 是东财返回的原始价涨跌幅，除权日会显示成暴跌（如 -25.52%），不是真实亏损。因此表里另存 `pct_chg_adj`（复权涨跌幅，除权日亦正确）。

**筛选引擎的单日涨幅条件必须用 `pct_chg_adj`，不能用 `pct_chg`。**

### 3. 财务数据全部是推定公告日

akshare 财务摘要只返回报告期、不返回公告日，因此按法定披露截止日推定：  
一季报 4/30、半年报 8/31、三季报 10/31、年报次年 4/30。全部标 `ann_date_source='estimated'`。

`as-of` 切片因此是保守的（永远不早于真实公告日），不会产生前视偏差，但会略微滞后。

## 六、已知限制

1. 北交所列表接口（[www.bse.cn）偶发长时间不响应，已加](http://www.bse.cn）偶发长时间不响应，已加) 25 秒超时保护，超时则跳过并保留上次数据。
2. `total_asset`（总资产）无对应指标，暂为空；`deduct_net_profit_yoy` 由系统按同期反算。
3. 极端比率（净利趋零导致的同比天文数字）超过 10 万% 时置空。
4. 停牌股当前不生成行情记录，`fact_event_suspend` 尚未采集。
5. 指数行情、板块成分、预计算指标（`fact_indicator_daily`）留待 M2。

## 七、M2 指标与筛选（已实现）

### 1. 指标计算

```bash
python -m stock_system.scripts.sync --task indicator              # 全量重算
python -m stock_system.scripts.sync --task indicator --start 20260101
```

基于**复权序列**计算 26 个指标并落 `fact_indicator_daily`：

- 均线：MA5/10/20/60/120/250
- 趋势：MACD(DIF/DEA/柱)
- 摆动：KDJ(9,3,3)、RSI6/12/24（Wilder 平滑）
- 通道：BOLL(20,2)、ATR14
- 量能：5 日均量、量比
- 价格：5/20/60 日涨幅、60 日高低点
- 相对强度：`rs_20d` 待指数数据接入

未满窗口的位置保持 NULL，不做填充，避免"假信号"。

### 2. 筛选引擎

```bash
python -m stock_system.scripts.screen --template T01
python -m stock_system.scripts.screen --template T01 --show-detail
python -m stock_system.scripts.screen --file cond.json --date 2026-10-30
```

内置模板：T01 均线多头、T02 放量突破、T03 低估值高盈利、T04 业绩加速、T05 超跌反弹、T06 强势整理。

条件树支持 AND/OR 任意嵌套，运算符 11 类：
`gt/gte/lt/lte/eq/neq`、`between/not_between`、`in/not_in`、`is_true/is_false`、`pct_between`、`top_n`。

`value` 三种形态：常量、指标名（指标间比较，如 `ma5 > ma20`）、区间数组。

执行流程：条件校验 → 候选集构建（基础过滤）→ 指标一次性载入 → 向量化求值 → 排序 → 命中明细 → 落库（`fact_screen_run` / `fact_screen_result`）。

### 3. 验证结果（540 只样本）

| 策略 | 候选 | 命中 | 耗时 |
|---|---|---|---|
| T01 均线多头 | 518 | 4 | 156ms |
| T02 放量突破 | 518 | 2 | 154ms |
| T05 超跌反弹 | 518 | 19 | 160ms |

540 只 × 5 条件约 155ms，全市场 5577 只按线性估算约 1.6 秒，满足 3 秒目标。

### 4. M2 期间修正的两个数据错误

**PE(TTM) 不能用最近四期直接相加。** 财务数据是累计值（Q1、H1、Q3、年报），四期相加会把一季度算四遍。正确公式：

```
最新为年报 → TTM = 年报值
否则       → TTM = 上年年报 + 本期累计 − 上年同期累计
```

实测国药一致：错误算法得 PE 3.8，修正后 10.1（市值 114 亿 / TTM 净利 11.3 亿），与市场一致。

**股本来源要分市场。** 深交所列表接口自带股本（且是带千分位逗号的字符串，需清洗）；沪市与北交所没有，只能用快照的「总市值 ÷ 最新价」反推。反推值会在增发、送转后滞后，因此只补空值，不覆盖交易所给出的准确值。

### 5. 当前覆盖缺口

| 数据 | 覆盖 | 影响 |
|---|---|---|
| 日线 | 575 / 5577（采集中） | 候选集偏小 |
| 指标 | 540 只 | — |
| 财务 | 30 / 5577 | PE、ROE、营收同比大量为空，T03/T04 类策略失效 |

补齐命令：

```bash
python -m stock_system.scripts.sync --task quote       # 约 60 分钟
python -m stock_system.scripts.sync --task financial   # 约 100 分钟
python -m stock_system.scripts.sync --task indicator
```

## 八、M3 Web 界面（已实现）

### 启动

**顺序不能反：先数据库，后应用。** 应用启动时会连库，库不在端口上直接报错。

点 `D:\Stocks\选股系统\启动全部.bat` 就行（依次检测 3306 / 8800，没起就拉起，等数据库就绪后打开浏览器）。脚本内容纯 ASCII，路径用 `%~dp0` 取，所以中文目录不会乱码。

拆开手动启动：

```bat
:: 1) 数据库（新开一个窗口，窗口关掉 MySQL 就停）
D:\Stocks\mysql\start-mysql.bat

:: 2) 应用（再开一个窗口）
D:\Stocks\选股系统\start-web.bat
```

不想留窗口就用静默版：双击 `D:\Stocks\mysql\start-mysql.vbs` 和 `D:\Stocks\选股系统\web-server.vbs`，无窗口在后台跑。

验证三件事：

```bat
:: 数据库活着
D:\Stocks\mysql\mysql-8.0.29-winx64\bin\mysqladmin.exe -u root -pStockSys_2026 -h 127.0.0.1 --protocol=TCP ping
:: 应用活着（应返回 {"status":"ok"}）
curl http://127.0.0.1:8800/health
```

停服务：双点 `D:\Stocks\选股系统\关闭服务.bat`，会列出两个端口的 PID 与进程名，输入 `y` 确认后停止。也可以只查状态：`查看状态.bat`。

命令行等价物：

```bat
python D:\Stocks\选股系统\service.py status
python D:\Stocks\选股系统\service.py stop      :: 加 -y 跳过确认
```

`service.py` 用 ctypes 直接调 Win32 API（`OpenProcess` + `TerminateProcess`），不依赖 `taskkill`/`wmic`。三条安全约束：

1. **只按端口定位**，不按进程名全杀，避免误伤同机其他 Python 服务
2. **停之前核对可执行文件名**，只允许 `mysqld.exe` 和 `python.exe`；端口被别的程序占用时拒绝执行
3. 确认提示默认是「取消」，回车不会误停

> **自启已关闭**：登录自启文件夹里的 `StockWeb-Server.vbs` 已移到 `D:\Stocks\选股系统\_disabled\`，现在重启电脑后两个服务都不会自启，需要手动点 `启动全部.bat`。想恢复自启，把该文件复制回 `shell:startup` 即可。
>
> 想静默启动（不留窗口）也可以手动双击 `D:\Stocks\mysql\start-mysql.vbs` 和 `D:\Stocks\选股系统\web-server.vbs`，效果同上但不开控制台窗口。

浏览器打开 `http://127.0.0.1:8800`。前端依赖（Vue 3.5、ECharts 5.5）已下载到 `web/vendor/`，**完全离线可用**。

### 页面

单页三栏工作台：

- **左栏**：策略模板下拉 + 条件列表，每条条件可改阈值、可删除（数值型给输入框，指标间比较给字段下拉）
- **中栏**：候选/命中/耗时统计 + 14 列结果表格，红涨绿跌、评分进度条、可买入性标记
- **右栏**：选中标的的实时详情——ECharts 日 K（120 日，含 MA5/MA20 与成交量）、命中溯源（逐条条件的实际值与判定）、财务摘要、技术指标

### 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/meta/data-date` | 数据截止日与覆盖标的数 |
| GET | `/api/v1/meta/templates` | 六个内置策略 |
| GET | `/api/v1/meta/indicators` | 41 个可筛选指标 |
| POST | `/api/v1/screen/run` | 执行筛选，返回结果与命中明细 |
| POST | `/api/v1/screen/preview` | 仅返回命中数量（条件调试用） |
| GET | `/api/v1/stocks/{code}/kline?days=120` | 复权 K 线 + 均线 |
| GET | `/api/v1/stocks/{code}/detail` | 个股信息、行情、指标、财报 |
| GET | `/api/v1/stats` | 数据规模统计 |
| GET | `/api/v1/tasks` | 采集任务日志 |
| GET | `/api/v1/dq/issues` | 数据质量异常 |
| GET | `/api/v1/screen/runs` | 筛选执行历史 |

### 实现说明

- 前端用 Vue 3 全局构建 + 原生 fetch，无打包步骤，改完刷新即生效
- K 线走 `fact_daily_quote_adj`，与指标计算同口径（前复权），避免"图上和算出来的不一样"
- 条件树在前端扁平化展示（当前模板均为单层 AND），提交时重新组装为树
- ECharts 实例在结果为空、详情区销毁后会重建，避免复用已 dispose 的实例

### 迁移到另一台机器

```bat
:: 项目根目录双击，或命令行
python -m stock_system.tools.make_bundle              :: 结构 + 配置数据，约 0.8MB
python -m stock_system.tools.make_bundle --with-data  :: 连行情/财务/指标大表，约 300-500MB
```

产物在 `dist/迁移包_<时间戳>.zip`，内含：

```
code/        stock_system 包 + config.bat + 启动服务.bat + 停止服务.bat + requirements.txt
db/          01_schema.sql（建库建表）02_config_data.sql（小表）[03_fact_data.sql（大表）]
部署说明.md  逐步操作手册
```

**两种模式怎么选**：行情/财务/指标是 akshare 拉下来的，可以重新采集，所以默认只带表结构和小表（股票列表、交易日历、策略、自选股），到新机器重跑采集约 2.5 小时。不想等就用 `--with-data`，1.7GB 数据全带走，解压后直接可用。

新机器上要改的只有 `code/config.bat` 三行：

```bat
set "PY=C:\Python313\python.exe"                    :: 装了依赖的解释器
set "MYSQL_HOME=D:\Stocks\mysql\mysql-8.0.29-winx64" :: MySQL 安装目录
set "MY_CNF=D:\Stocks\mysql\my.ini"                  :: 配置文件
```

数据库连接参数不在代码里写死，走 `STOCK_DB_*` 环境变量（默认值与当前机器一致），换账号密码改 `config.py` 或设环境变量均可。

> 打包时踩过一个坑：用 `subprocess.run(stdout=f)` 往同一个文件追加 mysqldump 输出时，必须先 `f.flush()`。Python 的缓冲内容没落盘，子进程会从文件偏移 0 开始写，把前面写的 `CREATE DATABASE` / `USE` 头部整个覆盖掉，导入时就报「No database selected」。

**打包后的自检**：实际把 SQL 导入一个临时库验证——22 张表、5577 只股票、8797 个交易日、策略与自选股备注中文均正常。

### 每日数据更新（10-11-03 新增）

调度器里固定注册一个 `daily-data` 任务，**每天 16:00**（Asia/Shanghai）依次执行：

```
行情增量 → 财务增量（skip_existing）→ 指标重算 → 横截面缓存失效
```

三个采集函数各自写 `sys_task_log`，所以数据页的「采集任务」能看到分段进度。

设计要点：

- **非交易日直接跳过**：交易日历表只收录交易日，查不到即跳过。否则周末会为 5570 只股票各发一次请求，空跑约一小时
- **时间写在 `api/main.py` 顶部**：`DAILY_UPDATE_HOUR` / `DAILY_UPDATE_MINUTE`
- **必须注册在 `load_jobs()` 内**，不能只在启动时加一次——`load_jobs()` 开头有 `remove_all_jobs()`，否则每次重建策略定时都会把它清掉
- **放在策略定时之前**（16:00 vs 18:30），保证策略跑的是当天数据。如果顺序反了，策略会静默使用前一交易日的行情

数据页新增「定时任务」区块，展示每个 job 的中文名、执行规则与下次运行时间（`GET /api/v1/scheduler` 返回 `label` / `cron_human` 字段）。

### 结果导出与定时执行

**导出**：筛选后点「导出 Excel」，生成四个工作表——

1. 结果清单：样式化表头、冻结首行、涨跌红绿着色、列宽自适应
2. 命中明细：每只标的 × 每条条件一行（条件、运算符、阈值、实际值、是否通过）
3. 条件快照：完整条件树 JSON，便于留档复现
4. 图表：板块分布（饼图）、涨跌幅分布（柱状）、市值分档（柱状）

图表用 openpyxl 原生对象而非图片，接收方可以在 Excel 里继续改样式或换数据源。三个图都引用本表第 46 行起的数据区，**不放到隐藏列**——Excel 默认不绘制隐藏区域，隐藏后图会变空白。

第三张图最初做的是「评分前十」，画出来发现柱高几乎一样（99.98 / 99.96 / …）。因为 `score` 是命中集内的百分位，按定义近似均匀分布，前十必然挤在一起。换成市值分档才有信息量：能看出策略偏大盘还是小盘。

文件名带数据日期与 run_id，如 `筛选结果_2026-11-02_run11.xlsx`。

**定时**：策略表「定时」按钮设置 5 段式 cron，如 `30 18 * * 1-5` 表示工作日 18:30。留空取消。

- 调度器随服务启动，从 `dim_strategy.schedule_cron` 重建任务
- 执行结果以 `run_type='schedule'` 落 `fact_screen_run`，与应用内手动执行区分
- 非法 cron 直接返回 400 并说明原因
- 单进程运行，不存在多 worker 重复执行问题

### 界面触发采集

数据管理页「数据维护」区域提供六个操作，全部异步执行：

| 按钮 | 任务 | 说明 |
|---|---|---|
| 同步 | `stock_list` | 沪深北全市场代码、名称、上市日期、股本 |
| 补齐 | `shares` | 沪市与北交所无股本，用快照市值反推 |
| 增量同步 | `quote`（不传 start） | 从库中最大交易日次日开始 |
| 补齐历史 | `quote`（start=界面上选的日期） | 起始日可选，默认 2024-01-01 |
| 同步 | `financial` | 全市场财报，约 100 分钟 |
| 重算 | `indicator` | 行情变动后重算全部标的 |

机制：

- `POST /api/v1/tasks/run` 起线程执行，立即返回；`GET /api/v1/tasks/status` 查运行中任务
- 同名任务互斥，重复点击返回 409
- 前端每 4 秒轮询，任务结束后自动刷新统计卡片与任务日志
- 服务重启会中断进行中的任务（采集器有断点续传，重跑即可）

**任务链**：`financial` 成功后自动接续 `indicator`。理由很直接——财报补齐后如果不重算指标，PE/ROE 仍然是空的，筛选照样跑不出结果。失败的任务不接续，避免在脏数据上继续算。

触发接口的返回体带 `next` 字段，告知会接续哪个任务。

**补历史的起始日**：按钮左侧的日期框可选（**默认 1990-01-01**，上限为今天），选完点「补齐历史」即按该日期发起。

同一默认值在 `config.py` 的 `HISTORY_START`（`STOCK_HISTORY_START` 环境变量可覆盖），用于命令行不带 `--start` 且库中无数据的场景。两处保持一致，都是 1990-01-01。

实测起始日对接口是生效的（akshare 原样传给东财）：

| start_date | 000001 返回 |
|---|---|
| 20240101 | 685 行，起于 2024-01-02 |
| 19900101 | 8509 行，起于 1991-04-03（该股上市日） |

**1990 年起的实测影响**：库内现有 2010-01-04 起 1099 万行；补到 1990 年需再增加约 **358 万行/表**（按各年已上市数 × 交易日估算），日线表 +476MB、三张事实表合计约 **+1.4GB**。

分区无需调整：事实表首个分区是 `p2005`（上界 `TO_DAYS('2006-01-01')`），RANGE 分区会覆盖低于该上界的全部日期，1990—2004 的数据落在 p2005 内，实测可正常插入。代价是 p2005 会比较大（约 360 万行），但筛选都是按单日查询、裁剪到具体分区，不影响日常使用。

注意耗时**不是**由跨度决定的——采集器对每只股票只发一次请求，取回整段区间，所以 5570 只的成本基本固定（约 50—90 分钟）；跨度大只是单次响应的数据量变大，略慢一点。想让耗时明显下降，只能缩小股票范围（`--limit`）。

### 执行对比

结果栏「执行对比」按钮，选两次执行记录后展示三组：

- **共同命中**：两期都在，策略稳定筛出的标的
- **仅 A 命中**：A 有 B 没有，说明条件收紧后消失
- **仅 B 命中**：B 新增的标的

`GET /api/v1/screen/runs/diff?a=&b=`，按 `fact_screen_result` 的代码集合做差集，比 `hit_cnt` 更准（后者是分页后的数量）。

### 断点续传

财务采集支持跳过已有财报的标的（`skip_existing=True`）。服务重启后重跑只补缺口，不必从头开始——实测 5577 只中已有 1772 只，任务总量自动降为 3805。

需要更新已有财报（新报告期发布）时，用「全量刷新」入口强制重采。

### 已知限制

- 财务覆盖仍在补齐中（采集器按 `skip_existing` 续跑），未覆盖的标的 PE/ROE 显示"—"
- 筛选结果最多载入 1000 条（超出时工具栏会提示真实命中数）

## 九、四个页面（M3 完整）

顶部导航切换，共用一套数据与状态：

| 页面 | 内容 |
|---|---|
| 筛选工作台 | 三栏：条件构建 / 结果表格 / 个股详情（ECharts K 线 + 命中溯源） |
| 策略管理 | 策略列表（条件数、执行次数、最近执行日）、保存当前条件、执行、删除 |
| 自选股 | 代码添加、最新行情、备注（点单元格就地编辑）、移除；点行或「详情」直接跳工作台看 K 线与财务 |
| 数据管理 | 四项规模统计、采集任务日志、数据质量异常、系统设置（涨跌配色切换） |

策略 CRUD 落 `dim_strategy`，执行时把 `strategy_id` 写入 `fact_screen_run`，因此每个策略的执行次数与最近执行日可直接统计。

新增接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/api/v1/strategies` | 列表 / 新建 |
| GET/PUT/DELETE | `/api/v1/strategies/{id}` | 详情 / 更新 / 删除 |
| POST | `/api/v1/strategies/{id}/run` | 执行并落库 |
| GET/POST | `/api/v1/watchlist` | 自选列表 / 添加 |
| DELETE | `/api/v1/watchlist/{code}` | 移除 |

### 策略编辑

策略列表每行有「编辑」：点后把该策略的条件载回工作台，顶部出现蓝色编辑条——显示策略名、版本号、当前条件条数，右侧是「保存修改 / 另存为 / 退出编辑」。

保存走 `PUT /api/v1/strategies/{id}`，`version` 自增；「另存为」走 `POST` 建新策略，并自动切到副本继续编辑（避免改完副本又误覆盖原策略）。切换模板或点「退出编辑」会离开编辑态，未保存修改有二次确认。

**为什么不做一个独立的策略编辑器**：工作台里的条件卡片已经支持改阈值、删除、从指标库添加。另做编辑器等于把同一套交互实现两遍，而且两处容易长出不一致的能力。

**边界**：工作台只支持平铺 AND 条件组。载入时接口返回 `nested` 标记（条件树里是否还有子 `children`），为 true 时前端直接拦下并说明原因，不会静默丢掉嵌套结构——静默丢弃会导致保存后条件被悄悄改写，这种问题很难发现。

接口侧同步改了两处：`GET /strategies/{id}` 把 MySQL 返回的 JSON 字符串解析成对象并附带 `cond_cnt`/`nested`；`PUT` 补了名称非空校验与重名 409（原先是 IntegrityError 直接 500）。

### 列表页对齐与样式作用域

`.grid-table`（策略/自选/数据三个列表页）与工作台结果表（`.table-wrap`）共用 `th`/`td`。早期样式里 `table`、`thead th`、`tbody td` 是**裸元素选择器**，没有限定作用域，会溢出到 `.grid-table`：

- `tbody td{text-align:right}` → 列表页单元格被右对齐，而表头因 `.grid-table th` 优先级更高仍是左对齐，于是整列错位
- `table{min-width:1120px}` → 列表页表格被强行撑到 1120px，窄窗口下横向溢出

现在四段规则全部限定在 `.table-wrap` 下。改动这类公共样式时，务必确认没有新增裸 `td`/`th` 选择器。

对齐规范：

| 列类型 | 规则 | 适用 |
|---|---|---|
| 数值 | `class="num"` 右对齐 + `tabular-nums` | 收盘、涨跌幅、换手率、条件数、执行次数、进度、成功/失败 |
| 时间/代码 | `class="mono"` 左对齐 + 等宽数字 | 加入时间、最近执行、更新时间、开始、结束、股票代码 |
| 操作 | `class="act"` 右对齐 + `nowrap` | 详情/移除、编辑/执行/定时/删除 |

右对齐列在末尾按钮上要注意 `.mini-btn` 自带 `margin-right:6px`，会顶开 6px，需 `:last-child{margin-right:0}`。

chip（`.tag` / `.badge`）默认带 1px 6~7px 内边距，盒子对齐表头但**盒内文字会比表头缩进 6px**。列表页首个 chip 用 `margin-left:-6px` 抵消，让文字左缘严格重合。

### 浏览器缓存

`index.html` 由中间件统一加 `Cache-Control: no-cache, must-revalidate`，浏览器每次回源校验（带 ETag，未变更返回 304）。

> 注意：给 `@app.get("/")` 的 `FileResponse` 单独加 header 是无效的——`app.mount("/", StaticFiles(html=True))` 在路由之后仍会接管 HTML。必须用 `@app.middleware("http")` 按 `content-type` 判断。

前端改完看不到效果时，先确认响应头有没有 `Cache-Control`，再怀疑代码。

> 验证方式：Edge 无头截图 + Pillow 逐列测量像素坐标。表头与数据块的左/右边缘误差应 ≤2px（CJK 字形有 1—2px 侧边距）。

### 深链接

支持 `#watch`（自选股）、`#strategy`（策略管理）、`#data`（数据管理）直接打开对应页，可加书签。切换页面时同步更新地址栏 hash，工作台对应无 hash。

### 结果表的排序与分页

14 列表头全部可点击排序：数字列默认降序、文本列默认升序，再点一次反向。空值恒排末尾，不受升降序影响。

分页在表格底部，每页 20/50/100/200 可选。筛选请求固定取 1000 条，命中超过 1000 时工具栏出现橙色提示「命中 N 条，仅载入前 1000 条」——**命中数是截断前的真实总数**（后端 `run_screen` 在 `head(limit)` 之前先取 `len(hits)`）。

> 这个细节踩过坑：最初 `hit` 直接取 `len(items)`，结果 limit=1000 时永远显示「命中 1000」，看起来像全市场只有 1000 只符合条件。

### 执行对比钻取

对比弹窗里点任一标的，会关闭弹窗、切回工作台并加载该股详情（K 线、财务趋势、技术指标）。

- 若该股在当前结果集中，直接复用结果行，评分与命中溯源都在
- 若不在（比如「仅 A 命中」的标的），走独立详情模式：头部行情从详情接口补齐，评分隐藏，命中溯源位置显示说明文字而非空白

### 筛选性能

横截面构建（技术指标 + 行情 + as-of 财务）是全市场筛选的主要成本，且随股票数与财务表行数增长。两处优化：

1. **合并财务查询**：原先是两条 SQL 各做一遍 `ROW_NUMBER()` 窗口（取最新一期 / 取最近 8 期算 TTM），现合并为一次扫描取 8 期，Python 侧再用 merge 拆出最新一期。
2. **TTM 向量化**：原按股票逐只循环（`.groupby` + `iterrows`），改为整表 merge 计算。
3. **横截面短期缓存**：按交易日缓存 180 秒、最多 3 个日期；任务结束时自动 `invalidate()`，避免读到采集前的旧快照。

实测（5564 只、5221 命中、返回 1000 条）：

| 场景 | 优化前 | 优化后 |
|---|---|---|
| 首次筛选（缓存未命中） | 4.9 s | 2.0 s |
| 连续筛选（缓存命中） | 4.9 s | 0.23 s |
