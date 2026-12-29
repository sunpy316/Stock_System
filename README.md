# A股智能选股（A-Share Intelligent Stock Selection System）

> **当前版本**：`v0.6.4`（2026-12-29）  
> **访问地址**：https://sunpy.top（鲁ICP备2026085464号）  
> **英文名称**：**A-Share Intelligent Stock Selection System**  
> **更新记录**：完整版本演进与每次改动明细详见 [CHANGELOG.md](CHANGELOG.md)

面向 A 股市场的全栈智能选股与投研跟踪系统，涵盖 **MySQL 数据底座、技术指标引擎、多策略选股工作台、个股/ETF 启动信号池、近 30 日强势概念模拟个股、实时模拟交易明细、权限管理与登录审计**，支持 **Web 浏览器（PC / H5）** 与 **Android / iOS 手机 App** 多端访问。

---

## 一、核心功能一览

| 标签页 | 权限 | 核心能力 |
| :--- | :--- | :--- |
| **筛选工作台** | 全部用户 | 多条件组合筛选（行情/财务/技术指标）、预设模板（含 T10/T11 启动模板）、市场情绪温度计、全历史 K 线弹窗（含动态指标颜色图例条）、Excel 带图导出 |
| **个股启动** | 全部用户 | 基于 T10/T11 模板的每日持续跟踪信号池，含 S/A/B/C/D 买入级别、动态防守位（MA20）、入池/移出理由与移动端原生卡片流 |
| **ETF启动** | 全部用户 | 高流动性 A 股权益 ETF 启动扫描（Tier1/Tier2）与持续跟踪池，工作日 `18:15` 自动更新 |
| **模拟个股** | 全部用户 | 统计近 30 个交易日全市场概念板块上榜天数 Top 10（附 30 日走势对比图），在 Top 10 板块内筛选涨幅前 15 个股，每只个股独立卡片内嵌完整画像、入榜原因与 **30 日双面板趋势图**，工作日 `18:20` 自动更新 |
| **模拟交易明细** | 全部用户（按账号隔离） | 录入买入明细（最低 100 股且按 100 股整数倍增减）、深/沪万分之一（`0.01%`）手续费计入成本、账户总金额与可用余额管理、A 股交易时段每 **30 秒**实时刷新盈利金额、卖出平仓锁定净盈亏 |
| **策略管理** | 全部用户 | 自定义筛选策略保存、编辑、手动运行与 Cron 定时执行 |
| **自选股** | 全部用户 | 自选标的收藏、备注管理与快捷查看 K 线 |
| **数据管理** | 仅 `admin` | 数据统计、手动触发采集/重算任务、APScheduler 定时任务监控、DQ 数据质量异常、**人员登录日志（最近 50 条）** |
| **人员管理** | 仅 `admin` | 多账号增删改、角色分配（`admin` / `user`）、启用/禁用与密码重置（`sys_user`） |

---

## 二、目录结构

```text
StockSystem/
├── README.md                           # 项目总说明（本文件）
├── CHANGELOG.md                        # 版本更新说明（每次改动同步维护）
├── requirements.txt                    # Python 依赖清单
├── service.py                          # 服务启动入口
├── docs/
│   └── LAUNCH_SIGNAL_SPEC.md           # 个股/ETF 启动信号池设计规范
├── stock_system/
│   ├── README.md                       # 内部模块与数据底座详细说明
│   ├── config.py                       # 数据库、鉴权与采集参数配置
│   ├── db.py                           # SQLAlchemy 连接池、批量 upsert、任务日志
│   ├── api/
│   │   ├── main.py                     # FastAPI 接口、鉴权、登录日志与定时调度
│   │   └── exporter.py                 # 筛选结果 Excel（含统计图表）导出
│   ├── datasource/                     # 数据源适配层（AKShare / 腾讯行情）
│   ├── collectors/                     # 股票列表、交易日历、日线、财务、股本采集
│   ├── indicators/                     # 技术指标计算引擎（MA/BOLL/MACD/KDJ/RSI 等）
│   ├── screener/
│   │   ├── engine.py                   # 多条件筛选与打分引擎
│   │   ├── cross_section.py            # 横截面宽表缓存与预热
│   │   ├── templates.py                # 预设策略模板（含 T10/T11）
│   │   ├── etf_launch.py               # ETF 启动信号扫描引擎
│   │   ├── launch_pool.py              # 个股/ETF 启动信号持续跟踪池
│   │   ├── concept_sim.py              # 模拟个股：30日强势概念 Top10 & 个股 Top15
│   │   └── sim_trade.py                # 模拟交易明细：账户资金、万一手续费、实时盈亏
│   ├── quality/checks.py               # DQ-01 ~ DQ-07 数据质量校验
│   ├── scripts/                        # 建表、采集 CLI、接口探测脚本
│   ├── sql/01_schema.sql               # 核心 22 张基础表建表脚本
│   └── web/
│       ├── index.html                  # Vue 3 + ECharts 单页应用（PC + 移动端响应式）
│       ├── manifest.webmanifest        # PWA 配置
│       └── vendor/                     # 本地化 Vue 3 与 ECharts 依赖
└── mobile/                             # Capacitor 跨平台移动端工程（Android / iOS）
    ├── capacitor.config.json           # App 名称与运行配置
    ├── package.json                    # 前端打包依赖与版本号
    ├── www/index.html                  # 移动端构建产物（指向云端 API）
    ├── android/                        # Android Gradle 工程
    ├── ios/                            # iOS Xcode 工程（GitHub Actions 云构建）
    └── IOS_GITHUB_ACTIONS.md           # iOS 云端打包说明
```

