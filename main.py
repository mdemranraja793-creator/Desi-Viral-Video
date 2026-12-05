import os, io, re, gc, html, time, hmac, hashlib, json, random, asyncio, urllib.parse, base64, ipaddress, fcntl, importlib.util
from datetime import datetime, timedelta, timezone, date
from contextlib import asynccontextmanager

import httpx
from PIL import Image, ImageFilter, ImageEnhance
from bson import ObjectId
from fastapi import FastAPI, Request, HTTPException, Header, BackgroundTasks, APIRouter
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from aiogram import Bot, Dispatcher, Router, F, types
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import BaseStorage, StorageKey
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, BufferedInputFile
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramBadRequest

from db import (
    init_db, get_settings, users_col, videos_col,
    unlocks_col, trending_col, bot_msgs_col, settings_col,
    analytics_col, requests_col, support_col, chat_col, activity_col,
    plugins_data_col
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = [int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
IMGBB_API_KEY = os.getenv("IMGBB_API_KEY", "")
STORAGE_CHANNEL_ID = int(os.getenv("STORAGE_CHANNEL_ID", "0"))
MINI_APP_URL = os.getenv("MINI_APP_URL", "").rstrip("/")
BOT_USERNAME = os.getenv("BOT_USERNAME", "")

BD_TZ = timezone(timedelta(hours=6))
DEFAULT_CATEGORIES = [
    {"id": "movies", "name": "Movies", "is_18": False},
    {"id": "web_series", "name": "Web Series", "is_18": False},
    {"id": "bangla", "name": "Bangla", "is_18": False},
    {"id": "hindi", "name": "Hindi", "is_18": False},
    {"id": "south", "name": "South", "is_18": False},
    {"id": "hollywood", "name": "Hollywood", "is_18": False},
    {"id": "18plus", "name": "18+", "is_18": True}
]

HIGH_CPM_CODES = {"US", "GB", "CA", "AU", "AE", "SA", "QA", "KW", "OM", "SG", "DE", "FR", "NL", "CH", "NO", "SE", "MY", "JP", "KR"}
COUNTRY_NAMES = {
    "BD": "Bangladesh", "IN": "India", "PK": "Pakistan", "SA": "Saudi Arabia",
    "AE": "UAE", "US": "USA", "GB": "UK", "MY": "Malaysia", "SG": "Singapore",
    "CA": "Canada", "AU": "Australia", "QA": "Qatar", "KW": "Kuwait", "OM": "Oman",
    "DE": "Germany", "FR": "France", "IT": "Italy", "ES": "Spain", "ID": "Indonesia",
    "TR": "Turkey", "BH": "Bahrain", "MV": "Maldives", "NP": "Nepal"
}
COUNTRY_FLAGS = {
    "BD": "🇧🇩", "IN": "🇮🇳", "PK": "🇵🇰", "SA": "🇸🇦", "AE": "🇦🇪",
    "US": "🇺🇸", "GB": "🇬🇧", "MY": "🇲🇾", "SG": "🇸🇬", "CA": "🇨🇦",
    "AU": "🇦🇺", "QA": "🇶🇦", "KW": "🇰🇼", "OM": "🇴🇲", "DE": "🇩🇪",
    "FR": "🇫🇷", "IT": "🇮🇹", "ES": "🇪🇸", "ID": "🇮🇩", "TR": "🇹🇷",
    "BH": "🇧🇭", "MV": "🇲🇻", "NP": "🇳🇵"
}

CDN_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*"
}

class MongoStorage(BaseStorage):
    def __init__(self, col):
        self.col = col

    @staticmethod
    def _k(key: StorageKey) -> str:
        return f"{key.bot_id}:{key.chat_id}:{key.user_id}:{key.thread_id or ''}:{key.business_connection_id or ''}:{key.destiny}"

    async def set_state(self, key: StorageKey, state=None) -> None:
        s_val = state.state if isinstance(state, State) else state
        await self.col.update_one(
            {"_id": self._k(key)},
            {"$set": {"state": s_val, "updated_at": datetime.now(timezone.utc)}},
            upsert=True
        )

    async def get_state(self, key: StorageKey):
        doc = await self.col.find_one({"_id": self._k(key)}, {"state": 1})
        return doc.get("state") if doc else None

    async def set_data(self, key: StorageKey, data: dict) -> None:
        await self.col.update_one(
            {"_id": self._k(key)},
            {"$set": {"data": dict(data), "updated_at": datetime.now(timezone.utc)}},
            upsert=True
        )

    async def get_data(self, key: StorageKey) -> dict:
        doc = await self.col.find_one({"_id": self._k(key)}, {"data": 1})
        return dict(doc.get("data") or {}) if doc else {}

    async def close(self) -> None:
        pass

fsm_col = users_col.database["fsm_states"]
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MongoStorage(fsm_col))
plugin_bot_router = Router(name="plugins_bot_router")
fallback_router = Router(name="fallback_spam_router")
BOT_LOCK_FP = None

def try_acquire_bot_lock() -> bool:
    global BOT_LOCK_FP
    if BOT_LOCK_FP is not None:
        return True
    try:
        fp = open("/tmp/videovault_bot_polling.lock", "w")
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fp.write(str(os.getpid()))
        fp.flush()
        BOT_LOCK_FP = fp
        return True
    except (BlockingIOError, OSError):
        return False

async def safe_call_answer(call: types.CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        await call.answer(text=text, show_alert=show_alert)
    except Exception:
        pass

SETTINGS_CACHE = {"data": None, "expires": 0}
HTML_CACHE = {}
FEED_CACHE = {"data": None, "expires": 0}
LEADERBOARD_CACHE = {"data": None, "expires": 0}
CHAT_CACHE = {"data": None, "expires": 0}
GEO_USER_CACHE = {"data": None, "expires": 0}
ACTIVITY_CACHE = {"data": None, "expires": 0}
GROQ_MODELS_CACHE = {"models": [], "expires": 0}
AI_CATALOG_CACHE = {"items": [], "expires": 0}
AI_SEARCH_CACHE = {}
IP_GEO_CACHE = {}
CHAT_COOLDOWN = {}
BOT_NOTICE_COOLDOWN = {}
AD_SESSIONS = {}
UPLOAD_LOCK = asyncio.Lock()
UPLOAD_QUEUE = asyncio.Queue()
UPLOAD_TRACKERS = {}
AI_STATE = {"last_reply_ts": 0.0, "key_idx": 0, "lock": None, "last_error": ""}
LOADED_PLUGINS = {}

async def get_cached_settings() -> dict:
    if SETTINGS_CACHE["data"] is not None and time.time() < SETTINGS_CACHE["expires"]:
        return SETTINGS_CACHE["data"]
    cfg = await get_settings()
    SETTINGS_CACHE["data"] = cfg
    SETTINGS_CACHE["expires"] = time.time() + 15
    return cfg

def get_ai_lock():
    if AI_STATE["lock"] is None:
        AI_STATE["lock"] = asyncio.Lock()
    return AI_STATE["lock"]

LINK_PATTERN = re.compile(
    r"(?i)(?:https?://|www\.|t\.me/|telegram\.me/|telegram\.dog/|youtu\.be/|bit\.ly/|@[a-z0-9_]{3,}|"
    r"\b[a-z0-9-]+\.(?:com|net|org|xyz|info|in|me|io|co|bd|tv|cc|tk|ml|ga|cf|gq|top|vip|site|online|club|live|app|link|ly|gg|ru|pk|store|shop|pro|biz)\b)"
)

def clear_feed_cache():
    FEED_CACHE["data"] = None
    FEED_CACHE["expires"] = 0
    AI_CATALOG_CACHE["items"] = []
    AI_CATALOG_CACHE["expires"] = 0
    AI_SEARCH_CACHE.clear()

def clear_chat_cache():
    CHAT_CACHE["data"] = None
    CHAT_CACHE["expires"] = 0

def get_cfg_categories(cfg: dict) -> list:
    cats = cfg.get("categories")
    if isinstance(cats, list) and len(cats) > 0:
        return cats
    return DEFAULT_CATEGORIES

def detect_video_quality(file_name: str, caption: str, width: int, height: int) -> tuple:
    patterns = [
        (r"(?:^|[^a-z0-9])(2160p|4k|uhd)(?:[^a-z0-9]|$)", "4K", 2160),
        (r"(?:^|[^a-z0-9])(1440p|2k)(?:[^a-z0-9]|$)", "1440p", 1440),
        (r"(?:^|[^a-z0-9])(1080p|fhd)(?:[^a-z0-9]|$)", "1080p", 1080),
        (r"(?:^|[^a-z0-9])720p(?:[^a-z0-9]|$)", "720p", 720),
        (r"(?:^|[^a-z0-9])480p(?:[^a-z0-9]|$)", "480p", 480),
        (r"(?:^|[^a-z0-9])360p(?:[^a-z0-9]|$)", "360p", 360),
        (r"(?:^|[^a-z0-9])240p(?:[^a-z0-9]|$)", "240p", 240),
    ]

    cap = (caption or "").lower()
    if cap:
        for pat, lbl, rnk in patterns:
            if re.search(pat, cap):
                return (lbl, rnk)

    fn = (file_name or "").lower()
    if fn:
        for pat, lbl, rnk in patterns:
            if re.search(pat, fn):
                return (lbl, rnk)

    if width > 0 or height > 0:
        if height >= 1800 or width >= 3400:
            return ("4K", 2160)
        if height >= 1300 or width >= 2300:
            return ("1440p", 1440)
        if height >= 900 or width >= 1700:
            return ("1080p", 1080)
        if height >= 600 or width >= 1150:
            return ("720p", 720)
        if height >= 400 or width >= 700:
            return ("480p", 480)
        if height >= 300 or width >= 500:
            return ("360p", 360)
        return ("240p", 240)

    return ("", 0)

def detect_season_episode(file_name: str, caption: str) -> tuple:
    for txt in (caption or "", file_name or ""):
        if not txt:
            continue
        m = re.search(r"(?i)(?:season|s)\s*0*(\d{1,2})\s*[-._x\s]*(?:episode|ep|e)\s*0*(\d{1,4})", txt)
        if m:
            return (int(m.group(1)), int(m.group(2)), False)
        m_x = re.search(r"(?i)\b0*(\d{1,2})x0*(\d{1,4})\b", txt)
        if m_x:
            return (int(m_x.group(1)), int(m_x.group(2)), False)

    for txt in (caption or "", file_name or ""):
        if not txt:
            continue
        m_s = re.search(r"(?i)(?:^|[^a-z0-9])(?:season\s*0*(\d{1,2})|s0*(\d{1,2})(?:\s*(?:complete|full|pack))?)(?:[^a-z0-9]|$)", txt)
        if m_s:
            s_val = int(m_s.group(1) or m_s.group(2))
            m_e = re.search(r"(?i)(?:^|[^a-z0-9])(?:episode|ep|e)\s*0*(\d{1,4})(?:[^a-z0-9]|$)", txt)
            if m_e:
                return (s_val, int(m_e.group(1)), False)
            return (s_val, 0, True)

    for txt in (caption or "", file_name or ""):
        if not txt:
            continue
        m_e = re.search(r"(?i)(?:^|[^a-z0-9])(?:episode|ep|e)\s*0*(\d{1,4})(?:[^a-z0-9]|$)", txt)
        if m_e:
            return (0, int(m_e.group(1)), False)

    return (0, 0, False)

def format_part_title(content_type: str, part_num: int, quality: str, file_size: float, season: int = 0, is_season_complete: bool = False) -> str:
    if content_type == "movie":
        if quality:
            return f"Download {quality}"
        return f"Download ({round(file_size)} MB)"
    if content_type == "series":
        if is_season_complete and season > 0:
            q_txt = f" ({quality})" if quality else ""
            return f"Season {season:02d}{q_txt}"
        return f"Episode {part_num:02d}"
    return f"Part {part_num:02d}"

def upsert_movie_part(parts: list, new_part: dict, sort_parts: bool = False) -> tuple:
    parts = [dict(p) for p in parts]
    q = (new_part.get("quality") or "").strip().lower()
    replaced = False

    if q:
        for i, existing in enumerate(parts):
            if (existing.get("quality") or "").strip().lower() == q:
                p_num = existing.get("part_num", i + 1)
                updated = dict(new_part)
                updated["part_num"] = p_num
                updated["title"] = format_part_title("movie", p_num, new_part.get("quality", ""), new_part.get("file_size", 0))
                parts[i] = updated
                replaced = True
                action_label = f"{updated['title']} (আপডেট)"
                break

    if not replaced:
        next_num = max((p.get("part_num", 0) for p in parts), default=0) + 1
        added = dict(new_part)
        added["part_num"] = next_num
        added["title"] = format_part_title("movie", next_num, new_part.get("quality", ""), new_part.get("file_size", 0))
        parts.append(added)
        action_label = added["title"]

    if sort_parts:
        parts.sort(key=lambda p: (0 if p.get("quality_rank") else 1, p.get("quality_rank") or 0, p.get("file_size") or 0))
        for idx, p in enumerate(parts, start=1):
            p["part_num"] = idx
            p["title"] = format_part_title("movie", idx, p.get("quality", ""), p.get("file_size", 0))

    return parts, action_label, replaced

def clean_part_for_db(p: dict) -> dict:
    return {
        "part_num": p["part_num"],
        "title": p["title"],
        "file_id": p["file_id"],
        "message_id": p["message_id"],
        "file_size": p.get("file_size", 0),
        "duration": p.get("duration", 0),
        "quality": p.get("quality", ""),
        "quality_rank": p.get("quality_rank", 0),
        "season": p.get("season", 0),
        "ep_num": p.get("ep_num", p["part_num"]),
        "is_season_complete": bool(p.get("is_season_complete", False))
    }

def append_series_part(parts: list, raw_part: dict, series_mode: str, cur_season: int, ep_cursor: int) -> tuple:
    parts = [dict(p) for p in parts]
    next_pnum = max((p.get("part_num", 0) for p in parts), default=0) + 1
    q = raw_part.get("quality", "")
    sz = raw_part.get("file_size", 0)

    if series_mode == "season_complete":
        s_num = max(1, cur_season)
        item = dict(raw_part)
        item["part_num"] = next_pnum
        item["season"] = s_num
        item["ep_num"] = 0
        item["is_season_complete"] = True
        item["title"] = format_part_title("series", s_num, q, sz, season=s_num, is_season_complete=True)
        parts.append(clean_part_for_db(item))
        return parts, item["title"], s_num + 1, ep_cursor

    if series_mode == "auto":
        d_s, d_e, d_comp = detect_season_episode(raw_part.get("file_name", ""), raw_part.get("caption", ""))
        s_num = d_s if d_s > 0 else max(1, cur_season)
        if d_comp:
            item = dict(raw_part)
            item["part_num"] = next_pnum
            item["season"] = s_num
            item["ep_num"] = 0
            item["is_season_complete"] = True
            item["title"] = format_part_title("series", s_num, q, sz, season=s_num, is_season_complete=True)
            parts.append(clean_part_for_db(item))
            return parts, item["title"], s_num, ep_cursor
        if d_e > 0:
            ep_val = d_e
        else:
            existing_eps = [p.get("ep_num", p.get("part_num", 0)) for p in parts if p.get("season", 0) == s_num and not p.get("is_season_complete")]
            ep_val = (max(existing_eps) + 1) if existing_eps else max(1, ep_cursor)
        item = dict(raw_part)
        item["part_num"] = next_pnum
        item["season"] = s_num
        item["ep_num"] = ep_val
        item["is_season_complete"] = False
        item["title"] = format_part_title("series", ep_val, q, sz, season=s_num, is_season_complete=False)
        parts.append(clean_part_for_db(item))
        return parts, f"S{s_num:02d} • {item['title']}", s_num, ep_val + 1

    s_num = max(1, cur_season)
    ep_val = max(1, ep_cursor)
    item = dict(raw_part)
    item["part_num"] = next_pnum
    item["season"] = s_num
    item["ep_num"] = ep_val
    item["is_season_complete"] = False
    item["title"] = format_part_title("series", ep_val, q, sz, season=s_num, is_season_complete=False)
    parts.append(clean_part_for_db(item))
    return parts, f"S{s_num:02d} • {item['title']}", s_num, ep_val + 1

def sort_series_parts_order(parts: list) -> list:
    return sorted(parts, key=lambda p: (p.get("season", 0), 0 if p.get("is_season_complete") else 1, p.get("ep_num", p.get("part_num", 0)), p.get("part_num", 0)))

def build_publish_keyboard(vid_id: str, is_published: bool = False, content_type: str = "video", series_mode: str = "", cur_season: int = 1) -> InlineKeyboardMarkup:
    rows = []
    if content_type == "series" and series_mode in ("episode", "auto"):
        rows.append([InlineKeyboardButton(text=f"🔄 Season পরিবর্তন (বর্তমান: S{max(1, cur_season):02d})", callback_data=f"switch_season:{vid_id}")])
    if is_published:
        rows.append([InlineKeyboardButton(text="🟢 আপলোড সম্পন্ন", callback_data=f"finish_upload_silent:{vid_id}")])
    else:
        rows.append([InlineKeyboardButton(text="🟢 এখনই পাবলিশ করুন", callback_data=f"finish_upload:{vid_id}")])
        rows.append([InlineKeyboardButton(text="⏰ শিডিউল করুন (পরে পাবলিশ)", callback_data=f"schedule_upload:{vid_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

async def log_live_activity(text: str):
    try:
        await activity_col.insert_one({"text": text[:120], "created_at": datetime.now(timezone.utc)})
        ACTIVITY_CACHE["data"] = None
    except Exception:
        pass

def get_free_hour_status(cfg: dict) -> dict:
    if not cfg.get("free_hour_enabled"):
        return {"enabled": False, "active": False, "left_sec": 0, "next_sec": 0}
    try:
        hh, mm = [int(x) for x in str(cfg.get("free_hour_start", "21:00")).split(":")]
        dur = max(1, int(cfg.get("free_hour_duration", 30)))
    except Exception:
        hh, mm, dur = 21, 0, 30

    now_bd = bd_now()
    start_today = datetime(now_bd.year, now_bd.month, now_bd.day, hh, mm, tzinfo=BD_TZ)
    end_today = start_today + timedelta(minutes=dur)
    if start_today <= now_bd < end_today:
        return {"enabled": True, "active": True, "left_sec": int((end_today - now_bd).total_seconds()), "next_sec": 0}
    next_start = start_today if now_bd < start_today else (start_today + timedelta(days=1))
    return {"enabled": True, "active": False, "left_sec": 0, "next_sec": int((next_start - now_bd).total_seconds())}

def contains_forbidden_link(text: str) -> bool:
    if LINK_PATTERN.search(text):
        return True
    digits_only = re.sub(r"[\s\-().+]", "", text)
    if re.search(r"\d{9,}", digits_only):
        return True
    return False

def bd_now() -> datetime:
    return datetime.now(BD_TZ)

def format_bd_ampm(dt_utc: datetime) -> str:
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return dt_utc.astimezone(BD_TZ).strftime("%d %b %Y, %I:%M %p")

def hour_ampm_label(h: int) -> str:
    if h == 0:
        return "12 AM"
    if h < 12:
        return f"{h} AM"
    if h == 12:
        return "12 PM"
    return f"{h - 12} PM"

def parse_bd_ampm_time(text: str, base_date: date):
    bn_map = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
    s = (text or "").translate(bn_map).strip()
    now_bd = bd_now()

    rel_clean = re.sub(r"(?i)\s*(?:পর|পরে|later|from\s+now)\s*$", "", s).lstrip("+").strip()
    rel_m = re.match(
        r"(?i)^(?:(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours|ঘণ্টা|ঘন্টা))?"
        r"\s*(?:(\d+)\s*(?:m|min|mins|minute|minutes|মি|মিঃ|মিনিট))?$",
        rel_clean
    )
    if rel_clean and rel_m and (rel_m.group(1) or rel_m.group(2)):
        hrs_val = float(rel_m.group(1) or 0)
        mins_val = int(rel_m.group(2) or 0)
        total_mins = round(hrs_val * 60) + mins_val
        if total_mins <= 0:
            return None, False
        return now_bd + timedelta(minutes=total_mins), False

    day_offset_match = re.match(r"(?i)^(\d+)\s*d\s+(.+)$", s)
    if day_offset_match:
        days_add = int(day_offset_match.group(1))
        base_date = now_bd.date() + timedelta(days=days_add)
        s = day_offset_match.group(2).strip()

    date_match = re.match(r"^(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?\s+(.+)$", s)
    explicit_date = False
    if date_match:
        d_val, m_val = int(date_match.group(1)), int(date_match.group(2))
        y_raw = date_match.group(3)
        y_val = int(y_raw) if y_raw else now_bd.year
        if y_val < 100:
            y_val += 2000
        try:
            base_date = date(y_val, m_val, d_val)
            explicit_date = True
            s = date_match.group(4).strip()
        except ValueError:
            return None, False

    bn_period = ""
    bn_prefix_m = re.match(r"^(ভোর|সকাল|দুপুর|বিকাল|বিকেল|সন্ধ্যা|রাত)\s+(.+)$", s)
    if bn_prefix_m:
        bn_period = bn_prefix_m.group(1)
        s = bn_prefix_m.group(2).strip()

    s = re.sub(r"\s*টা\s*", ":", s)
    s = re.sub(r"\s*(?:মিনিট|মিঃ|মি)\s*$", "", s).strip()
    s = re.sub(r":$", "", s)

    tm = re.match(r"(?i)^(\d{1,2})(?:[:.\s](\d{1,2}))?\s*(am|pm)?$", s)
    if not tm:
        return None, False
    hr = int(tm.group(1))
    mn = int(tm.group(2) or 0)
    ampm = (tm.group(3) or "").lower()
    if mn < 0 or mn > 59:
        return None, False

    if not ampm and bn_period:
        if bn_period in ("ভোর", "সকাল"):
            ampm = "am"
        elif bn_period in ("দুপুর", "বিকাল", "বিকেল", "সন্ধ্যা"):
            ampm = "pm"
        elif bn_period == "রাত":
            ampm = "am" if (hr == 12 or 1 <= hr <= 5) else "pm"

    if ampm:
        if hr < 1 or hr > 12:
            return None, False
        if ampm == "am":
            hr = 0 if hr == 12 else hr
        else:
            hr = 12 if hr == 12 else hr + 12
    else:
        if hr < 0 or hr > 23:
            return None, False

    dt_bd = datetime(base_date.year, base_date.month, base_date.day, hr, mn, tzinfo=BD_TZ)
    shifted = False
    if not explicit_date and base_date == now_bd.date() and dt_bd <= now_bd:
        dt_bd = dt_bd + timedelta(days=1)
        shifted = True
    return dt_bd, shifted

def get_client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    xff = request.headers.get("x-forwarded-for", "")
    xri = request.headers.get("x-real-ip", "").strip()
    return cf_ip or (xff.split(",")[0].strip() if xff else "") or xri or (request.client.host if request.client else "")

def is_public_ip(ip: str) -> bool:
    try:
        obj = ipaddress.ip_address(ip)
        return not (obj.is_private or obj.is_loopback or obj.is_reserved or obj.is_multicast)
    except Exception:
        return False

async def resolve_and_save_country(uid: int, ip: str):
    if not is_public_ip(ip):
        return
    cached = IP_GEO_CACHE.get(ip)
    if cached:
        cc, cname = cached
    else:
        cc, cname = "", ""
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"https://ipwho.is/{ip}")
                d = r.json()
                if d.get("success"):
                    cc = (d.get("country_code") or "").upper()
                    cname = d.get("country") or ""
        except Exception:
            pass
        if not cc:
            try:
                async with httpx.AsyncClient(timeout=5) as client:
                    r = await client.get(f"http://ip-api.com/json/{ip}?fields=status,country,countryCode")
                    d = r.json()
                    if d.get("status") == "success":
                        cc = (d.get("countryCode") or "").upper()
                        cname = d.get("country") or ""
            except Exception:
                pass
        if cc:
            if len(IP_GEO_CACHE) > 2000:
                IP_GEO_CACHE.clear()
            IP_GEO_CACHE[ip] = (cc, cname)

    if cc:
        await users_col.update_one(
            {"user_id": uid},
            {"$set": {"country_code": cc, "country": cname or COUNTRY_NAMES.get(cc, cc), "last_ip": ip}}
        )
        GEO_USER_CACHE["data"] = None

# ---------------- REAL GROQ AI MODELS & FAILOVER ----------------
REAL_GROQ_CHAT_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "mixtral-8x7b-32768",
    "gemma2-9b-it"
]

async def get_active_groq_models(client: httpx.AsyncClient, key: str) -> list:
    if GROQ_MODELS_CACHE["models"] and time.time() < GROQ_MODELS_CACHE["expires"]:
        return GROQ_MODELS_CACHE["models"]
    try:
        r = await client.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}", "User-Agent": "Mozilla/5.0"}
        )
        if r.status_code == 200:
            items = (r.json() or {}).get("data") or []
            skip_words = ("whisper", "tts", "guard", "safeguard", "prompt-guard", "embed")
            chat_ids = [
                m["id"] for m in items
                if m.get("id") and m.get("active", True) and not any(sw in m["id"].lower() for sw in skip_words)
            ]
            prefer = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b", "gemma2"]
            def rank(mid: str):
                for i, p in enumerate(prefer):
                    if p in mid.lower():
                        return i
                return 99
            chat_ids.sort(key=rank)
            if chat_ids:
                GROQ_MODELS_CACHE["models"] = chat_ids[:4]
                GROQ_MODELS_CACHE["expires"] = time.time() + 600
                return GROQ_MODELS_CACHE["models"]
    except Exception:
        pass
    return REAL_GROQ_CHAT_MODELS

