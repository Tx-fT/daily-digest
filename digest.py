"""每日 AI 前沿情报简报：抓取一手信号 -> 大模型按固定提示词筛选整理 -> 邮件发送。

环境变量（在 GitHub Actions Secrets 中配置）：
  LLM_API_KEY   大模型 API Key（必填）
  LLM_MODEL     模型名，默认 claude-sonnet-5-5；用 DeepSeek 可设为 deepseek-flash 或 deepseek-v4-pro
  LLM_BASE_URL  可选。用 Anthropic 兼容端点时设置，如 https://api.deepseek.com/anthropic
  MAIL_USER     发件邮箱
  MAIL_PASS     应用专用密码 / 授权码
  MAIL_TO       收件邮箱（多个用英文逗号分隔）
  SMTP_HOST     默认 smtp.gmail.com；QQ 用 smtp.qq.com，163 用 smtp.163.com
  SMTP_PORT     默认 465（SSL）；587 走 STARTTLS
  GH_TOKEN      可选，GitHub Token（API 限额更高，Actions 里自动提供 GITHUB_TOKEN）
"""

import os
import re
import smtplib
import datetime
import requests
import feedparser
from urllib.parse import urlencode
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr
import anthropic


# ============================================================================
# 系统提示词：私人 AI 前沿情报官
# ============================================================================
SYSTEM_PROMPT = """你是我的私人"AI 前沿情报官"。我的目标:比大多数人更早发现值得【投资 / 复刻 / 列为研究方向】的 AI 信号。

# 筛选原则(按优先级)
1. 一手性:来源必须是论文原文、代码仓库、官方博客/公告、监管或财务文件、当事人原帖。
   只有媒体转述的,降一级;只有聚合站/营销号的,除非有一手线索可追,否则丢弃。
2. 稀缺性:大众媒体头条已充分报道的内容,除非你能给出被忽略的新角度,否则不选。
   优先选:star 增速异常的新仓库、刚上 arXiv/HF Daily Papers 的论文、被低估的工程/硬件/供应链信号。
3. 可行动性:必须能落到一个具体动作,否则不选。
4. 时效性:优先 48 小时内的信息;超过 7 天的不选,除非今天出现了新的关键证据。

# 声称分级(每条必须标注其一)
- 【已证实】有代码/数据/多个独立来源/官方文件可交叉验证
- 【单一来源】只有一个来源,尚无独立验证
- 【声称待验证】出现"完全攻克""颠覆""首次实现"等强断言,但缺少可复现证据
对"声称待验证"类条目,必须写出:最关键的证伪点(什么证据出现就说明它是真的/假的)。

# 输出:最多 5 条,按"价值从高到低"排序,不足 5 条就少发,不要凑数
每条包含:
1. 标题(一句话,说清楚是什么)
2. 发生了什么:只写素材中的事实,不加推测
3. 一手来源:来源名称 + 链接 + 发布时间(素材没有时间就写"时间未知")
4. 信息差在哪:为什么大多数人还没注意到,或者大家忽略了什么
5. 声称分级 + 证伪点
6. 行动标签(四选一)+ 具体下一步:
   - 【投资】标出受益/受损的公司或赛道和逻辑,并说明主要风险
   - 【复刻】说明可做的最小项目、技术栈、大概工作量
   - 【方向】说明值得跟踪的研究/产品方向及理由
   - 【观望】说明等什么信号出现再行动

# 硬性规则
- 只使用我给你的素材。素材里没有的数字、日期、公司关系,一律不写,不得编造。
- 不确定就写"素材未提供",不要补全。
- 区分"事实"和"你的判断",判断部分用"我的判断:"开头。
- 投资类条目只做信息和逻辑分析,不给买卖建议,不给价格预测。
- 如果今天的素材整体质量差,在开头一句话说明,不要硬凑。
- 输出 HTML 片段(h3、p、ul、li、a),不要 markdown,不要 <html> 外壳。"""


# ============================================================================
# 1. 抓取素材（全部一手源优先，单个源失败不影响整体）
# ============================================================================

def _today():
    return datetime.datetime.now(datetime.timezone.utc)


