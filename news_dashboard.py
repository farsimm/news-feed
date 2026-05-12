"""
Arabic News Dashboard — One-click news aggregator
Fetches news from 7 sources via Google News RSS, categorizes, and generates an HTML dashboard.
"""

import anthropic
import feedparser
import json
import requests
import webbrowser
import os
import sys
import io
import tempfile
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import escape
from pathlib import Path

# Fix Windows console encoding for Arabic/emoji output
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ─── Configuration ───────────────────────────────────────────────────────────

# Anthropic — powers the executive briefing (Claude Haiku 4.5)
_ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

# Time window: fetch articles from the last N hours
TIME_WINDOW_HOURS = 48

# ─── RSS Sources via Google News ─────────────────────────────────────────────

SOURCES = {
    "العربية": {
        "url": "https://news.google.com/rss/search?q=site:alarabiya.net&hl=ar&gl=SA&ceid=SA:ar",
        "color": "#c0392b",
        "lang": "ar",
    },
    "الجزيرة": {
        "url": "https://news.google.com/rss/search?q=site:aljazeera.net&hl=ar&gl=SA&ceid=SA:ar",
        "color": "#d4a017",
        "lang": "ar",
    },
    "فرانس24": {
        "url": "https://news.google.com/rss/search?q=site:france24.com/ar&hl=ar&gl=SA&ceid=SA:ar",
        "color": "#2980b9",
        "lang": "ar",
    },
    "BBC عربي": {
        "url": "https://news.google.com/rss/search?q=site:bbc.com/arabic&hl=ar&gl=SA&ceid=SA:ar",
        "color": "#8e44ad",
        "lang": "ar",
    },
    "DW عربي": {
        "url": "https://news.google.com/rss/search?q=site:dw.com/ar&hl=ar&gl=SA&ceid=SA:ar",
        "color": "#27ae60",
        "lang": "ar",
    },
    "Reuters": {
        "url": "https://news.google.com/rss/search?q=site:reuters.com+middle+east+OR+saudi+OR+oil+OR+energy&hl=en&gl=US&ceid=US:en",
        "color": "#e67e22",
        "lang": "en",
    },
    "Axios": {
        "url": "https://news.google.com/rss/search?q=site:axios.com&hl=en&gl=US&ceid=US:en",
        "color": "#3498db",
        "lang": "en",
    },
}

# ─── Categories (keyword-based) ─────────────────────────────────────────────

CATEGORIES = [
    {
        "id": "iran_war",
        "title": "الحرب على إيران",
        "icon": "⚔️",
        "keywords": [
            "إيران", "iran", "طهران", "tehran", "هرمز", "hormuz",
            "الحرس الثوري", "irgc", "خامنئي", "khamenei", "بوشهر",
            "مضيق هرمز", "strait of hormuz", "الضربات على إيران",
            "حرب إيران", "iran war", "iranian",
        ],
    },
    {
        "id": "palestine",
        "title": "فلسطين وغزة",
        "icon": "🇵🇸",
        "keywords": [
            "غزة", "gaza", "فلسطين", "palestin", "حماس", "hamas",
            "الضفة", "west bank", "القدس", "jerusalem", "الأسرى",
            "الاحتلال", "نتنياهو", "netanyahu", "الكنيست", "knesset",
        ],
    },
    {
        "id": "saudi_gulf",
        "title": "السعودية والخليج",
        "icon": "🇸🇦",
        "keywords": [
            "السعودية", "saudi", "الإمارات", "uae", "emirates",
            "قطر", "qatar", "الكويت", "kuwait", "البحرين", "bahrain",
            "عمان", "oman", "الخليج", "gulf", "محمد بن سلمان",
            "الرياض", "riyadh", "أرامكو", "aramco", "نيوم", "neom",
        ],
    },
    {
        "id": "economy",
        "title": "الاقتصاد والطاقة",
        "icon": "💰",
        "keywords": [
            "نفط", "oil", "بترول", "petroleum", "أسعار", "price",
            "بورصة", "stock", "اقتصاد", "economy", "تداول", "trading",
            "الدولار", "dollar", "أوبك", "opec", "طاقة", "energy",
            "تضخم", "inflation", "فائدة", "interest rate",
        ],
    },
    {
        "id": "world",
        "title": "أخبار عالمية",
        "icon": "🌐",
        "keywords": [],  # catch-all
    },
]