---

## 三、运行环境与技术栈

- **后端**：Python 3.10+（生产环境 Python 3.14）、FastAPI、Uvicorn、APScheduler、SQLAlchemy、PyMySQL、pandas、numpy、akshare
- **数据库**：MySQL 8.0（库名 `stock_system`，22 张基础表 + 运行时自动幂等创建的扩展表：`sys_user`、`sys_login_log`、`fact_etf_launch_signal`、`fact_launch_pool`、`fact_concept_sim_snapshot`、`fact_sim_trade`、`fact_sim_account`）
- **前端**：Vue 3、ECharts 5（纯静态单页，无构建复杂度，支持 PC 与手机端自适应）
- **移动端**：Capacitor 6（本地构建 Android APK；GitHub Actions 自动构建未签名 iOS IPA）

---

## 四、常用命令

### 1. 数据底座初始化与同步
```bash
# 建表（22 张核心表，幂等）
python stock_system/scripts/build_schema.py

# 股票列表 + 交易日历
python -m stock_system.scripts.sync --task base

# 日线行情（增量自动从最大交易日续跑）
python -m stock_system.scripts.sync --task quote

# 财务摘要与技术指标
python -m stock_system.scripts.sync --task financial
python -m stock_system.scripts.sync --task indicator

# 数据质量校验
python -m stock_system.scripts.sync --task check
```

### 2. 启动 Web / API 服务
```bash
python -m uvicorn stock_system.api.main:app --host 127.0.0.1 --port 8800
```

### 3. 移动端构建
- **Android APK**：在 `mobile/` 下执行 `npx cap copy android`，进入 `mobile/android/` 执行 `.\gradlew.bat assembleDebug --no-daemon`。
- **iOS IPA**：推送代码至 GitHub `main` 分支后自动触发 GitHub Actions 工作流构建，详见 [mobile/IOS_GITHUB_ACTIONS.md](mobile/IOS_GITHUB_ACTIONS.md)。

---

## 五、核心数据与交易口径说明

1. **前复权与除权日涨跌幅**：历史趋势与筛选统一使用前复权口径及 `pct_chg_adj`，避免除权日原始价跳空失真。
2. **财务推定公告日**：季报/年报按法定披露截止日推定公告日（`ann_date_source='estimated'`），避免前视偏差。
3. **强势概念模拟口径**：每日全市场有效概念板块按成分股等权涨跌幅排名，前 15 且收涨计为「当日强势上榜」，近 30 交易日按上榜天数取 Top 10 概念，再取板块内 30 日复利累计涨幅前 15 个股。
4. **模拟交易手续费与资金口径**：深证（SZ）与上证（SH）手续费均为**万分之一（0.01%）**；买入含费总成本 = `买入价 × 股数 × (1 + 0.0001)`；账户余额 = `初始本金 − 持仓含费总成本 + 已实现净盈亏`；账户总金额 = `账户余额 + 当前持仓市值`；买入股数最低 100 股且须为 100 股整数倍。
