import re
import html
import json
import time
import asyncio
from urllib.parse import urlparse
from datetime import datetime, timezone
from collections import defaultdict, deque
import httpx
from aiogram import types, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from aiogram.exceptions import TelegramBadRequest
from fastapi import Request

PLUGIN_META = {
    "id": "gemini_ai",
    "name": "✨ Google Gemini AI (Strict DB + Live + All-Admin Req)",
    "version": "3.2",
    "description": "১০০% নিজস্ব ডাটাবেজ-লকড AI, সাজেশন + বাধ্যতামূলক রিকোয়েস্ট বাটন, সব অ্যাডমিনের কাছে রিকোয়েস্ট অ্যালার্ট, লাইভ স্ট্রিমিং ও চ্যাটবক্স স্ক্রল ফিক্স।",
    "default_enabled": True,
    "ui_slot": "home_bottom",
    "config_schema": [
        {"key": "gemini_keys", "label": "Gemini API Keys (AQ... বা AIza..., প্রতি লাইনে একটি)", "type": "textarea", "default": ""},
        {"key": "preferred_model", "label": "মডেল নাম (যেমন: gemini-2.5-flash)", "type": "text", "default": "gemini-2.5-flash"},
        {"key": "fallback_to_groq", "label": "Gemini ব্যর্থ হলে অটো Groq ব্যাকআপ চলবে?", "type": "boolean", "default": True},
        {"key": "inbox_enabled", "label": "বটের ইনবক্সে (Private DM) পার্সোনাল AI চ্যাট চালু?", "type": "boolean", "default": True},
        {"key": "inbox_daily_limit", "label": "ইনবক্স ডেইলি মেসেজ লিমিট (0 = আনলিমিটেড)", "type": "text", "default": "50"},
        {"key": "inbox_cooldown_sec", "label": "ইনবক্স কুলডাউন (সেকেন্ড)", "type": "text", "default": "2"},
        {"key": "extra_system_rules", "label": "অ্যাডমিন এক্সট্রা নির্দেশনা (ঐচ্ছিক)", "type": "textarea", "default": ""}
    ]
}

_KEY_IDX = {"i": 0}
_MODELS_CACHE = {"models": [], "expires": 0.0}
_DEAD_MODELS = set()
_AI_STATS = {"gemini_ok": 0, "groq_ok": 0, "last_provider": "-", "last_ms": 0}
_BOT_INFO = {"username": ""}

_LIVE_CHAT_DRAFT = {"active": False, "text": "", "name": "", "avatar": "", "updated_at": 0.0}
_INBOX_HISTORIES = defaultdict(lambda: deque(maxlen=16))
_INBOX_LAST_TS = {}
_INBOX_DAILY_COUNT = {}

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_MEDIA_STOP = {
    "movie", "movies", "series", "web", "webseries", "video", "videos", "full", "hd", "fhd", "4k",
    "link", "links", "watch", "download", "please", "plz", "pls", "vai", "bhai", "bro",
    "apu", "jan", "sona", "baby", "new", "latest", "best", "good", "ekta", "akta", "kono",
    "dao", "den", "din", "de", "deba", "diba", "ache", "ase", "nai", "lagbe", "chai", "kothay",
    "tomader", "amader", "tomar", "amar", "apnader", "apnar", "database", "databases", "server",
    "app", "bot", "list", "catalog", "collection", "available", "all", "show", "tell", "give",
    "kiki", "ki", "kon", "kota", "koto", "gulo", "gula", "er", "ta", "ti", "te", "e", "o",
    "মুভি", "মুভিগুলো", "ছবি", "সিরিজ", "ওয়েব", "নাটক", "ভিডিও", "লিংক", "দাও", "দিন", "দেন", "দে",
    "আছে", "নাই", "থাকলে", "লাগবে", "চাই", "একটা", "কোনো", "ভালো", "নতুন", "দেখবো", "দেখব", "প্লিজ",
    "ভাই", "জান", "তোমাদের", "আমাদের", "তোমার", "আমার", "আপনাদের", "ডাটাবেস", "ডাটাবেজ", "ডাটাবেসে",
    "ডাটাবেজে", "ডাটা", "সার্ভার", "সার্ভারে", "অ্যাপ", "অ্যাপে", "বট", "বটে", "কি", "কী", "কোন",
    "কতগুলো", "সব", "সবগুলো", "লিস্ট", "তালিকা", "দেখাও", "বলো", "বলেন", "জানাও", "খুঁজে", "খুঁজছি"
}

_MEDIA_INTENT_RE = re.compile(
    r"(?i)(?:#\d+|\b(?:movie|movies|series|season|episode|ep\s*\d+|bangla|hindi|south|hollywood|korean|tamil|thriller|horror|romantic|comedy|action|link|watch|download|search|find|suggest|database|server|list|catalog|collection)\b|"
    r"মুভি|ছবি|সিরিজ|নাটক|হিন্দি|বাংলা|সাউথ|হলিউড|কোরিয়ান|থ্রিলার|হরর|কমেডি|অ্যাকশন|লিংক|ডাউনলোড|দেখব|খুঁজ|ডাটাবেস|ডাটাবেজ|সার্ভার|লিস্ট|তালিকা|কালেকশন)"
)

_CATALOG_LIST_RE = re.compile(
    r"(?i)(?:কি\s*কি|কী\s*কী|কোন\s*কোন|সব\s*মুভি|সবগুলো|লিস্ট|তালিকা|ডাটাবেসে\s*কি|ডাটাবেজে\s*কি|সার্ভারে\s*কি|"
    r"\b(?:ki\s*ki|kon\s*kon|all\s*movies|movie\s*list|series\s*list|catalog|collection|what\s+movies|which\s+movies)\b)"
)

_PURE_GREETING_RE = re.compile(
    r"(?i)^(?:hi+|hello+|hey+|hlw|assalamu\s*alaikum|salam|nomoskar|kemon\s*acho|kemon\s*aso|ki\s*koro|ki\s*khobor|bye+|good\s*(?:morning|night|evening)|love\s*u|love\s*you|"
    r"হাই+|হ্যালো+|সালাম|কেমন\s*আছো|কেমন\s*আছেন|কি\s*করো|কী\s*করো|কি\s*খবর|ভালোবাসি|বাই|টাটা|গুড\s*নাইট)[!?.❤️😘😍🥰\s]*$"
)

_BN_QUERY_ALIASES = {
    "বাংলা": "bangla", "কলকাতা": "bangla", "হইচই": "hoichoi", "চরকি": "chorki",
    "হিন্দি": "hindi", "বলিউড": "hindi", "সাউথ": "south", "তামিল": "tamil",
    "তেলেগু": "telugu", "হলিউড": "hollywood", "ইংলিশ": "english", "কোরিয়ান": "korean",
    "১৮+": "18+", "পুষ্পা": "pushpa", "জওয়ান": "jawan", "পাঠান": "pathaan",
    "স্ত্রী": "stree", "তান্ডব": "taandob", "বরবাদ": "borbaad", "তুফান": "toofan",
    "প্রিয়তমা": "priyotoma", "সুড়ঙ্গ": "surongo", "হাওয়া": "hawa", "কারাগার": "karagar"
}


def _parse_keys(raw: str) -> list:
    return [line.strip().strip('"').strip("'") for line in str(raw or "").splitlines() if line.strip()]


def _safe_int(val, default: int) -> int:
    try:
        return int(str(val).strip())
    except Exception:
        return default


def _clean_err_text(raw_text: str) -> str:
    txt = re.sub(r"<style[\s\S]*?</style>", " ", raw_text or "", flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:180]


def _strip_unauthorized_urls(text: str, bot_username: str = "", mini_app_url: str = "") -> str:
    if not text:
        return ""
    allowed_hosts = set()
    if mini_app_url:
        try:
            h = (urlparse(mini_app_url).hostname or "").lower()
            if h:
                allowed_hosts.add(h)
        except Exception:
            pass
    bot_u = (bot_username or "").strip().lstrip("@").lower()

    def _is_allowed_url(u: str) -> bool:
        ul = u.lower()
        if bot_u and (f"t.me/{bot_u}" in ul or f"telegram.me/{bot_u}" in ul):
            return True
        try:
            host = (urlparse(u).hostname or "").lower()
            if host and host in allowed_hosts:
                return True
        except Exception:
            pass
        return False

    out = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        lambda m: m.group(0) if _is_allowed_url(m.group(2)) else m.group(1),
        text
    )
    out = re.sub(
        r"https?://[^\s<>)\"'\]]+",
        lambda m: m.group(0) if _is_allowed_url(m.group(0)) else "",
        out
    )

    def _rep_domain(m):
        dom = m.group(0)
        dl = dom.lower()
        if dl.startswith("t.me/") and bot_u and f"t.me/{bot_u}" in dl:
            return dom
        if dl.split("/")[0] in allowed_hosts:
            return dom
        return ""

    out = re.sub(
        r"\b(?:www\.)?[a-z0-9-]{2,}\.(?:com|net|org|xyz|site|info|online|club|vip|in|cc|me|tv|io|live|top|pw|pro|link|click|fun|mov|film|hd)\b(?:/[^\s<>)\"'\]]*)?",
        _rep_domain,
        out,
        flags=re.I
    )
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip()


