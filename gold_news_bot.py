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

# Prevent Windows Terminal encoding errors when printing Khmer text
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
RSS_FEEDS = [u.strip() for u in os.getenv("RSS_FEEDS", "").split(",") if u.strip()]
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip()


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


# Keep per-run volume moderate so channels are not spammed
MAX_NEWS = _parse_int_env("MAX_NEWS", 6, min_val=1)
MAX_PER_RUN = _parse_int_env("MAX_PER_RUN", 2, min_val=1)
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


def save_website_news_feed(
    published_entries: list[dict],
    max_stored: int = 40,
) -> None:
    """Persist published Khmer news items into news.json for the static site."""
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

    merged = list(by_link.values())[:max_stored]
    NEWS_JSON_FILE.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
CAMBODIA_TZ = timezone(timedelta(hours=7))

BIG_NEWS_KEYWORDS: list[tuple[str, str]] = [
    ("fed", "ធនាគារកណ្តាលអាមេរិក (Fed / FOMC)"),
    ("fomc", "ធនាគារកណ្តាលអាមេរិក (Fed / FOMC)"),
    ("jerome powell", "ប្រធាន Fed ជេរ៉ូម ផៅវែល"),
    ("powell", "ប្រធាន Fed ជេរ៉ូម ផៅវែល"),
    ("cpi", "អតិផរណា CPI"),
    ("inflation", "ទិន្នន័យអតិផរណា"),
    ("non-farm", "ទិន្នន័យការងារ NFP"),
    ("nonfarm", "ទិន្នន័យការងារ NFP"),
    ("nfp", "ទិន្នន័យការងារ NFP"),
    ("payroll", "តួលេខការងារអាមេរិក"),
    ("unemployment", "អត្រាអត់ការងារធ្វើ"),
    ("interest rate", "គោលនយោបាយអត្រាការប្រាក់"),
    ("rate cut", "ការកាត់បន្ថយអត្រាការប្រាក់"),
    ("rate hike", "ការដំឡើងអត្រាការប្រាក់"),
    ("ecb", "ធនាគារកណ្តាលអឺរ៉ុប (ECB)"),
    ("boe", "ធនាគារកណ្តាលអង់គ្លេស (BOE)"),
    ("central bank", "សេចក្តីសម្រេចធនាគារកណ្តាល"),
    ("geopolitical", "ភាពតានតឹងភូមិសាស្ត្រនយោបាយ"),
    ("tariff", "គោលនយោបាយពន្ធគយ"),
    ("recession", "ហានិភ័យវិបត្តិសេដ្ឋកិច្ច"),
    ("gdp", "កំណើនសេដ្ឋកិច្ច GDP"),
    ("treasury", "សញ្ញាប័ណ្ណ និងទិន្នផល Treasury"),
    ("yield", "ទិន្នផលសញ្ញាប័ណ្ណ"),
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


def clean_html(raw: str, max_len: int = 320) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3].rstrip() + "..."
    return text


def load_seen() -> list[str]:
    if not SEEN_FILE.exists():
        return []
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_seen(links: list[str]) -> None:
    trimmed = links[-200:]
    SEEN_FILE.write_text(
        json.dumps(trimmed, ensure_ascii=False, indent=2),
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
                    title = clean_html(child.text or "", max_len=220)
                elif cname in ("summary", "content") and not summary:
                    summary = clean_html(child.text or "", max_len=320)
                elif cname == "link":
                    href = (child.attrib.get("href") or "").strip()
                    rel = (child.attrib.get("rel") or "alternate").strip()
                    if href and (not link or rel == "alternate"):
                        link = href
                elif cname in ("published", "updated") and not pub_date:
                    pub_date = (child.text or "").strip()
            if link and title:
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

    source_name = (root.findtext("./channel/title") or "").strip() or source_fallback
    for item in root.findall(".//item"):
        link = (item.findtext("link") or "").strip()
        title = clean_html(item.findtext("title") or "", max_len=220)
        summary = clean_html(item.findtext("description") or "", max_len=320)
        pub_date = (item.findtext("pubDate") or "").strip()
        if link and title:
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
    """Return ('big', label_kh) for major macro/market movers, or ('normal', label_kh)."""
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
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/2.0)"}

    for url in urls:
        if "example.com" in url:
            print(f"[រំលង] សូមដាក់ RSS URL ពិតជំនួសឱ្យ៖ {url}")
            continue

        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as err:
            print(f"[កំហុស RSS] ទាញមិនបានពី {url}: {err}")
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
            out_type = out.get("type")
            text = out.get("text")
            if isinstance(text, str) and text.strip() and out_type in (None, "text"):
                parts.append(text.strip())
            elif isinstance(out.get("content"), list):
                for block in out["content"]:
                    if (
                        isinstance(block, dict)
                        and block.get("type") in (None, "text")
                        and isinstance(block.get("text"), str)
                        and block["text"].strip()
                    ):
                        parts.append(block["text"].strip())
        if parts:
            return "\n".join(parts)

    output_text = data.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    candidates = data.get("candidates")
    if isinstance(candidates, list) and candidates:
        cand_parts = candidates[0].get("content", {}).get("parts", [])
        if isinstance(cand_parts, list):
            texts = [
                p["text"].strip()
                for p in cand_parts
                if isinstance(p, dict)
                and isinstance(p.get("text"), str)
                and p["text"].strip()
            ]
            if texts:
                return "\n".join(texts)

    return ""