async def call_groq_chat(keys: list, sys_prompt: str, history_msgs: list, max_tokens: int = 300, temperature: float = 0.85):
    n_keys = len(keys)
    start_idx = AI_STATE["key_idx"] % n_keys
    last_err = ""
    async with httpx.AsyncClient(timeout=15) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            models = await get_active_groq_models(client, key)
            for mdl in models:
                try:
                    body_json = {
                        "model": mdl,
                        "messages": [{"role": "system", "content": sys_prompt}, *history_msgs],
                        "temperature": temperature,
                        "max_tokens": max_tokens
                    }
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {key}",
                            "Content-Type": "application/json",
                            "User-Agent": "Mozilla/5.0"
                        },
                        json=body_json
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        txt = (data["choices"][0]["message"]["content"] or "").strip()
                        txt = re.sub(r"<think>[\s\S]*?</think>", "", txt).strip()
                        if txt:
                            AI_STATE["key_idx"] = (idx + 1) % n_keys
                            AI_STATE["last_error"] = ""
                            return txt, "", mdl
                    else:
                        last_err = f"Key #{idx+1} ({mdl}) -> HTTP {resp.status_code}"
                        if resp.status_code in (401, 403, 429):
                            break
                except Exception as ex:
                    last_err = f"Key #{idx+1} ({mdl}) -> {ex}"
    AI_STATE["last_error"] = last_err
    return "", last_err, ""

async def get_catalog_for_ai(include_18: bool = False) -> list:
    if not include_18 and AI_CATALOG_CACHE["items"] and time.time() < AI_CATALOG_CACHE["expires"]:
        return AI_CATALOG_CACHE["items"]
    q_filter = {"is_published": {"$ne": False}}
    if include_18:
        q_filter["is_18"] = True
    else:
        q_filter["is_18"] = {"$ne": True}
    docs = await videos_col.find(
        q_filter,
        {"serial_num": 1, "title": 1, "content_type": 1, "category_name": 1}
    ).sort("created_at", -1).limit(80).to_list(80)
    items = [
        {
            "serial": d.get("serial_num", 0),
            "title": d.get("title", ""),
            "type": d.get("content_type", "video"),
            "cat": d.get("category_name", "")
        }
        for d in docs
    ]
    if not include_18:
        AI_CATALOG_CACHE["items"] = items
        AI_CATALOG_CACHE["expires"] = time.time() + 60
    return items

async def ai_smart_movie_search(q: str, allow_18: bool, cfg: dict) -> list:
    keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
    if not keys or len(q.strip()) < 2:
        return []
    cache_key = (q.strip().lower(), bool(allow_18))
    cached = AI_SEARCH_CACHE.get(cache_key)
    if cached and time.time() < cached["expires"]:
        return cached["docs"]

    catalog = await get_catalog_for_ai(include_18=allow_18)
    catalog_txt = "\n".join(
        f"#{c['serial']} | {c['title']} ({c['type']}{' - ' + c['cat'] if c['cat'] else ''})"
        for c in catalog[:60]
    )
    sys_prompt = (
        "You are a movie/series search translator for a Bengali/English database. "
        "The user typed a query (possibly in Bengali, Banglish, or misspelled English). "
        "Given the catalog below, return ONLY valid JSON with two keys:\n"
        '{"serials": [list of matching integer serial numbers from catalog], "keywords": [list of 2-4 English title keywords translated from user query]}\n'
        "No extra text."
    )
    user_msg = f"User query: {q}\n\nCatalog:\n{catalog_txt or 'Empty'}"
    raw_txt, _, _ = await call_groq_chat(keys, sys_prompt, [{"role": "user", "content": user_msg}], max_tokens=160, temperature=0.2)
    if not raw_txt:
        return []

    serials, keywords = [], []
    m_json = re.search(r"\{[\s\S]*\}", raw_txt)
    if m_json:
        try:
            parsed = json.loads(m_json.group(0))
            for s in (parsed.get("serials") or []):
                if isinstance(s, int) or (isinstance(s, str) and s.isdigit()):
                    serials.append(int(s))
            for k in (parsed.get("keywords") or []):
                if isinstance(k, str) and len(k.strip()) >= 2:
                    keywords.append(k.strip())
        except Exception:
            pass

    or_clauses = []
    if serials:
        or_clauses.append({"serial_num": {"$in": serials}})
    if keywords:
        safe_kw = "|".join(re.escape(k) for k in keywords[:5])
        or_clauses.append({"title": {"$regex": safe_kw, "$options": "i"}})
    if not or_clauses:
        return []

    db_q = {
        "is_published": {"$ne": False},
        "is_18": True if allow_18 else {"$ne": True},
        "$or": or_clauses
    }
    docs = await videos_col.find(db_q).sort("created_at", -1).limit(16).to_list(16)
    if len(AI_SEARCH_CACHE) > 200:
        AI_SEARCH_CACHE.clear()
    AI_SEARCH_CACHE[cache_key] = {"docs": docs, "expires": time.time() + 90}
    return docs

async def maybe_trigger_ai_reply(user_name: str, user_text: str):
    lock = get_ai_lock()
    if lock.locked():
        return
    async with lock:
        try:
            cfg = await get_cached_settings()
            if not cfg.get("chat_enabled", True) or not cfg.get("ai_chat_enabled", True):
                return
            keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
            if not keys:
                return

            cooldown = max(3, int(cfg.get("ai_cooldown_sec", 8)))
            if (time.time() - AI_STATE["last_reply_ts"]) < cooldown:
                return

            bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
            bot_style = (cfg.get("ai_bot_style") or "মিষ্টি, মজার ও হালকা রোমান্টিক").strip()
            bot_avatar = (cfg.get("ai_bot_avatar") or "").strip()

            catalog = await get_catalog_for_ai(include_18=False)
            catalog_lines = ", ".join(
                f"#{c['serial']} {c['title']} ({c['cat'] or c['type']})"
                for c in catalog[:35]
            )

            recent_docs = await chat_col.find().sort("created_at", -1).limit(6).to_list(6)
            recent_docs.reverse()
            history_msgs = []
            for d in recent_docs:
                t = (d.get("text") or "").strip()
                if not t:
                    continue
                if d.get("role") == "ai":
                    history_msgs.append({"role": "assistant", "content": t})
                else:
                    history_msgs.append({"role": "user", "content": f"[{d.get('name', 'User')}]: {t}"})

            if not recent_docs:
                history_msgs.append({"role": "user", "content": f"[{user_name}]: {user_text}"})

            sys_prompt = (
                f"You are '{bot_name}', a real, playful, charming Bangladeshi girl chatting casually in Bengali inside a Telegram movie app group chat. "
                f"Personality/Vibe: {bot_style}. "
                f"Available movies/series in our app (NEVER invent any title/serial outside this list): [{catalog_lines or 'No movies yet'}].\n"
                f"STRICT RULES:\n"
                f"1) You are a real friend, NOT an AI or support bot. NEVER say 'ধন্যবাদ', 'দুঃখিত', 'আপনি', 'আর কী বলতে চান', or 'সাহায্য'.\n"
                f"2) Always talk casually using 'তুমি' like real Bangladeshi friends chatting.\n"
                f"3) Your reply MUST begin immediately with @{user_name} at the very first word, followed by a direct, natural reaction to what '{user_name}' just said (1-2 short sentences, max 30 words).\n"
                f"4) If '{user_name}' asks about a movie/series, check the Available list above: if found, tell them the exact #serial and title to search in the Search bar; if NOT found, tell them to click the '📩 Request' button!\n"
                f"5) Write ONLY in spoken Bangladeshi Bengali with 1-2 fitting emojis."
            )

            ai_reply, _, _ = await call_groq_chat(keys, sys_prompt, history_msgs)
            if not ai_reply:
                return

            ai_reply = re.sub(r"^\[.*?\]:\s*", "", ai_reply).strip()
            if not ai_reply.startswith(f"@{user_name}"):
                ai_reply = re.sub(rf"\s*@{re.escape(user_name)}[,!:\s]*", " ", ai_reply).strip()
                ai_reply = f"@{user_name} {ai_reply}".strip()
            ai_reply = ai_reply[:350]
            if not ai_reply:
                return

            await chat_col.insert_one({
                "user_id": -1,
                "name": bot_name[:28],
                "role": "ai",
                "avatar": bot_avatar,
                "reply_to_name": user_name[:28],
                "reply_to_text": user_text[:80],
                "text": ai_reply,
                "created_at": datetime.now(timezone.utc)
            })
            AI_STATE["last_reply_ts"] = time.time()
            clear_chat_cache()
        except Exception as e:
            AI_STATE["last_error"] = str(e)

# ---------------- FSM STATES ----------------
class UploadState(StatesGroup):
    waiting_type = State()
    waiting_category = State()
    waiting_thumb = State()
    waiting_title = State()
    waiting_series_mode = State()
    waiting_season_num = State()
    waiting_ep_start = State()
    waiting_existing_select = State()
    waiting_old_search = State()
    batch_parts = State()
    waiting_batch_season_num = State()
    waiting_batch_ep_start = State()
    waiting_schedule_day = State()
    waiting_schedule_time = State()

class SupportReplyState(StatesGroup):
    waiting_reply = State()

# ---------------- ANALYTICS & VISIT TRACKING ----------------
async def track_analytics(method: str, country_code: str = ""):
    key_map = {"ad": "monetag", "monetag": "monetag", "direct": "direct", "coin": "coin", "coin_all": "coin", "ad_all": "monetag", "share": "share", "vip": "vip"}
    field = key_map.get(method, "other")
    now_bd = bd_now()
    today_bd = now_bd.strftime("%Y-%m-%d")
    hr = f"{now_bd.hour:02d}"
    inc_doc = {field: 1, f"hours.{hr}": 1}
    if country_code:
        inc_doc[f"countries.{country_code}"] = 1
        if country_code in HIGH_CPM_CODES:
            inc_doc[f"high_cpm_hours.{hr}"] = 1
    await analytics_col.update_one({"date": today_bd}, {"$inc": inc_doc}, upsert=True)

async def track_visit_time_geo(country_code: str = ""):
    now_bd = bd_now()
    today_bd = now_bd.strftime("%Y-%m-%d")
    hr = f"{now_bd.hour:02d}"
    inc_doc = {f"hours.{hr}": 1}
    if country_code:
        inc_doc[f"countries.{country_code}"] = 1
        if country_code in HIGH_CPM_CODES:
            inc_doc[f"high_cpm_hours.{hr}"] = 1
    await analytics_col.update_one({"date": today_bd}, {"$inc": inc_doc}, upsert=True)

