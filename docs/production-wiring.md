# 生产接入说明

## 当前决策

- OpenCLI：使用本机已安装的 `opencli`，通过 `deepseek/doubao/qwen/yuanbao/gemini` 适配器复用 Chrome 登录态。
- wechat-article-exporter：使用独立 Docker 服务，不把其内部微信后台搜索逻辑搬进本项目。
- Horizon：借鉴多通道 scraper、去重、AI 评分过滤的结构，不直接依赖其代码。

## 为什么公众号用 Docker 服务

wechat-article-exporter 官方支持 Docker 私有化部署和开放 API。其核心还包括微信扫码登录、auth-key、KV 存储、浏览器 IndexedDB、代理节点和导出逻辑。直接复刻代码会把这些易变逻辑都变成我们维护。

本项目只做上层编排：

1. 调它的公众号搜索 API。
2. 调它的文章列表 API。
3. 将结果统一进 HFCollector 的 source/article/score 数据模型。

## 启动公众号服务

OrbStack 可直接跑 Docker Compose：

```bash
docker compose -f docker-compose.wechat.yml up -d
```

打开：

```text
http://127.0.0.1:3000
```

推荐走 HFCollector 的统一登录入口：

1. 打开 HFCollector 的“二维码登录”页面。
2. 在“公众号导出服务”面板点击“打开登录页”，进入本机 `wechat-article-exporter`。
3. 在导出服务页面扫码登录微信公众号后台账号。
4. 回到 HFCollector，点击“检测并保存授权”。

HFCollector 会读取浏览器随本机域名带回来的 `auth-key` Cookie，调用导出服务验证后保存到 SQLite 的 `app_settings` 表。这样后续公众号搜索和文章获取会自动带上授权，不需要用户在两个系统之间复制粘贴。

如果自动检测失败，页面上仍保留 `auth-key` 手动输入作为兜底。也可以把导出服务登录后的 `auth-key` 固定写入本项目 `.env`：

```bash
HFC_WECHAT_EXPORTER_URL=http://127.0.0.1:3000
HFC_WECHAT_EXPORTER_AUTH_KEY=填这里
```

官方文档说明其 API 使用 `X-Auth-Key` 认证；搜索公众号为 `GET /api/public/v1/account?keyword=...`，文章列表为 `GET /api/public/v1/article?fakeid=...&begin=0&size=20`，下载文章为 `GET /api/public/v1/download?url=...&format=...`。

## LLM 配置

第三方 OpenAI 兼容服务填：

```bash
HFC_LLM_API_KEY=填这里
HFC_LLM_BASE_URL=https://你的服务/v1
HFC_LLM_MODEL=你的模型名
```

## OpenCLI 配置

本机检测到 OpenCLI 可用，且包含 `deepseek`、`doubao`、`qwen`、`yuanbao`、`gemini`、`weixin` 适配器。

当前调用方式：

```bash
opencli deepseek ask "..." --timeout 120 --new -f json --window background --search
opencli doubao ask "..." --timeout 120 --new -f json --window background
opencli qwen ask "..." --timeout 120 --new -f json --window background
opencli yuanbao ask "..." --timeout 120 -f json --window background --search true
opencli gemini ask "..." --timeout 120 -f json --window background --new true
```

如果你使用指定 Chrome profile：

```bash
HFC_OPENCLI_PROFILE=你的 profile alias
```

生产验证通过后，把兜底关掉：

```bash
HFC_ENABLE_SAMPLE_FALLBACK=false
```

这样外部服务失败时不会再混入样例数据。

## 还需要你提供什么

必须提供：

- `.env` 里的 LLM API Key / Base URL / Model。
- 公众号导出服务的扫码登录授权；优先通过 HFCollector 页面自动检测并保存，手动 `auth-key` 只作为兜底。
- 如果 OpenCLI 使用非默认 Chrome Profile，提供 profile alias。

不需要你提供：

- DeepSeek/豆包账号密码。
- 微信账号密码。
- 手工导出的 Cookie。OpenCLI 和 wechat-exporter 都应各自管理登录态。