def _call_gemini_khmer(prompt: str) -> str | None:
    if (
        not GEMINI_API_KEY
        or not GEMINI_MODEL
        or "YOUR_CURRENT_GEMINI_MODEL_ID" in GEMINI_MODEL
        or "ដាក់_" in GEMINI_API_KEY
    ):
        return None

    endpoint = "https://generativelanguage.googleapis.com/v1beta/interactions"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY,
    }
    payload = {
        "model": GEMINI_MODEL,
        "input": prompt,
    }

    start_t = time.monotonic()
    try:
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=120)
        elapsed = time.monotonic() - start_t
        if not resp.ok:
            safe_body = resp.text.replace(GEMINI_API_KEY, "***")[:280]
            print(
                f"[កំហុស AI] HTTP {resp.status_code} ({elapsed:.1f}s) "
                f"បង្ហាញអត្ថបទដើមជាភាសាខ្មែរជំនួស៖ {safe_body}"
            )
            return None

        data = resp.json()
        text = _extract_interaction_text(data)
        if not text:
            keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
            print(f"[កំហុស AI] អត់ឃើញអត្ថបទក្នុងចម្លើយ ({elapsed:.1f}s, keys={keys})")
            return None

        print(f"[AI] បកប្រែ និងសង្ខេបខ្មែរជោគជ័យ ({elapsed:.1f}s)!")
        return text.strip()
    except Exception as err:
        elapsed = time.monotonic() - start_t
        safe_err = str(err).replace(GEMINI_API_KEY, "***")
        print(
            f"[កំហុស AI] បកប្រែមិនបាន ({elapsed:.1f}s, {type(err).__name__})៖ {safe_err}"
        )
        return None


def translate_single_item_khmer(item: dict) -> str:
    """Translate one news item into pure Khmer (no English sentences)."""
    tier_text = (
        "ព័ត៌មានធំ / សំខាន់ (មានផលប៉ះពាល់ទីផ្សារ)"
        if item.get("tier") == "big"
        else "ព័ត៌មានទូទៅ / តូច"
    )
    prompt = (
        "សូមបកប្រែ និងសង្ខេបព័ត៌មានខាងក្រោមទៅជា **ភាសាខ្មែរសុទ្ធ** "
        "ងាយយល់ ខ្លីខ្លឹម សម្រាប់ផុសលើ Telegram។\n"
        "ច្បាប់ដាច់ខាត៖\n"
        "- សរសេរជា **ភាសាខ្មែរទាំងអស់** ហាមទុកប្រយោគអង់គ្លេស (លើកលែងតែឈ្មោះស្ថាប័ន/រូបិយប័ណ្ណ/សន្ទស្សន៍ខ្លីៗ "
        "ដូចជា Fed, CPI, NFP, USD, XAU ប្រសិនបើចាំបាច់)។\n"
        "- ប្រើតែព័ត៌មាន និងតួលេខដែលមានក្នុងអត្ថបទខាងក្រោមប៉ុណ្ណោះ ហាមទាយ ឬបន្ថែមតួលេខខ្លួនឯង។\n"
        "- សរសេរខ្លីៗប្រវែង ២ ទៅ ៣ បន្ទាត់ឱ្យច្បាស់លាស់។\n"
        "- កុំដាក់ក្បាលព័ត៌មាន ម៉ោង ប្រភព ឬ Link (ប្រព័ន្ធបន្ថែមខ្លួនឯង)។\n\n"
        f"កម្រិត៖ {tier_text}\n"
        f"ចំណងជើង៖ {item['title']}\n"
        f"សេចក្តីសង្ខេប៖ {item.get('summary', '')}"
    )
    kh_text = _call_gemini_khmer(prompt)
    if kh_text:
        return kh_text

    return (
        f"ព័ត៌មានថ្មីទាក់ទងនឹង៖ {item['title']} "
        "(ប្រព័ន្ធបកប្រែស្វ័យប្រវត្តិកំពុងរង់ចាំការឆ្លើយតប ឬអាចចុចអានព័ត៌មានពេញលេញតាមតំណខាងក្រោម)។"
    )


