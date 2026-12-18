# 部署到网上（Streamlit Community Cloud，免费）

同一个 GitHub 仓库部署两个网站，区别只在“Secrets”（环境设置）：

| 网站 | 用途 | Secrets |
|---|---|---|
| 演示版 | 打开就有数据：模拟数据 + 虚构的示例企业，不能上传，不开放 GPT | `HUAJUIQ_DEMO = "1"`<br>`HUAJUIQ_PUBLIC = "1"` |
| 上传分析版 | 打开没有数据：注册账号后上传自己的 Excel 分析 | `HUAJUIQ_UPLOAD_ONLY = "1"`<br>`HUAJUIQ_STORE_URL = "postgresql://…（Neon 连接地址）"` |

## 为什么上传分析版需要数据库

Streamlit Community Cloud 的服务器重启或重新部署时会清空硬盘。设置 `HUAJUIQ_STORE_URL` 后：

- 账号（密码只存 scrypt 哈希）保存在 PostgreSQL 的 `site` schema；
- 每个账号上传过的原始 Excel 打包成“数据包”保存在 `site.packages`（每个账号上限 40 MB）；
- 服务器重启后，用户登录时自动从数据包重新分析，看板、预警、报告全部恢复；
- 连续 30 天没有登录的账号连同数据自动删除（`HUAJUIQ_RETENTION_DAYS` 可改）。

`site` schema 和数据仓库的 `huajuiq` schema 互不影响，可以用同一个 Neon 数据库。

## 步骤

1. GitHub 新建仓库，上传本项目（`.gitignore` 已排除 `.env`、`data/raw/`、数据库、`userdata/` 等）。
2. 打开 https://share.streamlit.io ，用 GitHub 登录 → **Create app** → 选仓库、分支 `main`。主文件：演示版填 `app.py`，试用版填 `trial_app.py`（Streamlit 规定同一仓库 + 分支 + 主文件只能部署一个网站，所以两个网站用不同的入口文件）。
3. **Advanced settings**：Python 选 3.12；Secrets 填上表对应的内容 → **Deploy**。
4. 第二个网站：再 **Create app** 一次，同一个仓库，换一个网址，填另一组 Secrets。

演示版第一次打开会自动生成演示数据（约 1 分钟）。

## 安全检查清单

- 真实数据（`data/raw/`、`*.db`、`.env`）永远不进仓库；上传前在 GitHub Desktop 的变更列表里确认没有这些文件。
- Neon 连接地址只填在 Streamlit 的 Secrets 里，不写进代码。
- `HUAJUIQ_ALLOW_LOCAL_FOLDER` 不要在服务器上打开。

## 防止网站休眠

Streamlit Community Cloud 的网站 12 小时没人访问会休眠。`.github/workflows/keep_awake.yml` 每 4 小时运行一次
`scripts/keep_awake.py`：用 Playwright（真浏览器）打开两个网站，休眠时自动点唤醒按钮，并确认页面加载出来。
普通的网页请求或空提交都不算访问，所以必须用浏览器。

- 手动运行：GitHub 仓库 → Actions → Keep sites awake → Run workflow
- 某次运行失败（标红）时 GitHub 会发邮件；打开那次运行看日志里的 FAIL 行
- 仓库长期没有更新时，GitHub 可能自动停用定时任务：Actions 页面出现提示时点 Enable workflow 重新启用
- 改了网站地址时，同步修改 `scripts/keep_awake.py` 里的 `SITES`