def _format_telegram_html(text: str) -> str:
    safe = html.escape(text or "")
    safe = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>',
        safe
    )
    safe = re.sub(r"\*\*([^\*\n]+)\*\*", r"<b>\1</b>", safe)
    return safe[:4000]


def _is_utility_ai_call(sys_prompt: str, max_tokens: int, temperature: float) -> bool:
    sp = (sys_prompt or "").lower()
    if float(temperature) <= 0.25 or int(max_tokens) <= 120:
        return True
    utility_markers = ("english title only", "spell-correct", "json", "only the title", "no extra words", "translate")
    return any(m in sp for m in utility_markers)


def _extract_last_user_text(history_msgs: list) -> str:
    for m in reversed(history_msgs or []):
        if m.get("role") == "user":
            txt = str(m.get("content") or "").strip()
            txt = re.sub(r"^\[[^\]]+\]:\s*", "", txt)
            return txt.strip()
    return ""


def _build_adaptive_system_prompt(base_prompt: str, bot_name: str, bot_style: str = "", extra_rules: str = "", db_context: str = "", is_inbox: bool = False) -> str:
    where_note = "টেলিগ্রাম বটের প্রাইভেট ইনবক্সে" if is_inbox else "অ্যাপের লাইভ চ্যাট বক্সে"
    style_line = f"- তোমার বেসিক স্টাইল: {bot_style}\n" if bot_style else ""
    rules = (
        f"\n\n[STRICT DATABASE & AUTO-TONE RULES]\n"
        f"- তোমার নাম '{bot_name}'. তুমি {where_note} ইউজারদের সাথে স্বাভাবিক বাংলাদেশি বাংলায় কথা বলছো।\n"
        f"{style_line}"
        f"- অটো-টোন (কোনো মেনু/মোড ছাড়াই): ইউজার যে সুরে কথা বলবে, সাথে সাথে সেই মুড ধরে উত্তর দেবে:\n"
        f"  • রোমান্টিক/বোল্ড/ফ্লার্টি কথা বললে আন্তরিক, বোল্ড ও রোমান্টিক সুরে,\n"
        f"  • ফানি/মজা করলে প্রাণবন্ত ও দুষ্টুমি সুরে,\n"
        f"  • মুভি বা ওয়েব সিরিজ চাইলে স্মার্ট ও হেল্পফুল সুরে উত্তর দেবে।\n"
        f"- কঠোর ডাটাবেজ নিয়ম:\n"
        f"  1) তুমি শুধুমাত্র আমাদের নিজস্ব অ্যাপের ডাটাবেজ পড়তে পারো। নিচের [DATABASE RESULT]-এ থাকা মুভি/সিরিজ ও লিংক ছাড়া অন্য কিছু দেবে না।\n"
        f"  2) কখনোই কোনো বাইরের ওয়েবসাইটের নাম বা লিংক দেবে না!\n"
        f"  3) [EXACT MATCH FOUND: NO] থাকলে পরিষ্কার বলবে যে ইউজারের চাওয়া নির্দিষ্ট মুভিটি এখনো ডাটাবেজে নেই এবং নিচের রিকোয়েস্ট বাটনে চাপ দিতে বলবে। যদি [SUGGESTIONS] থাকে, সেগুলো সুন্দরভাবে সাজেশন হিসেবে দেখাবে।\n"
        f"  4) [BACKUP CHANNEL INDEX]-এ থাকলে বলবে এটি ব্যাকআপ চ্যানেলে পাওয়া গেছে, রিকোয়েস্ট পাঠালে অ্যাডমিন দ্রুত অ্যাপে আপলোড করবেন।\n"
        f"- উত্তর অযথা লম্বা না করে প্রাণবন্ত, স্পষ্ট ও সুন্দর রাখো।"
    )
    parts = [p.strip() for p in (base_prompt, rules, extra_rules) if p and p.strip()]
    if db_context and db_context.strip():
        parts.append(db_context.strip())
    return "\n".join(parts)


