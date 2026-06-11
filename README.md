# HFCollector

羽绒行业信息采集系统。项目包含 FastAPI 后端、REST CLI、Web 管理界面、SQLite 存储、APScheduler 定时任务，以及 OpenCLI / Playwright CLI / wechat-article-exporter / OpenAI 兼容 API 的适配层。

## 快速开始

```bash
uv sync
uv run hfc run --industry 羽绒
uv run hfc sources
uv run hfc articles
uv run hfc brief --generate
```

CLI 默认访问 `HFC_API_URL`。如果服务没有启动，CLI 会用同一套 FastAPI 路由做本地 ASGI REST 调用，方便单命令完成 Phase 1 验收。

启动 Web 管理界面：

```bash
uv run hfc serve --reload
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。

## Phase 1 DoD

`uv run hfc run --industry 羽绒` 会完成：

- 输入行业关键词并加载默认羽绒关注点
- LLM 生成扩展关键词；未配置 API Key 时使用本地确定性扩词
- OpenCLI 优先、Playwright CLI 降级进行 AI 平台提问；本地无命令时使用可验收兜底数据
- 提取不少于 3 个新信息源，公众号通道优先级最高
- Pipeline 按公众号 / 网站 / RSS 采集标准化文章 JSON
- 公众号文章优先通过 wechat-article-exporter 下载正文，行业简报优先展示 48 小时内内容
- 按 5 个维度评分并计算 0-100 总分，低于 30 标记为待淘汰
- 写入 SQLite，执行日志可通过 CLI 和 Web 查看

## 配置

复制 `.env.example` 为 `.env` 后按需填写：

```bash
cp .env.example .env
```

关键配置：

- `HFC_LLM_API_KEY`：OpenAI 兼容 API Key，空值时使用本地评分与扩词。
- `HFC_OPENCLI_COMMAND`：OpenCLI 命令，默认 `opencli`。
- `HFC_PLAYWRIGHT_CLI_COMMAND`：Playwright CLI 命令，默认 `playwright`。
- `HFC_WECHAT_EXPORTER_URL`：wechat-article-exporter 独立服务地址。
- `HFC_WEEKLY_CRON`：每周任务 Cron，默认 `0 9 * * 1`，Asia/Shanghai。

## REST API

核心入口：

- `POST /api/runs`：手动触发采集，可加 `?async_run=true`。
- `GET /api/sources`：信息源、评分、状态。
- `PATCH /api/sources/{id}/status?status=protected`：手动保活。
- `PATCH /api/sources/{id}/status?status=eliminated`：手动淘汰。
- `GET /api/articles`：Pipeline 采集结果。
- `GET /api/briefs/daily`、`POST /api/briefs/daily/generate`：查看或生成行业简报。
- `POST /api/logins`：创建 DeepSeek / 豆包 / 千问 / 元宝 / Gemini / 微信登录会话。
- `GET /api/scheduler`、`POST /api/scheduler/enable`、`POST /api/scheduler/disable`：定时任务控制。

## 公众号集成

本项目将 `wechat-article-exporter` 视为独立 Docker/HTTP 服务，不侵入其代码。当前适配器调用：

- `GET {HFC_WECHAT_EXPORTER_URL}/api/public/v1/account?keyword=...`
- `GET {HFC_WECHAT_EXPORTER_URL}/api/public/v1/article?fakeid=...&begin=0&size=20`
- `GET {HFC_WECHAT_EXPORTER_URL}/api/public/v1/download?url=...&format=json`

Web「二维码登录」页可打开 exporter 登录页，并自动检测保存 `auth-key`；手动粘贴只作为兜底。

## 数据

默认 SQLite 文件位于 `data/hfcollector.db`。删除 `data/` 可重新初始化本地数据。