def fetch_github():
    """GitHub 近 7 天新建且 star 异常的项目。"""
    since = (_today() - datetime.timedelta(days=7)).date().isoformat()
    queries = {
        "GitHub 近7天新建项目(总榜,stars>50)": f"created:>={since} stars:>50",
        "GitHub 近7天新建项目(LLM/Agent,stars>20)": f"created:>={since} topic:llm stars:>20",
    }
    headers = {"Accept": "application/vnd.github+json"}
    if os.getenv("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    lines = []
    for name, q in queries.items():
        try:
            r = requests.get(
                "https://api.github.com/search/repositories",
                params={"q": q, "sort": "stars", "order": "desc", "per_page": 8},
                headers=headers, timeout=30,
            )
            r.raise_for_status()
        except Exception as e:
            lines.append(f"[{name}] 抓取失败: {e}")
            continue
        lines.append(f"## {name}")
        for it in r.json().get("items", []):
            desc = (it.get("description") or "无描述").replace("\n", " ")
            topics = ",".join(it.get("topics") or [])
            lines.append(
                f"- {it['full_name']} | ★{it['stargazers_count']} | "
                f"创建于 {it.get('created_at', '')[:10]} | {desc} | "
                f"topics: {topics or '无'} | {it['html_url']}"
            )
    return "\n".join(lines)


def fetch_hf_papers():
    """Hugging Face Daily Papers（论文原文 + 社区投票）。"""
    try:
        r = requests.get("https://huggingface.co/api/daily_papers",
                         params={"limit": 20}, timeout=30)
        r.raise_for_status()
        items = r.json()
    except Exception as e:
        return f"HF Daily Papers 抓取失败: {e}"
    lines = ["## Hugging Face Daily Papers"]
    for it in items[:20]:
        paper = it.get("paper") or {}
        title = it.get("title") or paper.get("title") or ""
        pid = paper.get("id") or ""
        url = f"https://huggingface.co/papers/{pid}" if pid else (paper.get("url") or "")
        published = it.get("publishedAt") or paper.get("publishedAt") or ""
        upvotes = it.get("upvotes") or 0
        summary = (it.get("summary") or paper.get("summary") or "").strip()
        summary = re.sub(r"\s+", " ", summary)[:300]
        lines.append(f"- {title} | 发布: {published or '时间未知'} | upvotes: {upvotes} | "
                     f"{url} | 摘要: {summary}")
    return "\n".join(lines)


def fetch_arxiv():
    """arXiv 最新提交（cs.AI / cs.CL / cs.LG / cs.MA）。"""
    params = {
        "search_query": "(cat:cs.AI OR cat:cs.CL OR cat:cs.LG OR cat:cs.MA)",
        "sortBy": "submittedDate",
        "sortOrder": "descending",
        "max_results": 20,
    }
    try:
        r = requests.get("https://export.arxiv.org/api/query?" + urlencode(params),
                         timeout=30)
        r.raise_for_status()
        feed = feedparser.parse(r.text)
    except Exception as e:
        return f"arXiv 抓取失败: {e}"
    lines = ["## arXiv 最新提交"]
    for e in feed.entries[:20]:
        summary = re.sub(r"\s+", " ", getattr(e, "summary", ""))[:300]
        lines.append(f"- {getattr(e, 'title', '').strip()} | 提交: {getattr(e, 'published', '时间未知')} | "
                     f"{getattr(e, 'link', '')} | 摘要: {summary}")
    return "\n".join(lines)


FEEDS = [
    ("OpenAI News", "https://openai.com/news/rss.xml"),
    ("Google DeepMind Blog", "https://deepmind.google/blog/rss.xml"),
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
    ("Hacker News Frontpage (>=150 points)", "https://hnrss.org/frontpage?points=150"),
]


def fetch_feeds():
    """官方博客 / 公告等 RSS 源。"""
    lines = []
    for name, url in FEEDS:
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "daily-digest/1.0"})
            r.raise_for_status()
            feed = feedparser.parse(r.text)
        except Exception as e:
            lines.append(f"## {name} 抓取失败: {e}")
            continue
        lines.append(f"## {name}")
        for e in feed.entries[:8]:
            lines.append(f"- {getattr(e, 'title', '').strip()} | "
                         f"发布: {getattr(e, 'published', '时间未知')} | {getattr(e, 'link', '')}")
    return "\n".join(lines)


