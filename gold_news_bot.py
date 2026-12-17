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

DEFAULT_FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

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

_raw_ff_url = os.getenv("FF_CALENDAR_URL", "").strip()
FF_CALENDAR_URL = (
    _raw_ff_url
    if _raw_ff_url.startswith(("http://", "https://")) and "example.com" not in _raw_ff_url
    else DEFAULT_FF_URL
)

FF_COUNTRIES = [
    c.strip().upper()
    for c in os.getenv("FF_COUNTRIES", "ALL").split(",")
    if c.strip()
]
FF_IMPACTS = {
    x.strip().lower()
    for x in os.getenv("FF_IMPACTS", "high,medium,low,holiday").split(",")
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


SEND_CALENDAR_TELEGRAM = _parse_bool_env("SEND_CALENDAR_TELEGRAM", True)
FORCE_SEND_CALENDAR = _parse_bool_env("FORCE_SEND_CALENDAR", False)
SEND_AFTER_HOUR_ICT = _parse_int_env("SEND_AFTER_HOUR_ICT", 0, min_val=0)
FF_SHOW_NUMBERS = _parse_bool_env("FF_SHOW_NUMBERS", True)
SEND_RSS_NEWS = _parse_bool_env("SEND_RSS_NEWS", False)
MAX_AI_EVENTS_PER_RUN = _parse_int_env("MAX_AI_EVENTS_PER_RUN", 16, min_val=0)

MAX_NEWS = _parse_int_env("MAX_NEWS", 6, min_val=1)
MAX_PER_RUN = _parse_int_env("MAX_PER_RUN", 2, min_val=1)
MIN_INTERVAL_MINUTES = _parse_int_env("MIN_INTERVAL_MINUTES", 60, min_val=0)
DRY_RUN = _parse_bool_env("DRY_RUN", False)

BASE_DIR = Path(__file__).resolve().parent
SEEN_FILE = BASE_DIR / "sent_news.json"
STATE_FILE = BASE_DIR / "bot_state.json"
CALENDAR_JSON_FILE = BASE_DIR / "calendar.json"
CAMBODIA_TZ = timezone(timedelta(hours=7))

BIG_NEWS_KEYWORDS: list[tuple[str, str]] = [
    ("fed", "Fed / FOMC"),
    ("fomc", "Fed / FOMC"),
    ("powell", "Jerome Powell"),
    ("cpi", "CPI"),
    ("pce", "PCE"),
    ("ppi", "PPI"),
    ("inflation", "Inflation"),
    ("non-farm", "NFP"),
    ("nonfarm", "NFP"),
    ("nfp", "NFP"),
    ("interest rate", "Interest Rate"),
    ("rate cut", "Rate Cut"),
    ("rate hike", "Rate Hike"),
    ("ecb", "ECB"),
    ("boe", "BOE"),
    ("boj", "BOJ"),
    ("gdp", "GDP"),
]

# វចនានុក្រមខ្មែរបែប Forex Factory (ប្រើភ្លាមៗទោះ AI មមាញឹក)
KNOWN_FF_SPECS: list[tuple[str, dict]] = [
    (
        "mpc official bank rate votes",
        {
            "title_kh": "សំឡេងបោះឆ្នោតអត្រាការប្រាក់ BOE (MPC)",
            "source_kh": "Bank of England (BOE)",
            "measures_kh": "ចំនួនសមាជិក MPC ដែលបោះឆ្នោតដំឡើង កាត់បន្ថយ ឬរក្សាអត្រាការប្រាក់។",
            "usual_effect_kh": "សំឡេងគាំទ្រដំឡើងច្រើនជាងរំពឹងទុក → ល្អសម្រាប់ GBP។",
            "why_traders_care_kh": "បង្ហាញពីទិសដៅអត្រាការប្រាក់អង់គ្លេសនាពេលខាងមុខ។",
            "frequency_kh": "៨ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "ពាក់ព័ន្ធផ្ទាល់នឹងការសម្រេចអត្រាការប្រាក់ BOE។",
        },
    ),
    (
        "official bank rate",
        {
            "title_kh": "អត្រាការប្រាក់គោលអង់គ្លេស (BOE)",
            "source_kh": "Bank of England (BOE)",
            "measures_kh": "អត្រាការប្រាក់គោលសម្រាប់ប្រាក់កម្ចីរយៈពេលខ្លីនៅអង់គ្លេស។",
            "usual_effect_kh": "Actual > Forecast → ល្អសម្រាប់ GBP (អាចធ្វើឱ្យ DXY ទន់បន្តិច)។",
            "why_traders_care_kh": "អត្រាការប្រាក់ជាកត្តាធំបំផុតកំណត់តម្លៃ GBP និងលំហូរទុន។",
            "frequency_kh": "៨ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "ជាការប្រកាសអត្រាការប្រាក់ផ្ទាល់របស់ BOE។",
        },
    ),
    (
        "monetary policy summary",
        {
            "title_kh": "សេចក្តីសង្ខេបគោលនយោបាយរូបិយវត្ថុ (BOE)",
            "source_kh": "Bank of England (BOE)",
            "measures_kh": "សេចក្តីថ្លែងការណ៍ពន្យល់ពីសេដ្ឋកិច្ច និងហេតុផលសម្រេចអត្រាការប្រាក់។",
            "usual_effect_kh": "សារតឹងតែង (Hawkish) → ល្អសម្រាប់ GBP | សារទន់ភ្លន់ → ដាក់សម្ពាធ GBP។",
            "why_traders_care_kh": "Trader ស្វែងរកសញ្ញាថា BOE នឹងដំឡើង ឬកាត់បន្ថយអត្រាការប្រាក់បន្ទាប់។",
            "frequency_kh": "៨ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "កំណត់ទិសដៅអត្រាការប្រាក់រយៈពេលមធ្យមរបស់ BOE។",
        },
    ),
    (
        "boe inflation letter",
        {
            "title_kh": "លិខិតអតិផរណា BOE",
            "source_kh": "Bank of England (BOE)",
            "measures_kh": "ការពន្យល់ផ្លូវការរបស់ BOE ពេលអតិផរណាខុសពីគោលដៅ ២%។",
            "usual_effect_kh": "សារព្រួយបារម្ភអតិផរណាខ្ពស់ → អាចជួយ GBP រឹងមាំ។",
            "why_traders_care_kh": "បញ្ជាក់ពីទស្សនៈរបស់ BOE ចំពោះទិសដៅអតិផរណា និងអត្រាការប្រាក់។",
            "frequency_kh": "ចេញពេលអតិផរណាលើស ៣% ឬក្រោម ១%",
            "rate_link_kh": "ជួយវាយតម្លៃសម្ពាធដំឡើង/រក្សាអត្រាការប្រាក់ BOE។",
        },
    ),
    (
        "main refinancing rate",
        {
            "title_kh": "អត្រាការប្រាក់គោលអឺរ៉ុប (ECB)",
            "source_kh": "European Central Bank (ECB)",
            "measures_kh": "អត្រាការប្រាក់សំខាន់សម្រាប់ធនាគារក្នុងតំបន់អឺរ៉ូ។",
            "usual_effect_kh": "Actual > Forecast → ល្អសម្រាប់ EUR (អាចប៉ះពាល់ DXY និងមាសប្រយោល)។",
            "why_traders_care_kh": "បង្កើតចលនាខ្លាំងលើ EUR/USD និងអាចរុញសន្ទស្សន៍ដុល្លារ DXY។",
            "frequency_kh": "៨ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "ជាការប្រកាសអត្រាការប្រាក់ផ្ទាល់របស់ ECB។",
        },
    ),
    (
        "monetary policy statement",
        {
            "title_kh": "សេចក្តីថ្លែងការណ៍គោលនយោបាយរូបិយវត្ថុ",
            "source_kh": "ធនាគារកណ្តាល (ECB / Fed / ផ្សេងៗ)",
            "measures_kh": "ទស្សនៈសេដ្ឋកិច្ច អតិផរណា និងហេតុផលសម្រេចអត្រាការប្រាក់។",
            "usual_effect_kh": "Hawkish → ល្អសម្រាប់រូបិយប័ណ្ណ | Dovish → ដាក់សម្ពាធរូបិយប័ណ្ណ។",
            "why_traders_care_kh": "ប្រើព្យាករណ៍ជំហានអត្រាការប្រាក់នាពេលបន្ទាប់។",
            "frequency_kh": "តាមកិច្ចប្រជុំធនាគារកណ្តាល",
            "rate_link_kh": "ពាក់ព័ន្ធផ្ទាល់នឹងទិសដៅអត្រាការប្រាក់។",
        },
    ),
    (
        "ecb press conference",
        {
            "title_kh": "សន្និសីទសារព័ត៌មាន ECB",
            "source_kh": "European Central Bank (ECB)",
            "measures_kh": "ការឆ្លើយសំណួរផ្ទាល់របស់ប្រធាន ECB អំពីសេដ្ឋកិច្ច និងអត្រាការប្រាក់។",
            "usual_effect_kh": "សារតឹងតែង → ល្អសម្រាប់ EUR | សារទន់ភ្លន់ → ដាក់សម្ពាធ EUR។",
            "why_traders_care_kh": "ចម្លើយផ្ទាល់ច្រើនធ្វើឱ្យ EUR/USD និង DXY រង្គោះរង្គើខ្លាំង។",
            "frequency_kh": "៨ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "បញ្ជាក់ជំហរអត្រាការប្រាក់តំបន់អឺរ៉ូ។",
        },
    ),
    (
        "eu economic summit",
        {
            "title_kh": "កិច្ចប្រជុំកំពូលសេដ្ឋកិច្ចអឺរ៉ុប (EU Summit)",
            "source_kh": "European Council",
            "measures_kh": "កិច្ចពិភាក្សារបស់មេដឹកនាំអឺរ៉ុបលើគោលនយោបាយសេដ្ឋកិច្ច និងហិរញ្ញវត្ថុ។",
            "usual_effect_kh": "សេចក្តីសម្រេចវិជ្ជមាន → អាចគាំទ្រ EUR។",
            "why_traders_care_kh": "អាចមានព័ត៌មានបន្ទាន់ប៉ះពាល់ទំនុកចិត្តទីផ្សារអឺរ៉ុប។",
            "frequency_kh": "ប្រមាណ ៤ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើសេដ្ឋកិច្ចអឺរ៉ូ និង ECB។",
        },
    ),
    (
        "federal funds rate",
        {
            "title_kh": "អត្រាការប្រាក់ Fed អាមេរិក (FOMC)",
            "source_kh": "Federal Reserve (Fed)",
            "measures_kh": "អត្រាការប្រាក់គោលរបស់សហរដ្ឋអាមេរិក។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ USD / អាចដាក់សម្ពាធមាសធ្លាក់។",
            "why_traders_care_kh": "ព័ត៌មានធំបំផុតសម្រាប់ USD, XAU/USD និងទីផ្សារពិភពលោក។",
            "frequency_kh": "៨ ដងក្នុង ១ ឆ្នាំ",
            "rate_link_kh": "ជាការកំណត់អត្រាការប្រាក់ Fed ផ្ទាល់។",
        },
    ),
    (
        "mi inflation expectations",
        {
            "title_kh": "ការរំពឹងទុកអតិផរណាអូស្ត្រាលី (MI)",
            "source_kh": "Melbourne Institute",
            "measures_kh": "ភាគរយដែលអ្នកប្រើប្រាស់រំពឹងថាតម្លៃទំនិញនឹងកើនក្នុង ១២ ខែខាងមុខ។",
            "usual_effect_kh": "ខ្ពស់ជាងមុន → អាចជួយ AUD បន្តិច។",
            "why_traders_care_kh": "ជាសញ្ញាដើមនៃសម្ពាធអតិផរណាអូស្ត្រាលី។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើការសម្រេចអត្រាការប្រាក់ RBA។",
        },
    ),
    (
        "seco economic forecasts",
        {
            "title_kh": "ការព្យាករណ៍សេដ្ឋកិច្ចស្វីស (SECO)",
            "source_kh": "State Secretariat for Economic Affairs (SECO)",
            "measures_kh": "ការព្យាករណ៍កំណើន GDP និងអតិផរណាស្វីស។",
            "usual_effect_kh": "ព្យាករណ៍វិជ្ជមាន → អាចគាំទ្រ CHF បន្តិច។",
            "why_traders_care_kh": "ជួយវាយតម្លៃទស្សនវិស័យសេដ្ឋកិច្ចប្រទេសស្វីស។",
            "frequency_kh": "ប្រចាំត្រីមាស (Quarterly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើគោលនយោបាយ SNB។",
        },
    ),
    (
        "german ifo business climate",
        {
            "title_kh": "បរិយាកាសអាជីវកម្មអាល្លឺម៉ង់ (ifo)",
            "source_kh": "ifo Institute",
            "measures_kh": "ទំនុកចិត្តអាជីវកម្មអាល្លឺម៉ង់លើស្ថានភាពបច្ចុប្បន្ន និង ៦ ខែខាងមុខ។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ EUR។",
            "why_traders_care_kh": "អាល្លឺម៉ង់ជាសេដ្ឋកិច្ចធំបំផុតក្នុងតំបន់អឺរ៉ូ។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើទិសដៅ ECB។",
        },
    ),
    (
        "core cpi",
        {
            "title_kh": "សន្ទស្សន៍អតិផរណាស្នូល (Core CPI)",
            "source_kh": "ការិយាល័យស្ថិតិជាតិ",
            "measures_kh": "ការប្រែប្រួលតម្លៃទំនិញ និងសេវាកម្ម មិនរាប់បញ្ចូលអាហារ និងថាមពល។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណ (បើ USD អាចដាក់សម្ពាធមាស)។",
            "why_traders_care_kh": "ជាមូលដ្ឋានសំខាន់បំផុតឱ្យធនាគារកណ្តាលសម្រេចអត្រាការប្រាក់។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "Core CPI ខ្ពស់ → ឱកាសរក្សា/ដំឡើងអត្រាការប្រាក់ខ្ពស់។",
        },
    ),
    (
        "cpi",
        {
            "title_kh": "សន្ទស្សន៍ថ្លៃអ្នកប្រើប្រាស់ (CPI)",
            "source_kh": "ការិយាល័យស្ថិតិជាតិ",
            "measures_kh": "កំណើនថ្លៃទំនិញ និងសេវាកម្មសរុបរបស់អ្នកប្រើប្រាស់។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណ (បើ USD អាចដាក់សម្ពាធមាស)។",
            "why_traders_care_kh": "ប៉ះពាល់ផ្ទាល់ដល់ការរំពឹងទុកអត្រាការប្រាក់ និងតម្លៃមាស។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "អតិផរណាខ្ពស់ពិបាកឱ្យធនាគារកណ្តាលកាត់បន្ថយអត្រាការប្រាក់។",
        },
    ),
    (
        "non-farm",
        {
            "title_kh": "តួលេខការងារថ្មីអាមេរិក (NFP)",
            "source_kh": "Bureau of Labor Statistics (BLS)",
            "measures_kh": "ចំនួនការងារថ្មីក្រៅវិស័យកសិកម្មក្នុងខែមុន។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ USD / អាចដាក់សម្ពាធមាសធ្លាក់។",
            "why_traders_care_kh": "តែងបង្កើតចលនាខ្លាំងបំផុតលើ USD និង XAU/USD។",
            "frequency_kh": "ប្រចាំខែ (សុក្រដំបូងនៃខែ)",
            "rate_link_kh": "ការងាររឹងមាំជួយ Fed រក្សាអត្រាការប្រាក់ខ្ពស់បានយូរ។",
        },
    ),
    (
        "employment change",
        {
            "title_kh": "ការប្រែប្រួលចំនួនការងារ (Employment Change)",
            "source_kh": "ការិយាល័យស្ថិតិជាតិ",
            "measures_kh": "ការកើនឡើង ឬថយចុះនៃចំនួនអ្នកមានការងារធ្វើ។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណនោះ។",
            "why_traders_care_kh": "ការងារកើនឡើងឆ្លុះបញ្ចាំងសេដ្ឋកិច្ច និងការចំណាយរឹងមាំ។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ជួយធនាគារកណ្តាលវាយតម្លៃកម្លាំងសេដ្ឋកិច្ចមុនសម្រេចអត្រាការប្រាក់។",
        },
    ),
    (
        "unemployment claims",
        {
            "title_kh": "ពាក្យសុំប្រាក់ឧបត្ថម្ភអត់ការងារ (USD)",
            "source_kh": "US Department of Labor",
            "measures_kh": "ចំនួនអ្នកដាក់ពាក្យសុំប្រាក់ឧបត្ថម្ភអត់ការងារលើកដំបូងក្នុងសប្តាហ៍មុន។",
            "usual_effect_kh": "ទាបជាងព្យាករណ៍ → ល្អសម្រាប់ USD | ខ្ពស់ជាង → អាចជួយមាសឡើង (បញ្ច្រាស)។",
            "why_traders_care_kh": "ទិន្នន័យសប្តាហ៍លឿនបំផុតសម្រាប់ឆែកទីផ្សារការងារអាមេរិក។",
            "frequency_kh": "ប្រចាំសប្តាហ៍ (ថ្ងៃព្រហស្បតិ៍)",
            "rate_link_kh": "អ្នកអត់ការងារកើនច្រើន អាចបង្កើនសង្ឃឹម Fed កាត់បន្ថយអត្រាការប្រាក់។",
        },
    ),
    (
        "unemployment rate",
        {
            "title_kh": "អត្រាអត់ការងារធ្វើ",
            "source_kh": "ការិយាល័យស្ថិតិជាតិ",
            "measures_kh": "ភាគរយនៃកម្លាំងពលកម្មសរុបដែលមិនមានការងារធ្វើ។",
            "usual_effect_kh": "ទាបជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណ (បញ្ច្រាស)។",
            "why_traders_care_kh": "ប៉ះពាល់ផ្ទាល់ដល់ការចំណាយអ្នកប្រើប្រាស់ និងគោលនយោបាយរូបិយវត្ថុ។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "អត្រាអត់ការងារខ្ពស់អាចជំរុញឱ្យកាត់បន្ថយអត្រាការប្រាក់។",
        },
    ),
    (
        "philly fed manufacturing",
        {
            "title_kh": "សន្ទស្សន៍ផលិតកម្ម Philly Fed",
            "source_kh": "Federal Reserve Bank of Philadelphia",
            "measures_kh": "ស្ថានភាពវិស័យផលិតកម្មតំបន់ Philadelphia (លើស 0.0 = កំពុងកើន)។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ USD / អាចដាក់សម្ពាធមាសបន្តិច។",
            "why_traders_care_kh": "ជាសញ្ញាដើមនៃស្ថានភាពសេដ្ឋកិច្ច និងអាជីវកម្មអាមេរិក។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើទិសដៅអត្រាការប្រាក់ Fed។",
        },
    ),
    (
        "building permits",
        {
            "title_kh": "លិខិតអនុញ្ញាតសាងសង់ (Building Permits)",
            "source_kh": "US Census Bureau",
            "measures_kh": "ចំនួនលិខិតអនុញ្ញាតសាងសង់លំនៅដ្ឋានថ្មីក្នុងខែមុន។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ USD បន្តិច។",
            "why_traders_care_kh": "ឆ្លុះបញ្ចាំងសកម្មភាពវិស័យអចលនទ្រព្យអាមេរិក។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលតិចតួចលើ Fed។",
        },
    ),
    (
        "housing starts",
        {
            "title_kh": "ការចាប់ផ្តើមសាងសង់លំនៅដ្ឋាន (Housing Starts)",
            "source_kh": "US Census Bureau",
            "measures_kh": "ចំនួនផ្ទះថ្មីដែលបានចាប់ផ្តើមសាងសង់ក្នុងខែមុន។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ USD បន្តិច។",
            "why_traders_care_kh": "បង្ហាញពីទំនុកចិត្តអ្នកវិនិយោគវិស័យលំនៅដ្ឋាន។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលតិចតួចលើ Fed។",
        },
    ),
    (
        "import prices",
        {
            "title_kh": "សន្ទស្សន៍ថ្លៃនាំចូល (Import Prices)",
            "source_kh": "Bureau of Labor Statistics (BLS)",
            "measures_kh": "ការប្រែប្រួលតម្លៃទំនិញនាំចូលទៅសហរដ្ឋអាមេរិក។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → អាចបន្ថែមសម្ពាធអតិផរណា/USD។",
            "why_traders_care_kh": "ជាសញ្ញាប្រយោលនៃថ្លៃទំនិញ និងអតិផរណា។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើការរំពឹងទុកអតិផរណា។",
        },
    ),
    (
        "pending home sales",
        {
            "title_kh": "កិច្ចសន្យាលក់ផ្ទះរង់ចាំបញ្ចប់ (Pending Home Sales)",
            "source_kh": "National Association of Realtors",
            "measures_kh": "ភាគរយផ្លាស់ប្តូរចំនួនផ្ទះដែលចុះកិច្ចសន្យាលក់ តែមិនទាន់បិទការលក់។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់ USD បន្តិច។",
            "why_traders_care_kh": "ជាសញ្ញាដើមនៃការចំណាយវិស័យលំនៅដ្ឋាន។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលតិចតួចលើ Fed។",
        },
    ),
    (
        "natural gas storage",
        {
            "title_kh": "ស្តុកឧស្ម័នធម្មជាតិអាមេរិក",
            "source_kh": "Energy Information Administration (EIA)",
            "measures_kh": "ការប្រែប្រួលបរិមាណឧស្ម័នធម្មជាតិក្នុងឃ្លាំងស្តុកសប្តាហ៍មុន។",
            "usual_effect_kh": "ប៉ះពាល់ផ្ទាល់លើតម្លៃឧស្ម័ន និងថាមពល (តិចលើ USD/មាស)។",
            "why_traders_care_kh": "ជួយតាមដានការផ្គត់ផ្គង់ និងតម្រូវការថាមពល។",
            "frequency_kh": "ប្រចាំសប្តាហ៍ (ថ្ងៃព្រហស្បតិ៍)",
            "rate_link_kh": "មិនប៉ះពាល់អត្រាការប្រាក់ផ្ទាល់ទេ។",
        },
    ),
    (
        "foreign securities purchases",
        {
            "title_kh": "ការទិញមូលបត្របរទេស (កាណាដា)",
            "source_kh": "Statistics Canada",
            "measures_kh": "តម្លៃមូលបត្រកាណាដាដែលវិនិយោគិនបរទេសបានទិញក្នុងខែមុន។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → អាចជួយ CAD។",
            "why_traders_care_kh": "ឆ្លុះបញ្ចាំងលំហូរទុនចូលប្រទេសកាណាដា។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "មិនប៉ះពាល់អត្រាការប្រាក់ផ្ទាល់ទេ។",
        },
    ),
    (
        "ippi",
        {
            "title_kh": "សន្ទស្សន៍ថ្លៃផលិតផលឧស្សាហកម្មកាណាដា (IPPI)",
            "source_kh": "Statistics Canada",
            "measures_kh": "ការប្រែប្រួលតម្លៃទំនិញដែលក្រុមហ៊ុនផលិតលក់ចេញ។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → អាចជួយ CAD បន្តិច។",
            "why_traders_care_kh": "ជាសញ្ញាដើមនៃសម្ពាធអតិផរណាកាណាដា។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលតិចតួចលើ BOC។",
        },
    ),
    (
        "nhpi",
        {
            "title_kh": "សន្ទស្សន៍ថ្លៃផ្ទះថ្មីកាណាដា (NHPI)",
            "source_kh": "Statistics Canada",
            "measures_kh": "ការប្រែប្រួលតម្លៃលក់ផ្ទះថ្មីនៅកាណាដា។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → អាចគាំទ្រ CAD បន្តិច។",
            "why_traders_care_kh": "តាមដានកម្លាំងទីផ្សារលំនៅដ្ឋានកាណាដា។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលតិចតួចលើ BOC។",
        },
    ),
    (
        "rmpi",
        {
            "title_kh": "សន្ទស្សន៍ថ្លៃវត្ថុធាតុដើមកាណាដា (RMPI)",
            "source_kh": "Statistics Canada",
            "measures_kh": "ការប្រែប្រួលតម្លៃវត្ថុធាតុដើមដែលក្រុមហ៊ុនផលិតទិញចូល។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → អាចគាំទ្រ CAD បន្តិច។",
            "why_traders_care_kh": "ជាសញ្ញាដើមនៃថ្លៃដើមផលិតកម្ម និងអតិផរណា។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលតិចតួចលើ BOC។",
        },
    ),
    (
        "gdp",
        {
            "title_kh": "កំណើនសេដ្ឋកិច្ច GDP",
            "source_kh": "ការិយាល័យស្ថិតិជាតិ",
            "measures_kh": "ការប្រែប្រួលតម្លៃទំនិញ និងសេវាកម្មសរុបដែលផលិតបានក្នុងប្រទេស។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណនោះ។",
            "why_traders_care_kh": "ជារង្វាស់ធំបំផុតនៃសុខភាពសេដ្ឋកិច្ចជាតិ។",
            "frequency_kh": "ប្រចាំត្រីមាស (Quarterly)",
            "rate_link_kh": "GDP ខ្លាំងជួយធនាគារកណ្តាលរក្សាអត្រាការប្រាក់រឹងមាំ។",
        },
    ),
    (
        "retail sales",
        {
            "title_kh": "តួលេខការលក់រាយ (Retail Sales)",
            "source_kh": "ក្រសួងពាណិជ្ជកម្ម / ស្ថិតិជាតិ",
            "measures_kh": "កំណើនការចំណាយសរុបនៅកម្រិតលក់រាយ។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណ (បើ USD អាចដាក់សម្ពាធមាស)។",
            "why_traders_care_kh": "ការចំណាយអ្នកប្រើប្រាស់ជាចន្ទល់ធំនៃសេដ្ឋកិច្ច និងអតិផរណា។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ការចំណាយខ្លាំងអាចរក្សាអតិផរណា និងអត្រាការប្រាក់ខ្ពស់។",
        },
    ),
    (
        "pmi",
        {
            "title_kh": "សន្ទស្សន៍ PMI",
            "source_kh": "S&P Global / ISM",
            "measures_kh": "ស្ថានភាពពង្រីក ឬធ្លាក់ចុះនៃវិស័យផលិតកម្ម/សេវាកម្ម (លើស 50 = កើន)។",
            "usual_effect_kh": "ខ្ពស់ជាងព្យាករណ៍ → ល្អសម្រាប់រូបិយប័ណ្ណនោះ។",
            "why_traders_care_kh": "ឆ្លុះបញ្ចាំងស្ថានភាពអាជីវកម្មទាន់ហេតុការណ៍។",
            "frequency_kh": "ប្រចាំខែ (Monthly)",
            "rate_link_kh": "ប៉ះពាល់ប្រយោលលើទិសដៅអត្រាការប្រាក់។",
        },
    ),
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
            print("[DRY_RUN] Preview:")
            print(html.unescape(re.sub(r"<[^>]+>", "", chunk)))
            print("---")
            continue
        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            raise ValueError("ខ្វះ TELEGRAM_BOT_TOKEN ឬ TELEGRAM_CHAT_ID ក្នុង GitHub Secrets!")

        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=20)
        if not resp.ok and resp.status_code == 400:
            print(f"[Telegram] HTML error 400, retry plain text: {resp.text[:180]}")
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
        if not resp.ok:
            print(f"[កំហុស Telegram] HTTP {resp.status_code}: {resp.text[:250]}")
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
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/4.2)"}
    print(f"[Calendar] កំពុងទាញទិន្នន័យពី៖ {url}")
    try:
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
    except Exception as err:
        print(f"[កំហុស Forex Factory] ទាញ Calendar មិនបាន៖ {err}")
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
                            "epoch_ms": int(dt_ict.timestamp() * 1000) if dt_ict else None,
                            "date_key": dt_ict.strftime("%Y-%m-%d") if dt_ict else "",
                            "day_label": dt_ict.strftime("%a %b %d") if dt_ict else "-",
                            "day_short": dt_ict.strftime("%d/%m") if dt_ict else "-",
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
        except ValueError as err:
            print(f"[កំហុស Forex Factory] អាន JSON មិនបាន៖ {err}")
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
                        "epoch_ms": int(dt_ict.timestamp() * 1000) if dt_ict else None,
                        "date_key": dt_ict.strftime("%Y-%m-%d") if dt_ict else "",
                        "day_label": dt_ict.strftime("%a %b %d") if dt_ict else "-",
                        "day_short": dt_ict.strftime("%d/%m") if dt_ict else "-",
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
        except ET.ParseError as err:
            print(f"[កំហុស Forex Factory] អាន XML មិនបាន៖ {err}")
            return []

    max_dt = datetime.max.replace(tzinfo=CAMBODIA_TZ)
    events.sort(key=lambda e: e["dt_ict"] or max_dt)
    print(f"[Calendar] ទាញបានសរុប {len(events)} ព្រឹត្តិការណ៍ក្នុងសប្តាហ៍នេះ។")
    return events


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
        return None
    endpoint = "https://generativelanguage.googleapis.com/v1beta/interactions"
    headers = {"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY}
    payload = {"model": GEMINI_MODEL, "input": prompt}
    try:
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=120)
        if not resp.ok:
            print(f"[កំហុស Gemini] HTTP {resp.status_code}: {resp.text[:220]}")
            return None
        text = _extract_interaction_text(resp.json())
        return text.strip() if text else None
    except Exception as err:
        print(f"[កំហុស Gemini] {err}")
        return None


