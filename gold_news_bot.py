import hashlib
import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
RSS_FEEDS = [u.strip() for u in os.getenv("RSS_FEEDS", "").split(",") if u.strip()]
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip()

WEBSITE_URL = os.getenv(
    "WEBSITE_URL", "https://ookoung1-del.github.io/gold-new-telegram-bot/"
).strip()
if not WEBSITE_URL.endswith("/"):
    WEBSITE_URL += "/"

FF_CALENDAR_URL = os.getenv("FF_CALENDAR_URL", "").strip()
FF_COUNTRIES = [
    c.strip().upper()
    for c in os.getenv("FF_COUNTRIES", "USD").split(",")
    if c.strip()
]


def _parse_int_env(name: str, default: int, min_val: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_val, int(raw))
    except ValueError:
        return default


def _parse_float_env(name: str, default: float, min_val: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_val, float(raw))
    except ValueError:
        return default


MAX_NEWS = _parse_int_env("MAX_NEWS", 6, min_val=1)
MAX_PER_RUN = _parse_int_env("MAX_PER_RUN", 2, min_val=1)
MAX_CALENDAR_EVENTS = _parse_int_env("MAX_CALENDAR_EVENTS", 12, min_val=1)
SEND_DELAY_SECONDS = _parse_float_env("SEND_DELAY_SECONDS", 4.0, min_val=0.0)
MIN_INTERVAL_MINUTES = _parse_int_env("MIN_INTERVAL_MINUTES", 60, min_val=0)
STRICT_BIG_NEWS = os.getenv("STRICT_BIG_NEWS", "false").strip().lower() in (
    "1",
    "true",
    "yes",
)
DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() in ("1", "true", "yes")

BASE_DIR = Path(__file__).resolve().parent
SEEN_FILE = BASE_DIR / "sent_news.json"
STATE_FILE = BASE_DIR / "bot_state.json"
NEWS_JSON_FILE = BASE_DIR / "news.json"
CALENDAR_JSON_FILE = BASE_DIR / "calendar.json"
CAMBODIA_TZ = timezone(timedelta(hours=7))

BIG_NEWS_KEYWORDS: list[tuple[str, str]] = [
    ("fed", "ធនាគារកណ្តាលអាមេរិក (Fed / FOMC)"),
    ("fomc", "ធនាគារកណ្តាលអាមេរិក (Fed / FOMC)"),
    ("federal funds", "អត្រាការប្រាក់ Fed"),
    ("jerome powell", "ប្រធាន Fed ជេរ៉ូម ផៅវែល"),
    ("powell", "ប្រធាន Fed ជេរ៉ូម ផៅវែល"),
    ("cpi", "អតិផរណា CPI"),
    ("pce", "អតិផរណា PCE"),
    ("ppi", "សន្ទស្សន៍ថ្លៃផលិតកម្ម PPI"),
    ("inflation", "ទិន្នន័យអតិផរណា"),
    ("non-farm", "ទិន្នន័យការងារ NFP"),
    ("nonfarm", "ទិន្នន័យការងារ NFP"),
    ("nfp", "ទិន្នន័យការងារ NFP"),
    ("payroll", "តួលេខការងារអាមេរិក"),
    ("jobless", "ពាក្យសុំប្រាក់ឧបត្ថម្ភអត់ការងារ"),
    ("unemployment", "អត្រាអត់ការងារធ្វើ"),
    ("interest rate", "គោលនយោបាយអត្រាការប្រាក់"),
    ("rate cut", "ការកាត់បន្ថយអត្រាការប្រាក់"),
    ("rate hike", "ការដំឡើងអត្រាការប្រាក់"),
    ("ecb", "ធនាគារកណ្តាលអឺរ៉ុប (ECB)"),
    ("boe", "ធនាគារកណ្តាលអង់គ្លេស (BOE)"),
    ("boj", "ធនាគារកណ្តាលជប៉ុន (BOJ)"),
    ("central bank", "សេចក្តីសម្រេចធនាគារកណ្តាល"),
    ("geopolitical", "ភាពតានតឹងភូមិសាស្ត្រនយោបាយ"),
    ("tariff", "គោលនយោបាយពន្ធគយ"),
    ("recession", "ហានិភ័យវិបត្តិសេដ្ឋកិច្ច"),
    ("gdp", "កំណើនសេដ្ឋកិច្ច GDP"),
    ("ism", "សន្ទស្សន៍ ISM"),
    ("pmi", "សន្ទស្សន៍ PMI"),
    ("retail sales", "ការលក់រាយអាមេរិក"),
    ("treasury", "ទិន្នផលសញ្ញាប័ណ្ណអាមេរិក"),
    ("yield", "ទិន្នផលសញ្ញាប័ណ្ណ"),
    ("war", "ជម្លោះភូមិសាស្ត្រនយោបាយ"),
    ("sanction", "ទណ្ឌកម្មសេដ្ឋកិច្ច"),
]