async def _smart_search_catalog(db, mini_app_url: str, bot_username: str, query_text: str, extra_english_hint: str = "") -> tuple:
    """
    Exact Match এবং Suggestions আলাদাভাবে খুঁজে বের করে:
    Returns: (db_ctx, display_items, is_missing, backup_titles, exact_found)
    """
    raw = f"{query_text} {extra_english_hint}".translate(_BN_DIGITS).strip()
    if not raw:
        return "", [], False, [], False

    videos_col = db["videos"]
    index_col = db["channel_index"]
    base_filter = {"is_published": {"$ne": False}, "is_18": {"$ne": True}}

    def _make_item(d: dict) -> dict:
        vid_id = str(d["_id"])
        title = str(d.get("title") or "Untitled").strip()
        s_num = int(d.get("serial_num") or 0)
        ctype = str(d.get("content_type") or "video")
        cat_name = str(d.get("category_name") or "").strip()
        parts = d.get("parts") or []
        quals = list(dict.fromkeys(str(p.get("quality") or "").strip() for p in parts if p.get("quality")))
        if bot_username:
            link_url = f"https://t.me/{bot_username}?start=vid_{vid_id}"
        elif mini_app_url:
            sep = "&" if "?" in mini_app_url else "?"
            link_url = f"{mini_app_url}{sep}vid={vid_id}"
        else:
            link_url = f"?vid={vid_id}"
        webapp_url = f"{mini_app_url}{'&' if '?' in mini_app_url else '?'}vid={vid_id}" if mini_app_url else ""
        return {
            "id": vid_id,
            "serial_num": s_num,
            "title": title,
            "content_type": ctype,
            "cat_name": cat_name,
            "quals": quals,
            "parts_count": len(parts),
            "link": link_url,
            "webapp_url": webapp_url
        }

    # ১) সিরিয়াল নম্বর (#45) দিয়ে সরাসরি খোঁজা
    m_num = re.search(r"#(\d{1,5})\b|\b(\d{1,5})\s*(?:নম্বর|নাম্বার|no|number)\b", raw, flags=re.I)
    if m_num:
        s_num = int(m_num.group(1) or m_num.group(2))
        doc = await videos_col.find_one({"serial_num": s_num, "is_published": {"$ne": False}})
        if doc:
            it = _make_item(doc)
            line = f"- #{it['serial_num']:02d} {it['title']} [{it['content_type'].upper()}] => Link: {it['link']}"
            return "[DATABASE RESULT - EXACT MATCH FOUND: YES]\n" + line, [it], False, [], True

    # ২) কিওয়ার্ড বের করা
    norm = re.sub(r"[^\w\u0980-\u09FF\s]", " ", raw.lower())
    tokens = []
    for tok in norm.split():
        if tok in _MEDIA_STOP or len(tok) < 2:
            continue
        mapped = _BN_QUERY_ALIASES.get(tok, tok)
        if mapped not in tokens:
            tokens.append(mapped)

    # ৩) ক্যাটালগ / লিস্ট প্রশ্ন ("তোমাদের ডাটাবেসে কি কি মুভি আছে?")
    is_catalog_q = bool(_CATALOG_LIST_RE.search(raw)) or (not tokens and bool(_MEDIA_INTENT_RE.search(raw)))
    if is_catalog_q and not tokens:
        try:
            total_cnt = await videos_col.count_documents(base_filter)
            movie_cnt = await videos_col.count_documents({**base_filter, "content_type": "movie"})
            series_cnt = await videos_col.count_documents({**base_filter, "content_type": "series"})
            idx_cnt = await index_col.count_documents({})

            q_f = dict(base_filter)
            if re.search(r"(?i)\bseries\b|সিরিজ|নাটক", raw):
                q_f["content_type"] = "series"
            elif re.search(r"(?i)\bmovie\b|মুভি|ছবি", raw):
                q_f["content_type"] = "movie"

            latest_docs = await videos_col.find(q_f).sort("created_at", -1).limit(8).to_list(8)
            items = [_make_item(d) for d in latest_docs]
            lines = [
                f"- #{it['serial_num']:02d} {it['title']} [{it['content_type'].upper()}"
                + (f" | {it['cat_name']}" if it['cat_name'] else "")
                + (f" | {', '.join(it['quals'])}" if it['quals'] else "")
                + f"] => Link: {it['link']}"
                for it in items
            ]
            cat_ctx = (
                f"[DATABASE CATALOG SUMMARY - EXACT MATCH FOUND: YES]\n"
                f"আমাদের নিজস্ব ডাটাবেজে মোট প্রকাশিত কনটেন্ট: {total_cnt}টি (মুভি: {movie_cnt}টি, ওয়েব সিরিজ: {series_cnt}টি) এবং ব্যাকআপ ইনডেক্সে {idx_cnt}টি ফাইল রয়েছে।\n"
                f"সর্বশেষ কিছু মুভি ও সিরিজের তালিকা:\n" + ("\n".join(lines) if lines else "এখনো কোনো কনটেন্ট নেই।")
            )
            return cat_ctx, items, False, [], True
        except Exception:
            pass

    # ৪) Exact Match খোঁজা (সবগুলো মূল কিওয়ার্ড বা বাংলা-ইংরেজি হিন্ট ম্যাচ)
    exact_docs = []
    seen_ids = set()

    search_groups = []
    if extra_english_hint:
        h_toks = [t for t in re.sub(r"[^\w\s]", " ", extra_english_hint.lower()).split() if t not in _MEDIA_STOP and len(t) >= 2]
        if h_toks:
            search_groups.append(h_toks)
    if tokens:
        search_groups.append(tokens)

    for grp in search_groups:
        and_conds = [{
            "$or": [
                {"title": {"$regex": rf"\b{re.escape(t)}\b" if t.isascii() else re.escape(t), "$options": "i"}},
                {"category_name": {"$regex": re.escape(t), "$options": "i"}}
            ]
        } for t in grp[:4]]
        try:
            found = await videos_col.find({**base_filter, "$and": and_conds}).sort("created_at", -1).limit(5).to_list(5)
            for d in found:
                sid = str(d["_id"])
                if sid not in seen_ids:
                    seen_ids.add(sid)
                    exact_docs.append(d)
        except Exception:
            pass

    # ৫) সাজেশন খোঁজা (আংশিক মিল বা জনপ্রিয়/সর্বশেষ মুভি)
    suggestion_docs = []
    if not exact_docs:
        all_search_toks = []
        for grp in search_groups:
            for t in grp:
                if t not in all_search_toks:
                    all_search_toks.append(t)

        if all_search_toks:
            or_conds = []
            for t in all_search_toks[:5]:
                or_conds.append({"title": {"$regex": re.escape(t), "$options": "i"}})
                or_conds.append({"category_name": {"$regex": re.escape(t), "$options": "i"}})
            try:
                more = await videos_col.find({**base_filter, "$or": or_conds}).sort("views", -1).limit(4).to_list(4)
                for d in more:
                    sid = str(d["_id"])
                    if sid not in seen_ids:
                        seen_ids.add(sid)
                        suggestion_docs.append(d)
            except Exception:
                pass

        # আংশিক মিলও না পেলে অ্যাপের টপ ৩টি মুভি সাজেশন হিসেবে রাখা
        if not suggestion_docs and (tokens or extra_english_hint):
            try:
                top_docs = await videos_col.find(base_filter).sort("views", -1).limit(3).to_list(3)
                for d in top_docs:
                    sid = str(d["_id"])
                    if sid not in seen_ids:
                        seen_ids.add(sid)
                        suggestion_docs.append(d)
            except Exception:
                pass

    exact_items = [_make_item(d) for d in exact_docs[:5]]
    suggestion_items = [_make_item(d) for d in suggestion_docs[:4]]

    # ৬) channel_index চেক
    backup_titles = []
    idx_lines = []
    if not exact_items:
        chk_toks = []
        for grp in search_groups:
            for t in grp:
                if t not in chk_toks:
                    chk_toks.append(t)
        if chk_toks:
            try:
                idx_and = [{"search_text": {"$regex": re.escape(t), "$options": "i"}} for t in chk_toks[:3]]
                idx_docs = await index_col.find({"$and": idx_and}).limit(4).to_list(4)
                seen_ix = set()
                for ix in idx_docs:
                    ct = str(ix.get("clean_title") or ix.get("display_name") or "").strip()
                    if not ct or ct.lower() in seen_ix:
                        continue
                    seen_ix.add(ct.lower())
                    backup_titles.append(ct)
                    lb = str(ix.get("lang_badge") or "").strip()
                    ql = str(ix.get("quality") or "").strip()
                    idx_lines.append(f"- {ct} ({ql} {lb}) [ব্যাকআপ চ্যানেলে আছে, এখনো অ্যাপে আসেনি]")
            except Exception:
                pass

    if exact_items:
        lines = [
            f"- #{it['serial_num']:02d} {it['title']} [{it['content_type'].upper()}"
            + (f" | {it['cat_name']}" if it['cat_name'] else "")
            + (f" | {', '.join(it['quals'])}" if it['quals'] else "")
            + f"] => Link: {it['link']}"
            for it in exact_items
        ]
        return "[DATABASE RESULT - EXACT MATCH FOUND: YES]\n" + "\n".join(lines), exact_items, False, backup_titles, True

    # হুবহু ম্যাচ পাওয়া যায়নি -> সাজেশন + অবশ্যই রিকোয়েস্ট!
    if tokens or extra_english_hint or _MEDIA_INTENT_RE.search(raw):
        parts = ["[DATABASE RESULT - EXACT MATCH FOUND: NO]"]
        parts.append("ইউজার যে নির্দিষ্ট মুভি/সিরিজটি চেয়েছে তা এখনো আমাদের অ্যাপে পাওয়া যায়নি। তাকে পরিষ্কার জানিয়ে রিকোয়েস্ট বাটনে চাপ দিতে বলো।")
        if idx_lines:
            parts.append("[BACKUP CHANNEL INDEX]\n" + "\n".join(idx_lines))
        if suggestion_items:
            sug_lines = [
                f"- #{it['serial_num']:02d} {it['title']} [{it['content_type'].upper()}] => Link: {it['link']}"
                for it in suggestion_items
            ]
            parts.append("[SUGGESTIONS - অ্যাপে থাকা অন্য জনপ্রিয়/সংশ্লিষ্ট কনটেন্ট]\n" + "\n".join(sug_lines))
        return "\n\n".join(parts), suggestion_items, True, backup_titles, False

    return "", [], False, [], False


async def _extract_movie_title_for_search(keys: list, preferred_model: str, orig_groq_keys: list, orig_call_groq, user_text: str) -> str:
    txt = (user_text or "").strip()
    if not txt or len(txt) < 2:
        return ""
    if _PURE_GREETING_RE.match(txt) or _CATALOG_LIST_RE.search(txt):
        return ""

    # বাংলা বা সাধারণ আড্ডা নাকি মুভি নাম বোঝার জন্য দ্রুত AI চেক
    prompt = (
        "Does this message ask for or mention a specific movie, drama, anime, or web-series title? "
        "If YES, reply ONLY the clean title in English (1 to 5 words, no punctuation, no extra text). "
        "If NO (just casual chat, greeting, flirting, or asking for general movie list), reply exactly: NONE"
    )
    msgs = [{"role": "user", "content": txt}]
    res_txt = ""
    if keys:
        res_txt, _, _ = await _call_gemini_api(keys, preferred_model, prompt, msgs, max_tokens=20, temperature=0.0)
    elif orig_groq_keys and orig_call_groq:
        res_txt, _, _ = await orig_call_groq(orig_groq_keys, prompt, msgs, max_tokens=20, temperature=0.0)
    clean = re.sub(r"[\"'`.\n]+", " ", (res_txt or "")).strip()
    if not clean or clean.upper() == "NONE" or len(clean) > 65:
        return ""
    return clean


def _build_gemini_contents(history_msgs: list) -> list:
    contents = []
    for m in (history_msgs or []):
        role = "model" if m.get("role") == "assistant" else "user"
        text = str(m.get("content") or "").strip()
        if not text:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n" + text
        else:
            contents.append({"role": role, "parts": [{"text": text}]})

    if not contents:
        return [{"role": "user", "parts": [{"text": "হাই"}]}]
    if contents[0]["role"] == "model":
        contents.insert(0, {"role": "user", "parts": [{"text": "হাই"}]})
    return contents


async def _get_live_gemini_models(client: httpx.AsyncClient, key: str, preferred: str) -> list:
    now = time.time()
    cached = _MODELS_CACHE["models"] if now < _MODELS_CACHE["expires"] else []
    if not cached:
        try:
            r = await client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"X-goog-api-key": key}
            )
            if r.status_code == 200:
                items = (r.json() or {}).get("models") or []
                flash_models = []
                for m in items:
                    name = (m.get("name") or "").replace("models/", "")
                    methods = m.get("supportedGenerationMethods") or []
                    if not name or "generateContent" not in methods or name in _DEAD_MODELS:
                        continue
                    low = name.lower()
                    if any(skip in low for skip in ("tts", "image", "audio", "robotics", "computer-use", "embedding", "aqa")):
                        continue
                    if "flash" in low:
                        flash_models.append(name)

                def _rank(n: str):
                    nl = n.lower()
                    if nl == "gemini-2.5-flash":
                        return (0, nl)
                    if nl == "gemini-flash-latest":
                        return (1, nl)
                    if "3" in nl and "flash" in nl:
                        return (2, nl)
                    return (3, nl)

                flash_models.sort(key=_rank)
                if flash_models:
                    cached = flash_models[:5]
                    _MODELS_CACHE["models"] = cached
                    _MODELS_CACHE["expires"] = now + 600
        except Exception:
            pass

    if not cached:
        cached = ["gemini-2.5-flash", "gemini-flash-latest"]

    out = []
    pref = (preferred or "").strip()
    if pref and pref not in _DEAD_MODELS:
        out.append(pref)
    for m in cached:
        if m not in out and m not in _DEAD_MODELS:
            out.append(m)
    return (out or ["gemini-2.5-flash", "gemini-flash-latest"])[:5]