def _extract_json_list(raw: str) -> list | None:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text).strip()
    try:
        arr = json.loads(text)
        return arr if isinstance(arr, list) else None
    except json.JSONDecodeError:
        start = text.find("[")
        end = text.rfind("]")
        if start != -1 and end > start:
            try:
                arr = json.loads(text[start : end + 1])
                return arr if isinstance(arr, list) else None
            except json.JSONDecodeError:
                return None
    return None


def _event_cache_key(country: str, title: str) -> str:
    return f"{country.strip().upper()}::{title.strip().lower()}"


def _default_spec_for_event(ev: dict) -> dict:
    impact = ev["impact"]
    cur = ev["country"] or "USD"
    title_low = ev["title"].lower()

    matched = None
    for phrase, spec in KNOWN_FF_SPECS:
        if phrase in title_low:
            matched = spec
            break

    if impact == "high":
        market_impact = (
            f"ប៉ះពាល់ទីផ្សារខ្លាំង — អាចធ្វើឱ្យ {cur} និង XAU/USD រំកិលខ្លាំង។"
            if cur == "USD"
            else f"ប៉ះពាល់ខ្លាំងលើ {cur} និងអាចប៉ះពាល់ DXY / មាសប្រយោល។"
        )
        gold_effect = (
            "ប៉ះពាល់ផ្ទាល់ និងខ្លាំងលើមាស (XAU/USD)"
            if cur == "USD"
            else f"ប៉ះពាល់ប្រយោលតាម {cur} និង DXY"
        )
    elif impact == "medium":
        market_impact = f"ប៉ះពាល់ទីផ្សារមធ្យម — អាចឱ្យ {cur} និងមាសរង្គោះរង្គើរយៈពេលខ្លី។"
        gold_effect = (
            "អាចឱ្យមាស (XAU/USD) រំកិលមធ្យម"
            if cur == "USD"
            else "ប៉ះពាល់តិច ឬប្រយោលលើមាស"
        )
    elif impact == "holiday":
        market_impact = f"ថ្ងៃឈប់សម្រាកទីផ្សារ ({cur}) — សាច់ប្រាក់ជួញដូរអាចថយចុះ។"
        gold_effect = "ទីផ្សារអាចស្ងាត់ ឬ Spread រីកបន្តិច"
    else:
        market_impact = "ផលប៉ះពាល់ទាប — ជាទូទៅប៉ះពាល់ទីផ្សារតិចតួចប៉ុណ្ណោះ។"
        gold_effect = "ជាទូទៅមិនសូវប៉ះពាល់មាស (XAU/USD) ខ្លាំងទេ"

    if matched:
        return {
            **matched,
            "market_impact_kh": market_impact,
            "gold_effect_kh": gold_effect,
            "impacts_market": impact in ("high", "medium"),
            "is_translated": False,
        }

    return {
        "title_kh": ev["title"],
        "source_kh": f"ស្ថាប័នផ្លូវការ ({cur})",
        "measures_kh": f"ទិន្នន័យសេដ្ឋកិច្ចរបស់ {cur} ពី Forex Factory។",
        "usual_effect_kh": (
            f"ជាទូទៅ Actual ខ្ពស់ជាង Forecast → ល្អសម្រាប់ {cur}"
            + (" (អាចដាក់សម្ពាធមាស)" if cur == "USD" else "")
            if impact in ("high", "medium")
            else "ផលប៉ះពាល់ទាប — ផ្តោតលើ High/Medium ជាចម្បង។"
        ),
        "why_traders_care_kh": (
            "ជួយវាយតម្លៃកម្លាំងសេដ្ឋកិច្ច និងលំហូរទុន។"
            if impact in ("high", "medium")
            else "ភាគច្រើនមិនបង្កើតចលនាទីផ្សារធំទេ លើកលែងតែតួលេខខុសពីព្យាករណ៍ឆ្ងាយ។"
        ),
        "frequency_kh": "តាមកាលវិភាគផ្លូវការ",
        "rate_link_kh": (
            "ប៉ះពាល់ប្រយោលដល់អត្រាការប្រាក់ធនាគារកណ្តាល។"
            if impact in ("high", "medium")
            else "មិនប៉ះពាល់អត្រាការប្រាក់ផ្ទាល់ទេ។"
        ),
        "market_impact_kh": market_impact,
        "gold_effect_kh": gold_effect,
        "impacts_market": impact in ("high", "medium"),
        "is_translated": False,
    }


