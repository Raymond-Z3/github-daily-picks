#!/usr/bin/env python3
"""
GitHub 每日精选：抓取热门/新晋仓库 → AI 中文分类与总结 → 生成网页和日报。

只依赖 Python 标准库。
- GITHUB_TOKEN：可选，GitHub API 限额更高（Actions 里自动提供）
- AI_API_KEY：可选，DeepSeek 等 OpenAI 兼容接口的 key，用于中文分类与总结
- 没有 AI key 时：关键词规则分类（之后配上 key 会自动补上中文总结）
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "data" / "repos.json"
DOCS_DIR = ROOT / "docs"
REPORTS_DIR = ROOT / "reports"

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
# AI 使用 OpenAI 兼容接口，默认 DeepSeek；换其他厂商只需改这三个环境变量
AI_KEY = re.sub(r"[^A-Za-z0-9_\-]", "", os.environ.get("AI_API_KEY", ""))  # 去掉粘贴带进来的空格/隐藏字符
AI_ENDPOINT = os.environ.get("AI_BASE_URL", "").strip() or "https://api.deepseek.com/chat/completions"
MODEL = os.environ.get("AI_MODEL", "").strip() or "deepseek-chat"
MAX_NEW_PER_DAY = int(os.environ.get("MAX_NEW_PER_DAY", "40"))
AI_BATCH = 5
UA = "github-daily-picks/1.0"

TODAY = dt.date.today()


# ---------------------------------------------------------------- HTTP 工具
def http_get(url, accept="application/vnd.github+json", api=True, timeout=30):
    headers = {"User-Agent": UA, "Accept": accept}
    if api and TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 数据源
def search_repos(query, sort="stars", per_page=30):
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": query, "sort": sort, "order": "desc", "per_page": per_page}
    )
    try:
        data = json.loads(http_get(url))
    except urllib.error.HTTPError as e:
        log(f"  搜索失败 ({e.code}): {query}")
        return []
    time.sleep(2 if TOKEN else 7)  # 匿名搜索限 10 次/分钟
    return data.get("items", [])


def fetch_trending(since="daily"):
    """解析 github.com/trending 页面，返回 [(full_name, stars_gained)]。"""
    try:
        html = http_get(f"https://github.com/trending?since={since}", accept="text/html", api=False)
    except Exception as e:
        log(f"  Trending 抓取失败: {e}")
        return []
    out = []
    for art in re.findall(r"<article class=\"Box-row\">(.*?)</article>", html, re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="/([^"/]+/[^"/]+)"', art, re.S)
        if not m:
            continue
        g = re.search(r"([\d,]+)\s+stars?\s+(today|this week|this month)", art)
        gained = int(g.group(1).replace(",", "")) if g else 0
        out.append((m.group(1), gained))
    return out


def get_repo(full_name):
    try:
        return json.loads(http_get(f"https://api.github.com/repos/{full_name}"))
    except Exception as e:
        log(f"  获取仓库失败 {full_name}: {e}")
        return None


def get_readme(full_name, limit=1500):
    # raw.githubusercontent.com 不占 API 限额
    for name in ("README.md", "readme.md", "README_zh.md", "README.rst", "README"):
        try:
            txt = http_get(f"https://raw.githubusercontent.com/{full_name}/HEAD/{name}",
                           accept="text/plain", api=False, timeout=15)
            txt = re.sub(r"<[^>]+>|!\[[^\]]*\]\([^)]*\)", " ", txt)  # 去掉 HTML 和图片
            txt = re.sub(r"\s+", " ", txt)
            return txt[:limit]
        except Exception:
            continue
    return ""


def slim(item, source, gained=0):
    created = (item.get("created_at") or "")[:10]
    return {
        "full_name": item["full_name"],
        "url": item["html_url"],
        "description": item.get("description") or "",
        "language": item.get("language") or "",
        "topics": item.get("topics") or [],
        "stars": item.get("stargazers_count", 0),
        "forks": item.get("forks_count", 0),
        "created_at": created,
        "pushed_at": (item.get("pushed_at") or "")[:10],
        "license": (item.get("license") or {}).get("spdx_id") or "",
        "owner_avatar": (item.get("owner") or {}).get("avatar_url", ""),
        "source": source,
        "stars_gained": gained,
    }


def score(r):
    try:
        age = max((TODAY - dt.date.fromisoformat(r["created_at"])).days, 1)
    except Exception:
        age = 365
    per_day = r["stars"] / age
    return r.get("stars_gained", 0) * 2 + per_day + (r["stars"] ** 0.5) * 0.2


def collect_candidates():
    cands = {}
    week_ago = (TODAY - dt.timedelta(days=7)).isoformat()
    month_ago = (TODAY - dt.timedelta(days=30)).isoformat()

    log("▶ 抓取 GitHub Trending …")
    trending = fetch_trending("daily")
    log(f"  得到 {len(trending)} 个")
    for full, gained in trending:
        cands[full] = {"_trending": gained}

    log("▶ GitHub 搜索 …")
    queries = [
        (f"created:>{week_ago} stars:>50", "新晋"),
        (f"created:>{month_ago} stars:>300", "本月新星"),
        (f"created:>{week_ago} stars:>20 topic:security", "新晋"),
        (f"created:>{week_ago} stars:>20 topic:llm", "新晋"),
    ]
    for q, src in queries:
        for it in search_repos(q):
            cands.setdefault(it["full_name"], {})["_item"] = it
            cands[it["full_name"]].setdefault("_src", src)

    results = []
    for full, info in cands.items():
        item = info.get("_item")
        if not item:
            item = get_repo(full)
            if not item:
                continue
        src = "今日热榜" if "_trending" in info else info.get("_src", "搜索")
        results.append(slim(item, src, info.get("_trending", 0)))
    return results


# ---------------------------------------------------------------- 分类
RULES = [  # (分类, 图标, 关键词)
    ("漏洞与 PoC", "🐞", ["cve-", "poc", "exploit", "vulnerability", "漏洞"]),
    ("渗透测试", "🛡️", ["pentest", "penetration", "red team", "redteam", "c2", "recon", "fuzz", "渗透", "security", "hacking", "ctf"]),
    ("AI 智能体", "🤖", ["agent", "agentic", "mcp", "autogen", "crewai", "智能体", "claude code", "copilot"]),
    ("AI 图像与视频", "🎬", ["diffusion", "image generation", "text-to-video", "video generation", "comfyui", "sora", "图像生成", "视频生成", "flux"]),
    ("AI 语音", "🎙️", ["tts", "speech", "voice", "asr", "whisper", "语音"]),
    ("大模型与推理", "🧠", ["llm", "gpt", "transformer", "inference", "fine-tun", "rag", "embedding", "大模型", "deepseek", "qwen", "llama", "machine learning", "deep learning"]),
    ("量化与股票", "📈", ["quant", "stock", "trading", "finance", "crypto", "股票", "量化", "backtest"]),
    ("爬虫与自动化", "🕷️", ["crawler", "scraper", "spider", "automation", "playwright", "selenium", "爬虫", "自动化", "bot"]),
    ("视频与多媒体", "🎞️", ["video", "audio", "ffmpeg", "media", "music", "watermark", "去水印", "视频"]),
    ("iOS 与苹果", "🍎", ["ios", "swift", "swiftui", "macos", "apple", "xcode"]),
    ("移动开发", "📱", ["android", "flutter", "react native", "kotlin", "mobile"]),
    ("前端与 UI", "🎨", ["react", "vue", "svelte", "frontend", "css", "tailwind", "ui component", "nextjs", "next.js", "前端"]),
    ("运维与云原生", "☁️", ["kubernetes", "docker", "devops", "k8s", "terraform", "monitoring", "cloud", "self-hosted", "selfhosted"]),
    ("数据库与存储", "🗄️", ["database", "sql", "postgres", "redis", "vector", "storage", "数据库"]),
    ("开发工具", "🛠️", ["cli", "terminal", "editor", "vscode", "neovim", "developer tool", "devtool", "linter", "sdk", "framework", "工具"]),
    ("学习资源", "📚", ["awesome", "tutorial", "course", "interview", "roadmap", "book", "教程", "学习", "guide"]),
    ("游戏与 3D", "🎮", ["game", "unity", "godot", "3d", "webgl", "three.js", "游戏"]),
]
DEFAULT_CAT = ("其他精选", "✨")
ICONS = {c: i for c, i, _ in RULES}
ICONS[DEFAULT_CAT[0]] = DEFAULT_CAT[1]


def rule_classify(r):
    text = " ".join([r["full_name"], r["description"], " ".join(r["topics"]), r["language"]]).lower()
    for cat, icon, kws in RULES:
        for k in kws:
            # 英文关键词按整词匹配（避免 "ios" 命中 "studios"），中文直接包含
            if re.search(r"[\u4e00-\u9fff]", k):
                hit = k in text
            else:
                hit = re.search(r"(?<![a-z0-9])" + re.escape(k), text) is not None
            if hit:
                return cat, icon
    return DEFAULT_CAT


AI_ENDPOINTS = [(AI_ENDPOINT, MODEL)]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # 不要把 POST 重定向成 GET
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _ai_call(url, model, messages, json_mode):
    payload = {"model": model, "messages": messages, "temperature": 0.3}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {AI_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": UA,
    })
    try:
        with _opener.open(req, timeout=90) as r:
            status, ctype, raw = r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {e.code} @ {url} [{model}]: {body}")
    try:
        return json.loads(raw)["choices"][0]["message"]["content"] or ""
    except Exception:
        raise RuntimeError(f"HTTP {status} @ {url} [{model}] {ctype}: {raw[:300]!r}")


def ai_chat(messages):
    errors = []
    for i, (url, model) in enumerate(AI_ENDPOINTS):
        for json_mode in (True, False):
            try:
                out = _ai_call(url, model, messages, json_mode)
                if i:  # 备用接口可用，以后优先用它
                    AI_ENDPOINTS.insert(0, AI_ENDPOINTS.pop(i))
                return out
            except Exception as e:
                errors.append(str(e))
                if "429" in str(e):
                    raise
    raise RuntimeError(" || ".join(errors))


def parse_json_loose(txt):
    """从模型输出里尽量提取 JSON（兼容代码块、前后多余文字）。"""
    txt = txt.strip()
    txt = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", txt)
    try:
        return json.loads(txt)
    except Exception:
        pass
    pairs = sorted((("{", "}"), ("[", "]")), key=lambda p: txt.find(p[0]) if p[0] in txt else 1e9)
    for open_c, close_c in pairs:
        s, e = txt.find(open_c), txt.rfind(close_c)
        if s != -1 and e > s:
            try:
                return json.loads(txt[s:e + 1])
            except Exception:
                continue
    raise RuntimeError(f"无法解析 AI 输出：{txt[:300]!r}")


def ai_classify(batch, existing_cats):
    items = []
    for r in batch:
        items.append({
            "full_name": r["full_name"],
            "description": r["description"],
            "language": r["language"],
            "topics": r["topics"][:8],
            "readme": get_readme(r["full_name"]),
        })
    prompt = (
        "你是资深开源项目编辑。为下面每个 GitHub 仓库输出中文分类和介绍。\n"
        f"已有分类（优先复用，确实不合适再新建，新分类名 2~6 个汉字，可含英文缩写）：{', '.join(existing_cats)}\n"
        '只返回一个 JSON 对象：{"items": [...]}，不要任何其他文字。items 每项格式：\n'
        '{"full_name": "...", "category": "分类名", "icon": "一个 emoji", '
        '"summary": "一句话说明它是什么（30字内）", '
        '"highlights": ["亮点1", "亮点2", "亮点3"], "audience": "适合谁（15字内）"}\n\n'
        + json.dumps(items, ensure_ascii=False)
    )
    data = parse_json_loose(ai_chat([
        {"role": "system", "content": "你只输出合法 JSON。"},
        {"role": "user", "content": prompt},
    ]))
    if isinstance(data, dict):
        data = data.get("items") or next((v for v in data.values() if isinstance(v, list)), [])
    return {x["full_name"]: x for x in data if isinstance(x, dict) and x.get("full_name")}


def enrich(repos, db):
    """给缺少 AI 总结的仓库补上中文分类和介绍。"""
    for r in repos:
        if not r.get("category"):
            r["category"], r["icon"] = rule_classify(r)
    with_ai = bool(AI_KEY)
    if not with_ai:
        log("ℹ 未设置 AI_API_KEY：使用关键词规则分类（无中文总结）")
        return
    todo = [r for r in repos if not r.get("ai")]
    log(f"▶ AI 中文总结：{len(todo)} 个仓库，模型 {MODEL}")
    cats = sorted({x.get("category") for x in db.values() if x.get("category")} | {c for c, _, _ in RULES})
    fails = 0
    for i in range(0, len(todo), AI_BATCH):
        batch = todo[i:i + AI_BATCH]
        try:
            res = ai_classify(batch, cats)
            fails = 0
        except Exception as e:
            fails += 1
            log(f"  AI 批次失败，保留规则分类: {e}")
            if "429" in str(e):
                log("  AI 接口限流，剩余的下次再补")
                break
            if fails >= 3:
                log("  连续失败 3 次，本次停止 AI 总结")
                break
            continue
        for r in batch:
            x = res.get(r["full_name"])
            if not x:
                continue
            r.update({
                "category": x.get("category") or r["category"],
                "icon": x.get("icon") or r.get("icon"),
                "summary": x.get("summary", ""),
                "highlights": x.get("highlights", [])[:4],
                "audience": x.get("audience", ""),
                "ai": True,
            })
            cats.append(r["category"])
        log(f"  完成 {min(i + AI_BATCH, len(todo))}/{len(todo)}")
        time.sleep(1)


# ---------------------------------------------------------------- 输出
def write_outputs(db, today_names):
    DOCS_DIR.mkdir(exist_ok=True)
    REPORTS_DIR.mkdir(exist_ok=True)
    payload = {
        "updated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "today": TODAY.isoformat(),
        "repos": sorted(db.values(), key=lambda r: (r["first_seen"], r.get("score", 0)), reverse=True),
    }
    (DOCS_DIR / "data.js").write_text(
        "window.PICKS = " + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8")

    # Markdown 日报
    lines = [f"# GitHub 每日精选 · {TODAY.isoformat()}\n", f"今日新收录 **{len(today_names)}** 个仓库。\n"]
    by_cat = {}
    for n in today_names:
        r = db[n]
        by_cat.setdefault(r["category"], []).append(r)
    for cat, rs in sorted(by_cat.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"\n## {rs[0].get('icon', '')} {cat}（{len(rs)}）\n")
        for r in sorted(rs, key=lambda r: -r.get("score", 0)):
            desc = r.get("summary") or r["description"]
            gained = f" · 今日 +{r['stars_gained']}" if r.get("stars_gained") else ""
            lines.append(f"- **[{r['full_name']}]({r['url']})** ⭐ {r['stars']}{gained} · {r['language'] or '—'}  \n  {desc}")
            if r.get("highlights"):
                lines.append("  " + " / ".join(r["highlights"]))
    (REPORTS_DIR / f"{TODAY.isoformat()}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    db = json.loads(DATA_FILE.read_text("utf-8")) if DATA_FILE.exists() else {}
    log(f"已有收录：{len(db)} 个；GitHub Token：{'有' if TOKEN else '无'}；AI：{MODEL + f'（key 长度 {len(AI_KEY)}）' if AI_KEY else '未配置'}")

    cands = collect_candidates()
    for r in cands:
        r["score"] = round(score(r), 2)
    # 已收录的只更新数据，不重复推荐
    for r in cands:
        if r["full_name"] in db:
            old = db[r["full_name"]]
            old.update({k: r[k] for k in ("stars", "forks", "pushed_at", "description", "topics")})
    new = sorted([r for r in cands if r["full_name"] not in db], key=lambda r: -r["score"])[:MAX_NEW_PER_DAY]
    for r in new:
        r["first_seen"] = TODAY.isoformat()
        db[r["full_name"]] = r
    log(f"▶ 今日新收录 {len(new)} 个")

    # 新的 + 以前没有 AI 总结的，一起补
    enrich(new + [r for r in db.values() if not r.get("ai") and r not in new], db)

    DATA_FILE.parent.mkdir(exist_ok=True)
    DATA_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")
    # 同一天跑多次时，日报包含当天所有新收录的
    write_outputs(db, [n for n, r in db.items() if r.get("first_seen") == TODAY.isoformat()])
    log(f"✅ 完成。打开 {DOCS_DIR / 'index.html'} 查看")


if __name__ == "__main__":
    main()
