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
    for c in os.getenv("FF_COUNTRIES", "ALL").split(",")
    if c.strip()
]
FF_IMPACTS = {
    x.strip().lower()
    for x in os.getenv("FF_IMPACTS", "high,medium,low").split(",")
    if x.strip()
}


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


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


# បិទ/បើកប្រភេទសារក្នុង Telegram
SEND_CALENDAR_TELEGRAM = _parse_bool_env("SEND_CALENDAR_TELEGRAM", True)
FORCE_SEND_CALENDAR = _parse_bool_env("FORCE_SEND_CALENDAR", False)
FF_SHOW_NUMBERS = _parse_bool_env("FF_SHOW_NUMBERS", False)
SEND_RSS_NEWS = _parse_bool_env("SEND_RSS_NEWS", False)

MAX_NEWS = _parse_int_env("MAX_NEWS", 6, min_val=1)
MAX_PER_RUN = _parse_int_env("MAX_PER_RUN", 2, min_val=1)
SEND_DELAY_SECONDS = _parse_float_env("SEND_DELAY_SECONDS", 4.0, min_val=0.0)
MIN_INTERVAL_MINUTES = _parse_int_env("MIN_INTERVAL_MINUTES", 60, min_val=0)
DRY_RUN = _parse_bool_env("DRY_RUN", True)

BASE_DIR = Path(__file__).resolve().parent
SEEN_FILE = BASE_DIR / "sent_news.json"
STATE_FILE = BASE_DIR / "bot_state.json"
NEWS_JSON_FILE = BASE_DIR / "news.json"
CALENDAR_JSON_FILE = BASE_DIR / "calendar.json"
CAMBODIA_TZ = timezone(timedelta(hours=7))

BIG_NEWS_KEYWORDS: list[tuple[str, str]] = [
    ("fed", "ធនាគារកណ្តាលអាមេរិក (Fed / FOMC)"),
    ("fomc", "ធនាគារកណ្តាលអាមេរិក (Fed / FOMC)"),
    ("powell", "ប្រធាន Fed ជេរ៉ូម ផៅវែល"),
    ("cpi", "អតិផរណា CPI"),
    ("pce", "អតិផរណា PCE"),
    ("ppi", "សន្ទស្សន៍ថ្លៃផលិតកម្ម PPI"),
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
    ("boj", "ធនាគារកណ្តាលជប៉ុន (BOJ)"),
    ("tariff", "គោលនយោបាយពន្ធគយ"),
    ("gdp", "កំណើនសេដ្ឋកិច្ច GDP"),
    ("pmi", "សន្ទស្សន៍ PMI"),
    ("war", "ជម្លោះភូមិសាស្ត្រនយោបាយ"),
]


def now_cambodia() -> datetime:
    return datetime.now(CAMBODIA_TZ)


def now_cambodia_str() -> str:
    return now_cambodia().strftime("%d/%m/%Y • %H:%M ICT")


def format_short_time_ict(dt: datetime | None) -> str:
    if dt is None:
        return "All Day"
    hour = dt.hour % 12 or 12
    ampm = "am" if dt.hour < 12 else "pm"
    return f"{hour}:{dt.minute:02d}{ampm}"


def is_safe_http_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith("https://") or u.startswith("http://")


def load_json_file(path: Path, default):
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if type(data) is type(default) else default
    except (json.JSONDecodeError, OSError):
        return default