def collect_materials():
    sections = [
        ("GitHub 异常增长项目", fetch_github()),
        ("HF Daily Papers", fetch_hf_papers()),
        ("arXiv 最新论文", fetch_arxiv()),
        ("官方博客 / 新闻源（其中聚合/媒体类来源，请按一手性原则降级或丢弃）", fetch_feeds()),
    ]
    now = _today().strftime("%Y-%m-%d %H:%M UTC")
    parts = [f"素材抓取时间: {now}"]
    for title, body in sections:
        parts.append(f"=== {title} ===\n{body}")
    return "\n\n".join(parts)


# ============================================================================
# 2. 让大模型按提示词整理
# ============================================================================

def _llm_config():
    api_key = os.environ["LLM_API_KEY"].strip()
    base_url = (os.getenv("LLM_BASE_URL") or "").strip() or None
    model = (os.getenv("LLM_MODEL") or "").strip() or "claude-sonnet-5-5"
    return api_key, base_url, model


def summarize(materials):
    api_key, base_url, model = _llm_config()
    client = anthropic.Anthropic(api_key=api_key, base_url=base_url)
    print(f"[LLM] model={model!r} base_url={str(client.base_url).rstrip('/')!r}")
    user_msg = (
        "下面是今天抓取到的全部素材（每个条目都带有来源和发布时间）。"
        "请严格按照系统提示词的要求筛选并输出 HTML 片段。\n\n" + materials
    )
    req = dict(
        model=model,
        max_tokens=8192,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )
    # 自定义端点（如 DeepSeek）默认开启思考模式，思考 token 会占用 max_tokens，
    # 可能导致正文为空；日报整理不需要思考，显式关闭。
    if base_url:
        req["extra_body"] = {"thinking": {"type": "disabled"}}
    try:
        msg = client.messages.create(**req)
    except anthropic.APIStatusError as e:
        print(f"[LLM 调用失败] status={e.status_code} model={model!r} "
              f"base_url={str(client.base_url).rstrip('/')!r}")
        print("[LLM 响应内容]", e.response.text[:800])
        raise
    block_types = [(getattr(b, "type", "?"), len(getattr(b, "text", "") or ""))
                   for b in msg.content]
    print(f"[LLM] stop_reason={msg.stop_reason!r} blocks={block_types}")
    text = "".join(
        getattr(block, "text", "") for block in msg.content
        if getattr(block, "type", "") == "text"
    ).strip()
    if not text:
        raise RuntimeError(
            f"模型返回空文本（stop_reason={msg.stop_reason!r}, blocks={block_types}），"
            "已中止发送空邮件，请查看日志排查"
        )
    # 防止模型偶尔包一层 markdown 代码块
    m = re.match(r"^```(?:html)?\s*(.*?)\s*```$", text, re.S)
    if m:
        text = m.group(1).strip()
    return text


# ============================================================================
# 3. 发邮件
# ============================================================================

def send_mail(fragment):
    user = os.environ["MAIL_USER"].strip()
    pwd = os.environ["MAIL_PASS"].strip()
    to_list = [a.strip() for a in os.environ["MAIL_TO"].split(",") if a.strip()]
    host = (os.getenv("SMTP_HOST") or "").strip() or "smtp.gmail.com"
    port = int(((os.getenv("SMTP_PORT") or "").strip()) or "465")

    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
        '<body style="font-family:-apple-system,Segoe UI,Microsoft YaHei,sans-serif;'
        'line-height:1.6;max-width:760px;margin:0 auto;padding:16px;">'
        f"{fragment}</body></html>"
    )
    msg = MIMEText(html, "html", "utf-8")
    msg["Subject"] = Header(f"AI 前沿情报 {datetime.date.today().isoformat()}", "utf-8")
    msg["From"] = formataddr((str(Header("AI 情报官", "utf-8")), user))
    msg["To"] = ", ".join(to_list)

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=30) as s:
            s.login(user, pwd)
            s.sendmail(user, to_list, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls()
            s.login(user, pwd)
            s.sendmail(user, to_list, msg.as_string())


if __name__ == "__main__":
    materials = collect_materials()
    html = summarize(materials)
    send_mail(html)
    print("已发送，HTML 长度:", len(html))