GOLD_USD_KEYWORDS: list[str] = [
    "gold",
    "xau",
    "xau/usd",
    "xauusd",
    "bullion",
    "usd",
    "dollar",
    "dxy",
]


def now_cambodia() -> datetime:
    return datetime.now(CAMBODIA_TZ)


def now_cambodia_str() -> str:
    return now_cambodia().strftime("%d/%m/%Y • %H:%M ICT")


def make_item_id(link: str) -> str:
    return hashlib.md5(link.encode("utf-8")).hexdigest()[:10]


def is_safe_http_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith("https://") or u.startswith("http://")


def clean_html(raw: str, max_len: int = 500) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3].rstrip() + "..."
    return text


def _short_text(text: str, max_len: int = 120) -> str:
    t = re.sub(r"\s+", " ", (text or "")).strip()
    if not t:
        return ""
    if "។" in t:
        first = t.split("។", 1)[0].strip() + "។"
        if 15 <= len(first) <= max_len:
            return first
    if len(t) <= max_len:
        return t
    cut = t[: max_len - 1].rsplit(" ", 1)[0]
    if len(cut) < int(max_len * 0.6):
        cut = t[: max_len - 1]
    return cut.rstrip(" ,;៖") + "…"


def _clean_source_name(source: str) -> str:
    s = re.sub(r"\s+", " ", (source or "")).strip()
    if "google news" in s.lower():
        return "Google News"
    return _short_text(s, 36) or "ប្រភពព័ត៌មាន"