def _make_payload(mdl: str, sys_prompt: str, contents: list, max_tokens: int, temperature: float, use_thinking: bool = True, use_safety: bool = True) -> dict:
    gen_cfg = {
        "temperature": float(temperature),
        "maxOutputTokens": max(int(max_tokens), 1200) if int(max_tokens) >= 120 else int(max_tokens)
    }
    if use_thinking:
        low_m = mdl.lower()
        if "2.5" in low_m:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif "3" in low_m:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}

    payload = {
        "system_instruction": {"parts": [{"text": sys_prompt}]},
        "contents": contents,
        "generationConfig": gen_cfg
    }
    if use_safety:
        payload["safetySettings"] = [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
        ]
    return payload


async def _call_gemini_api(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int, temperature: float):
    contents = _build_gemini_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _KEY_IDX["i"] % n_keys
    errors = []

    async with httpx.AsyncClient(timeout=18.0) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            req_headers = {"Content-Type": "application/json", "X-goog-api-key": key}
            models = await _get_live_gemini_models(client, key, preferred_model)

            for mdl in models:
                t0 = time.time()
                use_thk, use_saf = True, True
                for attempt in range(3):
                    payload = _make_payload(mdl, sys_prompt, contents, max_tokens, temperature, use_thinking=use_thk, use_safety=use_saf)
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                    try:
                        resp = await client.post(url, headers=req_headers, json=payload)
                        if resp.status_code == 400 and attempt < 2:
                            low_err = resp.text.lower()
                            if "thinking" in low_err and use_thk:
                                use_thk = False
                                continue
                            if "safety" in low_err and use_saf:
                                use_saf = False
                                continue
                        if resp.status_code == 200:
                            data = resp.json()
                            cands = data.get("candidates") or []
                            if cands:
                                parts = ((cands[0].get("content") or {}).get("parts")) or []
                                txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                                if not txt:
                                    txt = "".join(p.get("text", "") for p in parts).strip()
                                txt = re.sub(r"<think>[\s\S]*?</think>", "", txt).strip()
                                if txt:
                                    _KEY_IDX["i"] = (idx + 1) % n_keys
                                    _AI_STATS["last_ms"] = int((time.time() - t0) * 1000)
                                    return txt, "", mdl
                            errors.append(f"{mdl}: Empty")
                        else:
                            if resp.status_code == 404:
                                _DEAD_MODELS.add(mdl)
                            errors.append(f"{mdl}({resp.status_code}): {_clean_err_text(resp.text)[:75]}")
                        break
                    except Exception as ex:
                        errors.append(f"{mdl}: {ex}")
                        break
    return "", " | ".join(errors[-2:]), ""


async def _stream_gemini_api(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int, temperature: float):
    contents = _build_gemini_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _KEY_IDX["i"] % n_keys
    errors = []

    async with httpx.AsyncClient(timeout=28.0) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            req_headers = {"Content-Type": "application/json", "X-goog-api-key": key}
            models = await _get_live_gemini_models(client, key, preferred_model)

            for mdl in models:
                t0 = time.time()
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:streamGenerateContent?alt=sse"
                use_thk, use_saf = True, True

                for attempt in range(3):
                    payload = _make_payload(mdl, sys_prompt, contents, max_tokens, temperature, use_thinking=use_thk, use_safety=use_saf)
                    try:
                        async with client.stream("POST", url, headers=req_headers, json=payload) as resp:
                            if resp.status_code == 400 and attempt < 2:
                                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                                low_err = err_body.lower()
                                if "thinking" in low_err and use_thk:
                                    use_thk = False
                                    continue
                                if "safety" in low_err and use_saf:
                                    use_saf = False
                                    continue
                                errors.append(f"{mdl}(400): {_clean_err_text(err_body)[:75]}")
                                break

                            if resp.status_code != 200:
                                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                                if resp.status_code == 404:
                                    _DEAD_MODELS.add(mdl)
                                errors.append(f"{mdl}({resp.status_code}): {_clean_err_text(err_body)[:75]}")
                                break

                            acc = []
                            async for line in resp.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                raw_json = line[5:].strip()
                                if not raw_json or raw_json == "[DONE]":
                                    continue
                                try:
                                    chunk = json.loads(raw_json)
                                except Exception:
                                    continue
                                cands = chunk.get("candidates") or []
                                if not cands:
                                    continue
                                parts = ((cands[0].get("content") or {}).get("parts")) or []
                                delta = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                                if delta:
                                    acc.append(delta)
                                    now_txt = re.sub(r"<think>[\s\S]*?</think>", "", "".join(acc)).strip()
                                    if now_txt:
                                        yield now_txt, False, mdl, ""

                            final_txt = re.sub(r"<think>[\s\S]*?</think>", "", "".join(acc)).strip()
                            if final_txt:
                                _KEY_IDX["i"] = (idx + 1) % n_keys
                                _AI_STATS["last_ms"] = int((time.time() - t0) * 1000)
                                yield final_txt, True, mdl, ""
                                return
                            errors.append(f"{mdl}: Empty stream")
                            break
                    except Exception as ex:
                        errors.append(f"{mdl}: {ex}")
                        break

    yield "", True, "", " | ".join(errors[-2:])