def load_existing_calendar_cache() -> dict[str, dict]:
    old_rows = load_json_file(CALENDAR_JSON_FILE, [])
    cache: dict[str, dict] = {}
    for row in old_rows:
        if not isinstance(row, dict) or not row.get("is_translated"):
            continue
        ck = _event_cache_key(str(row.get("country", "")), str(row.get("title", "")))
        if ck != "::":
            cache[ck] = row
    return cache


def translate_ff_specs_batch(unique_events: list[dict]) -> dict[str, dict]:
    if not unique_events or MAX_AI_EVENTS_PER_RUN <= 0:
        return {}
    if not GEMINI_API_KEY or not GEMINI_MODEL:
        print("[Gemini] មិនទាន់មាន GEMINI_API_KEY / GEMINI_MODEL — ប្រើវចនានុក្រមខ្មែរស្រាប់។")
        return {}

    results: dict[str, dict] = {}
    targets = unique_events[:MAX_AI_EVENTS_PER_RUN]
    batch_size = 8

    for start in range(0, len(targets), batch_size):
        batch = targets[start : start + batch_size]
        compact = [
            {"idx": i, "country": ev["country"], "impact": ev["impact"], "title": ev["title"]}
            for i, ev in enumerate(batch)
        ]

        prompt = (
            "អ្នកជាអ្នកវិភាគសេដ្ឋកិច្ចដូចផ្ទាំង Details របស់ ForexFactory.com។\n"
            "សូមបកប្រែជា **JSON Array សុទ្ធ** (គ្មានអត្ថបទក្រៅ JSON) ជាភាសាខ្មែរខ្លីច្បាស់ងាយយល់។\n"
            "ទម្រង់៖ "
            '[{"idx":0,"title_kh":"","source_kh":"","measures_kh":"","usual_effect_kh":"","market_impact_kh":"","gold_effect_kh":"","why_traders_care_kh":"","frequency_kh":"","rate_link_kh":""}]\n\n'
            f"បញ្ជី៖ {json.dumps(compact, ensure_ascii=False)}"
        )

        raw = _call_gemini_khmer(prompt)
        parsed = _extract_json_list(raw or "")
        if not parsed:
            continue

        for obj in parsed:
            if not isinstance(obj, dict) or not isinstance(obj.get("idx"), int):
                continue
            idx = obj["idx"]
            if 0 <= idx < len(batch):
                ev = batch[idx]
                ck = _event_cache_key(ev["country"], ev["title"])
                results[ck] = {
                    "title_kh": str(obj.get("title_kh") or "").strip(),
                    "source_kh": str(obj.get("source_kh") or "").strip(),
                    "measures_kh": str(obj.get("measures_kh") or "").strip(),
                    "usual_effect_kh": str(obj.get("usual_effect_kh") or "").strip(),
                    "market_impact_kh": str(obj.get("market_impact_kh") or "").strip(),
                    "gold_effect_kh": str(obj.get("gold_effect_kh") or "").strip(),
                    "why_traders_care_kh": str(obj.get("why_traders_care_kh") or "").strip(),
                    "frequency_kh": str(obj.get("frequency_kh") or "").strip(),
                    "rate_link_kh": str(obj.get("rate_link_kh") or "").strip(),
                    "is_translated": True,
                }
    return results