# ---------------- OPTIMIZED DUAL CDN IMAGE PROCESSING & UPLOADER ----------------
def process_image_bytes_to_webp(raw_bytes: bytes) -> bytes:
    bio = io.BytesIO(raw_bytes)
    img = Image.open(bio).convert("RGB")
    img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    target_w, target_h = 1280, 720

    bg = img.copy()
    bg_ratio = max(target_w / bg.width, target_h / bg.height)
    bg = bg.resize((max(1, int(bg.width * bg_ratio)), max(1, int(bg.height * bg_ratio))), Image.Resampling.LANCZOS)
    left = max(0, (bg.width - target_w) // 2)
    top = max(0, (bg.height - target_h) // 2)
    bg = bg.crop((left, top, left + target_w, top + target_h)).filter(ImageFilter.GaussianBlur(22))

    fg_ratio = min(target_w / img.width, target_h / img.height)
    fg = img.resize((max(1, int(img.width * fg_ratio)), max(1, int(img.height * fg_ratio))), Image.Resampling.LANCZOS)
    fg = fg.filter(ImageFilter.UnsharpMask(radius=1.1, percent=110, threshold=2))
    fg = ImageEnhance.Brightness(fg).enhance(1.03)
    fg = ImageEnhance.Contrast(fg).enhance(1.05)
    fg = ImageEnhance.Color(fg).enhance(1.06)
    bg.paste(fg, ((target_w - fg.width) // 2, (target_h - fg.height) // 2))

    out = io.BytesIO()
    bg.save(out, format="JPEG", quality=85, optimize=True)
    res_bytes = out.getvalue()
    del img, bg, fg
    gc.collect()
    return res_bytes

async def upload_webp_to_imgbb(img_bytes: bytes) -> str:
    keys = [k.strip() for k in (IMGBB_API_KEY or "").split(",") if k.strip()]
    if not keys:
        raise RuntimeError("IMGBB_API_KEY missing")
    last_err = "ImgBB failed"
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=CDN_HEADERS) as client:
        for key in keys:
            try:
                resp = await client.post(
                    "https://api.imgbb.com/1/upload",
                    data={"key": key},
                    files={"image": ("thumb.jpg", io.BytesIO(img_bytes), "image/jpeg")}
                )
                if resp.status_code != 200:
                    last_err = f"ImgBB HTTP {resp.status_code}"
                    continue
                try:
                    data = resp.json()
                except Exception:
                    last_err = "ImgBB returned non-JSON response"
                    continue
                if data.get("success") and "data" in data:
                    return data["data"]["url"]
                last_err = (data.get("error") or {}).get("message") or "ImgBB error"
            except Exception as ex:
                last_err = str(ex)
    raise RuntimeError(last_err)

async def upload_to_catbox(img_bytes: bytes) -> str:
    catbox_headers = {
        **CDN_HEADERS,
        "Origin": "https://catbox.moe",
        "Referer": "https://catbox.moe/"
    }
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=catbox_headers) as client:
        data = {"reqtype": "fileupload"}
        files = {"fileToUpload": ("thumb.jpg", io.BytesIO(img_bytes), "image/jpeg")}
        resp = await client.post("https://catbox.moe/user/api.php", data=data, files=files)
        res_text = resp.text.strip()
        if resp.status_code == 200 and res_text.startswith("http"):
            return res_text
        raise RuntimeError(f"Catbox HTTP {resp.status_code}: {res_text[:80]}")

async def upload_to_any_cdn(img_bytes: bytes) -> str:
    errors = []
    if IMGBB_API_KEY:
        try:
            return await upload_webp_to_imgbb(img_bytes)
        except Exception as e:
            errors.append(f"ImgBB: {e}")
            print(f"[CDN Failover] ImgBB error: {e}. Switching to Catbox Backup...")

    try:
        return await upload_to_catbox(img_bytes)
    except Exception as e:
        errors.append(f"Catbox: {e}")
        print(f"[CDN Failover] Catbox error: {e}")
        raise RuntimeError(" | ".join(errors) or "All external image servers are currently busy.")

async def process_and_upload_thumb(file_id: str) -> str:
    file = await bot.get_file(file_id)
    bio = io.BytesIO()
    await bot.download_file(file.file_path, bio)
    processed_bytes = await asyncio.to_thread(process_image_bytes_to_webp, bio.getvalue())
    return await upload_to_any_cdn(processed_bytes)

# ---------------- BULLETPROOF NOTIFICATION DISPATCHER ----------------
async def send_channel_notification(video_doc: dict):
    cfg = await get_cached_settings()
    notif_ch = str(cfg.get("notification_channel_id", "")).strip()
    if not notif_ch:
        return

    target_channel = int(notif_ch) if (notif_ch.startswith("-100") or notif_ch.lstrip("-").isdigit()) else notif_ch

    vid_id = str(video_doc["_id"])
    s_num = video_doc.get("serial_num", 0)
    s_tag = f"#{s_num:02d} • " if s_num else ""
    parts = video_doc.get("parts", [])
    parts_count = len(parts)
    ctype = video_doc.get("content_type", "video")

    safe_title = html.escape(str(video_doc.get("title", "Untitled Movie")))
    raw_title = str(video_doc.get("title", "Untitled Movie"))

    cat_name = html.escape(str(video_doc.get("category_name", "")))
    cat_line = f"📂 <b>Category:</b> {cat_name}\n" if cat_name else ""

    if ctype == "movie":
        quals = [html.escape(str(q)) for q in dict.fromkeys(p.get("quality") for p in parts if p.get("quality"))]
        info_line = f"🎞️ <b>Quality:</b> {' • '.join(quals) if quals else f'{parts_count:02d} Files'}\n"
    elif ctype == "series":
        seasons = sorted({p.get("season", 0) for p in parts if p.get("season", 0) > 0})
        all_comp = bool(parts) and all(p.get("is_season_complete") for p in parts)
        if seasons and all_comp:
            info_line = f"📺 <b>Seasons:</b> {seasons[0]:02d} - {seasons[-1]:02d} ({parts_count:02d} টি)\n"
        elif len(seasons) > 1:
            info_line = f"📺 <b>Seasons:</b> {seasons[0]:02d} - {seasons[-1]:02d} ({parts_count:02d} Episodes)\n"
        elif len(seasons) == 1:
            ep_nums = [p.get("ep_num") or p.get("part_num", 1) for p in parts]
            ep_range = f"{min(ep_nums):02d}" if min(ep_nums) == max(ep_nums) else f"{min(ep_nums):02d} - {max(ep_nums):02d}"
            info_line = f"📺 <b>Season {seasons[0]:02d}:</b> Episodes {ep_range} ({parts_count:02d} টি)\n"
        else:
            info_line = f"📺 <b>Total Episodes:</b> {parts_count:02d}\n"
    else:
        info_line = f"🎞️ <b>Total Parts:</b> {parts_count:02d}\n"

    caption_html = (
        f"🎬 <b>{s_tag}{safe_title}</b>\n\n"
        f"{cat_line}{info_line}"
        f"🔥 <b>Status:</b> New Upload"
    )

    plain_cat_name = str(video_doc.get("category_name", "")).strip()
    plain_cat_line = f"📂 Category: {plain_cat_name}\n" if plain_cat_name else ""
    caption_plain = (
        f"🎬 {s_tag}{raw_title}\n\n"
        f"{plain_cat_line}"
        f"🔥 Status: New Upload"
    )

    global BOT_USERNAME
    if not BOT_USERNAME:
        try:
            me = await bot.get_me()
            BOT_USERNAME = me.username or ""
        except Exception:
            pass

    buttons = [[
        InlineKeyboardButton(
            text=cfg.get("watch_btn_text", "🟢 Watch Now"),
            url=f"https://t.me/{BOT_USERNAME}?start=vid_{vid_id}"
        )
    ]]
    if cfg.get("tutorial_btn_url") and str(cfg["tutorial_btn_url"]).strip().startswith("http"):
        buttons.append([InlineKeyboardButton(
            text=cfg.get("tutorial_btn_text", "🟡 কিভাবে ভিডিও দেখবেন?"),
            url=str(cfg["tutorial_btn_url"]).strip()
        )])
    if cfg.get("custom_btn_url") and str(cfg["custom_btn_url"]).strip().startswith("http"):
        buttons.append([InlineKeyboardButton(
            text=cfg.get("custom_btn_text", "🔵 আমাদের চ্যানেলে জয়েন করুন"),
            url=str(cfg["custom_btn_url"]).strip()
        )])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    photo_candidates = []
    if video_doc.get("thumb_file_id"):
        photo_candidates.append(video_doc["thumb_file_id"])
    if video_doc.get("thumbnail"):
        photo_candidates.append(video_doc["thumbnail"])

    sent_success = False
    for photo_src in photo_candidates:
        try:
            await bot.send_photo(
                chat_id=target_channel,
                photo=photo_src,
                caption=caption_html,
                parse_mode="HTML",
                reply_markup=kb
            )
            sent_success = True
            break
        except Exception as e_p:
            print(f"[Notif Warning] Photo send failed ({e_p}). Trying alternate...")

    if not sent_success:
        try:
            await bot.send_message(
                chat_id=target_channel,
                text=caption_html,
                parse_mode="HTML",
                reply_markup=kb
            )
        except Exception as e_txt:
            print(f"[Notif Warning] HTML Text message failed: {e_txt}. Sending as plain text...")
            try:
                await bot.send_message(
                    chat_id=target_channel,
                    text=caption_plain,
                    parse_mode=None,
                    reply_markup=kb
                )
            except Exception as e_crit:
                print(f"[Notif Critical Error] All notification attempts failed: {e_crit}")

async def repost_video_doc(vid: dict, now: datetime):
    set_fields = {
        "is_published": True,
        "last_viewed_at": now,
        "last_reposted_at": now,
        "created_at": now
    }
    if not vid.get("original_created_at"):
        set_fields["original_created_at"] = vid.get("created_at", now)

    await videos_col.update_one(
        {"_id": vid["_id"]},
        {
            "$set": set_fields,
            "$inc": {"repost_count": 1},
            "$unset": {"publish_at": ""}
        }
    )
    clear_feed_cache()
    await send_channel_notification(vid)

async def log_bot_msg(chat_id: int, message_id: int):
    cfg = await get_cached_settings()
    hours = cfg.get("auto_delete_hours", 6)
    if hours <= 0:
        return
    await bot_msgs_col.insert_one({
        "chat_id": chat_id,
        "message_id": message_id,
        "delete_at": datetime.now(timezone.utc) + timedelta(hours=hours)
    })

async def get_missing_channels(uid: int, cfg: dict) -> list:
    missing = []
    for raw_ch in cfg.get("force_channels", []):
        ch_id = raw_ch["id"] if isinstance(raw_ch, dict) else str(raw_ch).strip()
        if not ch_id:
            continue
        target = int(ch_id) if (ch_id.startswith("-100") or ch_id.lstrip("-").isdigit()) else ch_id
        try:
            member = await bot.get_chat_member(target, uid)
            if member.status in ["left", "kicked"]:
                chat = await bot.get_chat(target)
                url = f"https://t.me/{chat.username}" if chat.username else (chat.invite_link or "")
                if not url:
                    try:
                        url = await bot.export_chat_invite_link(target)
                    except Exception:
                        url = f"https://t.me/{BOT_USERNAME}"
                missing.append({"id": ch_id, "name": chat.title or "আমাদের চ্যানেল", "url": url})
        except Exception:
            pass
    return missing

async def deliver_or_force_join(uid: int, vid: dict, part: dict, cfg: dict):
    vid_id = str(vid["_id"])
    part_label = f"Season {part['season']:02d} • {part['title']}" if (part.get("season") and not part.get("is_season_complete")) else part["title"]
    safe_v_title = html.escape(str(vid.get("title", "")))
    safe_p_label = html.escape(str(part_label))

    missing = await get_missing_channels(uid, cfg)
    if missing:
        btns = [[InlineKeyboardButton(text=f"🔵 {ch['name']} (Join)", url=ch["url"])] for ch in missing]
        btns.append([InlineKeyboardButton(text="🟢 ✅ জয়েন করেছি — ভিডিও নিন", callback_data=f"verify_fj_{vid_id}_{part['part_num']}")])
        kb = InlineKeyboardMarkup(inline_keyboard=btns)
        cap = (
            f"🎬 <b>আপনার ভিডিওটি আনলক হয়েছে!</b>\n"
            f"🎞️ <b>{safe_v_title} - {safe_p_label}</b>\n\n"
            f"🔒 ভিডিওটি পেতে নিচের চ্যানেলে জয়েন করে <b>জয়েন করেছি</b> বাটনে ক্লিক করুন 👇"
        )
        photo_to_send = vid.get("thumb_file_id") or vid.get("thumbnail")
        try:
            if photo_to_send:
                sent = await bot.send_photo(uid, photo=photo_to_send, caption=cap, parse_mode="HTML", reply_markup=kb)
            else:
                sent = await bot.send_message(uid, text=cap, parse_mode="HTML", reply_markup=kb)
            await log_bot_msg(uid, sent.message_id)
        except TelegramForbiddenError:
            await users_col.update_one({"user_id": uid}, {"$set": {"is_blocked": True}})
            raise
        return

    del_hours = cfg.get("auto_delete_hours", 6)
    warn_txt = f"\n\n⚠️ <i>সতর্কতা: এই ভিডিওটি আগামী {del_hours} ঘণ্টা পর অটোমেটিক ডিলিট হয়ে যাবে।</i>" if del_hours > 0 else ""
    parts_list = vid.get("parts", [])
    ctype = vid.get("content_type", "video")
    dm_btns = [[InlineKeyboardButton(text="🟢 আরও ভিডিও দেখুন", web_app=WebAppInfo(url=MINI_APP_URL))]]

    cur_idx = next((i for i, p in enumerate(parts_list) if p.get("part_num") == part["part_num"]), -1)
    if cur_idx != -1 and cur_idx + 1 < len(parts_list):
        next_p = parts_list[cur_idx + 1]
        if ctype == "series":
            next_lbl = f"🟡 পরের এপিসোড ({next_p['title']})"
        elif ctype == "movie":
            next_lbl = "🟡 অন্য কোয়ালিটি দেখুন"
        else:
            next_lbl = f"🟡 পরের পার্ট ({next_p['title']})"
        dm_btns.append([InlineKeyboardButton(text=next_lbl, web_app=WebAppInfo(url=f"{MINI_APP_URL}?vid={vid_id}"))])
    kb = InlineKeyboardMarkup(inline_keyboard=dm_btns)
    cap = f"🎬 <b>{safe_v_title}</b>\n🎞️ <b>{safe_p_label}</b>{warn_txt}"

    try:
        sent = await bot.copy_message(
            chat_id=uid,
            from_chat_id=STORAGE_CHANNEL_ID,
            message_id=part["message_id"],
            caption=cap,
            parse_mode="HTML",
            protect_content=vid.get("protect_content", False),
            reply_markup=kb
        )
        await log_bot_msg(uid, sent.message_id)
    except TelegramForbiddenError:
        await users_col.update_one({"user_id": uid}, {"$set": {"is_blocked": True}})
        raise
    except Exception as primary_err:
        backup_token = cfg.get("backup_bot_token", "").strip()
        if not backup_token:
            raise primary_err
        b_bot = Bot(token=backup_token)
        try:
            await b_bot.copy_message(
                chat_id=uid,
                from_chat_id=STORAGE_CHANNEL_ID,
                message_id=part["message_id"],
                caption=cap,
                parse_mode="HTML",
                protect_content=vid.get("protect_content", False),
                reply_markup=kb
            )
        finally:
            await b_bot.session.close()

def build_start_keyboard(cfg: dict, vid_id: str = None) -> InlineKeyboardMarkup:
    app_url = f"{MINI_APP_URL}?vid={vid_id}" if vid_id else MINI_APP_URL
    rows = [[
        InlineKeyboardButton(text=cfg.get("watch_btn_text", "🟢 Watch Now"), web_app=WebAppInfo(url=app_url))
    ]]
    row2 = []
    if cfg.get("main_channel_url"):
        row2.append(InlineKeyboardButton(text=cfg.get("main_channel_name", "🔵 মেইন চ্যানেল"), url=cfg["main_channel_url"]))
    if cfg.get("request_channel_url"):
        row2.append(InlineKeyboardButton(text=cfg.get("request_channel_name", "🟡 রিকোয়েস্ট চ্যানেল"), url=cfg["request_channel_url"]))
    if row2:
        rows.append(row2)
    rows.append([
        InlineKeyboardButton(text="🎁 রেফারেল করুন (কয়েন আয়)", callback_data="my_ref")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)

# ---------------- TELEGRAM BOT HANDLERS ----------------
@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    args = message.text.split()
    payload = args[1] if len(args) > 1 else ""

    ref_by = None
    target_vid_id = None
    if "_ref_" in payload:
        parts = payload.split("_ref_")
        if parts[0].startswith("vid_"):
            target_vid_id = parts[0].replace("vid_", "")
        try:
            r_id = int(parts[1])
            if r_id != uid:
                ref_by = r_id
        except Exception:
            pass
    elif payload.startswith("ref_"):
        try:
            r_id = int(payload.replace("ref_", ""))
            if r_id != uid:
                ref_by = r_id
        except Exception:
            pass
    elif payload.startswith("vid_"):
        target_vid_id = payload.replace("vid_", "")

    cfg = await get_cached_settings()
    existing = await users_col.find_one({"user_id": uid})
    now = datetime.now(timezone.utc)
    welcome_bonus = int(cfg.get("welcome_bonus_coins", 20)) if ref_by else 0

    if not existing:
        await users_col.insert_one({
            "user_id": uid,
            "name": message.from_user.full_name,
            "username": message.from_user.username or "",
            "coins": welcome_bonus,
            "vip_until": None,
            "referred_by": ref_by,
            "weekly_refs": 0,
            "total_refs": 0,
            "completed_tasks": [],
            "ad_all_progress": {},
            "is_blocked": False,
            "last_checkin": None,
            "last_mystery": None,
            "last_active": now,
            "created_at": now
        })
        if ref_by:
            ref_reward = int(cfg.get("referral_coin_reward", 20))
            await users_col.update_one(
                {"user_id": ref_by},
                {"$inc": {"coins": ref_reward, "weekly_refs": 1, "total_refs": 1}}
            )
            LEADERBOARD_CACHE["data"] = None
            inviter = await users_col.find_one({"user_id": ref_by})
            inv_target = max(1, int(cfg.get("invites_for_vip", 3)))
            if inviter and inviter.get("total_refs", 0) > 0 and (inviter["total_refs"] % inv_target == 0):
                base = inviter["vip_until"].replace(tzinfo=timezone.utc) if (inviter.get("vip_until") and inviter["vip_until"].replace(tzinfo=timezone.utc) > now) else now
                new_vip = base + timedelta(days=1)
                await users_col.update_one({"user_id": ref_by}, {"$set": {"vip_until": new_vip}})
                await log_live_activity(f"🎉 {inviter.get('name', 'User')[:15]} মাত্র {inv_target} জনকে ইনভাইট করে 👑 VIP জিতেছে!")
    else:
        await users_col.update_one(
            {"user_id": uid},
            {"$set": {"last_active": now, "name": message.from_user.full_name, "is_blocked": False}}
        )

    if target_vid_id and ObjectId.is_valid(target_vid_id):
        vid = await videos_col.find_one({"_id": ObjectId(target_vid_id), "is_published": {"$ne": False}})
        if vid:
            kb = build_start_keyboard(cfg, vid_id=target_vid_id)
            safe_title = html.escape(str(vid.get("title", "")))
            cap = (
                f"🎬 <b>{safe_title}</b>\n"
                f"🎞️ <b>মোট ফাইল:</b> {len(vid.get('parts', [])):02d}\n\n"
                f"👇 নিচের <b>Watch Now</b> বাটনে ক্লিক করে ভিডিওটি দেখুন:"
            )
            photo_to_send = vid.get("thumb_file_id") or vid.get("thumbnail")
            if photo_to_send:
                sent = await message.answer_photo(photo_to_send, caption=cap, parse_mode="HTML", reply_markup=kb)
            else:
                sent = await message.answer(cap, parse_mode="HTML", reply_markup=kb)
            await log_bot_msg(uid, sent.message_id)
            return

    app_name = cfg.get("app_name", "VideoVault")
    kb = build_start_keyboard(cfg)
    bonus_note = f"\n🎁 ওয়েলকাম গিফট হিসেবে আপনি পেয়েছেন <b>+{welcome_bonus} কয়েন</b>!" if (not existing and welcome_bonus > 0) else ""
    sent = await message.answer(
        f"👋 স্বাগতম <b>{html.escape(message.from_user.first_name)}</b>!{bonus_note}\n\n"
        f"✨ <b>{html.escape(app_name)}</b>-এ আপনাকে স্বাগতম। নিচের বাটনে ক্লিক করে ভিডিও দেখুন 👇",
        parse_mode="HTML", reply_markup=kb
    )
    await log_bot_msg(uid, sent.message_id)

@dp.callback_query(F.data.startswith("verify_fj_"))
async def cb_verify_fj(call: types.CallbackQuery):
    parts_data = call.data.split("_")
    vid_id, part_num = parts_data[2], int(parts_data[3])
    uid = call.from_user.id
    cfg = await get_cached_settings()
    missing = await get_missing_channels(uid, cfg)
    if missing:
        await safe_call_answer(call, "⚠️ আপনি এখনো চ্যানেলে জয়েন করেননি! আগে জয়েন করুন।", show_alert=True)
        return
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    part = next((p for p in vid.get("parts", []) if p["part_num"] == part_num), None) if vid else None
    if not vid or not part:
        await safe_call_answer(call, "ভিডিও পাওয়া যায়নি!", show_alert=True)
        return
    try:
        await call.message.delete()
    except Exception:
        pass
    await deliver_or_force_join(uid, vid, part, cfg)
    await safe_call_answer(call, "✅ ভেরিফাই সফল!")

@dp.callback_query(F.data == "my_ref")
async def cb_my_ref(call: types.CallbackQuery):
    uid = call.from_user.id
    cfg = await get_cached_settings()
    reward = cfg.get("referral_coin_reward", 20)
    w_bonus = cfg.get("welcome_bonus_coins", 20)
    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={urllib.parse.quote(f'🔥 দারুণ সব মুভি দেখতে জয়েন করুন! পাবেন +{w_bonus} কয়েন ফ্রি!')}"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚀 বন্ধুদের শেয়ার করুন", url=share_url)]])
    sent = await call.message.answer(
        f"🎁 <b>আপনার রেফারেল লিংক:</b>\n<code>{ref_link}</code>\n\n"
        f"প্রতি রেফারে আপনি পাবেন <b>+{reward} কয়েন</b> ও বন্ধু পাবে <b>+{w_bonus} কয়েন</b>!",
        parse_mode="HTML", reply_markup=kb
    )
    await log_bot_msg(uid, sent.message_id)
    await safe_call_answer(call)

# ---------------- ADMIN SUPPORT REPLY HANDLERS ----------------
@dp.callback_query(F.data.startswith("sup_reply_"))
async def cb_sup_reply(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        return
    target_uid = int(call.data.replace("sup_reply_", ""))
    await state.set_state(SupportReplyState.waiting_reply)
    await state.update_data(reply_uid=target_uid)
    await call.message.reply(f"✏️ ইউজার <code>{target_uid}</code>-কে পাঠানোর জন্য উত্তর লিখুন:", parse_mode="HTML")
    await safe_call_answer(call)

@dp.message(SupportReplyState.waiting_reply)
async def handle_admin_support_reply(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    data = await state.get_data()
    target_uid = data.get("reply_uid")
    await state.clear()
    try:
        if message.photo:
            await bot.send_photo(
                target_uid,
                photo=message.photo[-1].file_id,
                caption=f"💬 <b>সাপোর্ট উত্তর:</b>\n\n{html.escape(message.caption or '')}",
                parse_mode="HTML"
            )
        else:
            await bot.send_message(
                target_uid,
                text=f"💬 <b>সাপোর্ট উত্তর:</b>\n\n{html.escape(message.text or '')}",
                parse_mode="HTML"
            )
        await message.reply("✅ উত্তর ইউজারের কাছে পাঠানো হয়েছে!")
    except Exception as e:
        await message.reply(f"❌ পাঠানো যায়নি: {e}")

# ---------------- BULK QUEUE & FLOOD-SAFE ADMIN VIDEO UPLOAD ----------------
def is_video_message(m: types.Message) -> bool:
    if m.video:
        return True
    if m.document and (m.document.mime_type or "").startswith("video/"):
        return True
    return False

def get_upload_tracker(uid: int, chat_id: int, mode: str, target_vid_id: str = "") -> dict:
    key = (uid, mode, target_vid_id or "")
    tracker = UPLOAD_TRACKERS.get(key)
    if tracker is None:
        tracker = {
            "key": key,
            "uid": uid,
            "chat_id": chat_id,
            "mode": mode,
            "target_vid_id": target_vid_id or "",
            "status_msg_id": None,
            "total": 0,
            "done": 0,
            "failed": 0,
            "replaced_count": 0,
            "last_action": "",
            "last_added_ts": time.time(),
            "last_edit_ts": 0.0,
            "pace_delay": 1.6,
            "pending_buffer": []
        }
        UPLOAD_TRACKERS[key] = tracker
    return tracker

async def safe_copy_to_storage(from_chat_id: int, message_id: int, tracker: dict):
    last_err = None
    for attempt in range(6):
        try:
            return await bot.copy_message(
                chat_id=STORAGE_CHANNEL_ID,
                from_chat_id=from_chat_id,
                message_id=message_id
            )
        except TelegramRetryAfter as e:
            wait_s = max(1.0, float(e.retry_after)) + 1.5
            tracker["pace_delay"] = max(tracker.get("pace_delay", 1.6), 2.5)
            await update_tracker_status(
                tracker,
                f"⏳ <b>Telegram লিমিটের কারণে {int(wait_s)} সেকেন্ড বিরতি নেওয়া হচ্ছে...</b>\n"
                f"📦 অগ্রগতি: <b>{tracker['done']} / {tracker['total']}</b> টি সম্পন্ন"
            )
            await asyncio.sleep(wait_s)
        except Exception as ex:
            last_err = ex
            if attempt >= 4:
                raise
            await asyncio.sleep(2.0)
    if last_err:
        raise last_err

async def update_tracker_status(tracker: dict, text: str, reply_markup=None, final: bool = False):
    chat_id = tracker["chat_id"]
    msg_id = tracker.get("status_msg_id")

    if msg_id is None:
        for _ in range(4 if final else 1):
            try:
                sent = await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup)
                tracker["status_msg_id"] = sent.message_id
                tracker["last_edit_ts"] = time.time()
                return
            except TelegramRetryAfter as e:
                if not final:
                    return
                await asyncio.sleep(max(1.0, float(e.retry_after)) + 1.5)
            except Exception:
                return
        return

    for _ in range(4 if final else 1):
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=msg_id,
                text=text,
                parse_mode="HTML",
                reply_markup=reply_markup
            )
            tracker["last_edit_ts"] = time.time()
            return
        except TelegramRetryAfter as e:
            if not final:
                return
            await asyncio.sleep(max(1.0, float(e.retry_after)) + 1.5)
        except TelegramBadRequest as e:
            if "message is not modified" in str(e).lower():
                tracker["last_edit_ts"] = time.time()
                return
            if final:
                try:
                    sent = await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup)
                    tracker["status_msg_id"] = sent.message_id
                    tracker["last_edit_ts"] = time.time()
                except Exception:
                    pass
            return
        except Exception:
            if final:
                try:
                    sent = await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup)
                    tracker["status_msg_id"] = sent.message_id
                except Exception:
                    pass
            return

