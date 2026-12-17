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

_max_news_raw = os.getenv("MAX_NEWS", "").strip()
try:
    MAX_NEWS = max(1, int(_max_news_raw)) if _max_news_raw else 5
except ValueError:
    MAX_NEWS = 5

DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() in ("1", "true", "yes")

SEEN_FILE = Path(__file__).with_name("sent_news.json")
CAMBODIA_TZ = timezone(timedelta(hours=7))


def now_cambodia_str() -> str:
    return datetime.now(CAMBODIA_TZ).strftime("%d/%m/%Y | %H:%M (ICT)")


def clean_html(raw: str, max_len: int = 280) -> str:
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
    # Keep only the latest 200 links so sent_news.json stays small
    trimmed = links[-200:]
    SEEN_FILE.write_text(
        json.dumps(trimmed, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _parse_feed_items(root: ET.Element, source_fallback: str) -> list[dict]:
    parsed: list[dict] = []
    root_tag = _strip_ns(root.tag).lower()

    if root_tag == "feed":
        # Atom feed support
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
                    title = clean_html(child.text or "", max_len=200)
                elif cname in ("summary", "content") and not summary:
                    summary = clean_html(child.text or "", max_len=280)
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

    # Standard RSS feed
    source_name = (root.findtext("./channel/title") or "").strip() or source_fallback
    for item in root.findall(".//item"):
        link = (item.findtext("link") or "").strip()
        title = clean_html(item.findtext("title") or "", max_len=200)
        summary = clean_html(item.findtext("description") or "", max_len=280)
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


def fetch_rss_news(urls: list[str], seen: set[str], max_items: int) -> list[dict]:
    results = []
    local_seen = set()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/1.0)"}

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

            local_seen.add(link)
            results.append(entry)
            if len(results) >= max_items:
                return results

    return results


def _extract_interaction_text(data: dict) -> str:
    if not isinstance(data, dict):
        return ""

    # Standard Interactions API: {"outputs": [{"type": "text", "text": "..."}]}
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

    # Fallback: direct output_text field
    output_text = data.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    # Fallback: legacy generateContent shape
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


def summarize_with_gemini(items: list[dict]) -> str | None:
    if (
        not GEMINI_API_KEY
        or not GEMINI_MODEL
        or "YOUR_CURRENT_GEMINI_MODEL_ID" in GEMINI_MODEL
        or "ដាក់_" in GEMINI_API_KEY
    ):
        return None

    articles_text = "\n\n".join(
        f"{i + 1}. [{item['source']}] {item['title']}\n   {item['summary']}"
        for i, item in enumerate(items)
    )

    prompt = (
        "សូមបកប្រែ និងសង្ខេបចំណុចសំខាន់ៗនៃព័ត៌មានមាស និងដុល្លារខាងក្រោម "
        "ទៅជាភាសាខ្មែរងាយយល់ ខ្លីខ្លឹម សម្រាប់ផុសលើ Telegram។\n"
        "ច្បាប់ដាច់ខាត៖\n"
        "- ប្រើតែព័ត៌មាន និងតួលេខដែលមានក្នុងអត្ថបទខាងក្រោមប៉ុណ្ណោះ "
        "ហាមទាយ ឬបន្ថែមតម្លៃមាស/ភាគរយខ្លួនឯង។\n"
        "- សរសេរជាចំណុចខ្លីៗ (•) ១ ព័ត៌មាន = ១ ឬ ២ បន្ទាត់។\n"
        "- កុំសរសេរចំណងជើងបើកក្បាល ឬ Disclaimer (ព្រោះប្រព័ន្ធបន្ថែមខ្លួនឯង)។\n\n"
        f"ព័ត៌មាន៖\n{articles_text}"
    )

    # Matches Google AI Studio cURL quickstart (/v1beta/interactions)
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
            safe_body = resp.text.replace(GEMINI_API_KEY, "***")[:300]
            print(
                f"[កំហុស AI] HTTP {resp.status_code} ({elapsed:.1f}s) "
                f"ប្រើចំណងជើងដើមជំនួស៖ {safe_body}"
            )
            return None

        data = resp.json()
        text = _extract_interaction_text(data)
        if not text:
            keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
            out_types = []
            if isinstance(data, dict) and isinstance(data.get("outputs"), list):
                out_types = [
                    o.get("type") for o in data["outputs"] if isinstance(o, dict)
                ]
            print(
                f"[កំហុស AI] អត់ឃើញអត្ថបទក្នុងចម្លើយ ({elapsed:.1f}s, "
                f"keys={keys}, output_types={out_types})"
            )
            return None
        print(f"[AI] បកប្រែ និងសង្ខេបខ្មែរជោគជ័យ ({elapsed:.1f}s)!")
        return text
    except Exception as err:
        elapsed = time.monotonic() - start_t
        safe_err = str(err).replace(GEMINI_API_KEY, "***")
        print(
            f"[កំហុស AI] បកប្រែមិនបាន ({elapsed:.1f}s, {type(err).__name__}) "
            f"ប្រើចំណងជើងដើមជំនួស៖ {safe_err}"
        )
        return None


def build_message(items: list[dict], summary_kh: str | None) -> str:
    sources = sorted({item["source"] for item in items})
    header = (
        "📊 អាប់ដេតព័ត៌មានមាស & ដុល្លារ (XAU/USD & USD)\n"
        f"📅 {now_cambodia_str()}\n"
    )

    if summary_kh:
        body = f"\n📝 សង្ខេបព័ត៌មានថ្មីៗ៖\n{summary_kh}\n"
    else:
        lines = [f"• {item['title']} ({item['source']})" for item in items]
        body = "\n📰 ចំណងជើងព័ត៌មានថ្មីៗ៖\n" + "\n".join(lines) + "\n"

    links_block = "\n🔗 អានបន្ថែម៖\n" + "\n".join(
        f"- {item['source']}: {item['link']}" for item in items
    )

    footer = (
        f"\n\n📌 ប្រភព៖ {', '.join(sources)}\n"
        "⚠️ ព័ត៌មាននេះសម្រាប់តាមដានទីផ្សារប៉ុណ្ណោះ មិនមែនជាការណែនាំវិនិយោគទេ។"
    )
    return header + body + links_block + footer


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

    # Split messages over 4000 chars (Telegram hard limit is 4096)
    for i in range(0, len(text), 4000):
        chunk = text[i : i + 4000]
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=20)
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

    print("[ជោគជ័យ] បានផ្ញើព័ត៌មានទៅ Telegram រួចរាល់!")


def main() -> None:
    if not RSS_FEEDS:
        print("សូមដាក់ RSS_FEEDS នៅក្នុងឯកសារ .env ឬ GitHub Secrets ជាមុនសិន។")
        return

    seen_list = load_seen()
    items = fetch_rss_news(RSS_FEEDS, set(seen_list), MAX_NEWS)

    if not items:
        print("អត់មានព័ត៌មានថ្មីត្រូវផុសទេ។")
        return

    summary_kh = summarize_with_gemini(items)
    message = build_message(items, summary_kh)
    send_telegram_message(message)

    # Only save links after a real send
    if not DRY_RUN:
        seen_list.extend(item["link"] for item in items)
        save_seen(seen_list)


if __name__ == "__main__":
    main()