def save_json_file(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def send_telegram_lines_html(lines: list[str], header: str = "", footer: str = "") -> None:
    if not lines:
        return

    chunks: list[str] = []
    current = header + "\n\n" if header else ""
    max_len = 3850 - (len(footer) + 2 if footer else 0)

    for line in lines:
        piece = line + "\n"
        if current and len(current) + len(piece) > max_len:
            chunks.append(current.rstrip())
            current = piece
        else:
            current += piece

    if current.strip():
        chunks.append(current.rstrip())

    if footer:
        chunks[-1] = chunks[-1] + "\n\n" + footer

    for chunk in chunks:
        if DRY_RUN:
            print(html.unescape(re.sub(r"<[^>]+>", "", chunk)))
            print("---")
            continue
        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            raise ValueError("ខ្វះ TELEGRAM_BOT_TOKEN ឬ TELEGRAM_CHAT_ID")

        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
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


def _normalize_impact(raw_impact: str) -> str:
    v = (raw_impact or "").strip().lower()
    if "high" in v or "red" in v:
        return "high"
    if "med" in v or "orange" in v:
        return "medium"
    if "holiday" in v or "non" in v:
        return "holiday"
    return "low"


def _impact_icon(level: str) -> str:
    if level == "high":
        return "🔴"
    if level == "medium":
        return "🟠"
    if level == "holiday":
        return "⚪"
    return "🟡"


def _parse_event_datetime_ict(raw_date: str, raw_time: str = "") -> datetime | None:
    d = (raw_date or "").strip()
    t = (raw_time or "").strip().lower()
    if not d:
        return None
    try:
        iso = d.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(CAMBODIA_TZ)
    except ValueError:
        pass

    if t and ("am" in t or "pm" in t):
        for fmt in ("%m-%d-%Y %I:%M%p", "%Y-%m-%d %I:%M%p"):
            try:
                dt = datetime.strptime(f"{d} {t.upper()}", fmt).replace(
                    tzinfo=timezone.utc
                )
                return dt.astimezone(CAMBODIA_TZ)
            except ValueError:
                continue
    return None


def fetch_ff_calendar_events(url: str) -> list[dict]:
    if not url or not is_safe_http_url(url):
        print("[ចំណាំ Forex Factory] មិនទាន់បានដាក់ FF_CALENDAR_URL ក្នុង GitHub Secrets ទេ។")
        return []

    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/4.0)"}
    try:
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
    except Exception as err:
        print(f"[ចំណាំ Forex Factory] ទាញ Calendar មិនទាន់បាន៖ {err}")
        return []

    body_text = resp.text.strip()
    if "request denied" in body_text.lower() or body_text.lower().startswith("<!doctype"):
        print("[ចំណាំ Forex Factory] ជាប់ Rate Limit បណ្តោះអាសន្ន — ចាំជុំ Run បន្ទាប់។")
        return []

    content_type = (resp.headers.get("content-type") or "").lower()
    events: list[dict] = []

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
                    if FF_IMPACTS and impact not in FF_IMPACTS:
                        continue
                    dt_ict = _parse_event_datetime_ict(str(row.get("date") or ""))
                    title = str(row.get("title") or "").strip()
                    if not title:
                        continue
                    events.append(
                        {
                            "title": title,
                            "country": country,
                            "impact": impact,
                            "dt_ict": dt_ict,
                            "date_key": dt_ict.strftime("%Y-%m-%d") if dt_ict else "",
                            "time_short": format_short_time_ict(dt_ict),
                            "time_ict": (
                                dt_ict.strftime("%d/%m/%Y • %H:%M ICT")
                                if dt_ict
                                else "សប្តាហ៍នេះ"
                            ),
                            "forecast": str(row.get("forecast") or "").strip(),
                            "previous": str(row.get("previous") or "").strip(),
                            "actual": str(row.get("actual") or "").strip(),
                        }
                    )
        except ValueError:
            print("[ចំណាំ Forex Factory] អាន JSON មិនបាន។")
            return []
    elif body_text.startswith("<"):
        try:
            root = ET.fromstring(resp.content)
            for ev in root.findall(".//event"):
                country = (ev.findtext("country") or "").strip().upper()
                if FF_COUNTRIES and "ALL" not in FF_COUNTRIES and country not in FF_COUNTRIES:
                    continue
                impact = _normalize_impact(ev.findtext("impact") or "")
                if FF_IMPACTS and impact not in FF_IMPACTS:
                    continue
                dt_ict = _parse_event_datetime_ict(
                    ev.findtext("date") or "", ev.findtext("time") or ""
                )
                title = (ev.findtext("title") or "").strip()
                if not title:
                    continue
                events.append(
                    {
                        "title": title,
                        "country": country,
                        "impact": impact,
                        "dt_ict": dt_ict,
                        "date_key": dt_ict.strftime("%Y-%m-%d") if dt_ict else "",
                        "time_short": format_short_time_ict(dt_ict),
                        "time_ict": (
                            dt_ict.strftime("%d/%m/%Y • %H:%M ICT")
                            if dt_ict
                            else "សប្តាហ៍នេះ"
                        ),
                        "forecast": (ev.findtext("forecast") or "").strip(),
                        "previous": (ev.findtext("previous") or "").strip(),
                        "actual": (ev.findtext("actual") or "").strip(),
                    }
                )
        except ET.ParseError:
            print("[ចំណាំ Forex Factory] អាន XML មិនបាន។")
            return []

    max_dt = datetime.max.replace(tzinfo=CAMBODIA_TZ)
    events.sort(key=lambda e: e["dt_ict"] or max_dt)
    return events