async def save_copied_part_to_batch_db(tracker: dict, part_data: dict):
    uid = tracker["uid"]
    chat_id = tracker["chat_id"]
    vid_id_str = tracker["target_vid_id"]
    if not vid_id_str or not ObjectId.is_valid(vid_id_str):
        return False

    ctx = FSMContext(storage=dp.storage, key=StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=uid))

    async with UPLOAD_LOCK:
        vid_id = ObjectId(vid_id_str)
        vid = await videos_col.find_one({"_id": vid_id})
        if not vid:
            return False

        cur_state = await ctx.get_state()
        data = await ctx.get_data() if cur_state == UploadState.batch_parts.state else {}

        ctype = vid.get("content_type", "video")
        parts = list(vid.get("parts", []))
        is_pub = vid.get("is_published", False) is not False

        if ctype == "movie":
            parts, action_lbl, replaced = upsert_movie_part(
                parts,
                clean_part_for_db({**part_data, "part_num": 1, "title": ""}),
                sort_parts=(not is_pub)
            )
            await videos_col.update_one({"_id": vid_id}, {"$set": {"parts": parts}})
            clear_feed_cache()
            tracker["last_action"] = action_lbl
            if replaced:
                tracker["replaced_count"] += 1
            return True

        if ctype == "series":
            s_mode = data.get("series_mode") or vid.get("series_mode") or "episode"
            cur_season = int(data.get("cur_season") or max((p.get("season", 0) for p in parts), default=0) or 1)
            default_ep = max((p.get("ep_num", p.get("part_num", 0)) for p in parts if p.get("season", 0) == cur_season and not p.get("is_season_complete")), default=0) + 1
            ep_cursor = int(data.get("ep_cursor") or default_ep)
            parts, action_lbl, next_season, next_ep = append_series_part(parts, part_data, s_mode, cur_season, ep_cursor)
            if not is_pub:
                parts = sort_series_parts_order(parts)
            await videos_col.update_one({"_id": vid_id}, {"$set": {"parts": parts, "series_mode": s_mode}})
            if cur_state == UploadState.batch_parts.state:
                await ctx.update_data(cur_season=next_season, ep_cursor=next_ep, series_mode=s_mode)
            clear_feed_cache()
            tracker["last_action"] = action_lbl
            return True

        next_num = max((p.get("part_num", 0) for p in parts), default=0) + 1
        clean_item = clean_part_for_db({
            **part_data,
            "part_num": next_num,
            "title": format_part_title(ctype, next_num, part_data.get("quality", ""), part_data.get("file_size", 0))
        })
        await videos_col.update_one({"_id": vid_id}, {"$push": {"parts": clean_item}})
        clear_feed_cache()
        tracker["last_action"] = clean_item["title"]
        return True

async def finalize_upload_tracker(tracker: dict):
    uid = tracker["uid"]
    chat_id = tracker["chat_id"]
    mode = tracker["mode"]
    ctx = FSMContext(storage=dp.storage, key=StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=uid))

    if mode == "pending":
        new_items = list(tracker["pending_buffer"])
        if not new_items:
            if tracker["failed"] > 0:
                await update_tracker_status(tracker, f"⚠️ {tracker['failed']}টি ফাইল স্টোরেজে কপি করা যায়নি। আবার চেষ্টা করুন।", final=True)
            return

        async with UPLOAD_LOCK:
            cur_state = await ctx.get_state()
            existing_pending = []
            if cur_state == UploadState.waiting_type.state:
                old_data = await ctx.get_data()
                existing_pending = list(old_data.get("pending_parts") or [])
            combined = existing_pending + new_items
            await ctx.update_data(pending_parts=combined)
            await ctx.set_state(UploadState.waiting_type)

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🎬 নতুন মুভি (Movie)", callback_data="up_new_movie"),
                InlineKeyboardButton(text="📺 ওয়েব সিরিজ (Series)", callback_data="up_new_series")
            ],
            [
                InlineKeyboardButton(text="🎥 সাধারণ ভিডিও", callback_data="up_new_video"),
                InlineKeyboardButton(text="🟡 আগেরটিতে যোগ", callback_data="up_old_pg_0")
            ]
        ])
        fail_note = f"\n⚠️ ({tracker['failed']}টি ফাইল ব্যর্থ হয়েছে)" if tracker["failed"] > 0 else ""
        count_txt = f"🎬 <b>{len(combined)}টি ফাইল পাওয়া গেছে!</b>" if len(combined) > 1 else "🎬 <b>ফাইল পাওয়া গেছে!</b>"
        await update_tracker_status(
            tracker,
            f"{count_txt} এগুলো কোন ধরনের কনটেন্ট?{fail_note}",
            reply_markup=kb,
            final=True
        )
        return

    vid_id_str = tracker["target_vid_id"]
    vid = await videos_col.find_one({"_id": ObjectId(vid_id_str)}) if ObjectId.is_valid(vid_id_str) else None
    if not vid:
        await update_tracker_status(tracker, "⚠️ টার্গেট ভিডিও ডাটাবেসে পাওয়া যায়নি!", final=True)
        return

    cur_state = await ctx.get_state()
    data = await ctx.get_data() if cur_state == UploadState.batch_parts.state else {}
    ctype = vid.get("content_type", "video")
    parts = list(vid.get("parts", []))
    is_pub = vid.get("is_published", False) is not False
    s_mode = data.get("series_mode") or vid.get("series_mode") or ""
    cur_s = int(data.get("cur_season") or max((p.get("season", 0) for p in parts), default=0) or 1)
    kb = build_publish_keyboard(vid_id_str, is_published=is_pub, content_type=ctype, series_mode=s_mode, cur_season=cur_s)

    fail_note = f"\n⚠️ ব্যর্থ: {tracker['failed']}টি" if tracker["failed"] > 0 else ""
    if ctype == "movie":
        summary = " • ".join(p["title"] for p in parts)
        note = "♻️ ডুপ্লিকেট কোয়ালিটি আপডেটসহ সম্পন্ন!" if tracker["replaced_count"] > 0 else "✅ যুক্ত হয়েছে!"
        txt = (
            f"{note}\n"
            f"🎬 <b>মোট প্রসেসড:</b> {tracker['done']}টি ({html.escape(tracker['last_action'])}){fail_note}\n\n"
            f"বর্তমান কোয়ালিটি লিস্ট:\n<b>{html.escape(summary)}</b>"
        )
    else:
        if tracker["done"] == 1 and tracker["last_action"]:
            head = f"✅ <b>{html.escape(tracker['last_action'])}</b> যুক্ত হয়েছে!"
        else:
            head = f"✅ একসাথে <b>{tracker['done']}টি</b> ফাইল যুক্ত হয়েছে! (সর্বশেষ: <b>{html.escape(tracker['last_action'])}</b>)"
        txt = (
            f"{head}{fail_note}\n"
            f"📦 মোট ফাইল সংখ্যা: <b>{len(parts)}টি</b>\n\n"
            f"আরও ফাইল থাকলে পাঠান অথবা নিচের বাটনে চাপুন 👇"
        )
    await update_tracker_status(tracker, txt, reply_markup=kb, final=True)

async def upload_worker():
    while True:
        try:
            first_job = await UPLOAD_QUEUE.get()
            await asyncio.sleep(0.25)
            batch = [first_job]
            while not UPLOAD_QUEUE.empty() and len(batch) < 500:
                batch.append(UPLOAD_QUEUE.get_nowait())
            batch.sort(key=lambda j: (j["uid"], j["message_id"]))

            for idx, job in enumerate(batch):
                tracker = UPLOAD_TRACKERS.get(job["tracker_key"])
                if not tracker:
                    continue

                if tracker["status_msg_id"] is None and (tracker["total"] > 1 or tracker["mode"] == "batch"):
                    await update_tracker_status(
                        tracker,
                        f"⏳ <b>ফাইল প্রসেসিং শুরু হয়েছে...</b>\n"
                        f"📦 অগ্রগতি: <b>0 / {tracker['total']}</b> টি"
                    )

                try:
                    copied = await safe_copy_to_storage(job["chat_id"], job["message_id"], tracker)
                    part_data = {**job["raw_part"], "message_id": copied.message_id}

                    if tracker["mode"] == "batch":
                        ok = await save_copied_part_to_batch_db(tracker, part_data)
                        if ok:
                            tracker["done"] += 1
                        else:
                            tracker["failed"] += 1
                    else:
                        tracker["pending_buffer"].append(part_data)
                        tracker["done"] += 1
                        tracker["last_action"] = f"{tracker['done']}টি ফাইল"
                except Exception as ex:
                    print(f"[UploadWorker Error] msg={job['message_id']}: {ex}")
                    tracker["failed"] += 1

                processed = tracker["done"] + tracker["failed"]
                remaining = max(0, tracker["total"] - processed)

                if remaining > 0 and (time.time() - tracker["last_edit_ts"] >= 3.5 or processed % 5 == 0):
                    last_lbl = f"\n🎬 সর্বশেষ: <b>{html.escape(tracker['last_action'])}</b>" if tracker["last_action"] else ""
                    await update_tracker_status(
                        tracker,
                        f"⏳ <b>ফাইল প্রসেসিং চলছে...</b>\n"
                        f"📦 অগ্রগতি: <b>{processed} / {tracker['total']}</b> টি সম্পন্ন{last_lbl}"
                    )

                if remaining > 0 or not UPLOAD_QUEUE.empty():
                    delay = tracker.get("pace_delay", 1.6) if tracker["total"] > 5 else 0.35
                    await asyncio.sleep(delay)
                    if tracker["total"] > 15 and processed % 20 == 0:
                        await asyncio.sleep(2.5)

            while UPLOAD_QUEUE.empty() and UPLOAD_TRACKERS:
                now_ts = time.time()
                ready_keys = []
                need_wait = False
                for tkey, trk in list(UPLOAD_TRACKERS.items()):
                    if (trk["done"] + trk["failed"]) >= trk["total"]:
                        quiet_needed = 0.8 if trk["mode"] == "pending" else 0.4
                        if (now_ts - trk["last_added_ts"]) >= quiet_needed:
                            ready_keys.append(tkey)
                        else:
                            need_wait = True
                for tkey in ready_keys:
                    trk = UPLOAD_TRACKERS.pop(tkey, None)
                    if trk:
                        try:
                            await finalize_upload_tracker(trk)
                        except Exception as ex:
                            print(f"[FinalizeTracker Error]: {ex}")
                if not UPLOAD_TRACKERS or (not need_wait and not ready_keys):
                    break
                await asyncio.sleep(0.4)
        except Exception as e:
            print(f"[UploadWorker Loop Error]: {e}")
            await asyncio.sleep(1)

@dp.message(is_video_message)
async def handle_admin_video(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        try:
            await message.delete()
        except Exception:
            pass
        return

    media = message.video or message.document
    f_size = round((media.file_size or 0) / (1024 * 1024), 2)
    f_name = getattr(media, "file_name", "") or ""
    w = getattr(media, "width", 0) or 0
    h = getattr(media, "height", 0) or 0
    q_label, q_rank = detect_video_quality(f_name, message.caption or "", w, h)

    raw_part = {
        "file_id": media.file_id,
        "file_size": f_size,
        "duration": getattr(media, "duration", 0),
        "quality": q_label,
        "quality_rank": q_rank,
        "file_name": f_name,
        "caption": message.caption or ""
    }

    uid = message.from_user.id
    chat_id = message.chat.id
    current_state = await state.get_state()

    mode = "pending"
    target_vid_id = ""
    if current_state == UploadState.batch_parts.state:
        data = await state.get_data()
        vid_id_str = data.get("target_vid_id", "")
        if vid_id_str and ObjectId.is_valid(vid_id_str):
            mode = "batch"
            target_vid_id = vid_id_str
        else:
            await state.clear()
    elif current_state not in (None, UploadState.waiting_type.state):
        await state.clear()

    tracker = get_upload_tracker(uid, chat_id, mode, target_vid_id)
    tracker["total"] += 1
    tracker["last_added_ts"] = time.time()

    UPLOAD_QUEUE.put_nowait({
        "tracker_key": tracker["key"],
        "uid": uid,
        "chat_id": chat_id,
        "message_id": message.message_id,
        "raw_part": raw_part
    })

@dp.callback_query(F.data.in_(["up_new_movie", "up_new_series", "up_new_video", "up_new"]))
async def cb_up_new(call: types.CallbackQuery, state: FSMContext):
    ctype_map = {"up_new_movie": "movie", "up_new_series": "series", "up_new_video": "video", "up_new": "video"}
    ctype = ctype_map.get(call.data, "video")
    await state.update_data(content_type=ctype, category="", category_name="", is_18=False)

    cfg = await get_cached_settings()
    cats = get_cfg_categories(cfg)
    if cats:
        await state.set_state(UploadState.waiting_category)
        btns = []
        row = []
        for c in cats:
            prefix = "🔞 " if c.get("is_18") else "📂 "
            row.append(InlineKeyboardButton(text=f"{prefix}{c['name']}", callback_data=f"upcat_{c['id']}"))
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([InlineKeyboardButton(text="🟡 Skip Category", callback_data="upcat_skip")])
        await call.message.edit_text("📂 এই কনটেন্টের <b>Category</b> সিলেক্ট করুন:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
    else:
        await state.set_state(UploadState.waiting_thumb)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🟡 Skip Thumbnail", callback_data="skip_thumb")]])
        await call.message.edit_text("🖼️ এখন <b>Thumbnail ছবি</b> পাঠান:", parse_mode="HTML", reply_markup=kb)
    await safe_call_answer(call)

@dp.callback_query(F.data.startswith("upcat_"))
async def cb_up_category(call: types.CallbackQuery, state: FSMContext):
    cat_id = call.data.replace("upcat_", "")
    if cat_id != "skip":
        cfg = await get_cached_settings()
        cats = get_cfg_categories(cfg)
        cat_obj = next((c for c in cats if c.get("id") == cat_id), None)
        if cat_obj:
            await state.update_data(
                category=cat_obj["id"],
                category_name=cat_obj["name"],
                is_18=bool(cat_obj.get("is_18", False))
            )
    await state.set_state(UploadState.waiting_thumb)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🟡 Skip Thumbnail", callback_data="skip_thumb")]])
    await call.message.edit_text("🖼️ এখন <b>Thumbnail ছবি</b> পাঠান:", parse_mode="HTML", reply_markup=kb)
    await safe_call_answer(call)

@dp.callback_query(F.data == "skip_thumb")
async def cb_skip_thumb(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(thumbnail="", thumb_file_id="", thumb_msg_id=None)
    await state.set_state(UploadState.waiting_title)
    await call.message.edit_text("✏️ এখন মুভি/ভিডিওটির <b>Title</b> লিখুন (ইংলিশে):", parse_mode="HTML")
    await safe_call_answer(call)

@dp.message(UploadState.waiting_thumb, F.photo | F.document)
async def handle_thumb(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    if message.photo:
        raw_file_id = message.photo[-1].file_id
        is_photo_msg = True
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        raw_file_id = message.document.file_id
        is_photo_msg = False
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🟡 Skip Thumbnail", callback_data="skip_thumb")]])
        await message.reply("⚠️ এটি ছবির ফাইল নয়! অনুগ্রহ করে একটি ছবি পাঠান অথবা Skip চাপুন।", reply_markup=kb)
        return

    wait_msg = await message.reply("⏳ Thumbnail প্রসেসিং ও ডুয়াল সার্ভারে সেভ হচ্ছে...")
    try:
        thumb_url = await process_and_upload_thumb(raw_file_id)
    except Exception:
        thumb_url = ""

    thumb_msg_id = None
    if STORAGE_CHANNEL_ID:
        try:
            if is_photo_msg:
                copied_thumb = await bot.copy_message(
                    chat_id=STORAGE_CHANNEL_ID,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id
                )
                thumb_msg_id = copied_thumb.message_id
            else:
                sent_p = await bot.send_photo(STORAGE_CHANNEL_ID, photo=raw_file_id)
                raw_file_id = sent_p.photo[-1].file_id
                thumb_msg_id = sent_p.message_id
        except Exception:
            pass

    await state.update_data(thumbnail=thumb_url, thumb_file_id=raw_file_id, thumb_msg_id=thumb_msg_id)
    await state.set_state(UploadState.waiting_title)
    status_txt = "✅ Thumbnail ডুয়াল সার্ভারে সেভ হয়েছে!" if thumb_url else "⚠️ এক্সটার্নাল সার্ভার ব্যস্ত (টেলিগ্রাম ব্যাকআপ ১০০% সেভ আছে, অটো-হিল হবে)!"
    next_txt = f"{status_txt}\n\n✏️ এখন মুভি/ভিডিওটির <b>Title</b> লিখুন:"
    try:
        await wait_msg.edit_text(next_txt, parse_mode="HTML")
    except Exception:
        await message.reply(next_txt, parse_mode="HTML")

async def create_video_and_enter_batch(target_msg, state: FSMContext, start_num: int = 1, season_num: int = 1, series_mode: str = "episode", edit_mode: bool = False):
    data = await state.get_data()
    ctype = data.get("content_type", "video")
    title = data.get("video_title", "Untitled")
    pending = data.get("pending_parts") or []
    if not pending:
        await state.clear()
        txt = "⚠️ কোনো ভিডিও ফাইল পাওয়া যায়নি।"
        await (target_msg.edit_text(txt) if edit_mode else target_msg.reply(txt))
        return

    cur_s = max(1, season_num)
    ep_cur = max(1, start_num)

    if ctype == "movie":
        final_parts = []
        for p in pending:
            final_parts, _, _ = upsert_movie_part(final_parts, clean_part_for_db({**p, "part_num": 1, "title": ""}), sort_parts=True)
    elif ctype == "series":
        final_parts = []
        for p in pending:
            final_parts, _, cur_s, ep_cur = append_series_part(final_parts, p, series_mode, cur_s, ep_cur)
        final_parts = sort_series_parts_order(final_parts)
    else:
        final_parts = []
        for idx, p in enumerate(pending):
            ep_num = start_num + idx
            item = dict(p)
            item["part_num"] = ep_num
            item["title"] = format_part_title(ctype, ep_num, item.get("quality", ""), item.get("file_size", 0))
            final_parts.append(clean_part_for_db(item))

    now = datetime.now(timezone.utc)
    last_v = await videos_col.find_one({"serial_num": {"$exists": True}}, sort=[("serial_num", -1)])
    next_serial = (last_v["serial_num"] + 1) if last_v else 1

    doc = {
        "serial_num": next_serial,
        "title": title,
        "content_type": ctype,
        "series_mode": series_mode if ctype == "series" else "",
        "category": data.get("category", ""),
        "category_name": data.get("category_name", ""),
        "is_18": bool(data.get("is_18", False)),
        "thumbnail": data.get("thumbnail", ""),
        "thumb_file_id": data.get("thumb_file_id", ""),
        "thumb_msg_id": data.get("thumb_msg_id"),
        "parts": final_parts,
        "protect_content": False,
        "is_published": False,
        "views": 0,
        "repost_count": 0,
        "last_viewed_at": now,
        "created_at": now,
        "original_created_at": now
    }
    res = await videos_col.insert_one(doc)
    vid_id = str(res.inserted_id)
    await state.update_data(
        target_vid_id=vid_id,
        pending_parts=[],
        series_mode=series_mode if ctype == "series" else "",
        cur_season=cur_s,
        ep_cursor=ep_cur
    )
    await state.set_state(UploadState.batch_parts)

    kb = build_publish_keyboard(vid_id, is_published=False, content_type=ctype, series_mode=series_mode, cur_season=cur_s)
    parts_preview = " • ".join(p["title"] for p in final_parts[:5])
    if len(final_parts) > 5:
        parts_preview += f" ... (+আরও {len(final_parts) - 5}টি)"
    msg_txt = (
        f"✅ <b>#{next_serial:02d} {html.escape(doc['title'])}</b> সেভ হয়েছে!\n"
        f"🎞️ <b>যুক্ত হয়েছে ({len(final_parts)}টি):</b> {html.escape(parts_preview)}\n\n"
        f"আরও ফাইল থাকলে পাঠান, শেষ হলে নিচের বাটন থেকে <b>এখনই পাবলিশ</b> অথবা <b>⏰ শিডিউল</b> করুন 👇"
    )
    if edit_mode:
        await target_msg.edit_text(msg_txt, parse_mode="HTML", reply_markup=kb)
    else:
        await target_msg.reply(msg_txt, parse_mode="HTML", reply_markup=kb)

@dp.message(UploadState.waiting_title, F.text)
async def handle_title(message: types.Message, state: FSMContext):
    data = await state.get_data()
    ctype = data.get("content_type", "video")
    await state.update_data(video_title=message.text.strip())

    if ctype == "series":
        await state.set_state(UploadState.waiting_series_mode)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⚡ Auto-Detect (ফাইলের নাম থেকে)", callback_data="smode_auto")],
            [InlineKeyboardButton(text="📦 Season Complete (১ ফাইল = ১ সিজন)", callback_data="smode_season_complete")],
            [InlineKeyboardButton(text="🎞️ Episode Mode (সিজন + এপিসোড)", callback_data="smode_episode")]
        ])
        await message.reply(
            "📺 <b>সিরিজ আপলোড মোড সিলেক্ট করুন:</b>",
            parse_mode="HTML", reply_markup=kb
        )
        return

    await create_video_and_enter_batch(message, state, start_num=1, edit_mode=False)

@dp.callback_query(UploadState.waiting_series_mode, F.data.startswith("smode_"))
async def cb_series_mode(call: types.CallbackQuery, state: FSMContext):
    mode = call.data.replace("smode_", "")
    await state.update_data(series_mode=mode)
    if mode == "auto":
        await create_video_and_enter_batch(call.message, state, start_num=1, season_num=1, series_mode="auto", edit_mode=True)
        await safe_call_answer(call)
        return

    await state.set_state(UploadState.waiting_season_num)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="1️⃣ Season 01 থেকে শুরু", callback_data="snum_1")]
    ])
    await call.message.edit_text("📺 <b>Season নম্বর লিখুন (যেমন: 1, 2) বা বাটনে চাপুন:</b>", parse_mode="HTML", reply_markup=kb)
    await safe_call_answer(call)

async def proceed_after_season_num(target_msg, state: FSMContext, s_num: int, edit_mode: bool):
    data = await state.get_data()
    mode = data.get("series_mode", "episode")
    await state.update_data(cur_season=s_num)
    if mode == "season_complete":
        await create_video_and_enter_batch(target_msg, state, start_num=1, season_num=s_num, series_mode="season_complete", edit_mode=edit_mode)
        return

    await state.set_state(UploadState.waiting_ep_start)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="1️⃣ Episode 01 থেকে শুরু", callback_data="ep_start_1")]
    ])
    txt = f"🔢 <b>Season {s_num:02d}-এর এপিসোড কত নম্বর থেকে শুরু হবে?</b>"
    if edit_mode:
        await target_msg.edit_text(txt, parse_mode="HTML", reply_markup=kb)
    else:
        await target_msg.reply(txt, parse_mode="HTML", reply_markup=kb)