def build_single_news_message(item: dict, kh_body: str) -> str:
    is_big = item.get("tier") == "big"
    badge = "🔴 ព័ត៌មានធំ • សំខាន់ខ្លាំង" if is_big else "🟡 ព័ត៌មានតូច • ទូទៅ"
    topic_label = item.get("topic_label") or (
        "ព័ត៌មានធំប្រចាំថ្ងៃ" if is_big else "ព័ត៌មានមាស & ដុល្លារ"
    )
    time_str = now_cambodia_str()
    source_name = item.get("source") or "ប្រភពព័ត៌មាន"
    link = (item.get("link") or "").strip()
    link_line = f"🔗 [អានបន្ថែម]({link})" if link else ""

    return (
        f"{badge}\n"
        f"📌 ប្រធានបទ៖ {topic_label}\n\n"
        f"{kh_body}\n\n"
        f"🕒 {time_str}\n"
        f"📰 ប្រភព៖ {source_name}\n"
        f"{link_line}"
    ).strip()


def build_big_news_brief_message(big_items: list[dict]) -> str | None:
    """Optional brief summary of major items found in this run, in pure Khmer."""
    if not big_items:
        return None

    raw_list = "\n".join(
        f"- [{it.get('topic_label', 'ព័ត៌មានធំ')}] {it['title']} ({it.get('summary', '')})"
        for it in big_items
    )
    prompt = (
        "ខាងក្រោមនេះជាបញ្ជីព័ត៌មានធំ/សំខាន់ដែលទាញបាន។ "
        "សូមសរសេរសេចក្តីសង្ខេបខ្លីៗ ២ ទៅ ៣ ចំណុចជា **ភាសាខ្មែរសុទ្ធ** "
        "អំពីចំណុចធំៗទាំងនេះសម្រាប់អ្នកតាមដានទីផ្សារមាស និងដុល្លារ។\n"
        "ច្បាប់ដាច់ខាត៖ ប្រើតែព័ត៌មានក្នុងបញ្ជីខាងក្រោម ហាមបន្ថែមតួលេខខ្លួនឯង "
        "និងកុំទុកប្រយោគអង់គ្លេសវែងៗ។\n\n"
        f"{raw_list}"
    )
    summary = _call_gemini_khmer(prompt)
    if not summary:
        summary = "\n".join(f"• {it['title']}" for it in big_items)

    return (
        "🚨 សេចក្តីជូនដំណឹងព័ត៌មានធំប្រចាំថ្ងៃ\n"
        f"🕒 {now_cambodia_str()}\n\n"
        f"{summary}"
    )


def _describe_chat_id(chat_id: str) -> str:
    if chat_id.startswith("@"):
        return "public @username"
    if chat_id.startswith("-100"):
        return "private channel/supergroup (-100...)"
    if chat_id.startswith("-"):
        return "group (-...)"
    if chat_id.isdigit():
        return "numeric ID (គ្មាន -100)"
    if "t.me/" in chat_id.lower():
        return "URL t.me/... (ខុសទម្រង់ — ត្រូវប្រើ @username ឬ -100...)"
    return "ទម្រង់មិនប្រក្រតី"