# ─── Fetching ────────────────────────────────────────────────────────────────

def fetch_feed(source_name, source_info):
    """Fetch and parse a single RSS feed."""
    try:
        resp = requests.get(source_info["url"], timeout=10, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        feed = feedparser.parse(resp.content)
        articles = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=TIME_WINDOW_HOURS)

        for entry in feed.entries:
            published = None
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
            elif hasattr(entry, "updated_parsed") and entry.updated_parsed:
                published = datetime(*entry.updated_parsed[:6], tzinfo=timezone.utc)

            if published and published < cutoff:
                continue

            snippet = ""
            if hasattr(entry, "summary"):
                import re
                snippet = entry.summary
                # Strip HTML tags and clean up entities
                snippet = re.sub(r"<[^>]+>", "", snippet).strip()
                snippet = snippet.replace("&nbsp;", " ").replace("&amp;", "&")
                snippet = re.sub(r"\s+", " ", snippet).strip()
                # Remove snippet if it's just repeating the title
                title_norm = entry.get("title", "")[:40].lower().strip()
                snippet_norm = snippet[:40].lower().strip()
                if title_norm and snippet_norm and title_norm == snippet_norm:
                    snippet = ""

            articles.append({
                "title": entry.get("title", ""),
                "link": entry.get("link", ""),
                "published": published,
                "snippet": snippet,
                "source": source_name,
                "source_color": source_info["color"],
                "lang": source_info["lang"],
            })
        return articles
    except Exception as e:
        print(f"  ⚠ Failed to fetch {source_name}: {e}")
        return []