@dp.callback_query(UploadState.waiting_season_num, F.data == "snum_1")
async def cb_season_num_one(call: types.CallbackQuery, state: FSMContext):
    await proceed_after_season_num(call.message, state, 1, edit_mode=True)
    await safe_call_answer(call)

@dp.message(UploadState.waiting_season_num, F.text)
async def handle_season_num(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    bn_map = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
    raw = (message.text or "").translate(bn_map).strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.reply("⚠️ সঠিক Season নম্বর লিখুন!")
        return
    await proceed_after_season_num(message, state, int(raw), edit_mode=False)

@dp.callback_query(UploadState.waiting_ep_start, F.data == "ep_start_1")
async def cb_ep_start_one(call: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    s_num = int(data.get("cur_season") or 1)
    mode = data.get("series_mode") or "episode"
    await create_video_and_enter_batch(call.message, state, start_num=1, season_num=s_num, series_mode=mode, edit_mode=True)
    await safe_call_answer(call)

@dp.message(UploadState.waiting_ep_start, F.text)
async def handle_ep_start_num(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    bn_map = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
    raw = (message.text or "").translate(bn_map).strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.reply("⚠️ সঠিক এপিসোড নম্বর লিখুন!")
        return
    data = await state.get_data()
    s_num = int(data.get("cur_season") or 1)
    mode = data.get("series_mode") or "episode"
    await create_video_and_enter_batch(message, state, start_num=int(raw), season_num=s_num, series_mode=mode, edit_mode=False)

# ---------------- BATCH SEASON SWITCH & SCHEDULE HANDLERS ----------------
@dp.callback_query(F.data.startswith("switch_season:"))
async def cb_switch_season(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        return
    vid_id = call.data.split(":", 1)[1]
    data = await state.get_data()
    cur_s = int(data.get("cur_season") or 1)
    next_s = cur_s + 1
    await state.update_data(target_vid_id=vid_id)
    await state.set_state(UploadState.waiting_batch_season_num)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"➕ Season {next_s:02d} চালু করুন", callback_data=f"batch_snum:{next_s}:{vid_id}")],
        [InlineKeyboardButton(text="← ফিরে যান", callback_data=f"batch_cancel:{vid_id}")]
    ])
    await call.message.edit_text(
        f"📺 <b>কোন Season আপলোড করবেন?</b>\nনম্বর লিখুন (যেমন: <code>2</code>) অথবা নিচের বাটনে চাপুন:",
        parse_mode="HTML", reply_markup=kb
    )
    await safe_call_answer(call)

async def apply_batch_season_switch(target_msg, state: FSMContext, vid_id: str, s_num: int, edit_mode: bool):
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)}) if ObjectId.is_valid(vid_id) else None
    if not vid:
        await state.clear()
        txt = "⚠️ ভিডিও পাওয়া যায়নি।"
        await (target_msg.edit_text(txt) if edit_mode else target_msg.reply(txt))
        return
    parts = list(vid.get("parts", []))
    existing_eps = [p.get("ep_num", p.get("part_num", 0)) for p in parts if p.get("season", 0) == s_num and not p.get("is_season_complete")]
    next_ep = (max(existing_eps) + 1) if existing_eps else 1
    data = await state.get_data()
    s_mode = data.get("series_mode") or vid.get("series_mode") or "episode"
    await state.update_data(target_vid_id=vid_id, cur_season=s_num, ep_cursor=next_ep, series_mode=s_mode)

    if s_mode == "season_complete":
        await state.set_state(UploadState.batch_parts)
        is_pub = vid.get("is_published", False) is not False
        kb = build_publish_keyboard(vid_id, is_published=is_pub, content_type="series", series_mode=s_mode, cur_season=s_num)
        txt = f"✅ এখন <b>Season {s_num:02d}</b> সিলেক্ট আছে। পরবর্তী ফাইল পাঠান 👇"
        await (target_msg.edit_text(txt, parse_mode="HTML", reply_markup=kb) if edit_mode else target_msg.reply(txt, parse_mode="HTML", reply_markup=kb))
        return

    await state.set_state(UploadState.waiting_batch_ep_start)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"1️⃣ Episode {next_ep:02d} থেকে শুরু", callback_data=f"batch_ep:{next_ep}:{vid_id}")]
    ])
    txt = f"🔢 <b>Season {s_num:02d}</b>-এর এপিসোড কত নম্বর থেকে শুরু হবে? (লিখুন অথবা বাটনে চাপুন):"
    await (target_msg.edit_text(txt, parse_mode="HTML", reply_markup=kb) if edit_mode else target_msg.reply(txt, parse_mode="HTML", reply_markup=kb))

@dp.callback_query(UploadState.waiting_batch_season_num, F.data.startswith("batch_snum:"))
async def cb_batch_snum(call: types.CallbackQuery, state: FSMContext):
    _, s_str, vid_id = call.data.split(":", 2)
    await apply_batch_season_switch(call.message, state, vid_id, int(s_str), edit_mode=True)
    await safe_call_answer(call)

@dp.message(UploadState.waiting_batch_season_num, F.text)
async def handle_batch_snum_text(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    bn_map = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
    raw = (message.text or "").translate(bn_map).strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.reply("⚠️ সঠিক Season নম্বর লিখুন!")
        return
    data = await state.get_data()
    vid_id = data.get("target_vid_id", "")
    await apply_batch_season_switch(message, state, vid_id, int(raw), edit_mode=False)

@dp.callback_query(UploadState.waiting_batch_ep_start, F.data.startswith("batch_ep:"))
async def cb_batch_ep_start(call: types.CallbackQuery, state: FSMContext):
    _, ep_str, vid_id = call.data.split(":", 2)
    data = await state.get_data()
    s_num = int(data.get("cur_season") or 1)
    s_mode = data.get("series_mode") or "episode"
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)}) if ObjectId.is_valid(vid_id) else None
    is_pub = (vid.get("is_published", False) is not False) if vid else False
    await state.update_data(ep_cursor=int(ep_str))
    await state.set_state(UploadState.batch_parts)
    kb = build_publish_keyboard(vid_id, is_published=is_pub, content_type="series", series_mode=s_mode, cur_season=s_num)
    await call.message.edit_text(
        f"✅ এখন <b>Season {s_num:02d} • Episode {int(ep_str):02d}</b> থেকে শুরু হবে। ভিডিও ফাইল পাঠান 👇",
        parse_mode="HTML", reply_markup=kb
    )
    await safe_call_answer(call)

@dp.message(UploadState.waiting_batch_ep_start, F.text)
async def handle_batch_ep_start_text(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    bn_map = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
    raw = (message.text or "").translate(bn_map).strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.reply("⚠️ সঠিক এপিসোড নম্বর লিখুন!")
        return
    data = await state.get_data()
    vid_id = data.get("target_vid_id", "")
    s_num = int(data.get("cur_season") or 1)
    s_mode = data.get("series_mode") or "episode"
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)}) if ObjectId.is_valid(vid_id) else None
    is_pub = (vid.get("is_published", False) is not False) if vid else False
    await state.update_data(ep_cursor=int(raw))
    await state.set_state(UploadState.batch_parts)
    kb = build_publish_keyboard(vid_id, is_published=is_pub, content_type="series", series_mode=s_mode, cur_season=s_num)
    await message.reply(
        f"✅ এখন <b>Season {s_num:02d} • Episode {int(raw):02d}</b> থেকে শুরু হবে। ভিডিও ফাইল পাঠান 👇",
        parse_mode="HTML", reply_markup=kb
    )

@dp.callback_query(F.data.startswith("batch_cancel:"))
async def cb_batch_cancel(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        return
    vid_id = call.data.split(":", 1)[1]
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)}) if ObjectId.is_valid(vid_id) else None
    if not vid:
        await state.clear()
        await safe_call_answer(call, "ভিডিও পাওয়া যায়নি!", show_alert=True)
        return
    data = await state.get_data()
    ctype = vid.get("content_type", "video")
    is_pub = vid.get("is_published", False) is not False
    s_mode = data.get("series_mode") or vid.get("series_mode") or ""
    cur_s = int(data.get("cur_season") or 1)
    await state.set_state(UploadState.batch_parts)
    kb = build_publish_keyboard(vid_id, is_published=is_pub, content_type=ctype, series_mode=s_mode, cur_season=cur_s)
    await call.message.edit_text("আরও ফাইল থাকলে পাঠান অথবা নিচের বাটন ব্যবহার করুন 👇", reply_markup=kb)
    await safe_call_answer(call)

@dp.callback_query(F.data.startswith("schedule_upload:"))
async def cb_schedule_upload(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        return
    vid_id = call.data.split(":", 1)[1]
    await state.update_data(sched_vid_id=vid_id)
    await state.set_state(UploadState.waiting_schedule_day)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📅 আজ (Today)", callback_data=f"sched_day:today:{vid_id}"),
            InlineKeyboardButton(text="📅 আগামীকাল (Tomorrow)", callback_data=f"sched_day:tomorrow:{vid_id}")
        ],
        [InlineKeyboardButton(text="🟢 এখনই পাবলিশ করুন", callback_data=f"finish_upload:{vid_id}")]
    ])
    await call.message.edit_text(
        "⏰ <b>কোন দিন পাবলিশ করতে চান?</b>\nনিচ থেকে বেছে নিন:",
        parse_mode="HTML", reply_markup=kb
    )
    await safe_call_answer(call)

@dp.callback_query(UploadState.waiting_schedule_day, F.data.startswith("sched_day:"))
async def cb_schedule_day(call: types.CallbackQuery, state: FSMContext):
    _, day_key, vid_id = call.data.split(":", 2)
    base_d = bd_now().date() if day_key == "today" else (bd_now().date() + timedelta(days=1))
    await state.update_data(sched_vid_id=vid_id, sched_base_date=base_d.isoformat())
    await state.set_state(UploadState.waiting_schedule_time)
    await call.message.edit_text(
        "🕒 <b>বাংলাদেশ সময় অনুযায়ী কখন পাবলিশ হবে তা লিখুন:</b>\n\n"
        "উদাহরণ:\n"
        "• <code>9:30 PM</code> বা <code>10:00 AM</code>\n"
        "• <code>রাত ১০টা</code> বা <code>বিকাল ৫:৩০</code>\n"
        "• <code>2 ঘন্টা পর</code> বা <code>30 মিনিট পর</code>\n"
        "• <code>25-05 8:00 PM</code>",
        parse_mode="HTML"
    )
    await safe_call_answer(call)

@dp.message(UploadState.waiting_schedule_time, F.text)
async def handle_schedule_time(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    data = await state.get_data()
    vid_id = data.get("sched_vid_id", "")
    base_str = data.get("sched_base_date")
    base_d = date.fromisoformat(base_str) if base_str else bd_now().date()

    dt_bd, shifted = parse_bd_ampm_time(message.text, base_d)
    if not dt_bd:
        await message.reply("⚠️ সময়টি বুঝতে পারিনি! যেমন লিখুন: <code>9:30 PM</code> বা <code>রাত ১০টা</code> বা <code>2 ঘন্টা পর</code>", parse_mode="HTML")
        return

    pub_utc = dt_bd.astimezone(timezone.utc)
    if not ObjectId.is_valid(vid_id):
        await state.clear()
        await message.reply("⚠️ ভিডিও পাওয়া যায়নি!")
        return

    await videos_col.update_one(
        {"_id": ObjectId(vid_id)},
        {"$set": {"is_published": False, "publish_at": pub_utc}}
    )
    clear_feed_cache()
    await state.clear()
    shift_note = "\n<i>(সময়টি আজ পেরিয়ে যাওয়ায় আগামীকালের জন্য সেট করা হয়েছে)</i>" if shifted else ""
    await message.reply(
        f"✅ <b>ভিডিও শিডিউল সম্পন্ন হয়েছে!</b>\n\n"
        f"⏰ পাবলিশ সময় (BD): <b>{format_bd_ampm(pub_utc)}</b>{shift_note}",
        parse_mode="HTML"
    )

# ---------------- ADD TO EXISTING (PAGINATED & SEARCHABLE) ----------------
PAGE_SIZE = 6

@dp.callback_query(F.data.startswith("up_old_pg_"))
async def cb_up_old_paginated(call: types.CallbackQuery, state: FSMContext):
    page_num = int(call.data.replace("up_old_pg_", ""))
    skip = page_num * PAGE_SIZE

    total_vids = await videos_col.count_documents({})
    vids = await videos_col.find().sort("created_at", -1).skip(skip).limit(PAGE_SIZE).to_list(PAGE_SIZE)

    if not vids and page_num == 0:
        await safe_call_answer(call, "কোনো আগের ভিডিও পাওয়া যায়নি!", show_alert=True)
        return

    btns = []
    for v in vids:
        s_tag = f"#{v.get('serial_num', 0):02d} " if v.get("serial_num") else ""
        btns.append([InlineKeyboardButton(text=f"🟡 {s_tag}{v['title'][:26]} ({len(v.get('parts', []))})", callback_data=f"selvid_{str(v['_id'])}")])

    nav_row = []
    if page_num > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ আগের পেজ", callback_data=f"up_old_pg_{page_num - 1}"))
    if (skip + PAGE_SIZE) < total_vids:
        nav_row.append(InlineKeyboardButton(text="পরের পেজ ➡️", callback_data=f"up_old_pg_{page_num + 1}"))
    if nav_row:
        btns.append(nav_row)

    btns.append([InlineKeyboardButton(text="🔍 নাম বা #সিরিয়াল দিয়ে খুঁজুন", callback_data="up_old_search_prompt")])
    await state.set_state(UploadState.waiting_existing_select)

    txt = f"📂 <b>কোন মুভি/সিরিজে যোগ করবেন?</b> (পেজ {page_num + 1} / {max(1, (total_vids + PAGE_SIZE - 1) // PAGE_SIZE)})\nনিচ থেকে বেছে নিন অথবা সার্চ করুন 👇"
    await call.message.edit_text(txt, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
    await safe_call_answer(call)

@dp.callback_query(F.data == "up_old_search_prompt")
async def cb_up_old_search_prompt(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(UploadState.waiting_old_search)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="← পেজ লিস্টে ফিরে যান", callback_data="up_old_pg_0")]])
    await call.message.edit_text(
        "🔍 <b>পুরোনো মুভি খুঁজতে মেসেজ লিখুন:</b>\n\n"
        "• মুভির নাম (যেমন: <code>Pathaan</code> বা <code>KGF</code>)\n"
        "• অথবা সিরিয়াল নম্বর (যেমন: <code>#15</code> বা <code>15</code>)\n\n"
        "নিচে বক্সে লিখে সেন্ড করুন 👇",
        parse_mode="HTML", reply_markup=kb
    )
    await safe_call_answer(call)

@dp.message(UploadState.waiting_old_search, F.text)
async def handle_old_search_query(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    raw = message.text.strip()
    q_num = raw.lstrip("#").strip()

    if q_num.isdigit():
        q_cond = {"$or": [{"serial_num": int(q_num)}, {"title": {"$regex": re.escape(raw), "$options": "i"}}]}
    else:
        q_cond = {"title": {"$regex": re.escape(raw), "$options": "i"}}

    matched = await videos_col.find(q_cond).sort("created_at", -1).limit(10).to_list(10)
    if not matched:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 আবার সার্চ করুন", callback_data="up_old_search_prompt")],
            [InlineKeyboardButton(text="← পেজ লিস্টে ফিরে যান", callback_data="up_old_pg_0")]
        ])
        await message.reply(f"❌ <b>'{html.escape(raw)}'</b> নামে কোনো মুভি/ভিডিও পাওয়া যায়নি!", parse_mode="HTML", reply_markup=kb)
        return

    btns = []
    for v in matched:
        s_tag = f"#{v.get('serial_num', 0):02d} " if v.get("serial_num") else ""
        btns.append([InlineKeyboardButton(text=f"🎬 {s_tag}{v['title'][:28]} ({len(v.get('parts', []))})", callback_data=f"selvid_{str(v['_id'])}")])
    btns.append([InlineKeyboardButton(text="🔄 অন্য নাম খুঁজুন", callback_data="up_old_search_prompt")])

    await state.set_state(UploadState.waiting_existing_select)
    await message.reply(f"🔍 <b>'{html.escape(raw)}'-এর সার্চ রেজাল্ট ({len(matched)} টি):</b>\nযেটিতে ফাইল যোগ করবেন সেটিতে চাপুন 👇", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))

@dp.callback_query(F.data.startswith("selvid_"))
async def cb_sel_vid(call: types.CallbackQuery, state: FSMContext):
    vid_id = call.data.replace("selvid_", "")
    data = await state.get_data()
    pending = data.get("pending_parts") or []
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)}) if ObjectId.is_valid(vid_id) else None
    if not vid or not pending:
        await state.clear()
        await safe_call_answer(call, "ভিডিও পাওয়া যায়নি!", show_alert=True)
        return

    ctype = vid.get("content_type", "video")
    parts = list(vid.get("parts", []))
    added_labels = []
    is_pub = vid.get("is_published", False) is not False
    s_mode = vid.get("series_mode") or "episode"
    cur_s = max((p.get("season", 0) for p in parts), default=0) or 1
    if s_mode == "season_complete":
        cur_s = max((p.get("season", 0) for p in parts), default=0) + 1
        ep_cur = 1
    else:
        ep_cur = max((p.get("ep_num", p.get("part_num", 0)) for p in parts if p.get("season", 0) == cur_s and not p.get("is_season_complete")), default=0) + 1

    if ctype == "movie":
        for p in pending:
            parts, action_lbl, _ = upsert_movie_part(parts, clean_part_for_db({**p, "part_num": 1, "title": ""}), sort_parts=(not is_pub))
            added_labels.append(action_lbl)
        await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$set": {"parts": parts}})
    elif ctype == "series":
        for p in pending:
            parts, action_lbl, cur_s, ep_cur = append_series_part(parts, p, s_mode, cur_s, ep_cur)
            added_labels.append(action_lbl)
        if not is_pub:
            parts = sort_series_parts_order(parts)
        await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$set": {"parts": parts, "series_mode": s_mode}})
    else:
        next_num = max((p.get("part_num", 0) for p in parts), default=0) + 1
        new_items = []
        for p in pending:
            item = dict(p)
            item["part_num"] = next_num
            item["title"] = format_part_title(ctype, next_num, item.get("quality", ""), item.get("file_size", 0))
            added_labels.append(item["title"])
            new_items.append(clean_part_for_db(item))
            next_num += 1
        await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$push": {"parts": {"$each": new_items}}})

    clear_feed_cache()
    await state.update_data(target_vid_id=vid_id, pending_parts=[], series_mode=s_mode, cur_season=cur_s, ep_cursor=ep_cur)
    await state.set_state(UploadState.batch_parts)

    kb = build_publish_keyboard(vid_id, is_published=is_pub, content_type=ctype, series_mode=s_mode, cur_season=cur_s)
    preview_lbl = ", ".join(added_labels[:5])
    if len(added_labels) > 5:
        preview_lbl += f" ... (মোট {len(added_labels)}টি)"
    await call.message.edit_text(
        f"✅ <b>{html.escape(vid['title'])}</b>-এ <b>{html.escape(preview_lbl)}</b> যুক্ত হয়েছে!\nআরও ফাইল থাকলে পাঠান, শেষ হলে নিচের বাটনে চাপুন:",
        parse_mode="HTML", reply_markup=kb
    )
    await safe_call_answer(call)

@dp.callback_query(F.data.startswith("finish_upload"))
async def cb_finish_upload(call: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if ":" in call.data:
        action, vid_id = call.data.split(":", 1)
    else:
        action, vid_id = call.data, data.get("target_vid_id")

    await state.clear()

    if action == "finish_upload":
        if not vid_id or not ObjectId.is_valid(vid_id):
            await safe_call_answer(call, "ভিডিও পাওয়া যায়নি!", show_alert=True)
            return
        now = datetime.now(timezone.utc)
        await videos_col.update_one(
            {"_id": ObjectId(vid_id)},
            {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}}
        )
        clear_feed_cache()
        vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
        if vid:
            await send_channel_notification(vid)
        await safe_call_answer(call, "✅ পাবলিশ সম্পন্ন!")
        try:
            await call.message.edit_text("🎉 কনটেন্ট এখন অ্যাপে ও নোটিফিকেশন চ্যানেলে লাইভ হয়ে গেছে!")
        except Exception:
            pass
    else:
        await safe_call_answer(call, "✅ আপলোড সম্পন্ন!")
        try:
            await call.message.edit_text("🎉 আপলোড সম্পন্ন হয়েছে!")
        except Exception:
            pass

async def _delete_after_delay(chat_id: int, message_id: int, delay: int = 10):
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception:
        pass