def send_telegram_message(text: str) -> None:
    if DRY_RUN:
        print("\n===== [DRY RUN] សារដែលនឹងផ្ញើទៅ Telegram =====")
        print(text)
        print("==============================================\n")
        return

    if not TELEGRAM_BOT_TOKEN or "ដាក់_" in TELEGRAM_BOT_TOKEN:
        raise ValueError("សូមដាក់ TELEGRAM_BOT_TOKEN នៅក្នុងឯកសារ .env ឬ GitHub Secrets")
    if not TELEGRAM_CHAT_ID or "ដាក់_" in TELEGRAM_CHAT_ID:
        raise ValueError("សូមដាក់ TELEGRAM_CHAT_ID នៅក្នុងឯកសារ .env ឬ GitHub Secrets")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"

    for i in range(0, len(text), 4000):
        chunk = text[i : i + 4000]
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=20)
        if not resp.ok and resp.status_code == 400:
            # Retry plain text if Markdown entity parsing fails on special characters
            plain_chunk = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1: \2", chunk)
            plain_payload = {
                "chat_id": TELEGRAM_CHAT_ID,
                "text": plain_chunk,
                "disable_web_page_preview": True,
            }
            resp = requests.post(url, json=plain_payload, timeout=20)
        if not resp.ok:
            safe_body = resp.text.replace(TELEGRAM_BOT_TOKEN, "***")[:400]
            print(
                f"[កំហុស Telegram] HTTP {resp.status_code} "
                f"(chat_id format: {_describe_chat_id(TELEGRAM_CHAT_ID)}): "
                f"{safe_body}"
            )
        resp.raise_for_status()
        if not resp.json().get("ok"):
            safe_body = resp.text.replace(TELEGRAM_BOT_TOKEN, "***")[:400]
            raise RuntimeError(f"Telegram API error: {safe_body}")


def _can_post_now(state: dict) -> tuple[bool, int]:
    if MIN_INTERVAL_MINUTES <= 0:
        return True, 0
    last_ts = state.get("last_post_epoch")
    if not isinstance(last_ts, (int, float)):
        return True, 0
    elapsed_minutes = (time.time() - float(last_ts)) / 60.0
    if elapsed_minutes < MIN_INTERVAL_MINUTES:
        remaining = int(round(MIN_INTERVAL_MINUTES - elapsed_minutes))
        return False, max(1, remaining)
    return True, 0


def main() -> None:
    if not RSS_FEEDS:
        print("សូមដាក់ RSS_FEEDS នៅក្នុងឯកសារ .env ឬ GitHub Secrets ជាមុនសិន។")
        return

    state = load_state()
    allowed, rem_min = _can_post_now(state)
    if not allowed and not DRY_RUN:
        print(
            f"[ផ្អាកបណ្តោះអាសន្ន] ទើបផុសរួចថ្មីៗ — សូមរង់ចាំប្រហែល {rem_min} នាទីទៀត "
            f"(កំណត់ MIN_INTERVAL_MINUTES={MIN_INTERVAL_MINUTES} នាទី)។"
        )
        return

    seen_list = load_seen()
    candidates = fetch_rss_news(RSS_FEEDS, set(seen_list), MAX_NEWS)

    if not candidates:
        print("អត់មានព័ត៌មានថ្មីត្រូវផុសទេ។")
        return

    big_items = [it for it in candidates if it.get("tier") == "big"]
    normal_items = [it for it in candidates if it.get("tier") != "big"]
    ordered = big_items + normal_items
    selected = ordered[:MAX_PER_RUN]

    print(
        f"[ព័ត៌មាន] រកឃើញថ្មី {len(candidates)} (ធំ {len(big_items)} / តូច {len(normal_items)}) "
        f"→ ជ្រើសផុស {len(selected)} ព័ត៌មានក្នុងលើកនេះ។"
    )

    if big_items:
        brief_msg = build_big_news_brief_message(big_items[:3])
        if brief_msg:
            send_telegram_message(brief_msg)
            if SEND_DELAY_SECONDS > 0 and not DRY_RUN:
                time.sleep(SEND_DELAY_SECONDS)

    sent_items: list[dict] = []
    web_entries: list[dict] = []
    post_time_str = now_cambodia_str()
    for idx, item in enumerate(selected):
        kh_body = translate_single_item_khmer(item)
        msg = build_single_news_message(item, kh_body)
        send_telegram_message(msg)
        sent_items.append(item)
        web_entries.append(
            {
                "id": f"{int(time.time())}_{idx}",
                "tier": item.get("tier", "normal"),
                "badge": (
                    "🔴 ព័ត៌មានធំ • សំខាន់ខ្លាំង"
                    if item.get("tier") == "big"
                    else "🟡 ព័ត៌មានតូច • ទូទៅ"
                ),
                "topic": item.get("topic_label") or "ព័ត៌មានមាស & ដុល្លារ",
                "summary_kh": kh_body,
                "source": item.get("source") or "ប្រភពព័ត៌មាន",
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
        state["last_big_count"] = len(big_items)
        save_state(state)

    print(f"[ជោគជ័យ] បានផ្ញើព័ត៌មាន {len(sent_items)} ទៅ Telegram រួចរាល់!")


if __name__ == "__main__":
    main()
