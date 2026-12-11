---
description: StockSystem（A股智能选股）项目开发规范、版本与文档同步要求、权限与数据源约束
---

# StockSystem 项目规范

## 1. 每次改动必做：版本与文档同步
- 凡涉及功能新增、界面调整、接口或口径变更的代码提交，必须同步完成以下更新：
  1. **递增版本号**（按语义化版本 `vMAJOR.MINOR.PATCH`），统一同步到：
     - `stock_system/api/main.py`（`FastAPI(..., version="...")`）
     - `stock_system/web/index.html`（顶栏 `<small>v...</small>`）
     - `mobile/package.json`（`"version"`）
     - `mobile/android/app/build.gradle`（`versionCode` 自增 + `versionName`）
  2. **追加更新记录**到 `CHANGELOG.md`（注明日期、版本号及具体变更内容）。
  3. **同步说明文档**：若涉及新增模块、标签页、表结构或口径变化，同步更新 `README.md` 与 `stock_system/README.md`。

## 2. 项目命名与权限护栏
- 正式中文名：**A股智能选股**；正式英文名：**A-Share Intelligent Stock Selection System**（底层目录与包名保持 `stock_system` / `com.stocksystem.app` 不变）。
- 「数据管理」与「人员管理」标签页及所有运维/日志接口，必须严格限定 `admin` 管理员权限：
  - 前端导航按钮使用 `v-if="!currentUser.auth_enabled || currentUser.role==='admin'"`，并在 `switchView`、`loadStats`、`doLogin` 做好非管理员跳回兜底。
  - 后端接口统一调用 `_require_admin(request, ...)` 校验，非管理员返回 `403`。

## 3. 已验证的数据源与业务口径约束
- **云端行情接口避坑**：生产服务器（`47.104.78.144`）上东方财富 `push2.eastmoney.com` 易限流、`hq.sinajs.cn` 易超时：
  - 盘中实时报价优先使用腾讯行情接口 `https://qt.gtimg.cn/q=<sh|sz|bj><code>`（缺失时回退库内 `fact_daily_quote`）。
  - 概念板块清单与成分股使用新浪接口 `vip.stock.finance.sina.com.cn`，并缓存至 MySQL（`dim_concept` / `rel_stock_concept`）。
- **模拟交易明细口径**：
  - 深证（SZ）与上证（SH）手续费统一按**万分之一（`0.0001`）**计算并计入成本与净盈亏。
  - 买入股数必须为 **100 股整数倍且最低 100 股**（前后端双校验）。
  - 账户余额 = `初始本金 - 持仓含费总成本 + 已实现净盈亏`；账户总金额 = `账户余额 + 当前持仓市值`。