def save_calendar_for_website(events: list[dict]) -> None:
    if not events:
        if not CALENDAR_JSON_FILE.exists() and not DRY_RUN:
            save_json_file(CALENDAR_JSON_FILE, [])
        return

    web_rows = []
    for ev in events:
        web_rows.append(
            {
                "title": ev["title"],
                "title_kh": ev["title"],
                "country": ev["country"],
                "impact": ev["impact"] if ev["impact"] in ("high", "medium", "low") else "low",
                "time_ict": ev["time_ict"],
                "forecast": ev["forecast"] or "-",
                "previous": ev["previous"] or "-",
                "actual": ev["actual"] or "-",
                "what_it_measures_kh": "ទិន្នន័យសេដ្ឋកិច្ចពី Forex Factory។",
                "if_higher_kh": "ជាទូទៅបើតួលេខខ្លាំងជាងព្យាករណ៍ → អាចជួយរូបិយប័ណ្ណនោះឡើង។",
                "if_lower_kh": "ជាទូទៅបើតួលេខខ្សោយជាងព្យាករណ៍ → អាចឱ្យរូបិយប័ណ្ណនោះចុះខ្សោយ។",
                "rate_link_kh": "តាមដានផលប៉ះពាល់លើ USD និងមាស (XAU/USD)។",
            }
        )

    if not DRY_RUN:
        save_json_file(CALENDAR_JSON_FILE, web_rows)


def send_daily_calendar_telegram(events: list[dict], state: dict) -> None:
    if not SEND_CALENDAR_TELEGRAM or not events:
        return

    today_dt = now_cambodia()
    today_key = today_dt.strftime("%Y-%m-%d")
    today_label = today_dt.strftime("%d/%m/%Y")

    if not FORCE_SEND_CALENDAR and not DRY_RUN:
        if state.get("last_calendar_post_date") == today_key:
            print(f"[Calendar] បានផ្ញើប្រតិទិនថ្ងៃ {today_label} រួចហើយ — មិនផ្ញើជាន់គ្នាទេ។")
            return

    today_events = [e for e in events if e.get("date_key") == today_key]
    if not today_events:
        print(f"[Calendar] គ្មានព្រឹត្តិការណ៍ត្រូវនឹងថ្ងៃ {today_label} ទេ។")
        return

    lines: list[str] = []
    for ev in today_events:
        t_pad = ev["time_short"].ljust(7)
        cur = html.escape(ev["country"])
        icon = _impact_icon(ev["impact"])
        title = html.escape(ev["title"])
        extra = ""
        if FF_SHOW_NUMBERS and (ev["forecast"] or ev["previous"]):
            parts = []
            if ev["forecast"]:
                parts.append(f"F:{html.escape(ev['forecast'])}")
            if ev["previous"]:
                parts.append(f"P:{html.escape(ev['previous'])}")
            extra = f" <i>({' | '.join(parts)})</i>"
        lines.append(f"<code>{t_pad}</code> • <b>{cur}</b> • {icon} {title}{extra}")

    header = f"<b>📅 Forex Factory • {today_label} (ម៉ោងកម្ពុជា)</b>"
    safe_web = html.escape(WEBSITE_URL, quote=True)
    footer = f'🔗 <a href="{safe_web}">មើលលើ Website</a>'

    send_telegram_lines_html(lines, header=header, footer=footer)
    print(f"[ជោគជ័យ Calendar] ផ្ញើបាន {len(today_events)} ព្រឹត្តិការណ៍សម្រាប់ថ្ងៃ {today_label}។")

    if not DRY_RUN:
        state["last_calendar_post_date"] = today_key
        state["last_calendar_post_ict"] = now_cambodia_str()
        save_json_file(STATE_FILE, state)