@fallback_router.message()
async def cleanup_spam(message: types.Message):
    if message.from_user.id in ADMIN_IDS:
        return
    try:
        await message.delete()
    except Exception:
        pass
    if message.chat.type != "private" or not MINI_APP_URL:
        return

    uid = message.from_user.id
    now_ts = time.time()
    if (now_ts - BOT_NOTICE_COOLDOWN.get(uid, 0)) < 8:
        return
    BOT_NOTICE_COOLDOWN[uid] = now_ts

    raw_q = re.sub(r"\s+", " ", (message.text or "")).strip()
    btn_url = MINI_APP_URL
    btn_text = "🔍 অ্যাপে গিয়ে সার্চ করুন"
    notice_txt = (
        "⚠️ <b>বটে মেসেজ লিখবেন না!</b>\n\n"
        "🔍 মুভি বা সিরিজ খুঁজতে নিচের বাটনে ক্লিক করে মিনি অ্যাপ ওপেন করুন 👇\n\n"
        "⏳ <i>(এই মেসেজটি ১০ সেকেন্ড পর মুছে যাবে)</i>"
    )

    if len(raw_q) >= 2:
        matched = await videos_col.find_one(
            {"is_published": {"$ne": False}, "is_18": {"$ne": True}, "title": {"$regex": re.escape(raw_q[:40]), "$options": "i"}},
            {"_id": 1, "title": 1}
        )
        if matched:
            btn_url = f"{MINI_APP_URL}?vid={str(matched['_id'])}"
            btn_text = f"🎬 দেখুন: {matched['title'][:22]}"
            notice_txt = f"🎬 <b>{html.escape(matched['title'])}</b> আমাদের অ্যাপে রয়েছে! নিচের বাটনে চাপুন 👇"

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=btn_text, web_app=WebAppInfo(url=btn_url))]])
    try:
        sent = await bot.send_message(message.chat.id, notice_txt, parse_mode="HTML", reply_markup=kb)
        asyncio.create_task(_delete_after_delay(message.chat.id, sent.message_id, 10))
    except Exception:
        pass

# ---------------- BACKGROUND WORKERS ----------------
async def auto_delete_worker():
    while True:
        try:
            now = datetime.now(timezone.utc)
            expired = await bot_msgs_col.find({"delete_at": {"$lte": now}}).limit(50).to_list(50)
            for item in expired:
                try:
                    await bot.delete_message(item["chat_id"], item["message_id"])
                except Exception:
                    pass
                await bot_msgs_col.delete_one({"_id": item["_id"]})
        except Exception as e:
            print("AutoDelete Error:", e)
        await asyncio.sleep(60)

async def scheduled_publish_worker():
    while True:
        try:
            now = datetime.now(timezone.utc)
            due_videos = await videos_col.find({"is_published": False, "publish_at": {"$lte": now}}).limit(20).to_list(20)
            for vid in due_videos:
                await videos_col.update_one(
                    {"_id": vid["_id"]},
                    {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}}
                )
                clear_feed_cache()
                await send_channel_notification(vid)
        except Exception as e:
            print("SchedulePublish Error:", e)
        await asyncio.sleep(30)

async def auto_repost_worker():
    await asyncio.sleep(60)
    while True:
        try:
            cfg = await get_cached_settings()
            if cfg.get("auto_repost_enabled", False):
                today_bd = bd_now().strftime("%Y-%m-%d")
                daily_limit = max(1, int(cfg.get("repost_daily_limit", 2)))
                today_doc = await analytics_col.find_one({"date": today_bd}, {"reposts": 1}) or {}
                if today_doc.get("reposts", 0) < daily_limit:
                    inactive_days = max(1, int(cfg.get("repost_inactive_days", 7)))
                    max_reposts = max(1, int(cfg.get("repost_max_count", 2)))
                    now = datetime.now(timezone.utc)
                    cutoff = now - timedelta(days=inactive_days)
                    query = {
                        "is_published": {"$ne": False},
                        "$or": [
                            {"repost_count": {"$exists": False}},
                            {"repost_count": {"$lt": max_reposts}}
                        ],
                        "$and": [{
                            "$or": [
                                {"last_viewed_at": {"$lte": cutoff}},
                                {"last_viewed_at": {"$exists": False}, "created_at": {"$lte": cutoff}}
                            ]
                        }]
                    }
                    vid = await videos_col.find_one(query, sort=[("created_at", 1)])
                    if vid:
                        await repost_video_doc(vid, now)
                        await analytics_col.update_one({"date": today_bd}, {"$inc": {"reposts": 1}}, upsert=True)
        except Exception as e:
            print("AutoRepost Error:", e)
        await asyncio.sleep(900)

async def auto_thumb_healer_worker():
    await asyncio.sleep(15)
    while True:
        try:
            query = {
                "$or": [
                    {"thumbnail": ""},
                    {"thumbnail": None},
                    {"thumbnail": {"$exists": False}},
                    {"thumbnail": {"$regex": "placeholder", "$options": "i"}}
                ],
                "thumb_file_id": {"$exists": True, "$ne": ""}
            }
            broken_vids = await videos_col.find(query).sort("created_at", -1).limit(5).to_list(5)
            for vid in broken_vids:
                fid = vid.get("thumb_file_id")
                if not fid:
                    continue
                try:
                    new_thumb_url = await process_and_upload_thumb(fid)
                    if new_thumb_url:
                        await videos_col.update_one(
                            {"_id": vid["_id"]},
                            {"$set": {"thumbnail": new_thumb_url}}
                        )
                        clear_feed_cache()
                        print(f"[Auto-Healer] Healed poster for #{vid.get('serial_num', 0)}: {vid.get('title', '')[:30]}")
                except Exception as ex:
                    print(f"[Auto-Healer] Retry failed for #{vid.get('serial_num', 0)}: {ex}")
                await asyncio.sleep(2)
        except Exception as e:
            print(f"[Auto-Healer Worker Error]: {e}")
        await asyncio.sleep(300)

async def keep_alive_worker():
    await asyncio.sleep(30)
    while True:
        if MINI_APP_URL:
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    await client.get(f"{MINI_APP_URL}/health")
            except Exception:
                pass
        await asyncio.sleep(240)

# ---------------- AUTH & PLUGIN SYSTEM CORE ----------------
def verify_telegram_init_data(init_data: str) -> dict:
    if not init_data:
        raise HTTPException(status_code=401, detail="Invalid Telegram Auth")
    parsed = dict(urllib.parse.parse_qsl(init_data))
    received_hash = parsed.pop("hash", "")
    if not received_hash or "user" not in parsed:
        raise HTTPException(status_code=401, detail="Invalid Telegram Auth")
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        raise HTTPException(status_code=401, detail="Invalid Telegram Auth")
    try:
        return json.loads(parsed["user"])
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid Telegram Auth")

def verify_admin(x_admin_pass: str = Header(None)):
    if x_admin_pass != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="Unauthorized Admin")

def get_merged_plugin_config(plugin_id: str, meta: dict, cfg: dict) -> tuple:
    all_p_cfg = cfg.get("plugins_config") or {}
    saved = all_p_cfg.get(plugin_id) or {}
    enabled = saved.get("enabled")
    if enabled is None:
        enabled = bool(meta.get("default_enabled", True))
    merged = {}
    for field in (meta.get("config_schema") or []):
        k = field.get("key")
        if k:
            merged[k] = saved[k] if k in saved else field.get("default")
    for k, v in saved.items():
        if k != "enabled":
            merged[k] = v
    return bool(enabled), merged

class PluginContext:
    def __init__(self, app_ref: FastAPI, api_router_ref: APIRouter, bot_router_ref: Router):
        self.app = app_ref
        self.api_router = api_router_ref
        self.bot_router = bot_router_ref
        self.bot = bot
        self.dp = dp
        self.users_col = users_col
        self.videos_col = videos_col
        self.unlocks_col = unlocks_col
        self.settings_col = settings_col
        self.chat_col = chat_col
        self.activity_col = activity_col
        self.plugins_data_col = plugins_data_col
        self.ADMIN_IDS = ADMIN_IDS
        self.verify_telegram_init_data = verify_telegram_init_data
        self.verify_admin = verify_admin
        self.log_live_activity = log_live_activity
        self.clear_feed_cache = clear_feed_cache
        self.clear_chat_cache = clear_chat_cache

    @property
    def bot_username(self) -> str:
        return BOT_USERNAME

    @property
    def mini_app_url(self) -> str:
        return MINI_APP_URL

    async def get_settings(self) -> dict:
        return await get_cached_settings()

    async def get_plugin_config(self, plugin_id: str) -> tuple:
        cfg = await get_cached_settings()
        entry = LOADED_PLUGINS.get(plugin_id)
        meta = entry["meta"] if entry else {}
        return get_merged_plugin_config(plugin_id, meta, cfg)

    async def get_data(self, plugin_id: str, key: str, default=None):
        doc = await plugins_data_col.find_one({"plugin_id": plugin_id, "key": key})
        return doc.get("value", default) if doc else default

    async def set_data(self, plugin_id: str, key: str, value):
        await plugins_data_col.update_one(
            {"plugin_id": plugin_id, "key": key},
            {"$set": {"value": value, "updated_at": datetime.now(timezone.utc)}},
            upsert=True
        )

plugin_api_router = APIRouter(prefix="/api/p")
PLUGIN_CTX = None

def load_all_plugins(app_ref: FastAPI):
    global PLUGIN_CTX
    PLUGIN_CTX = PluginContext(app_ref, plugin_api_router, plugin_bot_router)
    plugins_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins")
    if not os.path.isdir(plugins_dir):
        return
    for fname in sorted(os.listdir(plugins_dir)):
        if not fname.endswith(".py") or fname.startswith("_"):
            continue
        fpath = os.path.join(plugins_dir, fname)
        mod_name = f"vv_plugin_{fname[:-3]}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, fpath)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            meta = getattr(mod, "PLUGIN_META", None)
            if not isinstance(meta, dict) or not meta.get("id"):
                print(f"[Plugin Skipped] {fname}: missing PLUGIN_META['id']")
                continue
            pid = str(meta["id"]).strip()
            setup_fn = getattr(mod, "setup", None)
            if callable(setup_fn):
                setup_fn(PLUGIN_CTX)
            LOADED_PLUGINS[pid] = {"meta": meta, "module": mod, "file": fname}
            print(f"[Plugin Loaded] {meta.get('name', pid)} (v{meta.get('version', '1.0')})")
        except Exception as ex:
            print(f"[Plugin Error] Failed to load {fname}: {ex}")

async def collect_client_widgets(user_doc: dict, cfg: dict) -> list:
    widgets = []
    for pid, entry in LOADED_PLUGINS.items():
        meta = entry["meta"]
        mod = entry["module"]
        enabled, p_cfg = get_merged_plugin_config(pid, meta, cfg)
        if not enabled:
            continue
        widget_fn = getattr(mod, "get_client_widget", None)
        if callable(widget_fn):
            try:
                res = await widget_fn(user_doc, cfg, p_cfg)
                if isinstance(res, dict) and (res.get("html") or res.get("script")):
                    widgets.append({
                        "id": pid,
                        "slot": res.get("slot") or meta.get("ui_slot") or "home_top",
                        "html": res.get("html", ""),
                        "script": res.get("script", "")
                    })
            except Exception as ex:
                print(f"[Plugin Widget Error] {pid}: {ex}")
    return widgets

@asynccontextmanager
async def lifespan(app: FastAPI):
    global BOT_USERNAME
    await init_db()
    if not BOT_USERNAME:
        try:
            me = await bot.get_me()
            BOT_USERNAME = me.username or ""
        except Exception:
            pass
    try:
        await fsm_col.create_index("updated_at", expireAfterSeconds=604800)
    except Exception:
        pass

    for pid, entry in LOADED_PLUGINS.items():
        on_start = getattr(entry["module"], "on_startup", None)
        if callable(on_start):
            try:
                await on_start(PLUGIN_CTX)
            except Exception as ex:
                print(f"[Plugin Startup Error] {pid}: {ex}")

    tasks = []
    async def bot_supervisor():
        while not try_acquire_bot_lock():
            await asyncio.sleep(5)
        print(f"Bot polling lock acquired by PID {os.getpid()}")
        t_poll = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
        t_upload = asyncio.create_task(upload_worker())
        t_clean = asyncio.create_task(auto_delete_worker())
        t_sched = asyncio.create_task(scheduled_publish_worker())
        t_repost = asyncio.create_task(auto_repost_worker())
        t_healer = asyncio.create_task(auto_thumb_healer_worker())
        t_ping = asyncio.create_task(keep_alive_worker())
        tasks.extend([t_poll, t_upload, t_clean, t_sched, t_repost, t_healer, t_ping])
        await asyncio.gather(*tasks, return_exceptions=True)

    sup_task = asyncio.create_task(bot_supervisor())
    yield
    sup_task.cancel()
    for t in tasks:
        t.cancel()
    if BOT_LOCK_FP is not None:
        try:
            fcntl.flock(BOT_LOCK_FP.fileno(), fcntl.LOCK_UN)
            BOT_LOCK_FP.close()
        except Exception:
            pass
    await bot.session.close()

app = FastAPI(lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Load plugins BEFORE mounting routers and BEFORE fallback_router (cleanup_spam)
load_all_plugins(app)
app.include_router(plugin_api_router)
dp.include_router(plugin_bot_router)
dp.include_router(fallback_router)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    print(f"[Unhandled Error] {request.url.path}: {exc}")
    return JSONResponse(status_code=500, content={"detail": "সার্ভার সাময়িকভাবে ব্যস্ত আছে, কিছুক্ষণ পর আবার চেষ্টা করুন।"})

@app.get("/", response_class=HTMLResponse)
async def serve_mini_app():
    if "index" not in HTML_CACHE:
        path = "index.html" if os.path.exists("index.html") else "index (1).html"
        with open(path, "r", encoding="utf-8") as f:
            HTML_CACHE["index"] = f.read()
    return HTML_CACHE["index"]

@app.get("/admin", response_class=HTMLResponse)
async def serve_admin_panel():
    if "admin" not in HTML_CACHE:
        with open("admin.html", "r", encoding="utf-8") as f:
            HTML_CACHE["admin"] = f.read()
    return HTML_CACHE["admin"]

@app.get("/health")
async def health():
    return {"status": "ok"}

# ---------------- USER MINI APP APIS ----------------
@app.post("/api/auth")
async def api_auth(request: Request, bg: BackgroundTasks):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    now = datetime.now(timezone.utc)

    client_ip = get_client_ip(request)
    cf_cc = request.headers.get("cf-ipcountry", "").strip().upper()
    valid_cf_cc = cf_cc if (len(cf_cc) == 2 and cf_cc not in {"XX", "T1"}) else ""

    user = await users_col.find_one({"user_id": uid})
    should_track_visit = False
    if not user:
        user = {
            "user_id": uid, "name": tg_user.get("first_name", "User"),
            "username": tg_user.get("username", ""), "coins": 0,
            "vip_until": None, "weekly_refs": 0, "total_refs": 0,
            "completed_tasks": [], "ad_all_progress": {}, "is_blocked": False,
            "country_code": valid_cf_cc,
            "country": COUNTRY_NAMES.get(valid_cf_cc, valid_cf_cc) if valid_cf_cc else "",
            "last_ip": client_ip,
            "last_checkin": None, "last_mystery": None, "last_active": now, "created_at": now
        }
        await users_col.insert_one(user)
        should_track_visit = True
        GEO_USER_CACHE["data"] = None
    else:
        prev_active = user.get("last_active")
        if not prev_active or (now - prev_active.replace(tzinfo=timezone.utc)).total_seconds() > 300:
            should_track_visit = True
        upd = {"last_active": now, "is_blocked": False}
        if valid_cf_cc and user.get("country_code") != valid_cf_cc:
            upd["country_code"] = valid_cf_cc
            upd["country"] = COUNTRY_NAMES.get(valid_cf_cc, valid_cf_cc)
            upd["last_ip"] = client_ip
            GEO_USER_CACHE["data"] = None
        await users_col.update_one({"user_id": uid}, {"$set": upd})

    if not valid_cf_cc and is_public_ip(client_ip):
        if not user.get("country_code") or user.get("last_ip") != client_ip:
            bg.add_task(resolve_and_save_country, uid, client_ip)

    if should_track_visit:
        await track_visit_time_geo(valid_cf_cc or user.get("country_code", ""))

    cfg = await get_cached_settings()
    is_vip = bool(user.get("vip_until") and user["vip_until"].replace(tzinfo=timezone.utc) > now)
    mys_enabled = cfg.get("mystery_box_enabled", True)
    last_mys = user.get("last_mystery")
    mys_cooldown = 259200
    if not mys_enabled:
        mystery_ready = False
        mystery_next_sec = 0
    elif not last_mys:
        mystery_ready = True
        mystery_next_sec = 0
    else:
        elapsed_mys = (now - last_mys.replace(tzinfo=timezone.utc)).total_seconds()
        mystery_ready = elapsed_mys >= mys_cooldown
        mystery_next_sec = 0 if mystery_ready else max(1, int(mys_cooldown - elapsed_mys))
    free_hour = get_free_hour_status(cfg)
    plugin_widgets = await collect_client_widgets(user, cfg)

    return {
        "user": {
            "id": uid, "name": user["name"], "coins": user.get("coins", 0),
            "is_vip": is_vip, "is_admin": uid in ADMIN_IDS,
            "vip_until": user["vip_until"].isoformat() if is_vip else None,
            "weekly_refs": user.get("weekly_refs", 0),
            "total_refs": user.get("total_refs", 0),
            "mystery_ready": mystery_ready,
            "mystery_next_sec": mystery_next_sec,
            "completed_tasks": user.get("completed_tasks", []),
            "ref_link": f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"
        },
        "config": {
            "app_name": cfg.get("app_name", "VideoVault"),
            "bot_username": BOT_USERNAME,
            "welcome_notice": cfg.get("welcome_notice", "✨ মুভি লাইব্রেরিতে স্বাগতম!"),
            "monetag_zone_id": cfg.get("monetag_zone_id", ""),
            "has_direct_links": len(cfg.get("direct_links", [])) > 0,
            "ad_timer": cfg.get("ad_timer", 15),
            "vip_coin_price": cfg.get("vip_coin_price", 50),
            "unlock_all_coin_price": cfg.get("unlock_all_coin_price", 30),
            "ads_for_all_parts": cfg.get("ads_for_all_parts", 3),
            "invites_for_vip": cfg.get("invites_for_vip", 3),
            "welcome_bonus_coins": cfg.get("welcome_bonus_coins", 20),
            "friend_commission_coins": cfg.get("friend_commission_coins", 2),
            "banner_ad_code": cfg.get("banner_ad_code", ""),
            "banner_placement": cfg.get("banner_placement", "top_detail"),
            "native_ad_code": cfg.get("native_ad_code", ""),
            "native_placement": cfg.get("native_placement", "feed"),
            "ad_every_n_videos": cfg.get("ad_every_n_videos", 5),
            "mystery_box_enabled": cfg.get("mystery_box_enabled", True),
            "free_hour": free_hour,
            "daily_coin_reward": cfg.get("daily_coin_reward", 10),
            "share_unlock_enabled": cfg.get("share_unlock_enabled", True),
            "maintenance_mode": cfg.get("maintenance_mode", False),
            "maintenance_msg": cfg.get("maintenance_msg", "🔧 সার্ভার আপডেট চলছে!"),
            "contest_prize": cfg.get("contest_prize", ""),
            "contest_end_date": cfg.get("contest_end_date", ""),
            "tasks": cfg.get("tasks", []),
            "categories": get_cfg_categories(cfg),
            "chat_enabled": cfg.get("chat_enabled", True),
            "chat_slow_seconds": cfg.get("chat_slow_seconds", 10),
            "ai_chat_enabled": bool(cfg.get("ai_chat_enabled", True) and len(cfg.get("groq_api_keys", [])) > 0),
            "ai_bot_name": cfg.get("ai_bot_name", "তানহা"),
            "ai_bot_avatar": cfg.get("ai_bot_avatar", "")
        },
        "plugins": plugin_widgets
    }

@app.get("/api/search-suggest")
async def api_search_suggest(q: str = "", cat: str = "", allow_18: int = 0):
    q = (q or "").strip()
    if len(q) < 1:
        return {"items": [], "ai_matched": False}

    cfg = await get_cached_settings()
    cats = get_cfg_categories(cfg)
    cat = (cat or "").strip()
    selected_cat = next((c for c in cats if c.get("id") == cat), None) if (cat and cat != "all") else None
    is_18_cat = bool(selected_cat and selected_cat.get("is_18"))

    if is_18_cat and allow_18 != 1:
        return {"items": [], "ai_matched": False}

    query = {"is_published": {"$ne": False}}
    if is_18_cat:
        query["$or"] = [{"category": cat}, {"is_18": True}]
    else:
        query["is_18"] = {"$ne": True}
        if cat and cat != "all":
            low_cat = cat.lower()
            if low_cat in ("movies", "movie"):
                query["$or"] = [{"content_type": "movie"}, {"category": cat}]
            elif low_cat in ("web_series", "series", "webseries"):
                query["$or"] = [{"content_type": "series"}, {"category": cat}]
            else:
                query["category"] = cat

    q_num = q.lstrip("#").strip()
    safe_q = re.escape(q)
    q_cond = (
        {"$or": [{"title": {"$regex": safe_q, "$options": "i"}}, {"serial_num": int(q_num)}]}
        if q_num.isdigit()
        else {"title": {"$regex": safe_q, "$options": "i"}}
    )
    full_q = {"$and": [query, q_cond]} if "$or" in query else {**query, **q_cond}

    docs = await videos_col.find(
        full_q,
        {"title": 1, "thumbnail": 1, "serial_num": 1, "content_type": 1, "series_mode": 1, "category_name": 1, "parts": 1}
    ).sort("created_at", -1).limit(8).to_list(8)

    ai_matched = False
    if len(docs) == 0 and len(q) >= 2 and cfg.get("groq_api_keys"):
        ai_docs = await ai_smart_movie_search(q, allow_18=(is_18_cat and allow_18 == 1), cfg=cfg)
        if ai_docs:
            docs = ai_docs[:8]
            ai_matched = True

    items = []
    for v in docs:
        parts = v.get("parts", [])
        seasons_count = len({p.get("season", 0) for p in parts if p.get("season", 0) > 0})
        items.append({
            "id": str(v["_id"]),
            "serial_num": v.get("serial_num", 0),
            "title": v["title"],
            "thumbnail": v.get("thumbnail", ""),
            "content_type": v.get("content_type", "video"),
            "series_mode": v.get("series_mode", ""),
            "seasons_count": seasons_count,
            "category_name": v.get("category_name", ""),
            "qualities": list(dict.fromkeys(p.get("quality") for p in parts if p.get("quality"))),
            "parts_count": len(parts)
        })
    return {"items": items, "ai_matched": ai_matched}

@app.get("/api/videos")
async def api_videos(q: str = "", page: int = 1, cat: str = "", allow_18: int = 0):
    cat = (cat or "").strip()
    is_default_feed = (page == 1 and not q and (not cat or cat == "all") and allow_18 == 0)
    if is_default_feed and FEED_CACHE["data"] and time.time() < FEED_CACHE["expires"]:
        return FEED_CACHE["data"]

    cfg = await get_cached_settings()
    cats = get_cfg_categories(cfg)
    selected_cat = next((c for c in cats if c.get("id") == cat), None) if (cat and cat != "all") else None
    is_18_cat = bool(selected_cat and selected_cat.get("is_18"))

    if is_18_cat and allow_18 != 1:
        return {"trending": [], "latest": [], "ai_matched": False}

    skip = (page - 1) * 16
    query = {"is_published": {"$ne": False}}

    if is_18_cat or (allow_18 == 1 and cat and cat != "all" and is_18_cat):
        query["$or"] = [{"category": cat}, {"is_18": True}]
    else:
        query["is_18"] = {"$ne": True}
        if cat and cat != "all":
            low_cat = cat.lower()
            if low_cat in ("movies", "movie"):
                query["$or"] = [{"content_type": "movie"}, {"category": cat}]
            elif low_cat in ("web_series", "series", "webseries"):
                query["$or"] = [{"content_type": "series"}, {"category": cat}]
            else:
                query["category"] = cat

    if q:
        q_num = q.lstrip("#").strip()
        safe_q = re.escape(q)
        q_cond = (
            {"$or": [{"title": {"$regex": safe_q, "$options": "i"}}, {"serial_num": int(q_num)}]}
            if q_num.isdigit()
            else {"title": {"$regex": safe_q, "$options": "i"}}
        )
        if "$or" in query:
            query = {"$and": [query, q_cond]}
        else:
            query.update(q_cond)

    latest = await videos_col.find(query).sort("created_at", -1).skip(skip).limit(16).to_list(16)
    ai_matched = False

    if q and page == 1 and len(latest) == 0 and cfg.get("groq_api_keys"):
        ai_docs = await ai_smart_movie_search(q, allow_18=(is_18_cat and allow_18 == 1), cfg=cfg)
        if ai_docs:
            latest = ai_docs
            ai_matched = True

    trending = []
    if is_default_feed:
        pipeline = [
            {"$group": {"_id": "$video_id", "score": {"$sum": 1}}},
            {"$sort": {"score": -1}},
            {"$limit": 10}
        ]
        top_ids = await trending_col.aggregate(pipeline).to_list(10)
        obj_ids = [ObjectId(x["_id"]) for x in top_ids if ObjectId.is_valid(x["_id"])]
        if obj_ids:
            t_docs = await videos_col.find({"_id": {"$in": obj_ids}, "is_published": {"$ne": False}, "is_18": {"$ne": True}}).to_list(10)
            t_map = {str(d["_id"]): d for d in t_docs}
            trending = [t_map[x["_id"]] for x in top_ids if x["_id"] in t_map][:6]

    def serialize(v):
        parts = v.get("parts", [])
        seasons_count = len({p.get("season", 0) for p in parts if p.get("season", 0) > 0})
        return {
            "id": str(v["_id"]),
            "serial_num": v.get("serial_num", 0),
            "title": v["title"], "thumbnail": v.get("thumbnail", ""),
            "content_type": v.get("content_type", "video"),
            "series_mode": v.get("series_mode", ""),
            "seasons_count": seasons_count,
            "category": v.get("category", ""),
            "category_name": v.get("category_name", ""),
            "is_18": bool(v.get("is_18", False)),
            "qualities": list(dict.fromkeys(p.get("quality") for p in parts if p.get("quality"))),
            "parts_count": len(parts), "views": v.get("views", 0),
            "created_at": v["created_at"].strftime("%d %b %Y")
        }

    result = {"trending": [serialize(v) for v in trending], "latest": [serialize(v) for v in latest], "ai_matched": ai_matched}
    if is_default_feed:
        FEED_CACHE["data"] = result
        FEED_CACHE["expires"] = time.time() + 30
    return result

@app.get("/api/video/{vid_id}")
async def api_video_detail(vid_id: str, x_init_data: str = Header("")):
    tg_user = verify_telegram_init_data(x_init_data)
    uid = tg_user["id"]
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id), "is_published": {"$ne": False}})
    if not vid:
        raise HTTPException(404, "Video not found")
    user = await users_col.find_one({"user_id": uid}) or {}
    ad_all_prog = (user.get("ad_all_progress") or {}).get(vid_id, 0)
    user_unlocks = await unlocks_col.find({"user_id": uid, "video_id": vid_id}).to_list(200)
    unlocked_parts = {u["part_num"] for u in user_unlocks}
    all_unlocked = 0 in unlocked_parts
    ctype = vid.get("content_type", "video")
    parts = []
    seen_qualities = set()
    for p in vid.get("parts", []):
        q_val = (p.get("quality") or "").strip().lower()
        if ctype == "movie" and q_val:
            if q_val in seen_qualities:
                continue
            seen_qualities.add(q_val)
        parts.append({
            "part_num": p["part_num"],
            "season": p.get("season", 0),
            "ep_num": p.get("ep_num", p["part_num"]),
            "is_season_complete": bool(p.get("is_season_complete", False)),
            "title": p["title"],
            "quality": p.get("quality", ""),
            "size": p.get("file_size", 0),
            "unlocked": all_unlocked or (p["part_num"] in unlocked_parts)
        })
    seasons_count = len({p.get("season", 0) for p in parts if p.get("season", 0) > 0})
    return {
        "id": str(vid["_id"]), "serial_num": vid.get("serial_num", 0),
        "title": vid["title"], "thumbnail": vid.get("thumbnail", ""),
        "content_type": ctype,
        "series_mode": vid.get("series_mode", ""),
        "seasons_count": seasons_count,
        "category": vid.get("category", ""),
        "category_name": vid.get("category_name", ""),
        "is_18": bool(vid.get("is_18", False)),
        "views": vid.get("views", 0), "all_unlocked": all_unlocked,
        "ad_all_progress": ad_all_prog, "parts": parts
    }

