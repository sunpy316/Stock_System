---
name: stocksystem-release
description: >-
  Use this skill when deploying StockSystem changes to the cloud server,
  pushing to GitHub, and rebuilding the Android APK and iOS unsigned IPA
  artifacts.
---

# StockSystem 三端发布与打包手册

## 前置校验
1. Python 语法检查：`python -m py_compile` 校验本次修改的后端文件；JSON 配置文件确保可正常解析。
2. 若修改了 `stock_system/web/index.html`，必须同步生成 `mobile/www/index.html`（将 `const API = '';` 替换为 `const API = 'http://47.104.78.144';`，UTF-8 无 BOM）。
3. 确认已按 `AGENTS.md` 更新版本号、`CHANGELOG.md` 及相关 `README.md`。

## 发布步骤
1. **同步云服务器（`root@47.104.78.144:/opt/stocksystem/`）**：
   - 通过 `scp` 上传变更文件，执行 `chown stock:stock <files>`。
   - 若后端 Python 文件有变更，执行 `systemctl restart stock-system.service && sleep 2 && systemctl is-active stock-system.service` 确认服务为 `active`。
   - 远端虚拟环境 Python 路径为 `/opt/stocksystem/venv/bin/python`（注意避免对千万级 `fact_daily_quote` 直接执行无条件 `COUNT(*)`）。
2. **提交并推送 GitHub**：
   - `git add` 变更文件（含 `mobile/www/index.html`、`CHANGELOG.md` 等）→ `git commit` → `git push origin main`。
3. **本地构建 Android APK**：
   - 设置环境变量：`JAVA_HOME=D:\Android\jdk17`、`ANDROID_HOME=D:\Android\Sdk`、`ANDROID_SDK_ROOT=D:\Android\Sdk`。
   - 在 `mobile/` 下执行 `npx cap copy android`。
   - 在 `mobile/android/` 下执行 `.\gradlew.bat assembleDebug --no-daemon`。
   - 复制 `app\build\outputs\apk\debug\app-debug.apk` 至 `D:\Stocks\Antigravity\Stock_System_Android.apk`。
4. **同步下载 GitHub Actions iOS IPA**：
   - 推送后约 2 分钟查询 GitHub Actions 最新构建（注意使用 `per_page=1` 避免 SSH 输出超过 16 KB 被截断）：
     `https://api.github.com/repos/sunpy316/Stock_System/actions/runs?per_page=1`
   - 确认 `head_sha` 匹配且 `status=completed`、`conclusion=success` 后，从
     `https://nightly.link/sunpy316/Stock_System/actions/runs/<run_id>/Stock_System_iOS_IPA.zip`
     下载并解压 `Stock_System_iOS_unsigned.ipa` 至 `D:\Stocks\Antigravity\`。