def save_calendar_for_website(events: list[dict]) -> None:
    if not events:
        if not CALENDAR_JSON_FILE.exists() and not DRY_RUN:
            save_json_file(CALENDAR_JSON_FILE, [])
        return

    cache = load_existing_calendar_cache()
    today_key = now_cambodia().strftime("%Y-%m-%d")

    seen_need_ai: set[str] = set()
    need_ai: list[dict] = []
    priority_events = sorted(
        events,
        key=lambda e: (
            0 if e["date_key"] == today_key else 1,
            0 if e["impact"] == "high" else (1 if e["impact"] == "medium" else 2),
        ),
    )
    for ev in priority_events:
        if ev["impact"] not in ("high", "medium"):
            continue
        ck = _event_cache_key(ev["country"], ev["title"])
        if ck not in cache and ck not in seen_need_ai:
            seen_need_ai.add(ck)
            need_ai.append(ev)

    ai_specs = translate_ff_specs_batch(need_ai)
    if ai_specs:
        print(f"[Calendar AI] បកប្រែថ្មីបាន {len(ai_specs)} ព្រឹត្តិការណ៍។")

    web_rows: list[dict] = []
    for ev in events:
        ck = _event_cache_key(ev["country"], ev["title"])
        base = _default_spec_for_event(ev)
        cached = ai_specs.get(ck) or cache.get(ck)
        if cached:
            for field in (
                "title_kh",
                "source_kh",
                "measures_kh",
                "usual_effect_kh",
                "market_impact_kh",
                "gold_effect_kh",
                "why_traders_care_kh",
                "frequency_kh",
                "rate_link_kh",
            ):
                val = str(cached.get(field) or "").strip()
                if val:
                    base[field] = val
            base["is_translated"] = True

        ev_id = hashlib.md5(
            f"{ev['country']}_{ev['title']}_{ev['date_key']}_{ev['time_short']}".encode("utf-8")
        ).hexdigest()[:10]

        web_rows.append(
            {
                "id": ev_id,
                "title": ev["title"],
                "title_kh": base["title_kh"],
                "country": ev["country"],
                "impact": ev["impact"],
                "epoch_ms": ev["epoch_ms"],
                "date_key": ev["date_key"],
                "day_label": ev["day_short"],
                "time_short": ev["time_short"],
                "time_ict": ev["time_ict"],
                "forecast": ev["forecast"] or "-",
                "previous": ev["previous"] or "-",
                "actual": ev["actual"] or "-",
                "impacts_market": bool(base["impacts_market"]),
                "market_impact_kh": base["market_impact_kh"],
                "gold_effect_kh": base["gold_effect_kh"],
                "source_kh": base["source_kh"],
                "measures_kh": base["measures_kh"],
                "usual_effect_kh": base["usual_effect_kh"],
                "why_traders_care_kh": base["why_traders_care_kh"],
                "frequency_kh": base["frequency_kh"],
                "rate_link_kh": base["rate_link_kh"],
                "is_translated": bool(base["is_translated"]),
            }
        )

    if not DRY_RUN:
        save_json_file(CALENDAR_JSON_FILE, web_rows)