def load_seen() -> list[str]:
    if not SEEN_FILE.exists():
        return []
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_seen(links: list[str]) -> None:
    SEEN_FILE.write_text(
        json.dumps(links[-250:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def save_website_news_feed(published_entries: list[dict], max_stored: int = 60) -> None:
    existing: list[dict] = []
    if NEWS_JSON_FILE.exists():
        try:
            loaded = json.loads(NEWS_JSON_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = loaded
        except (json.JSONDecodeError, OSError):
            existing = []

    by_link: dict[str, dict] = {}
    for entry in published_entries:
        link = (entry.get("link") or "").strip()
        if link:
            by_link[link] = entry

    for old in existing:
        link = (old.get("link") or "").strip()
        if link and link not in by_link:
            by_link[link] = old

    NEWS_JSON_FILE.write_text(
        json.dumps(list(by_link.values())[:max_stored], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _parse_feed_items(root: ET.Element, source_fallback: str) -> list[dict]:
    parsed: list[dict] = []
    root_tag = _strip_ns(root.tag).lower()

    if root_tag == "feed":
        title_el = next((el for el in root if _strip_ns(el.tag) == "title"), None)
        source_name = (
            (title_el.text or "").strip()
            if title_el is not None and title_el.text
            else source_fallback
        )
        source_name = _clean_source_name(source_name)
        for entry in root.iter():
            if _strip_ns(entry.tag) != "entry":
                continue
            title = ""
            summary = ""
            link = ""
            pub_date = ""
            for child in entry:
                cname = _strip_ns(child.tag)
                if cname == "title":
                    title = clean_html(child.text or "", max_len=240)
                elif cname in ("summary", "content") and not summary:
                    summary = clean_html(child.text or "", max_len=650)
                elif cname == "link":
                    href = (child.attrib.get("href") or "").strip()
                    rel = (child.attrib.get("rel") or "alternate").strip()
                    if href and (not link or rel == "alternate"):
                        link = href
                elif cname in ("published", "updated") and not pub_date:
                    pub_date = (child.text or "").strip()
            if link and title and is_safe_http_url(link):
                parsed.append(
                    {
                        "title": title,
                        "link": link,
                        "summary": summary,
                        "pub_date": pub_date,
                        "source": source_name,
                    }
                )
        return parsed

    raw_source = (root.findtext("./channel/title") or "").strip() or source_fallback
    source_name = _clean_source_name(raw_source)
    for item in root.findall(".//item"):
        link = (item.findtext("link") or "").strip()
        title = clean_html(item.findtext("title") or "", max_len=240)
        summary = clean_html(item.findtext("description") or "", max_len=650)
        pub_date = (item.findtext("pubDate") or "").strip()
        if link and title and is_safe_http_url(link):
            parsed.append(
                {
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "pub_date": pub_date,
                    "source": source_name,
                }
            )
    return parsed


def classify_news(item: dict) -> tuple[str, str]:
    haystack = f"{item.get('title', '')} {item.get('summary', '')}".lower()
    for kw, label in BIG_NEWS_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", haystack):
            return "big", label

    for gkw in GOLD_USD_KEYWORDS:
        if re.search(rf"\b{re.escape(gkw)}\b", haystack):
            return "normal", "ព័ត៌មានមាស & ដុល្លារ (ប្រចាំថ្ងៃ)"

    return "normal", "អាប់ដេតទីផ្សារទូទៅ"


def fetch_rss_news(urls: list[str], seen: set[str], max_items: int) -> list[dict]:
    results = []
    local_seen = set()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/3.1)"}

    for url in urls:
        if "example.com" in url:
            continue
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as err:
            print(f"[កំហុស RSS] {url}: {err}")
            continue

        fallback_source = urlparse(url).netloc or url
        for entry in _parse_feed_items(root, fallback_source):
            link = entry["link"]
            if link in seen or link in local_seen:
                continue

            tier, topic_label = classify_news(entry)
            if STRICT_BIG_NEWS and tier != "big":
                continue

            entry["tier"] = tier
            entry["topic_label"] = topic_label
            entry["id"] = make_item_id(link)
            local_seen.add(link)
            results.append(entry)
            if len(results) >= max_items:
                return results

    return results


def _extract_interaction_text(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    outputs = data.get("outputs")
    if isinstance(outputs, list):
        parts = []
        for out in outputs:
            if not isinstance(out, dict):
                continue
            if (
                isinstance(out.get("text"), str)
                and out["text"].strip()
                and out.get("type") in (None, "text")
            ):
                parts.append(out["text"].strip())
        if parts:
            return "\n".join(parts)
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"].strip()
    return ""


def _call_gemini_khmer(prompt: str) -> str | None:
    if not GEMINI_API_KEY or not GEMINI_MODEL or "ដាក់_" in GEMINI_API_KEY:
        print("[កំហុស Gemini] ខ្វះ GEMINI_API_KEY ឬ GEMINI_MODEL ក្នុង Secrets")
        return None
    endpoint = "https://generativelanguage.googleapis.com/v1beta/interactions"
    headers = {"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY}
    payload = {"model": GEMINI_MODEL, "input": prompt}
    try:
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=120)
        if not resp.ok:
            print(f"[កំហុស Gemini] HTTP {resp.status_code}: {resp.text[:250]}")
            return None
        text = _extract_interaction_text(resp.json())
        if not text:
            print("[កំហុស Gemini] មិនមានអត្ថបទឆ្លើយតបត្រឡប់មកវិញ")
            return None
        return text.strip()
    except Exception as err:
        print(f"[កំហុស Gemini] {err}")
        return None


def _strip_code_fence(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _extract_json_obj(raw: str) -> dict | None:
    cleaned = _strip_code_fence(raw)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(cleaned[start : end + 1])
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _extract_json_list(raw: str) -> list | None:
    cleaned = _strip_code_fence(raw)
    try:
        arr = json.loads(cleaned)
        return arr if isinstance(arr, list) else None
    except json.JSONDecodeError:
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end > start:
            try:
                arr = json.loads(cleaned[start : end + 1])
                return arr if isinstance(arr, list) else None
            except json.JSONDecodeError:
                return None
    return None


def translate_and_analyze_khmer(item: dict) -> dict:
    is_big = item.get("tier") == "big"
    default_level = "high" if is_big else "medium"
    fallback = {
        "is_fallback": True,
        "title_kh": item.get("topic_label") or "ព័ត៌មានទីផ្សារមាស & USD",
        "summary_kh": (
            "ព័ត៌មានថ្មីទាក់ទងនឹងទីផ្សារមាស និងដុល្លារអាមេរិក។ "
            "ប្រព័ន្ធបកប្រែ AI កំពុងមមាញឹកបណ្តោះអាសន្ន — សូមតាមដានព័ត៌មានលម្អិត "
            "និងប្រតិកម្មតម្លៃមាស/USD ពេលទីផ្សារមានចលនា។"
        ),
        "ff_impact_level": default_level,
        "gold_bias": "mixed",
        "gold_reason_kh": (
            "អាចមានការប្រែប្រួលទាំងសងខាងលើ XAU/USD — សូមតាមដានកម្លាំង USD (DXY) "
            "និងទិន្នផលសញ្ញាប័ណ្ណអាមេរិកបន្ថែម។"
        ),
        "usd_impact_kh": "អាចប៉ះពាល់ដល់កម្លាំង USD (DXY) និងគូរូបិយប័ណ្ណសំខាន់ៗ។",
        "rate_outlook_kh": "មិនទាន់បង្ហាញការផ្លាស់ប្តូរអត្រាការប្រាក់ផ្ទាល់ — តាមដាន Fed, CPI និង NFP បន្ថែម។",
        "affected_assets": ["XAU/USD (មាស)", "USD / DXY"],
        "key_points_kh": [
            "ប្រព័ន្ធ AI មមាញឹកបណ្តោះអាសន្ន — ចុចមើលប្រភពដើមលើ Website។",
        ],
    }

    prompt = (
        "អ្នកជាអ្នកវិភាគព័ត៌មានសេដ្ឋកិច្ចម៉ាក្រូបែប ForexFactory.com សម្រាប់ទីផ្សារមាស (XAU/USD) និង USD។\n"
        "សូមឆ្លើយជា **JSON សុទ្ធតែមួយគត់** (គ្មានអត្ថបទក្រៅ JSON) ដោយសរសេរតម្លៃទាំងអស់ជា **ភាសាខ្មែរសុទ្ធ** "
        "(អាចទុកតែនិមិត្តសញ្ញាខ្លីៗដូចជា XAU/USD, USD, DXY, Fed, CPI, NFP, FOMC, EUR/USD, US10Y)។\n"
        "ហាមបំផ្លើសតួលេខ និងហាមទាយដាច់ខាត 100% — ប្រើពាក្យ «អាចជំរុញ...» ឬ «អាចដាក់សម្ពាធ...»។\n\n"
        "ទម្រង់ JSON៖\n"
        "{\n"
        '  "title_kh": "ចំណងជើងខ្មែរខ្លីច្បាស់",\n'
        '  "summary_kh": "ពន្យល់ខ្លឹមសារពេញលេញជាខ្មែរងាយយល់ ៣ ទៅ ៥ ប្រយោគ (សម្រាប់ដាក់លើ Website)",\n'
        '  "ff_impact_level": "high ឬ medium ឬ low",\n'
        '  "gold_bias": "up ឬ down ឬ mixed",\n'
        '  "gold_reason_kh": "ពន្យល់ថាហេតុអ្វីមាស (XAU/USD) អាចឡើង ធ្លាក់ ឬរង្គោះរង្គើទាំងសងខាង",\n'
        '  "usd_impact_kh": "ពន្យល់ផលប៉ះពាល់លើ USD / DXY និងទីផ្សារពាក់ព័ន្ធ",\n'
        '  "rate_outlook_kh": "ខ្លីច្បាស់ ១ ប្រយោគអំពីអត្រាការប្រាក់ (Fed/Interest Rate)",\n'
        '  "affected_assets": ["XAU/USD (មាស)", "USD / DXY", "..."],\n'
        '  "key_points_kh": ["ចំណុចសំខាន់បំផុតខ្លី ១ ជួរ (សម្រាប់ Telegram)", "ចំណុចទី ២", "ចំណុចទី ៣"]\n'
        "}\n\n"
        f"ចំណងជើងដើម៖ {item['title']}\n"
        f"សេចក្តីសង្ខេបដើម៖ {item.get('summary', '')}\n"
        f"ប្រភព៖ {item.get('source', '')}"
    )

    raw = _call_gemini_khmer(prompt)
    if not raw:
        return fallback

    parsed = _extract_json_obj(raw)
    if not parsed:
        print(f"[កំហុស JSON] ទម្រង់ចម្លើយ AI មិនមែន JSON៖ {raw[:200]}")
        return fallback

    ff_level = str(parsed.get("ff_impact_level", default_level)).strip().lower()
    if ff_level not in ("high", "medium", "low"):
        ff_level = default_level

    gold_bias = str(parsed.get("gold_bias", "mixed")).strip().lower()
    if gold_bias not in ("up", "down", "mixed"):
        gold_bias = "mixed"

    assets_raw = parsed.get("affected_assets")
    assets = (
        [str(x).strip() for x in assets_raw if str(x).strip()][:6]
        if isinstance(assets_raw, list) and assets_raw
        else fallback["affected_assets"]
    )

    points_raw = parsed.get("key_points_kh")
    points = (
        [str(x).strip() for x in points_raw if str(x).strip()][:4]
        if isinstance(points_raw, list) and points_raw
        else fallback["key_points_kh"]
    )

    return {
        "is_fallback": False,
        "title_kh": str(parsed.get("title_kh") or fallback["title_kh"]).strip(),
        "summary_kh": str(parsed.get("summary_kh") or fallback["summary_kh"]).strip(),
        "ff_impact_level": ff_level,
        "gold_bias": gold_bias,
        "gold_reason_kh": str(
            parsed.get("gold_reason_kh") or fallback["gold_reason_kh"]
        ).strip(),
        "usd_impact_kh": str(
            parsed.get("usd_impact_kh") or fallback["usd_impact_kh"]
        ).strip(),
        "rate_outlook_kh": str(
            parsed.get("rate_outlook_kh") or fallback["rate_outlook_kh"]
        ).strip(),
        "affected_assets": assets,
        "key_points_kh": points,
    }


def _impact_badge(level: str) -> str:
    if level == "high":
        return "🔴 ប៉ះពាល់ខ្លាំង (High)"
    if level == "medium":
        return "🟠 ប៉ះពាល់មធ្យម (Medium)"
    return "🟡 ប៉ះពាល់ទាប (Low)"


def _short_impact_badge(level: str) -> str:
    if level == "high":
        return "🔴 High"
    if level == "medium":
        return "🟠 Medium"
    return "🟡 Low"


def _short_bias_label(bias: str) -> str:
    if bias == "up":
        return "📈 មាសអាចឡើង"
    if bias == "down":
        return "📉 មាសអាចធ្លាក់"
    return "⚖️ ប្រែប្រួលទាំងសងខាង"


def build_single_news_message_html(item: dict, analysis: dict) -> str:
    level = analysis["ff_impact_level"]
    top_line = f"{_short_impact_badge(level)} | {_short_bias_label(analysis['gold_bias'])}"
    title_kh = html.escape(_short_text(analysis["title_kh"], 90))

    if analysis.get("is_fallback"):
        body_block = "• <i>ប្រព័ន្ធ AI កំពុងមមាញឹក — ចុចមើលព័ត៌មានលម្អិតលើ Website។</i>"
    else:
        main_point = (
            analysis["key_points_kh"][0]
            if analysis.get("key_points_kh")
            else analysis.get("summary_kh", "")
        )
        short_main = html.escape(_short_text(main_point, 125))
        short_rate = html.escape(_short_text(analysis.get("rate_outlook_kh", ""), 100))
        lines = []
        if short_main:
            lines.append(f"• {short_main}")
        if short_rate:
            lines.append(f"• 🏦 អត្រាការប្រាក់៖ {short_rate}")
        body_block = "\n".join(lines)

    time_str = html.escape(now_cambodia_str())
    source_name = html.escape(_clean_source_name(item.get("source") or ""))
    web_article_url = f"{WEBSITE_URL}?id={item['id']}"
    safe_web_url = html.escape(web_article_url, quote=True)

    return (
        f"<b>{html.escape(top_line)}</b>\n"
        f"<b>📰 {title_kh}</b>\n\n"
        f"{body_block}\n\n"
        f"🕒 {time_str} | {source_name}\n"
        f'🔗 <a href="{safe_web_url}">អានវិភាគពេញលើ Website</a>'
    )


def send_telegram_message(text_html: str) -> None:
    if DRY_RUN:
        print(re.sub(r"<[^>]+>", "", text_html))
        return
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("ខ្វះ TELEGRAM_BOT_TOKEN ឬ TELEGRAM_CHAT_ID")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for i in range(0, len(text_html), 3900):
        chunk = text_html[i : i + 3900]
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=20)
        if not resp.ok and resp.status_code == 400:
            plain = html.unescape(re.sub(r"<[^>]+>", "", chunk))
            resp = requests.post(
                url,
                json={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": plain,
                    "disable_web_page_preview": True,
                },
                timeout=20,
            )
        resp.raise_for_status()


def _format_event_time_ict(raw_date: str, raw_time: str = "") -> str:
    combined = (raw_date or "").strip()
    if combined:
        try:
            iso = combined.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(CAMBODIA_TZ).strftime("%d/%m/%Y • %H:%M ICT")
        except ValueError:
            pass
    return f"{combined} {raw_time}".strip() or "សប្តាហ៍នេះ"


def _normalize_impact(raw_impact: str) -> str:
    v = (raw_impact or "").strip().lower()
    if "high" in v or "red" in v:
        return "high"
    if "med" in v or "orange" in v:
        return "medium"
    return "low"


def fetch_ff_calendar_events(url: str) -> list[dict]:
    if not url or not is_safe_http_url(url):
        return []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/3.1)"}
    try:
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
    except Exception as err:
        print(f"[ចំណាំ Forex Factory] ទាញ Calendar មិនទាន់បាន៖ {err}")
        return []

    raw_events: list[dict] = []
    content_type = (resp.headers.get("content-type") or "").lower()
    body_text = resp.text.strip()

    if "json" in content_type or body_text.startswith("["):
        try:
            data = resp.json()
            if isinstance(data, list):
                for row in data:
                    if not isinstance(row, dict):
                        continue
                    country = str(row.get("country") or "").strip().upper()
                    if FF_COUNTRIES and "ALL" not in FF_COUNTRIES and country not in FF_COUNTRIES:
                        continue
                    impact = _normalize_impact(str(row.get("impact") or ""))
                    if impact == "low" and len(raw_events) >= MAX_CALENDAR_EVENTS:
                        continue
                    raw_events.append(
                        {
                            "title": str(row.get("title") or "").strip(),
                            "country": country,
                            "impact": impact,
                            "time_ict": _format_event_time_ict(str(row.get("date") or "")),
                            "forecast": str(row.get("forecast") or "-").strip() or "-",
                            "previous": str(row.get("previous") or "-").strip() or "-",
                            "actual": str(row.get("actual") or "-").strip() or "-",
                        }
                    )
        except ValueError:
            pass
    elif body_text.startswith("<"):
        try:
            root = ET.fromstring(resp.content)
            for ev in root.findall(".//event"):
                country = (ev.findtext("country") or "").strip().upper()
                if FF_COUNTRIES and "ALL" not in FF_COUNTRIES and country not in FF_COUNTRIES:
                    continue
                raw_events.append(
                    {
                        "title": (ev.findtext("title") or "").strip(),
                        "country": country,
                        "impact": _normalize_impact(ev.findtext("impact") or ""),
                        "time_ict": _format_event_time_ict(
                            ev.findtext("date") or "", ev.findtext("time") or ""
                        ),
                        "forecast": (ev.findtext("forecast") or "-").strip() or "-",
                        "previous": (ev.findtext("previous") or "-").strip() or "-",
                        "actual": (ev.findtext("actual") or "-").strip() or "-",
                    }
                )
        except ET.ParseError:
            pass

    priority = {"high": 0, "medium": 1, "low": 2}
    raw_events = [e for e in raw_events if e.get("title")]
    raw_events.sort(key=lambda e: priority.get(e["impact"], 3))
    return raw_events[:MAX_CALENDAR_EVENTS]


def explain_calendar_events_khmer(events: list[dict]) -> list[dict]:
    if not events:
        return []

    compact = [
        {
            "idx": i,
            "title": ev["title"],
            "country": ev["country"],
            "impact": ev["impact"],
            "forecast": ev["forecast"],
            "previous": ev["previous"],
        }
        for i, ev in enumerate(events)
    ]

    prompt = (
        "អ្នកជាអ្នកវិភាគ ForexFactory.com។ សូមបកប្រែ និងពន្យល់ព្រឹត្តិការណ៍សេដ្ឋកិច្ចខាងក្រោមជា **JSON Array សុទ្ធ** "
        "(គ្មានអត្ថបទក្រៅ JSON) ជា **ភាសាខ្មែរសុទ្ធ**៖\n"
        "[{"
        '"idx": 0, '
        '"title_kh": "ឈ្មោះព្រឹត្តិការណ៍ខ្មែរ", '
        '"what_it_measures_kh": "ពន្យល់ខ្លីៗថាវាស់អ្វី", '
        '"if_higher_kh": "បើ Actual ខ្ពស់ជាង Forecast → USD & មាសអាចទៅម៉េច", '
        '"if_lower_kh": "បើ Actual ទាបជាង Forecast → USD & មាសអាចទៅម៉េច", '
        '"rate_link_kh": "ពាក់ព័ន្ធអត្រាការប្រាក់ Fed យ៉ាងម៉េច"'
        "}]\n\n"
        f"ទិន្នន័យ៖ {json.dumps(compact, ensure_ascii=False)}"
    )

    raw = _call_gemini_khmer(prompt)
    parsed_list = _extract_json_list(raw or "")
    by_idx: dict[int, dict] = {}
    if parsed_list:
        for obj in parsed_list:
            if isinstance(obj, dict) and isinstance(obj.get("idx"), int):
                by_idx[obj["idx"]] = obj

    enriched: list[dict] = []
    for i, ev in enumerate(events):
        kh = by_idx.get(i, {})
        enriched.append(
            {
                **ev,
                "title_kh": str(kh.get("title_kh") or ev["title"]).strip(),
                "what_it_measures_kh": str(
                    kh.get("what_it_measures_kh")
                    or "ទិន្នន័យសេដ្ឋកិច្ចសំខាន់សម្រាប់តាមដានកម្លាំង USD និងទិសដៅមាស (XAU/USD)។"
                ).strip(),
                "if_higher_kh": str(
                    kh.get("if_higher_kh")
                    or "បើតួលេខខ្លាំងជាងព្យាករណ៍ → អាចជួយ USD ឡើង និងដាក់សម្ពាធឱ្យមាសធ្លាក់។"
                ).strip(),
                "if_lower_kh": str(
                    kh.get("if_lower_kh")
                    or "បើតួលេខខ្សោយជាងព្យាករណ៍ → អាចឱ្យ USD ចុះខ្សោយ និងជំរុញឱ្យមាសឡើង។"
                ).strip(),
                "rate_link_kh": str(
                    kh.get("rate_link_kh")
                    or "ជួយទីផ្សារវាយតម្លៃទិសដៅអត្រាការប្រាក់ Fed នៅពេលបន្ទាប់។"
                ).strip(),
            }
        )
    return enriched


def update_calendar_file() -> None:
    if not FF_CALENDAR_URL:
        if not CALENDAR_JSON_FILE.exists() and not DRY_RUN:
            CALENDAR_JSON_FILE.write_text("[]", encoding="utf-8")
        return

    events = fetch_ff_calendar_events(FF_CALENDAR_URL)
    if not events:
        return

    enriched = explain_calendar_events_khmer(events)
    if not DRY_RUN:
        CALENDAR_JSON_FILE.write_text(
            json.dumps(enriched, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    print(f"[Calendar] អាប់ដេតព្រឹត្តិការណ៍ Forex Factory បាន {len(enriched)} ធាតុ។")


def _can_post_now(state: dict) -> tuple[bool, int]:
    if MIN_INTERVAL_MINUTES <= 0:
        return True, 0
    last_ts = state.get("last_post_epoch")
    if not isinstance(last_ts, (int, float)):
        return True, 0
    elapsed_minutes = (time.time() - float(last_ts)) / 60.0
    if elapsed_minutes < MIN_INTERVAL_MINUTES:
        return False, max(1, int(round(MIN_INTERVAL_MINUTES - elapsed_minutes)))
    return True, 0


def main() -> None:
    update_calendar_file()

    if not RSS_FEEDS:
        print("សូមដាក់ RSS_FEEDS ជាមុនសិន។")
        return

    state = load_state()
    allowed, rem_min = _can_post_now(state)
    if not allowed and not DRY_RUN:
        print(f"[ផ្អាកបណ្តោះអាសន្ន] រង់ចាំប្រហែល {rem_min} នាទីទៀត។")
        return

    seen_list = load_seen()
    candidates = fetch_rss_news(RSS_FEEDS, set(seen_list), MAX_NEWS)
    if not candidates:
        print("អត់មានព័ត៌មានថ្មីត្រូវផុសទេ។")
        return

    big_items = [it for it in candidates if it.get("tier") == "big"]
    normal_items = [it for it in candidates if it.get("tier") != "big"]
    selected = (big_items + normal_items)[:MAX_PER_RUN]

    sent_items: list[dict] = []
    web_entries: list[dict] = []
    post_time_str = now_cambodia_str()

    for idx, item in enumerate(selected):
        analysis = translate_and_analyze_khmer(item)
        msg_html = build_single_news_message_html(item, analysis)
        send_telegram_message(msg_html)
        sent_items.append(item)

        ff_level = analysis["ff_impact_level"]
        web_entries.append(
            {
                "id": item["id"],
                "tier": "big" if ff_level == "high" else "normal",
                "ff_impact_level": ff_level,
                "badge": _impact_badge(ff_level),
                "topic": item.get("topic_label") or "ព័ត៌មានមាស & ដុល្លារ",
                "title_kh": analysis["title_kh"],
                "summary_kh": analysis["summary_kh"],
                "gold_bias": analysis["gold_bias"],
                "gold_reason_kh": analysis["gold_reason_kh"],
                "usd_impact_kh": analysis["usd_impact_kh"],
                "rate_outlook_kh": analysis["rate_outlook_kh"],
                "affected_assets": analysis["affected_assets"],
                "key_points_kh": analysis["key_points_kh"],
                "impact_note": analysis["gold_reason_kh"],
                "source": _clean_source_name(item.get("source") or ""),
                "link": item.get("link") or "",
                "time_ict": post_time_str,
            }
        )
        if idx < len(selected) - 1 and SEND_DELAY_SECONDS > 0 and not DRY_RUN:
            time.sleep(SEND_DELAY_SECONDS)

    if not DRY_RUN and sent_items:
        seen_list.extend(it["link"] for it in sent_items)
        save_seen(seen_list)
        save_website_news_feed(web_entries)
        state["last_post_epoch"] = time.time()
        state["last_post_ict"] = post_time_str
        save_state(state)

    print(f"[ជោគជ័យ] ផ្ញើបាន {len(sent_items)} ព័ត៌មាន។")


if __name__ == "__main__":
    main()