@app.post("/api/video/{vid_id}/reload-thumb")
async def api_reload_thumb(vid_id: str, x_init_data: str = Header("")):
    tg_user = verify_telegram_init_data(x_init_data)
    if tg_user["id"] not in ADMIN_IDS:
        raise HTTPException(403, "Unauthorized")
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if not vid:
        raise HTTPException(404, "Video not found")
    fid = vid.get("thumb_file_id")
    if not fid:
        raise HTTPException(400, "এই থাম্বনেইলের টেলিগ্রাম ব্যাকআপ নেই!")
    try:
        new_url = await process_and_upload_thumb(fid)
    except Exception as ex:
        raise HTTPException(502, f"ইমেজ সার্ভার ব্যস্ত আছে ({str(ex)[:60]})! একটু পর আবার চেষ্টা করুন।")
    await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$set": {"thumbnail": new_url}})
    clear_feed_cache()
    return {"ok": True, "thumbnail": new_url}

@app.get("/api/live-activity")
async def api_live_activity():
    if ACTIVITY_CACHE["data"] is not None and time.time() < ACTIVITY_CACHE["expires"]:
        return ACTIVITY_CACHE["data"]
    docs = await activity_col.find().sort("created_at", -1).limit(10).to_list(10)
    items = [d.get("text", "") for d in docs if d.get("text")]
    ACTIVITY_CACHE["data"] = items
    ACTIVITY_CACHE["expires"] = time.time() + 20
    return items

@app.post("/api/mystery-box")
async def api_mystery_box(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    cfg = await get_cached_settings()
    if not cfg.get("mystery_box_enabled", True):
        raise HTTPException(400, "Mystery Box বর্তমানে বন্ধ আছে!")
    user = await users_col.find_one({"user_id": uid})
    if not user:
        raise HTTPException(404, "User not found")
    now = datetime.now(timezone.utc)
    mys_cooldown = 259200
    if user.get("last_mystery"):
        elapsed = (now - user["last_mystery"].replace(tzinfo=timezone.utc)).total_seconds()
        if elapsed < mys_cooldown:
            raise HTTPException(400, "⏳ ৩ দিন পর পর মিস্ট্রি বক্স খোলা যায়!")

    pool = [5, 7, 10, 12, 15, 20, 25]
    weights = [22, 23, 20, 14, 11, 7, 3]
    reward = random.choices(pool, weights=weights, k=1)[0]
    decoy_rewards = random.sample([x for x in pool if x != reward], 2)

    await users_col.update_one({"user_id": uid}, {"$inc": {"coins": reward}, "$set": {"last_mystery": now}})
    u_name = user.get("name", "User")[:14]
    await log_live_activity(f"🎁 {u_name} মিস্ট্রি বক্স থেকে +{reward} কয়েন জিতেছে!")
    return {
        "reward": reward,
        "decoy_rewards": decoy_rewards,
        "coins": user.get("coins", 0) + reward,
        "next_sec": mys_cooldown
    }

@app.post("/api/unlock/direct-link")
async def api_get_direct_link(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    cfg = await get_cached_settings()
    if cfg.get("maintenance_mode"):
        raise HTTPException(503, cfg.get("maintenance_msg", "Maintenance Mode Active"))
    links = cfg.get("direct_links", [])
    if not links:
        raise HTTPException(400, "No direct links configured")
    now_ts = time.time()
    AD_SESSIONS[tg_user["id"]] = now_ts
    await users_col.update_one({"user_id": tg_user["id"]}, {"$set": {"last_ad_start": now_ts}})
    return {"url": random.choice(links), "timer": cfg.get("ad_timer", 15)}

@app.post("/api/unlock/complete")
async def api_unlock_complete(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    vid_id = body.get("video_id")
    part_num = int(body.get("part_num", 0))
    method = body.get("method", "ad")
    ad_type = body.get("ad_type", "monetag")

    cfg = await get_cached_settings()
    if cfg.get("maintenance_mode"):
        raise HTTPException(503, cfg.get("maintenance_msg", "Maintenance Mode Active"))

    if not vid_id or not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id), "is_published": {"$ne": False}})
    if not vid:
        raise HTTPException(404, "Video not found")

    now = datetime.now(timezone.utc)
    user = await users_col.find_one({"user_id": uid})
    cc = user.get("country_code", "") if user else ""
    exp_hours = cfg.get("unlock_expiry_hours", 24)
    free_hour = get_free_hour_status(cfg)

    if method == "ad_all":
        req_ads = max(1, int(cfg.get("ads_for_all_parts", 3)))
        cur_prog = (user.get("ad_all_progress") or {}).get(vid_id, 0) + 1
        await track_analytics(ad_type, cc)
        if cur_prog >= req_ads:
            await users_col.update_one({"user_id": uid}, {"$unset": {f"ad_all_progress.{vid_id}": ""}})
            await unlocks_col.update_one(
                {"user_id": uid, "video_id": vid_id, "part_num": 0},
                {"$set": {"expires_at": now + timedelta(hours=exp_hours)}},
                upsert=True
            )
            return {"ok": True, "all_unlocked": True, "progress": req_ads, "required": req_ads}
        await users_col.update_one({"user_id": uid}, {"$set": {f"ad_all_progress.{vid_id}": cur_prog}})
        return {"ok": True, "all_unlocked": False, "progress": cur_prog, "required": req_ads}

    if method == "coin_all":
        price = cfg.get("unlock_all_coin_price", 30)
        res = await users_col.update_one({"user_id": uid, "coins": {"$gte": price}}, {"$inc": {"coins": -price}})
        if res.modified_count == 0:
            raise HTTPException(400, f"সব পার্ট আনলক করতে {price} কয়েন প্রয়োজন!")
        await unlocks_col.update_one(
            {"user_id": uid, "video_id": vid_id, "part_num": 0},
            {"$set": {"expires_at": now + timedelta(hours=exp_hours)}},
            upsert=True
        )
        await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$set": {"last_viewed_at": now}})
        await track_analytics("coin", cc)
        return {"ok": True, "all_unlocked": True, "coins": user.get("coins", 0) - price}

    part = next((p for p in vid.get("parts", []) if p["part_num"] == part_num), None)
    if not part:
        raise HTTPException(404, "Part not found")

    is_vip = bool(user.get("vip_until") and user["vip_until"].replace(tzinfo=timezone.utc) > now)
    already = await unlocks_col.find_one({"user_id": uid, "video_id": vid_id, "part_num": {"$in": [part_num, 0]}})
    new_coins = user.get("coins", 0)

    if not already and not is_vip and not free_hour["active"]:
        if method == "coin":
            res = await users_col.update_one({"user_id": uid, "coins": {"$gte": 10}}, {"$inc": {"coins": -10}})
            if res.modified_count == 0:
                raise HTTPException(400, "পর্যাপ্ত কয়েন নেই (১০ কয়েন প্রয়োজন)")
            new_coins -= 10
        await unlocks_col.insert_one({
            "user_id": uid, "video_id": vid_id, "part_num": part_num,
            "expires_at": now + timedelta(hours=exp_hours)
        })
        await track_analytics(method, cc)
        if method in ("ad", "monetag", "direct") and user.get("referred_by"):
            comm = int(cfg.get("friend_commission_coins", 2))
            if comm > 0:
                await users_col.update_one({"user_id": user["referred_by"]}, {"$inc": {"coins": comm}})
    elif is_vip and not already:
        await track_analytics("vip", cc)

    await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$inc": {"views": 1}, "$set": {"last_viewed_at": now}})
    await trending_col.insert_one({"video_id": vid_id, "created_at": now})

    try:
        await deliver_or_force_join(uid, vid, part, cfg)
    except Exception:
        raise HTTPException(400, "প্রথমে বটে /start দিন যাতে বট আপনাকে মেসেজ পাঠাতে পারে!")

    return {"ok": True, "bot_url": f"https://t.me/{BOT_USERNAME}", "coins": new_coins}