def send_daily_calendar_telegram(events: list[dict], state: dict) -> None:
    if not SEND_CALENDAR_TELEGRAM:
        print("[Calendar] SEND_CALENDAR_TELEGRAM = false (រំលងការផ្ញើ Telegram)")
        return
    if not events:
        print("[Calendar] គ្មានទិន្នន័យព្រឹត្តិការណ៍សម្រាប់ផ្ញើ Telegram ទេ។")
        return

    today_dt = now_cambodia()
    today_key = today_dt.strftime("%Y-%m-%d")
    today_label = today_dt.strftime("%d/%m/%Y")

    if not FORCE_SEND_CALENDAR and not DRY_RUN:
        if today_dt.hour < SEND_AFTER_HOUR_ICT:
            print(f"[Calendar] រង់ចាំដល់ម៉ោង {SEND_AFTER_HOUR_ICT}:00 ICT ទើបផ្ញើ។")
            return
        if state.get("last_calendar_post_date") == today_key:
            print(f"[Calendar] បានផ្ញើប្រតិទិនថ្ងៃ {today_label} រួចហើយ — ចាំថ្ងៃស្អែក។")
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
        nums = ""
        if FF_SHOW_NUMBERS:
            parts = []
            if ev["actual"]:
                parts.append(f"A:{html.escape(ev['actual'])}")
            if ev["forecast"]:
                parts.append(f"F:{html.escape(ev['forecast'])}")
            if ev["previous"]:
                parts.append(f"P:{html.escape(ev['previous'])}")
            if parts:
                nums = f" <i>({' | '.join(parts)})</i>"
        lines.append(f"<code>{t_pad}</code> <b>{cur}</b> {icon} {title}{nums}")

    header = f"<b>📅 Forex Factory • {today_label} (ម៉ោងកម្ពុជា)</b>"
    safe_web = html.escape(WEBSITE_URL, quote=True)
    footer = f'🔗 <a href="{safe_web}">មើលតារាង &amp; Details ខ្មែរលើ Website</a>'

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
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GoldNewsBot/4.2)"}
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
        state["last_post_ict"] = now_cambodia_str()
        save_json_file(STATE_FILE, state)


def main() -> None:
    print(
        f"[Status] ICT={now_cambodia_str()} | DRY_RUN={DRY_RUN} | "
        f"FORCE_SEND={FORCE_SEND_CALENDAR} | TOKEN={'YES' if TELEGRAM_BOT_TOKEN else 'NO'} | "
        f"CHAT_ID={'YES' if TELEGRAM_CHAT_ID else 'NO'} | "
        f"GEMINI={'YES' if (GEMINI_API_KEY and GEMINI_MODEL) else 'NO'}"
    )
    state = load_json_file(STATE_FILE, {})
    events = fetch_ff_calendar_events(FF_CALENDAR_URL)
    save_calendar_for_website(events)
    send_daily_calendar_telegram(events, state)
    process_optional_rss_news(state)


if __name__ == "__main__":
    main()