def _clean_html_text(raw: str, max_len: int = 300) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[: max_len - 3].rstrip() + "..." if len(text) > max_len else text


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _classify_rss(title: str, summary: str) -> str:
    hay = f"{title} {summary}".lower()
    for kw, _ in BIG_NEWS_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", hay):
            return "high"
    return "medium"


def process_optional_rss_news(state: dict) -> None:
    if not SEND_RSS_NEWS or not RSS_FEEDS:
        return

    if MIN_INTERVAL_MINUTES > 0 and not DRY_RUN:
        last_ts = state.get("last_post_epoch")
        if isinstance(last_ts, (int, float)):
            elapsed = (time.time() - float(last_ts)) / 60.0
            if elapsed < MIN_INTERVAL_MINUTES:
                return

    seen_list = load_json_file(SEEN_FILE, [])
    seen_set = set(seen_list)
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/4.0)"}
    items: list[dict] = []

    for url in RSS_FEEDS:
        if "example.com" in url:
            continue
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as err:
            print(f"[កំហុស RSS] {url}: {err}")
            continue

        for entry in root.findall(".//item"):
            link = (entry.findtext("link") or "").strip()
            title = _clean_html_text(entry.findtext("title") or "", max_len=140)
            summary = _clean_html_text(entry.findtext("description") or "", max_len=240)
            if not link or not title or link in seen_set or not is_safe_http_url(link):
                continue
            items.append(
                {
                    "id": hashlib.md5(link.encode("utf-8")).hexdigest()[:10],
                    "title": title,
                    "summary": summary,
                    "link": link,
                    "impact": _classify_rss(title, summary),
                    "source": urlparse(url).netloc or "RSS",
                }
            )
            if len(items) >= MAX_NEWS:
                break
        if len(items) >= MAX_NEWS:
            break

    selected = items[:MAX_PER_RUN]
    if not selected:
        return

    now_str = now_cambodia_str()
    lines = [
        f"{_impact_icon(it['impact'])} <a href=\"{html.escape(it['link'], quote=True)}\">{html.escape(it['title'])}</a>"
        for it in selected
    ]
    send_telegram_lines_html(lines, header=f"<b>📰 ព័ត៌មានថ្មី • {html.escape(now_str)}</b>")

    if not DRY_RUN:
        seen_list.extend(it["link"] for it in selected)
        save_json_file(SEEN_FILE, seen_list[-250:])
        state["last_post_epoch"] = time.time()
        state["last_post_ict"] = now_str
        save_json_file(STATE_FILE, state)


def main() -> None:
    state = load_json_file(STATE_FILE, {})
    events = fetch_ff_calendar_events(FF_CALENDAR_URL)
    save_calendar_for_website(events)
    send_daily_calendar_telegram(events, state)
    process_optional_rss_news(state)


if __name__ == "__main__":
    main()