@app.post("/api/checkin")
async def api_checkin(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    user = await users_col.find_one({"user_id": uid})
    now = datetime.now(timezone.utc)
    if user.get("last_checkin") and (now - user["last_checkin"].replace(tzinfo=timezone.utc)).total_seconds() < 86400:
        raise HTTPException(400, "আজকের চেক-ইন ইতিমধ্যেই নেওয়া হয়েছে!")
    reward = (await get_cached_settings()).get("daily_coin_reward", 10)
    await users_col.update_one({"user_id": uid}, {"$inc": {"coins": reward}, "$set": {"last_checkin": now}})
    return {"coins": user.get("coins", 0) + reward, "reward": reward}

@app.post("/api/buy-vip")
async def api_buy_vip(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    cfg = await get_cached_settings()
    price = cfg.get("vip_coin_price", 50)
    res = await users_col.update_one({"user_id": uid, "coins": {"$gte": price}}, {"$inc": {"coins": -price}})
    if res.modified_count == 0:
        raise HTTPException(400, f"VIP কিনতে {price} কয়েন প্রয়োজন!")
    user = await users_col.find_one({"user_id": uid})
    now = datetime.now(timezone.utc)
    base = user["vip_until"].replace(tzinfo=timezone.utc) if (user.get("vip_until") and user["vip_until"].replace(tzinfo=timezone.utc) > now) else now
    new_vip = base + timedelta(days=1)
    await users_col.update_one({"user_id": uid}, {"$set": {"vip_until": new_vip}})
    return {"vip_until": new_vip.isoformat(), "coins": user.get("coins", 0)}

@app.post("/api/task/complete")
async def api_task_complete(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    task_id = body.get("task_id")
    cfg = await get_cached_settings()
    task = next((t for t in cfg.get("tasks", []) if t.get("id") == task_id), None)
    if not task:
        raise HTTPException(404, "টাস্ক পাওয়া যায়নি!")
    reward = int(task.get("reward", 10))
    res = await users_col.update_one(
        {"user_id": uid, "completed_tasks": {"$ne": task_id}},
        {"$push": {"completed_tasks": task_id}, "$inc": {"coins": reward}}
    )
    if res.modified_count == 0:
        raise HTTPException(400, "আপনি এই টাস্কটি আগেই সম্পন্ন করেছেন!")
    user = await users_col.find_one({"user_id": uid})
    return {"coins": user.get("coins", 0), "reward": reward, "completed_tasks": user.get("completed_tasks", [])}

@app.get("/api/leaderboard")
async def api_leaderboard():
    if LEADERBOARD_CACHE["data"] and time.time() < LEADERBOARD_CACHE["expires"]:
        return LEADERBOARD_CACHE["data"]
    top_users = await users_col.find({"weekly_refs": {"$gt": 0}}).sort("weekly_refs", -1).limit(10).to_list(10)
    data = [{"name": u.get("name", "User")[:18], "refs": u.get("weekly_refs", 0)} for u in top_users]
    LEADERBOARD_CACHE["data"] = data
    LEADERBOARD_CACHE["expires"] = time.time() + 60
    return data

@app.post("/api/request-video")
async def api_request_video(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    title = (body.get("title") or "").strip()
    if len(title) < 2:
        raise HTTPException(400, "মুভির নাম লিখুন!")
    doc = {
        "user_id": tg_user["id"],
        "name": tg_user.get("first_name", "User"),
        "title": title[:120],
        "created_at": datetime.now(timezone.utc)
    }
    await requests_col.insert_one(doc)
    return {"ok": True}

@app.post("/api/support")
async def api_support(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    msg_text = (body.get("message") or "").strip()
    photo_b64 = body.get("photo_base64", "")
    if not msg_text and not photo_b64:
        raise HTTPException(400, "অনুগ্রহ করে সমস্যা লিখুন বা ছবি দিন!")

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ উত্তর দিন", callback_data=f"sup_reply_{uid}")
    ]])
    header = f"💬 <b>সাপোর্ট মেসেজ:</b>\n👤 {html.escape(tg_user.get('first_name', 'User'))} (<code>{uid}</code>)\n\n{html.escape(msg_text)}"

    for aid in ADMIN_IDS:
        try:
            if photo_b64 and "," in photo_b64:
                raw_bytes = base64.b64decode(photo_b64.split(",", 1)[1])
                sent = await bot.send_photo(aid, photo=BufferedInputFile(raw_bytes, filename="support.jpg"), caption=header, parse_mode="HTML", reply_markup=kb)
            else:
                sent = await bot.send_message(aid, text=header, parse_mode="HTML", reply_markup=kb)
            await support_col.insert_one({"user_id": uid, "admin_msg_id": sent.message_id, "created_at": datetime.now(timezone.utc)})
        except Exception:
            pass
    return {"ok": True}

# ---------------- LIVE CHAT APIS ----------------
async def get_cached_chat_messages():
    if CHAT_CACHE["data"] is not None and time.time() < CHAT_CACHE["expires"]:
        return CHAT_CACHE["data"]
    docs = await chat_col.find().sort("created_at", -1).limit(50).to_list(50)
    docs.reverse()
    msgs = [
        {
            "id": str(d["_id"]), "user_id": d["user_id"],
            "name": d.get("name", "User"), "role": d.get("role", "user"),
            "avatar": d.get("avatar", ""),
            "reply_to_name": d.get("reply_to_name", ""),
            "reply_to_text": d.get("reply_to_text", ""),
            "text": d.get("text", ""),
            "ts": d["created_at"].replace(tzinfo=timezone.utc).isoformat()
        }
        for d in docs
    ]
    CHAT_CACHE["data"] = msgs
    CHAT_CACHE["expires"] = time.time() + 4
    return msgs

@app.get("/api/chat/messages")
async def api_chat_messages(x_init_data: str = Header("")):
    verify_telegram_init_data(x_init_data)
    cfg = await get_cached_settings()
    msgs = await get_cached_chat_messages()
    return {"enabled": cfg.get("chat_enabled", True), "messages": msgs}

@app.post("/api/chat/send")
async def api_chat_send(request: Request, bg: BackgroundTasks):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    uid = tg_user["id"]
    is_admin = uid in ADMIN_IDS
    cfg = await get_cached_settings()

    if not cfg.get("chat_enabled", True) and not is_admin:
        raise HTTPException(403, "🔒 চ্যাট বর্তমানে বন্ধ আছে!")

    user = await users_col.find_one({"user_id": uid})
    if user and user.get("chat_muted") and not is_admin:
        raise HTTPException(403, "🚫 আপনি চ্যাটে মিউট আছেন!")

    text = re.sub(r"\s+", " ", (body.get("text") or "")).strip()
    if len(text) < 1 or len(text) > 300:
        raise HTTPException(400, "মেসেজ ১ থেকে ৩০০ অক্ষরের মধ্যে হতে হবে!")

    if not is_admin:
        if contains_forbidden_link(text):
            raise HTTPException(400, "⚠️ চ্যাটে লিংক বা ফোন নম্বর নিষিদ্ধ!")
        slow_sec = int(cfg.get("chat_slow_seconds", 10))
        last_sent = CHAT_COOLDOWN.get(uid, 0)
        elapsed = time.time() - last_sent
        if elapsed < slow_sec:
            raise HTTPException(429, f"⏳ {max(1, int(slow_sec - elapsed))} সেকেন্ড পর আবার পাঠান!")

    now = datetime.now(timezone.utc)
    is_vip = bool(user and user.get("vip_until") and user["vip_until"].replace(tzinfo=timezone.utc) > now)
    role = "admin" if is_admin else ("vip" if is_vip else "user")
    name = "Admin" if is_admin else (user.get("name") if user else tg_user.get("first_name", "User"))

    reply_name = (body.get("reply_to_name") or "").strip()[:28]
    reply_text = (body.get("reply_to_text") or "").strip()[:80]

    await chat_col.insert_one({
        "user_id": uid, "name": name[:28], "role": role,
        "reply_to_name": reply_name, "reply_to_text": reply_text,
        "text": text, "created_at": now
    })
    CHAT_COOLDOWN[uid] = time.time()
    clear_chat_cache()

    if cfg.get("ai_chat_enabled", True) and cfg.get("groq_api_keys"):
        bg.add_task(maybe_trigger_ai_reply, name[:28], text)

    return {"ok": True}

@app.delete("/api/chat/message/{msg_id}")
async def api_chat_delete_msg(msg_id: str, x_init_data: str = Header("")):
    tg_user = verify_telegram_init_data(x_init_data)
    if tg_user["id"] not in ADMIN_IDS:
        raise HTTPException(403, "অনুমতি নেই")
    if ObjectId.is_valid(msg_id):
        await chat_col.delete_one({"_id": ObjectId(msg_id)})
        clear_chat_cache()
    return {"ok": True}

@app.post("/api/chat/mute/{target_uid}")
async def api_chat_mute_user(target_uid: int, x_init_data: str = Header("")):
    tg_user = verify_telegram_init_data(x_init_data)
    if tg_user["id"] not in ADMIN_IDS:
        raise HTTPException(403, "Unauthorized")
    if target_uid in ADMIN_IDS or target_uid <= 0:
        raise HTTPException(400, "অ্যাডমিনকে মিউট করা যাবে না!")
    u = await users_col.find_one({"user_id": target_uid})
    new_val = not bool(u and u.get("chat_muted"))
    await users_col.update_one({"user_id": target_uid}, {"$set": {"chat_muted": new_val}})
    if new_val:
        await chat_col.delete_many({"user_id": target_uid})
        clear_chat_cache()
    return {"muted": new_val}

@app.post("/api/chat/clear")
async def api_chat_clear(request: Request):
    body = await request.json()
    tg_user = verify_telegram_init_data(body.get("initData", ""))
    if tg_user["id"] not in ADMIN_IDS:
        raise HTTPException(403, "Unauthorized")
    await chat_col.delete_many({})
    clear_chat_cache()
    return {"ok": True}

# ---------------- ADMIN PANEL APIS ----------------
@app.get("/api/admin/plugins")
async def admin_list_plugins(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    cfg = await get_settings()
    out = []
    for pid, entry in LOADED_PLUGINS.items():
        meta = entry["meta"]
        enabled, p_cfg = get_merged_plugin_config(pid, meta, cfg)
        out.append({
            "id": pid,
            "name": meta.get("name", pid),
            "version": meta.get("version", "1.0"),
            "description": meta.get("description", ""),
            "ui_slot": meta.get("ui_slot", ""),
            "file": entry.get("file", ""),
            "enabled": enabled,
            "config_schema": meta.get("config_schema", []),
            "config": p_cfg
        })
    return out

@app.post("/api/admin/plugins/{plugin_id}/config")
async def admin_save_plugin_config(plugin_id: str, request: Request, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if plugin_id not in LOADED_PLUGINS:
        raise HTTPException(404, "Plugin not found")
    body = await request.json()
    enabled = bool(body.get("enabled", True))
    cfg_vals = body.get("config") or {}
    save_obj = {"enabled": enabled}
    for k, v in cfg_vals.items():
        if k != "enabled":
            save_obj[k] = v
    await settings_col.update_one(
        {"_id": "global"},
        {"$set": {f"plugins_config.{plugin_id}": save_obj}},
        upsert=True
    )
    SETTINGS_CACHE["data"] = None
    return {"ok": True}

@app.get("/api/admin/stats")
async def admin_stats(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    now = datetime.now(timezone.utc)
    now_bd = bd_now()
    total_users = await users_col.count_documents({})
    live_online = await users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
    active_24h = await users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
    blocked_users = await users_col.count_documents({"is_blocked": True})
    total_videos = await videos_col.count_documents({"is_published": {"$ne": False}})
    scheduled_videos = await videos_col.count_documents({"is_published": False})
    trending_24h = await trending_col.count_documents({})

    today = now_bd.strftime("%Y-%m-%d")
    today_ad = await analytics_col.find_one({"date": today}) or {}
    recent_ads = await analytics_col.find().sort("date", -1).limit(7).to_list(7)
    ad_7d = {
        "monetag": sum(x.get("monetag", 0) for x in recent_ads),
        "direct": sum(x.get("direct", 0) for x in recent_ads),
        "coin": sum(x.get("coin", 0) for x in recent_ads),
        "share": sum(x.get("share", 0) for x in recent_ads)
    }

    country_hits_7d = {}
    hourly_totals = {h: 0 for h in range(24)}
    hourly_high_cpm = {h: 0 for h in range(24)}
    for doc in recent_ads:
        for cc, cnt in (doc.get("countries") or {}).items():
            country_hits_7d[cc] = country_hits_7d.get(cc, 0) + cnt
        for hr_str, cnt in (doc.get("hours") or {}).items():
            try:
                h_int = int(hr_str)
                if 0 <= h_int <= 23:
                    hourly_totals[h_int] += cnt
            except Exception:
                pass
        for hr_str, cnt in (doc.get("high_cpm_hours") or {}).items():
            try:
                h_int = int(hr_str)
                if 0 <= h_int <= 23:
                    hourly_high_cpm[h_int] += cnt
            except Exception:
                pass

    if GEO_USER_CACHE["data"] is not None and time.time() < GEO_USER_CACHE["expires"]:
        user_geo = GEO_USER_CACHE["data"]
    else:
        geo_pipe = [
            {"$match": {"country_code": {"$exists": True, "$ne": ""}}},
            {"$group": {"_id": "$country_code", "users": {"$sum": 1}, "name": {"$first": "$country"}}},
            {"$sort": {"users": -1}},
            {"$limit": 12}
        ]
        geo_docs = await users_col.aggregate(geo_pipe).to_list(12)
        user_geo = {
            d["_id"]: {"users": d["users"], "name": d.get("name") or COUNTRY_NAMES.get(d["_id"], d["_id"])}
            for d in geo_docs
        }
        GEO_USER_CACHE["data"] = user_geo
        GEO_USER_CACHE["expires"] = time.time() + 60

    all_ccs = set(user_geo.keys()) | set(country_hits_7d.keys())
    countries_list = []
    for cc in all_ccs:
        u_info = user_geo.get(cc, {})
        countries_list.append({
            "code": cc,
            "flag": COUNTRY_FLAGS.get(cc, "🌐"),
            "name": u_info.get("name") or COUNTRY_NAMES.get(cc, cc),
            "users": u_info.get("users", 0),
            "hits_7d": country_hits_7d.get(cc, 0),
            "high_cpm": cc in HIGH_CPM_CODES
        })
    countries_list.sort(key=lambda x: (x["hits_7d"], x["users"]), reverse=True)

    peak_hours = [
        {"hour": h, "label": hour_ampm_label(h), "total": hourly_totals[h], "high_cpm": hourly_high_cpm[h]}
        for h in range(24)
    ]
    best_hr = max(peak_hours, key=lambda x: x["total"])
    best_cpm_hr = max(peak_hours, key=lambda x: x["high_cpm"])

    return {
        "total_users": total_users, "live_online": live_online,
        "active_24h": active_24h, "blocked_users": blocked_users,
        "total_videos": total_videos, "scheduled_videos": scheduled_videos,
        "unlocks_24h": trending_24h, "reposts_today": today_ad.get("reposts", 0),
        "ad_today": {
            "monetag": today_ad.get("monetag", 0), "direct": today_ad.get("direct", 0),
            "coin": today_ad.get("coin", 0), "share": today_ad.get("share", 0)
        },
        "ad_7d": ad_7d,
        "countries": countries_list[:10],
        "peak_hours": peak_hours,
        "top_peak_label": f"{best_hr['label']} ({best_hr['total']} হিট)" if best_hr["total"] > 0 else "ডেটা নেই",
        "top_cpm_peak_label": f"{best_cpm_hr['label']} ({best_cpm_hr['high_cpm']} হাই-CPM)" if best_cpm_hr["high_cpm"] > 0 else "ডেটা নেই"
    }

@app.get("/api/admin/settings")
async def admin_get_settings(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    cfg = await get_settings()
    if not cfg.get("categories"):
        cfg["categories"] = DEFAULT_CATEGORIES
    return cfg

@app.post("/api/admin/settings")
async def admin_save_settings(request: Request, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    data = await request.json()
    data.pop("_id", None)
    await settings_col.update_one({"_id": "global"}, {"$set": data}, upsert=True)
    SETTINGS_CACHE["data"] = None
    GROQ_MODELS_CACHE["expires"] = 0
    clear_feed_cache()
    return {"ok": True}

@app.post("/api/admin/test-ai")
async def admin_test_ai(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    GROQ_MODELS_CACHE["expires"] = 0
    cfg = await get_settings()
    keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
    if not keys:
        return {"ok": False, "detail": "কোনো Groq API Key দেওয়া নেই!"}
    bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
    reply, err, mdl = await call_groq_chat(
        keys,
        f"You are '{bot_name}', a warm playful Bangladeshi girl. Start with @রাকিব and reply casually in Bengali in 1 short sentence.",
        [{"role": "user", "content": "[রাকিব]: হাই কেমন আছো?"}]
    )
    if reply:
        return {"ok": True, "reply": f"[{mdl}] {reply}"}
    return {"ok": False, "detail": err or AI_STATE.get("last_error") or "Unknown error"}

@app.post("/api/admin/upload-ai-avatar")
async def admin_upload_ai_avatar(request: Request, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    body = await request.json()
    photo_b64 = body.get("photo_base64", "")
    if not photo_b64 or "," not in photo_b64:
        raise HTTPException(400, "একটি ছবি সিলেক্ট করুন!")
    raw_bytes = base64.b64decode(photo_b64.split(",", 1)[1])
    def _resize_av(b):
        im = Image.open(io.BytesIO(b)).convert("RGB")
        im.thumbnail((400, 400), Image.Resampling.LANCZOS)
        o = io.BytesIO()
        im.save(o, format="JPEG", quality=88, optimize=True)
        return o.getvalue()
    av_bytes = await asyncio.to_thread(_resize_av, raw_bytes)
    try:
        url = await upload_to_any_cdn(av_bytes)
    except Exception as ex:
        raise HTTPException(502, f"ইমেজ সার্ভার ব্যর্থ হয়েছে ({str(ex)[:60]})! একটু পর চেষ্টা করুন।")
    await settings_col.update_one({"_id": "global"}, {"$set": {"ai_bot_avatar": url}}, upsert=True)
    SETTINGS_CACHE["data"] = None
    return {"ok": True, "url": url}

@app.get("/api/admin/chat")
async def admin_get_chat(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    cfg = await get_cached_settings()
    msgs = await get_cached_chat_messages()
    muted_docs = await users_col.find({"chat_muted": True}, {"user_id": 1}).to_list(500)
    muted_ids = {d["user_id"] for d in muted_docs}
    enriched = [{**m, "muted": m["user_id"] in muted_ids} for m in msgs]
    return {"enabled": cfg.get("chat_enabled", True), "messages": enriched, "last_ai_error": AI_STATE.get("last_error", "")}

@app.post("/api/admin/chat/send")
async def admin_send_chat(request: Request, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    body = await request.json()
    text = re.sub(r"\s+", " ", (body.get("text") or "")).strip()
    if not text:
        raise HTTPException(400, "মেসেজ লিখুন!")
    await chat_col.insert_one({
        "user_id": 0, "name": "Admin", "role": "admin",
        "text": text[:500], "created_at": datetime.now(timezone.utc)
    })
    clear_chat_cache()
    return {"ok": True}

@app.delete("/api/admin/chat/message/{msg_id}")
async def admin_del_chat_msg(msg_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if ObjectId.is_valid(msg_id):
        await chat_col.delete_one({"_id": ObjectId(msg_id)})
        clear_chat_cache()
    return {"ok": True}

@app.post("/api/admin/chat/clear")
async def admin_clear_chat(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    await chat_col.delete_many({})
    clear_chat_cache()
    return {"ok": True}

@app.post("/api/admin/chat/mute/{target_uid}")
async def admin_toggle_mute_user(target_uid: int, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if target_uid <= 0 or target_uid in ADMIN_IDS:
        raise HTTPException(400, "অ্যাডমিনকে মিউট করা যাবে না!")
    u = await users_col.find_one({"user_id": target_uid})
    new_val = not bool(u and u.get("chat_muted"))
    await users_col.update_one({"user_id": target_uid}, {"$set": {"chat_muted": new_val}})
    if new_val:
        await chat_col.delete_many({"user_id": target_uid})
        clear_chat_cache()
    return {"muted": new_val}

@app.get("/api/admin/videos")
async def admin_list_videos(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    vids = await videos_col.find().sort("created_at", -1).limit(200).to_list(200)
    res = []
    for v in vids:
        pub = v.get("is_published", True) is not False
        pub_at = v.get("publish_at")
        parts = v.get("parts", [])
        res.append({
            "id": str(v["_id"]),
            "serial_num": v.get("serial_num", 0),
            "title": v["title"],
            "content_type": v.get("content_type", "video"),
            "category": v.get("category", ""),
            "category_name": v.get("category_name", ""),
            "is_18": bool(v.get("is_18", False)),
            "thumbnail": v.get("thumbnail", ""),
            "has_thumb_backup": bool(v.get("thumb_file_id")),
            "parts_count": len(parts),
            "views": v.get("views", 0),
            "repost_count": v.get("repost_count", 0),
            "protect": v.get("protect_content", False),
            "is_published": pub,
            "publish_at_bd": format_bd_ampm(pub_at) if (not pub and pub_at) else ""
        })
    return res

@app.get("/api/admin/video/{vid_id}/details")
async def admin_video_details(vid_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if not vid:
        raise HTTPException(404, "Not found")
    return {
        "id": str(vid["_id"]),
        "title": vid.get("title", ""),
        "parts": vid.get("parts", [])
    }

@app.delete("/api/admin/video/{vid_id}/part/{part_num}")
async def admin_delete_single_part(vid_id: str, part_num: int, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid ID")
    await videos_col.update_one(
        {"_id": ObjectId(vid_id)},
        {"$pull": {"parts": {"part_num": part_num}}}
    )
    clear_feed_cache()
    return {"ok": True}

@app.post("/api/admin/videos/allow-forward-all")
async def admin_allow_forward_all(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    await videos_col.update_many({}, {"$set": {"protect_content": False}})
    return {"ok": True}

@app.post("/api/admin/video/{vid_id}/reload-thumb")
async def admin_reload_thumb(vid_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if not vid:
        raise HTTPException(404, "Video not found")
    fid = vid.get("thumb_file_id")
    if not fid:
        raise HTTPException(400, "এই থাম্বনেইলের টেলিগ্রাম ব্যাকআপ নেই!")
    try:
        new_url = await process_and_upload_thumb(fid)
    except Exception as ex:
        raise HTTPException(502, f"ইমেজ সার্ভার ব্যস্ত আছে ({str(ex)[:60]})! একটু পর আবার চেষ্টা করুন।")
    await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$set": {"thumbnail": new_url}})
    clear_feed_cache()
    return {"ok": True, "thumbnail": new_url}

@app.post("/api/admin/video/{vid_id}/update-thumb")
async def admin_update_thumb(vid_id: str, request: Request, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if not vid:
        raise HTTPException(404, "Video not found")
    body = await request.json()
    photo_b64 = body.get("photo_base64", "")
    if not photo_b64 or "," not in photo_b64:
        raise HTTPException(400, "ছবি সিলেক্ট করুন!")
    raw_bytes = base64.b64decode(photo_b64.split(",", 1)[1])
    webp_bytes = await asyncio.to_thread(process_image_bytes_to_webp, raw_bytes)
    try:
        new_url = await upload_to_any_cdn(webp_bytes)
    except Exception as ex:
        raise HTTPException(502, f"ইমেজ সার্ভার আপলোড ব্যর্থ ({str(ex)[:60]})!")

    thumb_fid = vid.get("thumb_file_id", "")
    thumb_msg_id = vid.get("thumb_msg_id")
    if STORAGE_CHANNEL_ID:
        try:
            sent_t = await bot.send_photo(
                STORAGE_CHANNEL_ID,
                photo=BufferedInputFile(raw_bytes, filename="thumb.jpg"),
                caption=f"🖼️ Backup Thumb: {vid['title'][:60]}"
            )
            thumb_fid = sent_t.photo[-1].file_id
            thumb_msg_id = sent_t.message_id
        except Exception:
            pass

    await videos_col.update_one(
        {"_id": ObjectId(vid_id)},
        {"$set": {"thumbnail": new_url, "thumb_file_id": thumb_fid, "thumb_msg_id": thumb_msg_id}}
    )
    clear_feed_cache()
    return {"ok": True, "thumbnail": new_url}

@app.post("/api/admin/video/{vid_id}/publish")
async def admin_publish_video(vid_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    now = datetime.now(timezone.utc)
    await videos_col.update_one(
        {"_id": ObjectId(vid_id)},
        {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}}
    )
    clear_feed_cache()
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if vid:
        await send_channel_notification(vid)
    return {"ok": True}

@app.post("/api/admin/video/{vid_id}/repost")
async def admin_repost_video(vid_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if not vid:
        raise HTTPException(404, "Video not found")
    await repost_video_doc(vid, datetime.now(timezone.utc))
    return {"ok": True}

@app.delete("/api/admin/video/{vid_id}")
async def admin_delete_video(vid_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if ObjectId.is_valid(vid_id):
        await videos_col.delete_one({"_id": ObjectId(vid_id)})
        clear_feed_cache()
    return {"ok": True}

@app.patch("/api/admin/video/{vid_id}/protect")
async def admin_toggle_protect(vid_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    if not ObjectId.is_valid(vid_id):
        raise HTTPException(400, "Invalid video ID")
    vid = await videos_col.find_one({"_id": ObjectId(vid_id)})
    if not vid:
        raise HTTPException(404, "Video not found")
    new_val = not vid.get("protect_content", False)
    await videos_col.update_one({"_id": ObjectId(vid_id)}, {"$set": {"protect_content": new_val}})
    return {"protect": new_val}

@app.get("/api/admin/requests")
async def admin_list_requests(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    reqs = await requests_col.find().sort("created_at", -1).limit(30).to_list(30)
    return [{"id": str(r["_id"]), "name": r.get("name", "User"), "title": r.get("title", ""), "date": r["created_at"].strftime("%d %b")} for r in reqs]

@app.delete("/api/admin/request/{req_id}")
async def admin_delete_request(req_id: str, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    await requests_col.delete_one({"_id": ObjectId(req_id)})
    return {"ok": True}

@app.post("/api/admin/reset-contest")
async def admin_reset_contest(x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    await users_col.update_many({}, {"$set": {"weekly_refs": 0}})
    LEADERBOARD_CACHE["data"] = None
    return {"ok": True}

async def do_broadcast(text: str, photo_url: str):
    cursor = users_col.find({"is_blocked": {"$ne": True}}, {"user_id": 1})
    async for u in cursor:
        uid = u["user_id"]
        try:
            if photo_url:
                sent = await bot.send_photo(uid, photo=photo_url, caption=text, parse_mode="HTML")
            else:
                sent = await bot.send_message(uid, text=text, parse_mode="HTML")
            await log_bot_msg(uid, sent.message_id)
            await asyncio.sleep(0.05)
        except TelegramForbiddenError:
            await users_col.update_one({"user_id": uid}, {"$set": {"is_blocked": True}})
        except Exception:
            pass

@app.post("/api/admin/broadcast")
async def admin_broadcast(request: Request, bg: BackgroundTasks, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    body = await request.json()
    bg.add_task(do_broadcast, body.get("text", ""), body.get("photo", ""))
    return {"ok": True, "message": "Broadcast started"}

async def do_wakeup(days: int, custom_msg: str):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔥 নতুন মুভি দেখুন", web_app=WebAppInfo(url=MINI_APP_URL))
    ]])
    cursor = users_col.find({"is_blocked": {"$ne": True}, "last_active": {"$lte": cutoff}}, {"user_id": 1})
    async for u in cursor:
        uid = u["user_id"]
        try:
            sent = await bot.send_message(uid, text=custom_msg, parse_mode="HTML", reply_markup=kb)
            await log_bot_msg(uid, sent.message_id)
            await asyncio.sleep(0.05)
        except TelegramForbiddenError:
            await users_col.update_one({"user_id": uid}, {"$set": {"is_blocked": True}})
        except Exception:
            pass

@app.post("/api/admin/wakeup")
async def admin_wakeup(request: Request, bg: BackgroundTasks, x_admin_pass: str = Header(None)):
    verify_admin(x_admin_pass)
    body = await request.json()
    cfg = await get_cached_settings()
    days = int(body.get("days") or cfg.get("wakeup_days", 3))
    msg = body.get("text") or "🔥 অনেক দিন পর আমাদের অ্যাপে দারুণ সব নতুন মুভি ও ভিডিও এসেছে! এখনি দেখে নিন 👇"
    bg.add_task(do_wakeup, days, msg)
    return {"ok": True}