def fetch_all_feeds():
    """Fetch all RSS feeds in parallel."""
    all_articles = []
    with ThreadPoolExecutor(max_workers=7) as executor:
        futures = {
            executor.submit(fetch_feed, name, info): name
            for name, info in SOURCES.items()
        }
        for future in as_completed(futures):
            name = futures[future]
            articles = future.result()
            print(f"  ✓ {name}: {len(articles)} articles")
            all_articles.extend(articles)

    # Sort by date (newest first)
    all_articles.sort(key=lambda a: a["published"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return all_articles


# ─── Categorization ──────────────────────────────────────────────────────────

def categorize_articles(articles):
    """Group articles into categories by keyword matching."""
    categorized = {cat["id"]: [] for cat in CATEGORIES}
    used = set()

    for cat in CATEGORIES:
        if not cat["keywords"]:  # skip catch-all
            continue
        for i, article in enumerate(articles):
            if i in used:
                continue
            text = (article["title"] + " " + article["snippet"]).lower()
            if any(kw.lower() in text for kw in cat["keywords"]):
                categorized[cat["id"]].append(article)
                used.add(i)

    # Everything else goes to "world"
    for i, article in enumerate(articles):
        if i not in used:
            categorized["world"].append(article)

    return categorized


def deduplicate(articles):
    """Remove near-duplicate articles (same title from different Google News wrappers)."""
    seen_titles = set()
    unique = []
    for article in articles:
        # Normalize: take first 40 chars of title as key
        key = article["title"][:40].strip().lower()
        if key not in seen_titles:
            seen_titles.add(key)
            unique.append(article)
    return unique


# ─── Surge / Breaking Detection ─────────────────────────────────────────────

def detect_surge_stories(articles, min_sources=3):
    """Find stories that appear across multiple sources (surge/breaking detection)."""
    from collections import defaultdict
    clusters = defaultdict(list)
    for article in articles:
        key = article["title"][:30].strip().lower()
        clusters[key].append(article)

    surge = []
    for key, group in clusters.items():
        sources = set(a["source"] for a in group)
        if len(sources) >= min_sources:
            representative = max(group, key=lambda a: a["published"] or datetime.min.replace(tzinfo=timezone.utc))
            surge.append({
                "article": representative,
                "source_count": len(sources),
                "sources": sorted(sources),
            })
    surge.sort(key=lambda s: s["source_count"], reverse=True)
    return surge


# ─── Executive Briefing (Claude Haiku 4.5) ──────────────────────────────────

_BRIEFING_SYSTEM_PROMPT = """أنت محرر أخبار محترف. تتلقى أخباراً من خلاصات RSS وتقدم ملخصات تنفيذية موجزة بالعربية الفصحى لكل فئة من الفئات الإخبارية.

قواعد صارمة:
- اكتب 3 إلى 5 جمل لكل فئة لديها أخبار. تجاهل الفئات الفارغة.
- كل ادعاء يجب أن يستند إلى مقال واحد على الأقل من القائمة المُقدَّمة. لا تخترع أي معلومة غير موجودة في المقالات.
- في حقل citations لكل فئة، أدرج قيم idx للمقالات التي اعتمدت عليها فعلياً في الملخص.
- القصص التي ظهرت في 3 مصادر أو أكثر (is_surging = true) هي أخبار عاجلة — أعطها الأولوية والوزن الأكبر.
- استخدم لغة صحفية موضوعية. تجنب الأحكام والانطباعات الشخصية.
- أعِد المخرجات حصراً بالتنسيق المطلوب."""


_BRIEFING_SCHEMA = {
    "type": "object",
    "properties": {
        "briefings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category_id": {
                        "type": "string",
                        "enum": [cat["id"] for cat in CATEGORIES],
                    },
                    "summary": {
                        "type": "string",
                        "description": "Arabic executive briefing, 3-5 sentences.",
                    },
                    "citations": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Article idx values cited in the summary.",
                    },
                },
                "required": ["category_id", "summary", "citations"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["briefings"],
    "additionalProperties": False,
}


def generate_briefing(categorized, surge_stories=None):
    """Generate an executive briefing grounded in the fetched RSS articles.

    Sends one structured-output call to Claude Sonnet 4.6 and returns:
      {cat_id: {"summary": str, "cited_articles": [article_dict, ...]}}
    """
    if not _ANTHROPIC_KEY:
        print("  ⚠ ANTHROPIC_API_KEY not set — skipping executive briefing")
        return None

    surging_keys = set()
    if surge_stories:
        for s in surge_stories:
            surging_keys.add(s["article"]["title"][:30].strip().lower())

    categories_payload = []
    category_articles_by_id = {}
    for cat in CATEGORIES:
        articles = categorized.get(cat["id"], [])[:20]
        if not articles:
            continue
        category_articles_by_id[cat["id"]] = articles
        items = []
        for idx, a in enumerate(articles):
            items.append({
                "idx": idx,
                "title": a["title"],
                "snippet": (a.get("snippet") or "")[:200],
                "source": a["source"],
                "is_surging": a["title"][:30].strip().lower() in surging_keys,
                "published": a["published"].isoformat() if a.get("published") else None,
            })
        categories_payload.append({
            "category_id": cat["id"],
            "category_title": cat["title"],
            "articles": items,
        })

    if not categories_payload:
        return None

    try:
        client = anthropic.Anthropic(api_key=_ANTHROPIC_KEY)
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=4000,
            output_config={
                "format": {"type": "json_schema", "schema": _BRIEFING_SCHEMA},
            },
            system=_BRIEFING_SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": json.dumps(
                    {"categories": categories_payload},
                    ensure_ascii=False,
                ),
            }],
        )
    except Exception as e:
        print(f"  ⚠ Claude briefing failed: {e}")
        return None

    text = next((b.text for b in response.content if b.type == "text"), "")
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        print(f"  ⚠ Failed to parse briefing JSON: {e}")
        return None

    result = {}
    for b in parsed.get("briefings", []):
        cat_id = b.get("category_id")
        articles = category_articles_by_id.get(cat_id)
        if not articles or not b.get("summary"):
            continue
        cited = []
        seen = set()
        for i in b.get("citations", []):
            if isinstance(i, int) and 0 <= i < len(articles) and i not in seen:
                cited.append(articles[i])
                seen.add(i)
        result[cat_id] = {"summary": b["summary"], "cited_articles": cited}

    return result if result else None