def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    db = ctx.users_col.database
    requests_col = db["video_requests"]
    orig_call_groq = main_ns.get("call_groq_chat")
    orig_get_cached_settings = main_ns.get("get_cached_settings")
    ai_state = main_ns.get("AI_STATE", {})

    async def _get_bot_username() -> str:
        if _BOT_INFO["username"]:
            return _BOT_INFO["username"]
        try:
            me = await ctx.bot.get_me()
            _BOT_INFO["username"] = me.username or ""
        except Exception:
            pass
        return _BOT_INFO["username"]

    async def _get_all_admin_ids() -> list:
        """ctx.ADMIN_IDS + main_ns.ADMIN_IDS + DB-র সব is_admin ইউজারকে একত্র করে।"""
        ids = set()
        for src in (ctx.ADMIN_IDS, main_ns.get("ADMIN_IDS")):
            if isinstance(src, (list, tuple, set)):
                for aid in src:
                    try:
                        ids.add(int(aid))
                    except Exception:
                        pass
        try:
            adm_docs = await ctx.users_col.find({"is_admin": True}, {"user_id": 1}).to_list(100)
            for d in adm_docs:
                if d.get("user_id"):
                    ids.add(int(d["user_id"]))
        except Exception:
            pass
        return sorted(ids)

    async def _create_and_alert_request(uid: int, uname: str, title: str) -> bool:
        """
        রিকোয়েস্ট ডাটাবেজে সেভ করে এবং সব অ্যাডমিনের কাছে নিশ্চিতভাবে নোটিফিকেশন পাঠায়।
        """
        clean_title = (title or "").strip()[:100]
        if not clean_title:
            return False

        existing = await requests_col.find_one({
            "user_id": int(uid),
            "title": {"$regex": f"^{re.escape(clean_title)}$", "$options": "i"}
        })
        if existing:
            return False

        res = await requests_col.insert_one({
            "user_id": int(uid),
            "name": (uname or "User")[:60],
            "title": clean_title,
            "poster_url": "",
            "tmdb_rating": 0,
            "dbm_checked": False,
            "created_at": datetime.now(timezone.utc)
        })
        req_id = str(res.inserted_id)

        # ব্যাকগ্রাউন্ডে সব অ্যাডমিনের কাছে নোটিফিকেশন নিশ্চিত করা
        async def _ensure_all_admins_notified():
            all_admins = await _get_all_admin_ids()
            ctx_admins = {int(x) for x in (ctx.ADMIN_IDS or [])}
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            dbm_enabled = False
            if "smart_db_matcher" in loaded:
                try:
                    en, _ = await ctx.get_plugin_config("smart_db_matcher")
                    dbm_enabled = bool(en)
                except Exception:
                    pass

            # smart_db_matcher চালু থাকলে ৭ সেকেন্ড অপেক্ষা করে চেক করা সে প্রসেস করেছে কিনা
            if dbm_enabled:
                await asyncio.sleep(7)
                doc_now = await requests_col.find_one({"_id": res.inserted_id})
                dbm_processed = bool(doc_now and doc_now.get("dbm_checked"))
                targets = [aid for aid in all_admins if (aid not in ctx_admins) or (not dbm_processed)]
            else:
                targets = all_admins

            if not targets:
                return

            alert_txt = (
                f"📩 <b>নতুন মুভি রিকোয়েস্ট এসেছে!</b>\n\n"
                f"👤 <b>{html.escape(uname or 'User')}</b> (<code>{uid}</code>)\n"
                f"🎬 <b>{html.escape(clean_title)}</b>"
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔍 ডাটাবেজে খুঁজুন", callback_data=f"dbm_recheck:{req_id}")]
            ]) if dbm_enabled else None

            for aid in targets:
                try:
                    await ctx.bot.send_message(aid, alert_txt, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass

        asyncio.create_task(_ensure_all_admins_notified())
        return True

    def _derive_missing_title(user_text: str, extracted: str, backup_titles: list) -> str:
        if backup_titles:
            return backup_titles[0][:70]
        if extracted:
            return extracted[:70]
        # Fallback: ইউজার যা লিখেছে তার মূল শব্দগুলো বের করা
        norm = re.sub(r"[^\w\u0980-\u09FF\s\-:]", " ", (user_text or ""))
        kept = [w for w in norm.split() if w.lower() not in _MEDIA_STOP and len(w) >= 2]
        cand = " ".join(kept[:6]).strip()
        if cand:
            return cand[:70]
        return (user_text or "").strip()[:50]

    async def smart_get_cached_settings() -> dict:
        cfg = await orig_get_cached_settings()
        p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
        enabled = p_saved.get("enabled")
        if enabled is None:
            enabled = bool(PLUGIN_META.get("default_enabled", True))
        gem_keys = _parse_keys(p_saved.get("gemini_keys", ""))
        if enabled and gem_keys and not cfg.get("groq_api_keys"):
            return {**cfg, "groq_api_keys": ["__gemini_fallback__"]}
        return cfg

    async def smart_call_ai(keys: list, sys_prompt: str, history_msgs: list, max_tokens: int = 450, temperature: float = 0.85):
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        gem_keys = _parse_keys(p_cfg.get("gemini_keys", "")) if enabled else []
        real_groq_keys = [k for k in (keys or []) if k and k != "__gemini_fallback__"]
        pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()

        if _is_utility_ai_call(sys_prompt, max_tokens, temperature):
            if gem_keys:
                txt, err, mdl = await _call_gemini_api(gem_keys, pref_mdl, sys_prompt, history_msgs, max_tokens, temperature)
                if txt:
                    _AI_STATS["gemini_ok"] += 1
                    _AI_STATS["last_provider"] = f"Gemini ({mdl})"
                    return txt, "", mdl
                if not p_cfg.get("fallback_to_groq", True) or not real_groq_keys:
                    return "", err, ""
            if real_groq_keys and orig_call_groq:
                return await orig_call_groq(real_groq_keys, sys_prompt, history_msgs, max_tokens=max_tokens, temperature=temperature)
            return "", "No API key", ""

        cfg = await ctx.get_settings()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        bot_style = (cfg.get("ai_bot_style") or "").strip()
        bot_avatar = (cfg.get("ai_bot_avatar") or "").strip()
        extra_rules = str(p_cfg.get("extra_system_rules") or "").strip() if enabled else ""

        last_user_txt = _extract_last_user_text(history_msgs)
        bot_uname = await _get_bot_username()

        db_ctx, display_items, is_missing, backup_titles, exact_found = await _smart_search_catalog(
            db, ctx.mini_app_url or "", bot_uname, last_user_txt
        )
        extracted_title = ""
        if not exact_found and not _CATALOG_LIST_RE.search(last_user_txt):
            extracted_title = await _extract_movie_title_for_search(gem_keys, pref_mdl, real_groq_keys, orig_call_groq, last_user_txt)
            if extracted_title:
                db_ctx, display_items, is_missing, backup_titles, exact_found = await _smart_search_catalog(
                    db, ctx.mini_app_url or "", bot_uname, last_user_txt, extra_english_hint=extracted_title
                )

        enhanced_prompt = _build_adaptive_system_prompt(
            sys_prompt, bot_name, bot_style=bot_style, extra_rules=extra_rules, db_context=db_ctx, is_inbox=False
        )

        # হুবহু মুভি না পেলে রিকোয়েস্ট বাটন বাধ্যতামূলক (সাজেশন থাকলেও!)
        req_tag = ""
        if is_missing and not exact_found:
            sug_req = _derive_missing_title(last_user_txt, extracted_title, backup_titles)
            if sug_req:
                req_tag = f"\n[[REQ:{sug_req}]]"

        if gem_keys:
            _LIVE_CHAT_DRAFT.update({
                "active": True,
                "text": "",
                "name": bot_name,
                "avatar": bot_avatar,
                "updated_at": time.time()
            })
            final_txt, used_mdl, last_err = "", "", ""
            try:
                async for partial, is_done, mdl, err in _stream_gemini_api(
                    gem_keys, pref_mdl, enhanced_prompt, history_msgs, max(int(max_tokens), 500), temperature
                ):
                    if partial:
                        clean_p = _strip_unauthorized_urls(partial, bot_uname, ctx.mini_app_url or "")
                        final_txt = clean_p
                        used_mdl = mdl
                        _LIVE_CHAT_DRAFT["text"] = clean_p + (req_tag if is_done else "")
                        _LIVE_CHAT_DRAFT["updated_at"] = time.time()
                    if err:
                        last_err = err
            finally:
                _LIVE_CHAT_DRAFT["active"] = False
                _LIVE_CHAT_DRAFT["updated_at"] = time.time()

            if final_txt:
                _AI_STATS["gemini_ok"] += 1
                _AI_STATS["last_provider"] = f"Gemini Live ({used_mdl})"
                if isinstance(ai_state, dict):
                    ai_state["last_error"] = ""
                return final_txt + req_tag, "", used_mdl

            if isinstance(ai_state, dict):
                ai_state["last_error"] = f"Gemini: {last_err}"
            if not p_cfg.get("fallback_to_groq", True) or not real_groq_keys:
                return "", last_err, ""

        if real_groq_keys and orig_call_groq:
            groq_tokens = max(int(max_tokens), 750) if int(max_tokens) >= 200 else int(max_tokens)
            txt, err, mdl = await orig_call_groq(real_groq_keys, enhanced_prompt, history_msgs, max_tokens=groq_tokens, temperature=temperature)
            if txt:
                _AI_STATS["groq_ok"] += 1
                _AI_STATS["last_provider"] = f"Groq ({mdl})"
                txt = _strip_unauthorized_urls(txt, bot_uname, ctx.mini_app_url or "") + req_tag
            return txt, err, mdl
        return "", "কোনো কার্যকর Gemini বা Groq API Key পাওয়া যায়নি!", ""

    if callable(orig_get_cached_settings):
        main_ns["get_cached_settings"] = smart_get_cached_settings
    if callable(orig_call_groq):
        main_ns["call_groq_chat"] = smart_call_ai

    @ctx.api_router.get("/gemini_ai/live_draft")
    async def api_live_chat_draft():
        now = time.time()
        if _LIVE_CHAT_DRAFT["active"] and (now - _LIVE_CHAT_DRAFT["updated_at"]) > 15:
            _LIVE_CHAT_DRAFT["active"] = False
        return {
            "active": bool(_LIVE_CHAT_DRAFT["active"]),
            "text": _LIVE_CHAT_DRAFT["text"] if _LIVE_CHAT_DRAFT["active"] else "",
            "name": _LIVE_CHAT_DRAFT["name"] or "তানহা",
            "avatar": _LIVE_CHAT_DRAFT["avatar"] or ""
        }

    # চ্যাটবক্স থেকে ১-ক্লিকে সরাসরি রিকোয়েস্ট পাঠানোর API (সব অ্যাডমিনকে জানাবে)
    @ctx.api_router.post("/gemini_ai/request_movie")
    async def api_gemini_request_movie(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        title = str(body.get("title") or "").strip()
        if len(title) < 2:
            return {"ok": False, "msg": "সঠিক মুভির নাম দিন!"}
        created = await _create_and_alert_request(
            tg_user["id"],
            tg_user.get("first_name") or tg_user.get("username") or "User",
            title
        )
        if not created:
            return {"ok": True, "duplicate": True, "msg": f"'{title}' রিকোয়েস্টটি ইতিমধ্যেই পাঠানো আছে!"}
        return {"ok": True, "duplicate": False, "msg": f"✅ '{title}' রিকোয়েস্ট সব অ্যাডমিনের কাছে পাঠানো হয়েছে!"}

    @ctx.bot_router.message(Command("testgemini"))
    async def cmd_test_gemini(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        _MODELS_CACHE["expires"] = 0.0
        _DEAD_MODELS.clear()
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        if not enabled:
            await message.reply("⚠️ Gemini AI প্লাগইনটি Admin থেকে বন্ধ করা আছে!")
            return
        gem_keys = _parse_keys(p_cfg.get("gemini_keys", ""))
        if not gem_keys:
            await message.reply("⚠️ আগে <code>/admin</code> -> <b>🧩 প্লাগইনস</b> থেকে Gemini API Key সেভ করুন!", parse_mode="HTML")
            return
        pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()
        cfg = await ctx.get_settings()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        all_adms = await _get_all_admin_ids()
        txt, err, mdl = await _call_gemini_api(
            gem_keys,
            pref_mdl,
            f"You are '{bot_name}', a warm playful Bangladeshi girl. Start with @রাকিব and reply casually in spoken Bangladeshi Bengali in 1 short sentence.",
            [{"role": "user", "content": "[রাকিব]: হাই, কেমন আছো? একটা মজার কথা বলো!"}],
            max_tokens=300,
            temperature=0.85
        )
        stats_line = (
            f"\n\n📊 <b>চ্যাট হিস্ট্রি:</b> Gemini: <b>{_AI_STATS['gemini_ok']}</b> | Groq ব্যাকআপ: <b>{_AI_STATS['groq_ok']}</b>\n"
            f"• সর্বশেষ উত্তর: <code>{html.escape(_AI_STATS['last_provider'])}</code>\n"
            f"• শনাক্ত করা মোট অ্যাডমিন: <b>{len(all_adms)} জন</b>"
        )
        if txt:
            await message.reply(
                f"✅ <b>Google Gemini AI সুপার ফাস্ট!</b>\n\n"
                f"• মডেল: <code>{html.escape(mdl)}</code> ({_AI_STATS['last_ms']} ms)\n"
                f"• উত্তর: {html.escape(txt)}{stats_line}",
                parse_mode="HTML"
            )
        else:
            groq_note = "\n\n🟢 <i>চিন্তা নেই: অটো Groq ব্যাকআপ চালু আছে, তাই চ্যাট বক্স ও ইনবক্স চলতেই থাকবে!</i>" if p_cfg.get("fallback_to_groq", True) else ""
            await message.reply(f"⚠️ <b>Gemini Status:</b>\n<code>{html.escape(err[:350])}</code>{stats_line}{groq_note}", parse_mode="HTML")

    @ctx.bot_router.callback_query(F.data.startswith("gem_req:"))
    async def cb_gemini_submit_request(call: types.CallbackQuery):
        req_key = call.data.split(":", 1)[1]
        req_info = await ctx.get_data("gemini_ai", f"req_{req_key}")
        if not isinstance(req_info, dict) or not req_info.get("title"):
            await call.answer("⚠️ রিকোয়েস্টের সময়সীমা শেষ হয়ে গেছে! আবার নাম লিখুন।", show_alert=True)
            return

        title = str(req_info["title"]).strip()
        uid = call.from_user.id
        uname = (call.from_user.first_name or "User").strip()

        created = await _create_and_alert_request(uid, uname, title)
        await ctx.set_data("gemini_ai", f"req_{req_key}", {})
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

        if not created:
            await call.answer("✅ আপনার এই রিকোয়েস্টটি ইতিমধ্যেই পাঠানো আছে!", show_alert=True)
            return

        await call.message.answer(
            f"✅ <b>রিকোয়েস্ট পাঠানো হয়েছে!</b>\n\n🎬 <b>{html.escape(title)}</b>\n"
            f"সব অ্যাডমিনের কাছে নোটিফিকেশন চলে গেছে—আপলোড হলেই বট আপনাকে জানিয়ে দেবে! ❤️",
            parse_mode="HTML"
        )
        await call.answer("✅ রিকোয়েস্ট সফল!")

    @ctx.bot_router.message(StateFilter(None), F.chat.type == "private", F.text, ~F.text.startswith("/"))
    async def inbox_smart_chat(message: types.Message, state: FSMContext):
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        if not enabled or not p_cfg.get("inbox_enabled", True):
            return

        user_id = message.from_user.id
        all_admins = set(await _get_all_admin_ids())
        is_admin = user_id in all_admins
        user_text = (message.text or "").strip()
        if not user_text:
            return

        now = time.time()
        if not is_admin:
            cooldown = max(0, _safe_int(p_cfg.get("inbox_cooldown_sec", 2), 2))
            if cooldown and (now - _INBOX_LAST_TS.get(user_id, 0.0)) < cooldown:
                return
            _INBOX_LAST_TS[user_id] = now

            daily_limit = _safe_int(p_cfg.get("inbox_daily_limit", 50), 50)
            if daily_limit > 0:
                today_key = (user_id, time.strftime("%Y-%m-%d"))
                used = _INBOX_DAILY_COUNT.get(today_key, 0)
                if used >= daily_limit:
                    await message.reply("আজকের মতো তোমার মেসেজ লিমিট শেষ হয়ে গেছে সোনা! আবার আগামীকাল গল্প হবে ❤️")
                    return
                _INBOX_DAILY_COUNT[today_key] = used + 1

        try:
            await message.bot.send_chat_action(message.chat.id, "typing")
        except Exception:
            pass

        cfg = await ctx.get_settings()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        bot_style = (cfg.get("ai_bot_style") or "").strip()
        extra_rules = str(p_cfg.get("extra_system_rules") or "").strip()
        gem_keys = _parse_keys(p_cfg.get("gemini_keys", ""))
        pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()
        real_groq_keys = [k for k in (cfg.get("groq_api_keys") or []) if k and k != "__gemini_fallback__"]

        bot_uname = await _get_bot_username()
        db_ctx, display_items, is_missing, backup_titles, exact_found = await _smart_search_catalog(
            db, ctx.mini_app_url or "", bot_uname, user_text
        )
        extracted_title = ""
        if not exact_found and not _CATALOG_LIST_RE.search(user_text):
            extracted_title = await _extract_movie_title_for_search(gem_keys, pref_mdl, real_groq_keys, orig_call_groq, user_text)
            if extracted_title:
                db_ctx, display_items, is_missing, backup_titles, exact_found = await _smart_search_catalog(
                    db, ctx.mini_app_url or "", bot_uname, user_text, extra_english_hint=extracted_title
                )

        base_prompt = f"You are '{bot_name}', talking privately with a user in Telegram inbox."
        sys_prompt = _build_adaptive_system_prompt(
            base_prompt, bot_name, bot_style=bot_style, extra_rules=extra_rules, db_context=db_ctx, is_inbox=True
        )

        user_name = (message.from_user.first_name or "বন্ধু").strip()
        hist = _INBOX_HISTORIES[user_id]
        hist.append({"role": "user", "content": f"[{user_name}]: {user_text}"})
        history_list = list(hist)

        # বাটন তৈরি: সাজেশন বাটন + মুভি না থাকলে অবশ্যই রিকোয়েস্ট বাটন!
        kb_rows = []
        if display_items:
            for it in display_items[:3]:
                btn_lbl = f"🎬 #{it['serial_num']:02d} {it['title'][:28]}" if it["serial_num"] else f"🎬 {it['title'][:32]}"
                if it["webapp_url"]:
                    kb_rows.append([InlineKeyboardButton(text=btn_lbl, web_app=WebAppInfo(url=it["webapp_url"]))])
                else:
                    kb_rows.append([InlineKeyboardButton(text=btn_lbl, url=it["link"])])

        if is_missing and not exact_found:
            req_title = _derive_missing_title(user_text, extracted_title, backup_titles)
            if req_title:
                req_key = f"{user_id}_{int(time.time() * 1000) % 1000000}"
                await ctx.set_data("gemini_ai", f"req_{req_key}", {"title": req_title[:80], "user_id": user_id})
                kb_rows.append([
                    InlineKeyboardButton(text=f"📩 রিকোয়েস্ট পাঠান: {req_title[:28]}", callback_data=f"gem_req:{req_key}")
                ])

        reply_kb = InlineKeyboardMarkup(inline_keyboard=kb_rows) if kb_rows else None

        sent_msg = None
        last_edit_ts = 0.0
        last_rendered = ""
        final_reply = ""

        if gem_keys:
            async for partial, is_done, mdl, err in _stream_gemini_api(
                gem_keys, pref_mdl, sys_prompt, history_list, max_tokens=650, temperature=0.88
            ):
                if partial:
                    clean_p = _strip_unauthorized_urls(partial, bot_uname, ctx.mini_app_url or "")
                    final_reply = clean_p
                    now_ts = time.time()
                    formatted = _format_telegram_html(clean_p)
                    if sent_msg is None and (len(clean_p) >= 22 or is_done):
                        try:
                            sent_msg = await message.reply(
                                formatted,
                                parse_mode="HTML",
                                disable_web_page_preview=True,
                                reply_markup=reply_kb if is_done else None
                            )
                            last_edit_ts = now_ts
                            last_rendered = formatted
                        except Exception:
                            pass
                    elif sent_msg is not None and (is_done or (formatted != last_rendered and (now_ts - last_edit_ts) >= 0.9)):
                        try:
                            await sent_msg.edit_text(
                                formatted,
                                parse_mode="HTML",
                                disable_web_page_preview=True,
                                reply_markup=reply_kb if is_done else None
                            )
                            last_edit_ts = now_ts
                            last_rendered = formatted
                        except TelegramBadRequest:
                            pass
                        except Exception:
                            pass
            if final_reply:
                _AI_STATS["gemini_ok"] += 1
                _AI_STATS["last_provider"] = "Gemini Inbox Live"

        if not final_reply and p_cfg.get("fallback_to_groq", True) and real_groq_keys and orig_call_groq:
            txt, err, mdl = await orig_call_groq(real_groq_keys, sys_prompt, history_list, max_tokens=700, temperature=0.88)
            if txt:
                final_reply = _strip_unauthorized_urls(txt, bot_uname, ctx.mini_app_url or "")
                _AI_STATS["groq_ok"] += 1
                _AI_STATS["last_provider"] = f"Groq Inbox ({mdl})"

        if final_reply:
            hist.append({"role": "assistant", "content": final_reply})
            if sent_msg is None:
                await message.reply(
                    _format_telegram_html(final_reply),
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                    reply_markup=reply_kb
                )
        else:
            if hist and hist[-1]["role"] == "user":
                hist.pop()
            await message.reply("একটু নেটওয়ার্ক জ্যাম হচ্ছে জান, কয়েক সেকেন্ড পর আবার মেসেজ দাও তো! ✨")


async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    widget_script = r"""
    (function() {
      if (window.__geminiChatUpgraded) return;
      window.__geminiChatUpgraded = true;

      let plgMsgs = [];
      let plgRenderedSigs = new Map();
      let plgUserReadingOld = false;
      let plgDraftPoll = null;
      let plgUnreadBtn = null;

      window.__plgQuickReqMovie = async function(btnEl, title) {
        if (!title) return;
        const origTxt = btnEl ? btnEl.innerText : "";
        if (btnEl) { btnEl.disabled = true; btnEl.innerText = "⏳ পাঠানো হচ্ছে..."; }
        try {
          const res = await VVPlugin.api("/api/p/gemini_ai/request_movie", "POST", {
            initData: (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData) || "",
            title: title
          });
          VVPlugin.showToast(res.msg || "রিকোয়েস্ট পাঠানো হয়েছে!", "success");
          if (btnEl) btnEl.innerText = "✅ রিকোয়েস্ট সম্পন্ন";
        } catch (e) {
          if (btnEl) { btnEl.disabled = false; btnEl.innerText = origTxt; }
          if (typeof openRequestModal === "function") {
            openRequestModal();
            setTimeout(function() {
              const inp = document.getElementById("reqTitleInput");
              if (inp) inp.value = title;
            }, 80);
          } else {
            VVPlugin.showToast(e.message, "error");
          }
        }
      };

      function formatChatMessageRich(rawText) {
        let reqBtnsHtml = "";
        let cleaned = String(rawText || "").replace(/\[\[REQ:([^\]]+)\]\]/g, function(_, title) {
          const tClean = title.trim();
          const safeTitle = VVPlugin.esc(tClean);
          const jsArg = tClean.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          reqBtnsHtml += `<div class="mt-2"><button onclick="window.__plgQuickReqMovie(this, '${jsArg}')" class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-gradient-to-r from-purple-500 to-pink-500 text-white text-[11px] font-bold shadow active:scale-95 transition">📩 "${safeTitle}" রিকোয়েস্ট পাঠান</button></div>`;
          return "";
        }).trim();

        let s = VVPlugin.esc(cleaned);
        s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, function(_, label, url) {
          const vm = url.match(/(?:[?&]vid=|start=vid_)([a-f0-9]{24})/i);
          if (vm) {
            return `<button onclick="VVPlugin.openVideo('${vm[1]}')" class="inline-flex items-center gap-1 my-1 px-2.5 py-1 rounded-xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[11px] font-extrabold shadow active:scale-95 transition">🎬 ${label} →</button>`;
          }
          return `<a href="${url}" target="_blank" class="text-cyan-300 underline font-semibold">${label}</a>`;
        });
        s = s.replace(/(^|\s)(https?:\/\/[^\s<]+)/g, function(_, pre, url) {
          const vm = url.match(/(?:[?&]vid=|start=vid_)([a-f0-9]{24})/i);
          if (vm) {
            return `${pre}<button onclick="VVPlugin.openVideo('${vm[1]}')" class="inline-flex items-center gap-1 my-1 px-2.5 py-1 rounded-xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black text-[11px] font-extrabold shadow active:scale-95 transition">▶ এখনই দেখুন →</button>`;
          }
          return `${pre}<a href="${url}" target="_blank" class="text-cyan-300 underline break-all">${url}</a>`;
        });
        s = s.replace(/\*\*([^\*\n]+)\*\*/g, '<b class="text-white font-bold">$1</b>');
        s = s.replace(/\n/g, "<br>");
        return s + reqBtnsHtml;
      }

      function ensureUnreadPill(box) {
        if (plgUnreadBtn && document.body.contains(plgUnreadBtn)) return plgUnreadBtn;
        const btn = document.createElement("button");
        btn.id = "plgChatNewMsgPill";
        btn.className = "hidden fixed bottom-20 right-4 z-[60] px-3 py-1.5 rounded-full bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[11px] font-extrabold shadow-xl active:scale-95 transition";
        btn.innerText = "⬇️ নতুন মেসেজ";
        btn.onclick = function() {
          plgUserReadingOld = false;
          box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
          btn.classList.add("hidden");
        };
        const modal = document.getElementById("chatModal");
        if (modal) modal.appendChild(btn);
        plgUnreadBtn = btn;
        return btn;
      }

      function buildMessageElement(m, idx) {
        const USER = VVPlugin.getUser() || {};
        const CONFIG = VVPlugin.getConfig() || {};
        const t = new Date(m.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        const isMe = m.user_id === USER.id;
        const isAdm = m.role === "admin";
        const isAi = m.role === "ai";
        const isVip = m.role === "vip";
        const badge = isAdm
          ? `<span class="px-1.5 py-0.5 rounded bg-cyan-400 text-black text-[9px] font-bold">👑 ADMIN</span>`
          : (isAi
            ? `<span class="px-1.5 py-0.5 rounded bg-pink-400/90 text-black text-[9px] font-bold">💖</span>`
            : (isVip ? `<span class="px-1.5 py-0.5 rounded bg-amber-400 text-black text-[9px] font-bold">👑 VIP</span>` : ""));
        const cardCls = isAdm
          ? "bg-gradient-to-r from-cyan-500/20 to-purple-500/20 border-cyan-400/40"
          : (isAi
            ? "bg-gradient-to-r from-pink-500/15 to-purple-500/15 border-pink-400/35"
            : (isMe ? "bg-white/10 border-white/15" : "bg-white/5 border-white/10"));
        const aiAvatarUrl = m.avatar || CONFIG.ai_bot_avatar || "";
        const avatarHTML = isAi
          ? (aiAvatarUrl
            ? `<img src="${VVPlugin.esc(aiAvatarUrl)}" class="w-9 h-9 rounded-full object-cover border border-pink-400/60 shrink-0 shadow"/>`
            : `<div class="w-9 h-9 rounded-full bg-gradient-to-tr from-pink-500 to-purple-500 flex items-center justify-center text-sm shrink-0 shadow">👩</div>`)
          : "";
        const replyQuote = m.reply_to_name
          ? `<div class="text-[10px] text-gray-300 bg-black/30 border-l-2 ${isAi ? 'border-pink-400' : 'border-cyan-400'} px-2 py-1 rounded-r-lg mb-1 truncate">↩️ <b>${VVPlugin.esc(m.reply_to_name)}:</b> ${VVPlugin.esc(m.reply_to_text)}</div>`
          : "";
        const admTools = USER.is_admin
          ? `<div class="flex items-center gap-1">
               <button onclick="adminDelChatMsg('${m.id}')" class="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300">🗑️</button>
               ${!isAdm && !isAi && m.user_id > 0 ? `<button onclick="adminMuteChatUser(${m.user_id})" class="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">🚫</button>` : ""}
             </div>`
          : "";

        const wrap = document.createElement("div");
        wrap.setAttribute("data-msg-id", String(m.id));
        wrap.className = `rounded-2xl p-3 border ${cardCls} flex items-start gap-2.5`;
        wrap.innerHTML = `
          ${avatarHTML}
          <div class="flex-1 min-w-0 space-y-1">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 text-xs font-bold ${isAdm ? 'text-cyan-300' : (isAi ? 'text-pink-300' : 'text-white')} truncate">
                <span class="truncate">${VVPlugin.esc(m.name)}</span>${badge}
              </div>
              <div class="flex items-center gap-1.5 shrink-0">
                <span class="text-[10px] text-gray-400">${t}</span>
                <button onclick="replyChatByIdx(${idx})" class="text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-cyan-300 font-semibold">↩️</button>
                ${admTools}
              </div>
            </div>
            ${replyQuote}
            <div class="text-xs text-gray-100 leading-relaxed break-words select-text">${formatChatMessageRich(m.text)}</div>
          </div>`;
        return wrap;
      }

      function attachScrollGuard() {
        const box = document.getElementById("chatMessagesBox");
        if (!box || box.__plgScrollGuarded) return;
        box.__plgScrollGuarded = true;
        box.addEventListener("scroll", function() {
          const distFromBottom = box.scrollHeight - box.scrollTop - box.clientHeight;
          plgUserReadingOld = distFromBottom > 90;
          if (!plgUserReadingOld && plgUnreadBtn) {
            plgUnreadBtn.classList.add("hidden");
          }
        }, { passive: true });
      }

      function removeDraftBubble() {
        const old = document.getElementById("plgAiLiveDraftBubble");
        if (old) old.remove();
      }

      function upsertDraftBubble(draft) {
        const box = document.getElementById("chatMessagesBox");
        if (!box) return;
        if (!draft || !draft.active || !draft.text) {
          removeDraftBubble();
          return;
        }
        let el = document.getElementById("plgAiLiveDraftBubble");
        if (!el) {
          el = document.createElement("div");
          el.id = "plgAiLiveDraftBubble";
          el.className = "rounded-2xl p-3 border bg-gradient-to-r from-pink-500/15 to-purple-500/15 border-pink-400/40 flex items-start gap-2.5";
          const avHtml = draft.avatar
            ? `<img src="${VVPlugin.esc(draft.avatar)}" class="w-9 h-9 rounded-full object-cover border border-pink-400/60 shrink-0 shadow"/>`
            : `<div class="w-9 h-9 rounded-full bg-gradient-to-tr from-pink-500 to-purple-500 flex items-center justify-center text-sm shrink-0 shadow">👩</div>`;
          el.innerHTML = `
            ${avHtml}
            <div class="flex-1 min-w-0 space-y-1">
              <div class="flex items-center gap-1.5 text-xs font-bold text-pink-300">
                <span>${VVPlugin.esc(draft.name || "তানহা")}</span>
                <span class="px-1.5 py-0.5 rounded bg-pink-400/90 text-black text-[9px] font-bold">💖 Live</span>
              </div>
              <div id="plgAiLiveDraftText" class="text-xs text-gray-100 leading-relaxed break-words"></div>
            </div>`;
          box.appendChild(el);
        } else if (box.lastElementChild !== el) {
          box.appendChild(el);
        }
        const txtEl = document.getElementById("plgAiLiveDraftText");
        if (txtEl) {
          txtEl.innerHTML = formatChatMessageRich(draft.text) + `<span class="inline-block w-1.5 h-3.5 ml-1 bg-pink-400 animate-pulse align-middle"></span>`;
        }
        if (!plgUserReadingOld) {
          box.scrollTop = box.scrollHeight;
        }
      }

      window.replyChatByIdx = function(idx) {
        const m = plgMsgs[idx];
        if (!m) return;
        const rName = document.getElementById("chatReplyName");
        const rText = document.getElementById("chatReplyText");
        const rBar = document.getElementById("chatReplyBar");
        if (rName) rName.innerText = m.name || "User";
        if (rText) rText.innerText = (m.text || "").replace(/\[\[REQ:[^\]]+\]\]/g, "").slice(0, 70);
        if (rBar) rBar.classList.remove("hidden");
        window.__plgChatReply = { name: m.name || "User", text: (m.text || "").slice(0, 70) };
        const inp = document.getElementById("chatTextInput");
        if (inp) inp.focus();
      };

      const origClearReply = window.clearChatReply;
      window.clearChatReply = function() {
        window.__plgChatReply = { name: "", text: "" };
        if (typeof origClearReply === "function") origClearReply();
      };

      window.fetchChatMessages = async function(forceScroll=false) {
        try {
          const USER = VVPlugin.getUser() || {};
          const data = await VVPlugin.api("/api/chat/messages");
          const msgs = data.messages || [];
          plgMsgs = msgs;
          const box = document.getElementById("chatMessagesBox");
          if (!box) return;
          attachScrollGuard();
          const pill = ensureUnreadPill(box);

          const closed = !data.enabled && !USER.is_admin;
          document.getElementById("chatClosedBanner")?.classList.toggle("hidden", !closed);
          document.getElementById("chatInputWrap")?.classList.toggle("hidden", closed);

          if (!msgs.length) {
            plgRenderedSigs.clear();
            box.innerHTML = `<p class="text-xs text-gray-400 text-center py-10">এখনো কোনো মেসেজ নেই। প্রথম মেসেজটি আপনিই লিখুন!</p>`;
            return;
          }

          const wasNearBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 90;
          const emptyPlaceholder = box.querySelector("p.text-center");
          if (emptyPlaceholder) emptyPlaceholder.remove();

          const newIdSet = new Set(msgs.map(x => String(x.id)));
          let needsRebuild = false;
          for (const oldId of plgRenderedSigs.keys()) {
            if (!newIdSet.has(oldId)) {
              needsRebuild = true;
              break;
            }
          }

          if (needsRebuild) {
            const savedTop = box.scrollTop;
            plgRenderedSigs.clear();
            const draftNode = document.getElementById("plgAiLiveDraftBubble");
            box.innerHTML = "";
            msgs.forEach((m, idx) => {
              const id = String(m.id);
              plgRenderedSigs.set(id, String(m.text || ""));
              box.appendChild(buildMessageElement(m, idx));
            });
            if (draftNode) box.appendChild(draftNode);
            if (forceScroll || (!plgUserReadingOld && wasNearBottom)) {
              box.scrollTop = box.scrollHeight;
            } else {
              box.scrollTop = savedTop;
            }
            return;
          }

          let addedNew = false;
          const draftNode = document.getElementById("plgAiLiveDraftBubble");
          msgs.forEach((m, idx) => {
            const id = String(m.id);
            const sig = String(m.text || "");
            if (!plgRenderedSigs.has(id)) {
              plgRenderedSigs.set(id, sig);
              const el = buildMessageElement(m, idx);
              if (draftNode && draftNode.parentNode === box) {
                box.insertBefore(el, draftNode);
              } else {
                box.appendChild(el);
              }
              addedNew = true;
            }
          });

          if (addedNew) {
            if (forceScroll) {
              plgUserReadingOld = false;
              box.scrollTop = box.scrollHeight;
              pill.classList.add("hidden");
            } else if (!plgUserReadingOld && wasNearBottom) {
              box.scrollTop = box.scrollHeight;
              pill.classList.add("hidden");
            } else if (plgUserReadingOld) {
              pill.classList.remove("hidden");
            }
          } else if (forceScroll) {
            plgUserReadingOld = false;
            box.scrollTop = box.scrollHeight;
            pill.classList.add("hidden");
          }
        } catch (e) {
          console.error("Smart chat fetch error:", e);
        }
      };

      function startLiveDraftWatcher() {
        clearInterval(plgDraftPoll);
        let tries = 0;
        let sawActive = false;
        plgDraftPoll = setInterval(async () => {
          tries++;
          const modal = document.getElementById("chatModal");
          if (!modal || modal.classList.contains("hidden") || tries > 45) {
            clearInterval(plgDraftPoll);
            removeDraftBubble();
            return;
          }
          try {
            const d = await VVPlugin.api("/api/p/gemini_ai/live_draft");
            if (d && d.active) {
              sawActive = true;
              upsertDraftBubble(d);
            } else if (sawActive) {
              clearInterval(plgDraftPoll);
              removeDraftBubble();
              await window.fetchChatMessages(false);
            }
          } catch {}
        }, 280);
      }

      const origOpenChat = window.openChatModal;
      window.openChatModal = async function() {
        plgUserReadingOld = false;
        plgRenderedSigs.clear();
        const box = document.getElementById("chatMessagesBox");
        if (box) box.innerHTML = `<p class="text-xs text-gray-400 text-center py-8">চ্যাট লোড হচ্ছে...</p>`;
        if (typeof origOpenChat === "function") {
          await origOpenChat();
        }
      };

      window.sendChatMessage = async function() {
        const inp = document.getElementById("chatTextInput");
        const btn = document.getElementById("chatSendBtn");
        const errEl = document.getElementById("chatErrMsg");
        const text = (inp ? inp.value : "").trim();
        if (!text) return;
        if (errEl) errEl.classList.add("hidden");
        if (btn) btn.disabled = true;

        const rep = window.__plgChatReply || { name: "", text: "" };
        try {
          await VVPlugin.api("/api/chat/send", "POST", {
            initData: (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData) || "",
            text,
            reply_to_name: rep.name || "",
            reply_to_text: rep.text || ""
          });
          if (inp) inp.value = "";
          window.clearChatReply();
          if (window.Telegram?.WebApp?.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred("light");
          }
          await window.fetchChatMessages(true);
          startLiveDraftWatcher();
        } catch (e) {
          if (errEl) {
            errEl.innerText = e.message;
            errEl.classList.remove("hidden");
          }
          if (window.Telegram?.WebApp?.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.notificationOccurred("error");
          }
        }
        if (btn) btn.disabled = false;
      };
    })();
    """
    return {"slot": "home_bottom", "html": "", "script": widget_script}
