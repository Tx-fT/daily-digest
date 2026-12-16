# daily-digest — 私人 AI 前沿情报官

Python 脚本 + GitHub Actions 每天定时抓取一手 AI 信号（GitHub 异常增长新仓库、HF Daily Papers、arXiv 最新论文、官方博客），交给大模型按固定提示词筛选整理成 HTML 简报，邮件发送。全程免费（Actions 在私有仓库免费额度内），大模型按调用量计费。

## 文件

- `digest.py` — 抓取 + 提示词 + 调模型 + 发邮件
- `.github/workflows/daily.yml` — 每天 UTC 00:00（北京时间 08:00）自动运行

## 配置 Secrets（仓库 Settings → Secrets and variables → Actions）

| 名称 | 内容 | 必填 |
|---|---|---|
| `LLM_API_KEY` | 大模型 API Key | ✅ |
| `MAIL_USER` | 发件邮箱地址 | ✅ |
| `MAIL_PASS` | 应用专用密码 / 授权码 | ✅ |
| `MAIL_TO` | 收件邮箱（多个用英文逗号分隔） | ✅ |
| `SMTP_HOST` | `smtp.qq.com` / `smtp.163.com` / `smtp.gmail.com` | ✅ |
| `SMTP_PORT` | 465（SSL）或 587（STARTTLS），默认 465 | 可选 |
| `LLM_MODEL` | 默认 `claude-sonnet-5-5`；DeepSeek 填 `deepseek-flash` 或 `deepseek-v4-pro` | 可选 |
| `LLM_BASE_URL` | Anthropic 兼容端点；DeepSeek 填 `https://api.deepseek.com/anthropic` | 可选 |

> `GH_TOKEN` 由 Actions 自动注入 `GITHUB_TOKEN`，不用手动配。

### 用 DeepSeek 的话

- `LLM_MODEL = deepseek-flash`（便宜够用）或 `deepseek-v4-pro`（更强）
- `LLM_BASE_URL = https://api.deepseek.com/anthropic`
- `LLM_API_KEY` = DeepSeek 的 API key

### 邮箱

- QQ 邮箱：`smtp.qq.com`，`MAIL_PASS` 填 QQ 邮箱设置里开启 SMTP 得到的授权码
- 163 邮箱：`smtp.163.com`，同样填授权码
- Gmail：`smtp.gmail.com`，填"应用专用密码"

## 测试

仓库 Actions 页面 → daily-digest → Run workflow。报错看日志，常见是授权码类型不对或 Secret 名字写错。

## 注意事项

- GitHub 定时任务可能延迟几分钟到半小时；仓库 60 天无活动会暂停定时任务，需手动重新启用。
- 想改关注主题：改 `digest.py` 里的 `queries` / `FEEDS`。
- 想改输出格式或筛选标准：改 `SYSTEM_PROMPT`。