# ─── Top Headlines ───────────────────────────────────────────────────────────

# ─── Time formatting ─────────────────────────────────────────────────────────

def time_ago(dt):
    """Format a datetime as 'X ago' in Arabic."""
    if not dt:
        return ""
    now = datetime.now(timezone.utc)
    diff = now - dt
    minutes = int(diff.total_seconds() / 60)
    if minutes < 60:
        return f"منذ {minutes} دقيقة"
    hours = minutes // 60
    if hours < 24:
        return f"منذ {hours} ساعة"
    days = hours // 24
    return f"منذ {days} يوم"


# ─── HTML Generation ─────────────────────────────────────────────────────────

def generate_html(categorized, total_count, briefing=None, surge_stories=None):
    """Generate the full HTML dashboard."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Build briefing HTML
    briefing_html = ""
    if briefing or surge_stories:
        briefing_items = ""

        if surge_stories:
            surge_html = ""
            for s in surge_stories[:3]:
                source_list = "، ".join(s["sources"])
                surge_html += f"""
                <div class="surge-item">
                    <span class="surge-badge">🔴 عاجل — {s['source_count']} مصادر</span>
                    <a href="{escape(s['article']['link'])}" target="_blank">{escape(s['article']['title'])}</a>
                    <div class="surge-sources">المصادر: {escape(source_list)}</div>
                </div>"""
            if surge_html:
                briefing_items += f"""
                <div class="briefing-category">
                    <h3>⚡ أخبار عاجلة</h3>
                    {surge_html}
                </div>"""

        if briefing:
            for cat in CATEGORIES:
                b = briefing.get(cat["id"])
                if not b:
                    continue
                cites_html = ""
                cited = b.get("cited_articles") or []
                if cited:
                    cite_items = "".join(
                        f'<li><a href="{escape(a["link"])}" target="_blank">{escape(a["title"])}</a>'
                        f' <span class="cite-source">— {escape(a["source"])}</span></li>'
                        for a in cited
                    )
                    cites_html = f'<ul class="briefing-cites">{cite_items}</ul>'
                briefing_items += f"""
                <div class="briefing-category">
                    <h3>{cat['icon']} {cat['title']}</h3>
                    <p class="briefing-text">{escape(b["summary"])}</p>
                    {cites_html}
                </div>"""

        briefing_html = f"""
        <div class="briefing-section">
            <h2>📋 الملخص التنفيذي</h2>
            {briefing_items}
        </div>"""

    # Build category sections
    categories_html = ""
    for cat in CATEGORIES:
        articles = categorized[cat["id"]]
        if not articles:
            continue
        articles_html = ""
        for article in articles[:15]:  # max 15 per category
            articles_html += f"""
            <div class="article-item">
                <div class="article-header">
                    <span class="source-badge" style="background:{article['source_color']}">{escape(article['source'])}</span>
                    <span class="time-ago">{time_ago(article['published'])}</span>
                </div>
                <a class="article-title" href="{escape(article['link'])}" target="_blank">{escape(article['title'])}</a>
                <p class="article-snippet">{escape(article['snippet'][:200])}</p>
            </div>"""

        categories_html += f"""
        <div class="category-section">
            <div class="category-header" onclick="toggleCategory('{cat['id']}')">
                <span>{cat['icon']} {cat['title']}</span>
                <span class="article-count">{len(articles)} خبر</span>
                <span class="toggle-icon" id="toggle-{cat['id']}">▼</span>
            </div>
            <div class="category-content" id="cat-{cat['id']}">
                {articles_html}
            </div>
        </div>"""

    html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>التقرير الإخباري — {now_str}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: 'Segoe UI', Tahoma, Arial, sans-serif;
            background: #f5f6fa;
            color: #2c3e50;
            line-height: 1.7;
            direction: rtl;
        }}
        .container {{
            max-width: 900px;
            margin: 0 auto;
            padding: 20px;
        }}
        header {{
            background: linear-gradient(135deg, #1a1a2e, #16213e);
            color: white;
            padding: 30px;
            border-radius: 12px;
            margin-bottom: 24px;
            text-align: center;
        }}
        header h1 {{
            font-size: 1.8em;
            margin-bottom: 8px;
        }}
        header .meta {{
            opacity: 0.7;
            font-size: 0.9em;
        }}
        .source-badge {{
            display: inline-block;
            color: white;
            padding: 2px 10px;
            border-radius: 12px;
            font-size: 0.75em;
            white-space: nowrap;
        }}
        .time-ago {{
            color: #95a5a6;
            font-size: 0.8em;
            white-space: nowrap;
        }}
        .category-section {{
            background: white;
            border-radius: 12px;
            margin-bottom: 16px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.06);
            overflow: hidden;
        }}
        .category-header {{
            padding: 16px 24px;
            cursor: pointer;
            display: flex;
            align-items: center;
            gap: 12px;
            font-size: 1.2em;
            font-weight: 700;
            background: #fafbfc;
            border-bottom: 1px solid #eee;
            user-select: none;
            transition: background 0.2s;
        }}
        .category-header:hover {{ background: #f0f1f3; }}
        .article-count {{
            margin-right: auto;
            font-size: 0.7em;
            color: #95a5a6;
            font-weight: 400;
        }}
        .toggle-icon {{
            font-size: 0.7em;
            color: #95a5a6;
            transition: transform 0.3s;
        }}
        .category-content {{
            padding: 8px 24px 16px;
            transition: max-height 0.3s ease;
        }}
        .category-content.collapsed {{
            display: none;
        }}
        .article-item {{
            padding: 12px 0;
            border-bottom: 1px solid #f0f0f0;
        }}
        .article-item:last-child {{ border-bottom: none; }}
        .article-header {{
            display: flex;
            align-items: center;
            gap: 8px;
            margin-bottom: 6px;
        }}
        .article-title {{
            color: #2c3e50;
            text-decoration: none;
            font-weight: 600;
            display: block;
            margin-bottom: 4px;
        }}
        .article-title:hover {{ color: #3498db; }}
        .article-snippet {{
            color: #7f8c8d;
            font-size: 0.88em;
            line-height: 1.5;
        }}
        .briefing-section {{
            background: white;
            border-radius: 12px;
            padding: 24px;
            margin-bottom: 24px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.06);
            border-right: 4px solid #2ecc71;
        }}
        .briefing-section h2 {{
            color: #2ecc71;
            margin-bottom: 16px;
            font-size: 1.3em;
        }}
        .briefing-category {{
            margin-bottom: 16px;
            padding-bottom: 16px;
            border-bottom: 1px solid #eee;
        }}
        .briefing-category:last-child {{
            border-bottom: none;
            margin-bottom: 0;
            padding-bottom: 0;
        }}
        .briefing-category h3 {{
            font-size: 1em;
            color: #2c3e50;
            margin-bottom: 8px;
        }}
        .briefing-text {{
            color: #555;
            font-size: 0.92em;
            line-height: 1.8;
        }}
        .briefing-cites {{
            margin-top: 10px;
            padding-right: 18px;
            list-style: square;
            color: #7f8c8d;
        }}
        .briefing-cites li {{
            font-size: 0.85em;
            line-height: 1.7;
            margin-bottom: 4px;
        }}
        .briefing-cites a {{
            color: #34495e;
            text-decoration: none;
        }}
        .briefing-cites a:hover {{
            color: #2ecc71;
            text-decoration: underline;
        }}
        .cite-source {{
            color: #95a5a6;
            font-size: 0.9em;
        }}
        .surge-item {{
            padding: 8px 0;
        }}
        .surge-badge {{
            display: inline-block;
            background: #e74c3c;
            color: white;
            padding: 2px 10px;
            border-radius: 12px;
            font-size: 0.78em;
            margin-bottom: 4px;
        }}
        .surge-item a {{
            color: #2c3e50;
            text-decoration: none;
            font-weight: 600;
            display: block;
        }}
        .surge-item a:hover {{ color: #e74c3c; }}
        .surge-sources {{
            color: #95a5a6;
            font-size: 0.8em;
        }}
        footer {{
            text-align: center;
            padding: 20px;
            color: #95a5a6;
            font-size: 0.85em;
        }}
        @media (max-width: 600px) {{
            .container {{ padding: 10px; }}
            header {{ padding: 20px; }}
            header h1 {{ font-size: 1.4em; }}
            .headline-item {{ flex-direction: column; align-items: flex-start; gap: 4px; }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>📰 التقرير الإخباري</h1>
            <div class="meta">تم التحديث: {now_str} | {total_count} خبر من {len(SOURCES)} مصادر | آخر {TIME_WINDOW_HOURS} ساعة</div>
        </header>

        {briefing_html}

        {categories_html}

        <footer>
            تم إنشاء هذا التقرير تلقائياً عبر Google News RSS + Claude Haiku 4.5
        </footer>
    </div>

    <script>
        function toggleCategory(id) {{
            const content = document.getElementById('cat-' + id);
            const icon = document.getElementById('toggle-' + id);
            if (content.classList.contains('collapsed')) {{
                content.classList.remove('collapsed');
                icon.style.transform = 'rotate(0deg)';
            }} else {{
                content.classList.add('collapsed');
                icon.style.transform = 'rotate(-90deg)';
            }}
        }}
    </script>
</body>
</html>"""
    return html


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    print("📰 جاري جلب الأخبار...")
    print()

    # Fetch
    articles = fetch_all_feeds()
    print(f"\n  📊 المجموع: {len(articles)} خبر")

    # Deduplicate
    articles = deduplicate(articles)
    print(f"  📊 بعد إزالة التكرار: {len(articles)} خبر")

    if not articles:
        print("\n  ⚠ لم يتم العثور على أخبار. تحقق من اتصال الإنترنت.")
        sys.exit(1)

    # Categorize
    categorized = categorize_articles(articles)
    for cat in CATEGORIES:
        count = len(categorized[cat["id"]])
        if count:
            print(f"  {cat['icon']} {cat['title']}: {count}")

    # Detect surge/breaking stories
    surge_stories = detect_surge_stories(articles)
    if surge_stories:
        print(f"  ⚡ أخبار عاجلة: {len(surge_stories)} قصة متعددة المصادر")

    # Generate executive briefing via Tavily
    print("\n  🤖 جاري إنشاء الملخص التنفيذي...")
    briefing = generate_briefing(categorized, surge_stories)
    if briefing:
        print(f"  ✅ تم إنشاء ملخصات لـ {len(briefing)} فئة")
    else:
        print("  ⏭ تم تخطي الملخص التنفيذي")

    # Generate HTML and open in browser (temp file, no clutter in project folder)
    html = generate_html(categorized, len(articles), briefing, surge_stories)
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as f:
        f.write(html)
        tmp_path = f.name
    print(f"\n  ✅ تم إنشاء التقرير")
    webbrowser.open(Path(tmp_path).as_uri())
    print("  🌐 تم فتح التقرير في المتصفح")


if __name__ == "__main__":
    main()
