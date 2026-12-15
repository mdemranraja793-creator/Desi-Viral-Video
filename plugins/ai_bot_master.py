import io
import re
import json
import html
import time
import base64
import asyncio
import secrets
import functools
import urllib.parse
from urllib.parse import urlparse
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import httpx
import aiohttp
from bson import ObjectId
from fastapi import Request, HTTPException, WebSocket, WebSocketDisconnect
from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, BufferedInputFile

try:
    import edge_tts
    HAS_EDGE_TTS = True
except ImportError:
    HAS_EDGE_TTS = False

PLUGIN_META = {
    "id": "ai_bot_master",
    "name": "🎙️ Jarvis v7.0 (Final Masterpiece: Native Live Voice + Strict DB)",
    "version": "7.0",
    "description": "আসল Gemini Live-to-Live মানুষের মতো ভয়েস কল, চ্যাটবক্স লাইভ স্ট্রিমিং ও স্ক্রল ফিক্স, কঠোর DB লক, সাজেশন + বাধ্যতামূলক Request বাটন, সরাসরি সব অ্যাডমিন অ্যালার্ট ও ফুল Jarvis কন্ট্রোল।",
    "default_enabled": True,
    "ui_slot": "header",
    "config_schema": [
        {"key": "enable_live_voice", "label": "🎙️ Admin Live Voice Call চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "live_voice_actor", "label": "🗣️ Gemini Live মানুষের মতো কণ্ঠ (Aoede / Kore / Leda / Zephyr)", "type": "text", "default": "Aoede"},
        {"key": "enable_chat_cards", "label": "💬 চ্যাটে লাইভ স্ট্রিমিং, স্ক্রল ফিক্স, মুভি কার্ড ও রিকোয়েস্ট দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_dm_ai", "label": "🤖 বট DM-এ Jarvis ও ইউজার স্মার্ট চ্যাট/মুভি লিংক চালু?", "type": "boolean", "default": True},
        {"key": "dm_delete_user_msg", "label": "🧹 বট DM-এ সাধারণ ইউজারের মেসেজ ডিলিট করে পরিষ্কার রাখবে?", "type": "boolean", "default": False},
        {"key": "dm_auto_delete_sec", "label": "⏳ বট DM মুভি রেজাল্ট কত সেকেন্ড পর ডিলিট হবে? (0 = ডিলিট হবে না)", "type": "number", "default": 0},
        {"key": "enable_promo_system", "label": "🎁 শুধুমাত্র প্রোফাইলের ভেতর প্রোমো কোড দেখাবে?", "type": "boolean", "default": True},
        {"key": "proactive_care", "label": "💖 নিজে থেকেই বসের খোঁজ ও গুরুত্বপূর্ণ অ্যালার্ট পাঠাবে?", "type": "boolean", "default": True},
        {"key": "daily_morning_report", "label": "☀️ প্রতিদিন সকাল ৯:৩০-এ AI রিপোর্ট পাঠাবে?", "type": "boolean", "default": False},
        {"key": "voice_name", "label": "ব্যাকআপ EdgeTTS কণ্ঠ (bn-BD-NabanitaNeural)", "type": "text", "default": "bn-BD-NabanitaNeural"},
        {"key": "extra_ai_rules", "label": "✨ AI পার্সোনালিটি নির্দেশনা (যেমন: বোল্ড/রোমান্টিক/হট ও অটো-টোন)", "type": "textarea", "default": ""}
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_CHAT_CARDS_MAP, _LIVE_MEMORY, _PENDING_CONFIRMS, _DM_REQ_TOKENS = {}, {}, {}, {}
_USER_DM_MEMORY = defaultdict(lambda: deque(maxlen=10))
_LIVE_CHAT_DRAFT = {"active": False, "text": "", "name": "", "avatar": "", "updated_at": 0.0}
_GEM_KEY_IDX = {"i": 0}
_GEM_MODELS_CACHE = {"models": [], "expires": 0.0}
_GEM_LIVE_MODELS_CACHE = {"models": [], "expires": 0.0}
_GEM_DEAD_MODELS = set()
_BOT_USERNAME_CACHE = {"u": ""}

STOP_WORDS = {
    "movie", "movies", "film", "full", "hd", "fhd", "uhd", "4k", "download", "video", "videos",
    "series", "web", "webseries", "season", "episode", "please", "plz", "pls", "vai", "bhai", "bro",
    "apu", "jan", "sona", "baby", "sir", "ache", "ase", "naki", "dao", "den", "din", "de", "chai",
    "kothay", "dekhbo", "lagbe", "pabo", "link", "links", "ta", "ti", "ekta", "akta", "kono", "ki",
    "kiki", "kon", "kore", "hobe", "amar", "amake", "tomader", "amader", "tomar", "apnader",
    "database", "databases", "server", "app", "bot", "list", "catalog", "collection", "available",
    "all", "show", "tell", "give", "part", "chapter", "new", "latest", "best", "good",
    "মুভি", "মুভিটা", "মুভিগুলো", "ছবি", "ভিডিও", "ভিডিওটা", "সিরিজ", "সিরিজটা", "ওয়েব", "নাটক",
    "আছে", "নাই", "নাকি", "থাকলে", "দাও", "দেন", "দিন", "দে", "চাই", "ভাই", "জান", "কোথায়",
    "দেখব", "দেখবো", "প্লিজ", "একটা", "ভালো", "নতুন", "ফুল", "লিংক", "লাগবে", "পাবো", "হবে",
    "আমার", "আমাকে", "তোমাদের", "আমাদের", "তোমার", "আপনাদের", "কোনো", "কি", "কী", "কোন",
    "কতগুলো", "ডাটাবেস", "ডাটাবেজ", "ডাটাবেসে", "ডাটাবেজে", "ডাটা", "সার্ভার", "সার্ভারে",
    "অ্যাপ", "অ্যাপে", "বট", "বটে", "সব", "সবগুলো", "লিস্ট", "তালিকা", "দেখাও", "বলো", "বলেন", "জানাও", "পার্ট"
}

HINT_WORDS = {
    "hindi", "hin", "bangla", "bengali", "english", "eng", "tamil", "telugu", "malayalam",
    "kannada", "korean", "dual", "audio", "dubbed", "sub", "esub", "4k", "1080p", "720p", "480p",
    "360p", "হিন্দি", "বাংলা", "ইংলিশ", "ডাবিং", "সাউথ", "হলিউড", "কোরিয়ান"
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

_BN_ALIASES = {
    "বাংলা": "bangla", "কলকাতা": "bangla", "হইচই": "hoichoi", "চরকি": "chorki",
    "হিন্দি": "hindi", "বলিউড": "hindi", "সাউথ": "south", "তামিল": "tamil",
    "তেলেগু": "telugu", "হলিউড": "hollywood", "ইংলিশ": "english", "কোরিয়ান": "korean",
    "পুষ্পা": "pushpa", "জওয়ান": "jawan", "পাঠান": "pathaan", "স্ত্রী": "stree",
    "তান্ডব": "taandob", "বরবাদ": "borbaad", "তুফান": "toofan", "প্রিয়তমা": "priyotoma",
    "সুড়ঙ্গ": "surongo", "হাওয়া": "hawa", "কারাগার": "karagar"
}


def _split_query_words(text: str) -> tuple:
    s = re.sub(r"[?!.,।@#$%^&*()_\-+=\[\]{}:;\"'<>~`/\\|]+", " ", (text or "").translate(_BN_DIGITS).lower())
    core, hints = [], []
    for w in s.split():
        if w in STOP_WORDS:
            continue
        w_mapped = _BN_ALIASES.get(w, w)
        if w_mapped in HINT_WORDS:
            hints.append(w_mapped)
        elif len(w_mapped) >= 2 or w_mapped.isdigit():
            if w_mapped not in core:
                core.append(w_mapped)
    return core[:5], hints[:3]


def _clean_search_words(text: str) -> list:
    return _split_query_words(text)[0]


def _norm_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9\u0980-\u09ff]+", "", (text or "").translate(_BN_DIGITS).lower())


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


def _sanitize_mongo(obj):
    if isinstance(obj, dict):
        if set(obj.keys()) == {"$oid"} and ObjectId.is_valid(str(obj["$oid"])):
            return ObjectId(str(obj["$oid"]))
        if set(obj.keys()) == {"$hours_ago"}:
            return datetime.now(timezone.utc) - timedelta(hours=float(obj["$hours_ago"]))
        if set(obj.keys()) == {"$days_ago"}:
            return datetime.now(timezone.utc) - timedelta(days=float(obj["$days_ago"]))
        if set(obj.keys()) == {"$date"}:
            try:
                return datetime.fromisoformat(str(obj["$date"]).replace("Z", "+00:00"))
            except Exception:
                return obj
        return {k: (ObjectId(v) if k == "_id" and isinstance(v, str) and ObjectId.is_valid(v) else _sanitize_mongo(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_mongo(x) for x in obj]
    return obj


def _get_gemini_keys_from_cfg(cfg: dict) -> tuple:
    p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
    enabled = p_saved.get("enabled")
    if enabled is None:
        enabled = True
    if not enabled:
        return [], "gemini-2.5-flash"
    raw = str(p_saved.get("gemini_keys") or "")
    keys = [ln.strip().strip('"').strip("'") for ln in raw.splitlines() if ln.strip()]
    pref = str(p_saved.get("preferred_model") or "gemini-2.5-flash").strip()
    return keys, pref


async def _get_gemini_models(client: httpx.AsyncClient, key: str, preferred: str) -> list:
    now = time.time()
    cached = _GEM_MODELS_CACHE["models"] if now < _GEM_MODELS_CACHE["expires"] else []
    if not cached:
        try:
            r = await client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"X-goog-api-key": key}
            )
            if r.status_code == 200:
                items = (r.json() or {}).get("models") or []
                fl = []
                for m in items:
                    name = (m.get("name") or "").replace("models/", "")
                    methods = m.get("supportedGenerationMethods") or []
                    if not name or "generateContent" not in methods or name in _GEM_DEAD_MODELS:
                        continue
                    low = name.lower()
                    if any(sk in low for sk in ("tts", "image", "audio", "robotics", "computer-use", "embedding", "aqa")):
                        continue
                    if "flash" in low:
                        fl.append(name)
                fl.sort(key=lambda n: (0 if n.lower() == "gemini-2.5-flash" else (1 if n.lower() == "gemini-flash-latest" else 2), n))
                if fl:
                    cached = fl[:4]
                    _GEM_MODELS_CACHE["models"] = cached
                    _GEM_MODELS_CACHE["expires"] = now + 600
        except Exception:
            pass
    if not cached:
        cached = ["gemini-2.5-flash", "gemini-flash-latest"]
    out = []
    if preferred and preferred not in _GEM_DEAD_MODELS:
        out.append(preferred)
    for m in cached:
        if m not in out and m not in _GEM_DEAD_MODELS:
            out.append(m)
    return (out or ["gemini-2.5-flash", "gemini-flash-latest"])[:4]


async def _get_gemini_live_audio_models(key: str) -> list:
    now = time.time()
    cached = _GEM_LIVE_MODELS_CACHE["models"] if now < _GEM_LIVE_MODELS_CACHE["expires"] else []
    if cached:
        return cached
    found = []
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"X-goog-api-key": key}
            )
            if r.status_code == 200:
                for m in (r.json() or {}).get("models") or []:
                    name = (m.get("name") or "").replace("models/", "")
                    methods = m.get("supportedGenerationMethods") or []
                    if name and "bidiGenerateContent" in methods:
                        found.append(name)
                found.sort(key=lambda n: (
                    0 if ("2.5" in n and "native-audio" in n.lower()) else (1 if "native-audio" in n.lower() else 2),
                    n
                ))
    except Exception:
        pass
    defaults = [
        "gemini-2.5-flash-native-audio-preview-12-2025",
        "gemini-2.5-flash-native-audio-preview-09-2025",
        "gemini-2.0-flash-live-001",
    ]
    merged = list(dict.fromkeys([*found, *defaults]))[:5]
    _GEM_LIVE_MODELS_CACHE["models"] = merged
    _GEM_LIVE_MODELS_CACHE["expires"] = now + 600
    return merged


def _build_gem_contents(history_msgs: list) -> list:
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


def _make_gem_payload(mdl: str, sys_prompt: str, contents: list, max_tokens: int, temperature: float, use_thk: bool = True, use_saf: bool = True) -> dict:
    gen_cfg = {
        "temperature": float(temperature),
        "maxOutputTokens": max(int(max_tokens), 900) if int(max_tokens) >= 120 else int(max_tokens)
    }
    if use_thk:
        lm = mdl.lower()
        if "2.5" in lm:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif "3" in lm:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
    p = {
        "system_instruction": {"parts": [{"text": sys_prompt}]},
        "contents": contents,
        "generationConfig": gen_cfg
    }
    if use_saf:
        p["safetySettings"] = [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
        ]
    return p


async def _stream_gemini_direct(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int = 500, temperature: float = 0.85):
    contents = _build_gem_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _GEM_KEY_IDX["i"] % n_keys

    async with httpx.AsyncClient(timeout=25.0) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            hdrs = {"Content-Type": "application/json", "X-goog-api-key": key}
            models = await _get_gemini_models(client, key, preferred_model)
            for mdl in models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:streamGenerateContent?alt=sse"
                use_thk, use_saf = True, True
                for attempt in range(3):
                    payload = _make_gem_payload(mdl, sys_prompt, contents, max_tokens, temperature, use_thk=use_thk, use_saf=use_saf)
                    try:
                        async with client.stream("POST", url, headers=hdrs, json=payload) as resp:
                            if resp.status_code == 400 and attempt < 2:
                                eb = (await resp.aread()).decode("utf-8", errors="ignore").lower()
                                if "thinking" in eb and use_thk:
                                    use_thk = False
                                    continue
                                if "safety" in eb and use_saf:
                                    use_saf = False
                                    continue
                                break
                            if resp.status_code != 200:
                                if resp.status_code == 404:
                                    _GEM_DEAD_MODELS.add(mdl)
                                break
                            acc = []
                            async for line in resp.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                rj = line[5:].strip()
                                if not rj or rj == "[DONE]":
                                    continue
                                try:
                                    chunk = json.loads(rj)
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
                                        yield now_txt, False, mdl
                            final_txt = re.sub(r"<think>[\s\S]*?</think>", "", "".join(acc)).strip()
                            if final_txt:
                                _GEM_KEY_IDX["i"] = (idx + 1) % n_keys
                                yield final_txt, True, mdl
                                return
                            break
                    except Exception:
                        break
    yield "", True, ""


async def _text_to_female_voice_mp3(text: str, voice_name: str = "bn-BD-NabanitaNeural") -> bytes:
    clean = re.sub(r"\s+", " ", re.sub(r"[*_`#\[\]<>|•]+", " ", re.sub(r"https?://\S+", "", text or ""))).strip()[:650]
    if not clean:
        return b""
    if HAS_EDGE_TTS:
        async def _run_edge():
            comm = edge_tts.Communicate(clean, voice_name.strip() or "bn-BD-NabanitaNeural", rate="+5%", pitch="+2Hz")
            chunks = [c["data"] async for c in comm.stream() if c.get("type") == "audio"]
            return b"".join(chunks)
        try:
            data = await asyncio.wait_for(_run_edge(), timeout=12.0)
            if len(data) > 500:
                return data
        except Exception as ex:
            print(f"[EdgeTTS Warn] {ex}")
    try:
        parts, cur = [], ""
        for w in clean.split():
            if len(cur) + len(w) + 1 <= 170:
                cur = f"{cur} {w}".strip()
            else:
                if cur:
                    parts.append(cur)
                cur = w
        if cur:
            parts.append(cur)
        out = []
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            for p in parts[:4]:
                r = await client.get(
                    f"https://translate.google.com/translate_tts?ie=UTF-8&q={urllib.parse.quote(p)}&tl=bn&client=tw-ob",
                    headers={"User-Agent": "Mozilla/5.0"}
                )
                if r.status_code == 200 and len(r.content) > 400:
                    out.append(r.content)
        return b"".join(out)
    except Exception:
        return b""


async def _transcribe_audio_with_ai(audio_bytes: bytes, mime_type: str, cfg: dict) -> str:
    gem_keys, pref_mdl = _get_gemini_keys_from_cfg(cfg)
    if gem_keys:
        b64_a = base64.b64encode(audio_bytes).decode("ascii")
        models = list(dict.fromkeys([pref_mdl, "gemini-2.5-flash", "gemini-flash-latest"]))
        async with httpx.AsyncClient(timeout=15.0) as client:
            for key in gem_keys[:2]:
                for mdl in models:
                    try:
                        r = await client.post(
                            f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent",
                            headers={"Content-Type": "application/json", "X-goog-api-key": key},
                            json={
                                "contents": [{"role": "user", "parts": [
                                    {"text": "Transcribe ONLY exact Bangladeshi Bengali/English spoken words. If silent, return EMPTY."},
                                    {"inline_data": {"mime_type": mime_type, "data": b64_a}}
                                ]}],
                                "generationConfig": {"temperature": 0.0, "maxOutputTokens": 250}
                            }
                        )
                        if r.status_code == 200:
                            parts = (((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
                            txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                            if txt and txt.upper() != "EMPTY" and not re.search(r"[þðæøåÞÐÆØÅ¿¡]", txt):
                                return txt
                    except Exception:
                        pass
    groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip() and k != "__gemini_fallback__"]
    if groq_keys:
        ext = "ogg" if "ogg" in mime_type else ("mp4" if "mp4" in mime_type else "webm")
        bn_prompt = "বাংলাদেশে কথা হচ্ছে। গিফট, কয়েন, ভিআইপি, ইউজার, চ্যানেল, পোস্ট, ব্রডকাস্ট, প্রোমো কোড, মিসিং মুভি, তানহা।"
        async with httpx.AsyncClient(timeout=15.0) as client:
            for key in groq_keys[:2]:
                for w_mdl in ("whisper-large-v3", "whisper-large-v3-turbo"):
                    try:
                        r = await client.post(
                            "https://api.groq.com/openai/v1/audio/transcriptions",
                            headers={"Authorization": f"Bearer {key}"},
                            data={"model": w_mdl, "language": "bn", "temperature": "0", "prompt": bn_prompt},
                            files={"file": (f"voice.{ext}", audio_bytes, mime_type)}
                        )
                        if r.status_code == 200:
                            txt = (r.json() or {}).get("text", "").strip()
                            if txt and txt != bn_prompt and not re.search(r"[þðæøåÞÐÆØÅ¿¡]", txt):
                                return txt
                    except Exception:
                        pass
    return ""


def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_trigger_ai = main_ns.get("maybe_trigger_ai_reply")
    orig_cleanup_spam = main_ns.get("cleanup_spam")
    db = ctx.users_col.database
    requests_col = db["video_requests"]
    withdraw_col = db["withdraw_requests"]
    index_col = db["channel_index"]
    analytics_col = db["ad_analytics"]
    silent_col = db["silent_searches"]
    promos_col = db["abm_promos"]

    COL_MAP = {
        "users": ctx.users_col, "videos": ctx.videos_col, "settings": ctx.settings_col,
        "chat": ctx.chat_col, "requests": requests_col, "withdraws": withdraw_col,
        "index": index_col, "analytics": analytics_col, "silent_searches": silent_col, "promos": promos_col
    }

    def _get_col(cname: str, all_cols: list):
        col = COL_MAP.get(cname)
        if col is None and cname in all_cols:
            col = db[cname]
        return col

    def _clear_user_cache(uid: int):
        fn = getattr(ctx, "clear_user_cache", None) or main_ns.get("clear_user_cache")
        if callable(fn):
            try:
                fn(uid)
            except Exception:
                pass
        uc = main_ns.get("USER_CACHE")
        if isinstance(uc, dict):
            uc.pop(uid, None)
            uc.pop(str(uid), None)

    async def _get_bot_username() -> str:
        bu = (main_ns.get("BOT_USERNAME") or getattr(ctx, "bot_username", "") or _BOT_USERNAME_CACHE["u"] or "").strip()
        if not bu:
            try:
                me = await ctx.bot.get_me()
                bu = (me.username or "").strip()
                _BOT_USERNAME_CACHE["u"] = bu
            except Exception:
                pass
        return bu

    async def _get_all_admin_ids() -> list:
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

    async def _save_request_and_alert_all_admins(uid: int, uname: str, title: str) -> tuple:
        clean_title = re.sub(r"\s+", " ", (title or "").strip())[:120]
        if len(clean_title) < 2:
            return False, 0

        recent = await requests_col.find_one({
            "user_id": int(uid),
            "title": {"$regex": f"^{re.escape(clean_title[:40])}$", "$options": "i"},
            "created_at": {"$gte": datetime.now(timezone.utc) - timedelta(seconds=60)}
        })
        if recent:
            return False, 0

        res = await requests_col.insert_one({
            "user_id": int(uid),
            "name": (uname or "User")[:60],
            "title": clean_title,
            "dbm_checked": True,
            "created_at": datetime.now(timezone.utc)
        })
        req_id = str(res.inserted_id)

        all_admins = await _get_all_admin_ids()
        loaded = main_ns.get("LOADED_PLUGINS") or {}
        dbm_enabled = False
        if "smart_db_matcher" in loaded:
            try:
                en, _ = await ctx.get_plugin_config("smart_db_matcher")
                dbm_enabled = bool(en)
            except Exception:
                pass

        in_index = False
        try:
            kws = _clean_search_words(clean_title)
            if kws:
                cnt_ix = await index_col.count_documents({"$and": [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in kws[:3]]})
                in_index = cnt_ix > 0
        except Exception:
            pass

        idx_note = "\n📦 <i>ডাটাবেস চ্যানেলে এই নামের ফাইল থাকতে পারে!</i>" if in_index else ""
        alert_txt = (
            f"📩 <b>নতুন মুভি রিকোয়েস্ট এসেছে!</b>\n\n"
            f"👤 <b>{html.escape(uname or 'User')}</b> (<code>{uid}</code>)\n"
            f"🎬 <b>{html.escape(clean_title)}</b>{idx_note}"
        )

        kb = None
        if dbm_enabled:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔍 ডাটাবেজে খুঁজুন ও আপলোড", callback_data=f"dbm_recheck:{req_id}")],
                [
                    InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"),
                    InlineKeyboardButton(text="✅ ডান / মুছুন", callback_data=f"dbm_done:{req_id}")
                ]
            ])

        bot_obj = ctx.bot or main_ns.get("bot")
        sent_cnt = 0
        for aid in all_admins:
            try:
                await bot_obj.send_message(aid, alert_txt, parse_mode="HTML", reply_markup=kb)
                sent_cnt += 1
            except Exception as ex:
                print(f"[ABM Admin Alert Error] aid={aid}: {ex}")

        return True, sent_cnt

    def _serialize_card(d: dict, bot_u: str = "") -> dict:
        vid_id = str(d["_id"])
        bu = bot_u or (main_ns.get("BOT_USERNAME") or getattr(ctx, "bot_username", "") or _BOT_USERNAME_CACHE["u"] or "").strip()
        return {
            "kind": "movie",
            "id": vid_id,
            "serial": d.get("serial_num", 0),
            "title": d.get("title", ""),
            "thumbnail": d.get("thumbnail", ""),
            "parts_count": len(d.get("parts") or []),
            "tg_url": f"https://t.me/{bu}?start=vid_{vid_id}" if bu else ""
        }

    async def _extract_title_hint_with_ai(user_text: str, cfg: dict) -> str:
        txt = (user_text or "").strip()
        if not txt or len(txt) < 2 or _PURE_GREETING_RE.match(txt) or _CATALOG_LIST_RE.search(txt):
            return ""
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai):
            return ""
        p = (
            "Does this message ask for or mention a specific movie, drama, anime, or web-series title? "
            "If YES, reply ONLY the clean English title (1 to 5 words, no punctuation). "
            "If NO (casual chat, greeting, flirting, or general list question), reply exactly: NONE"
        )
        try:
            ans, _, _ = await asyncio.wait_for(
                call_ai(keys, p, [{"role": "user", "content": txt}], max_tokens=20, temperature=0.0),
                timeout=6.0
            )
            clean = re.sub(r"[\"'`.\n]+", " ", (ans or "")).strip()
            if clean and clean.upper() != "NONE" and len(clean) <= 65:
                return clean
        except Exception:
            pass
        return ""

    async def _smart_find_movies_and_suggestions(query: str, cfg: dict, bot_u: str, extra_hint: str = "", allow_18: bool = False) -> tuple:
        raw = f"{query} {extra_hint}".translate(_BN_DIGITS).strip()
        base_f = {"is_published": {"$ne": False}}
        if not allow_18:
            base_f["is_18"] = {"$ne": True}

        m_ser = re.search(r"#(\d{1,5})\b|\b(\d{1,5})\s*(?:নম্বর|নাম্বার|no|number)\b", raw, flags=re.I)
        if m_ser or raw.isdigit():
            s_n = int((m_ser.group(1) or m_ser.group(2)) if m_ser else raw)
            doc = await ctx.videos_col.find_one({**base_f, "serial_num": s_n})
            if doc:
                return [_serialize_card(doc, bot_u)], [], False, [], ""

        core_words, hint_words = _split_query_words(raw)
        strong_words = [w for w in core_words if len(w) >= 2 and not w.isdigit()]
        num_words = [w for w in core_words if w.isdigit()]

        if (_CATALOG_LIST_RE.search(query) or (not strong_words and _MEDIA_INTENT_RE.search(query))) and not extra_hint:
            try:
                tot = await ctx.videos_col.count_documents(base_f)
                m_cnt = await ctx.videos_col.count_documents({**base_f, "content_type": "movie"})
                s_cnt = await ctx.videos_col.count_documents({**base_f, "content_type": "series"})
                qf = dict(base_f)
                if re.search(r"(?i)\bseries\b|সিরিজ|নাটক", query):
                    qf["content_type"] = "series"
                elif re.search(r"(?i)\bmovie\b|মুভি|ছবি", query):
                    qf["content_type"] = "movie"
                latest = await ctx.videos_col.find(qf).sort("created_at", -1).limit(5).to_list(5)
                cards = [_serialize_card(d, bot_u) for d in latest]
                summary = f"মোট {tot}টি প্রকাশিত কনটেন্ট (মুভি: {m_cnt}টি, ওয়েব সিরিজ: {s_cnt}টি)। সর্বশেষ: " + ", ".join(
                    f"#{c['serial']:02d} {c['title']}" for c in cards
                )
                return cards, [], False, [], summary
            except Exception:
                pass

        exact_docs = []
        seen_ids = set()
        search_groups = []
        if extra_hint:
            ht = [w for w in _split_query_words(extra_hint)[0] if len(w) >= 2]
            if ht:
                search_groups.append(ht)
        if core_words:
            search_groups.append(core_words)

        for grp in search_groups:
            and_c = [{"title": {"$regex": rf"\b{re.escape(w)}\b" if w.isascii() else re.escape(w), "$options": "i"}} for w in grp[:4]]
            if not and_c:
                continue
            docs = await ctx.videos_col.find({**base_f, "$and": and_c}).sort("created_at", -1).limit(8).to_list(8)
            for d in docs:
                sid = str(d["_id"])
                if sid not in seen_ids:
                    seen_ids.add(sid)
                    exact_docs.append(d)

        if not exact_docs and strong_words:
            q_comp = _norm_alnum("".join(core_words))
            all_docs = await ctx.videos_col.find(
                base_f, {"serial_num": 1, "title": 1, "thumbnail": 1, "parts": 1, "views": 1}
            ).sort("created_at", -1).limit(400).to_list(400)
            scored = []
            for d in all_docs:
                t_raw = d.get("title") or ""
                t_norm, t_low = _norm_alnum(t_raw), t_raw.lower()
                if num_words and not all(nw in t_norm for nw in num_words):
                    continue
                hs = sum(1 for h in hint_words if h in t_low)
                if q_comp and len(q_comp) >= 3 and q_comp in t_norm:
                    scored.append((10 + hs, d.get("views", 0), d))
                elif all(_norm_alnum(w) in t_norm for w in strong_words):
                    scored.append((5 + hs, d.get("views", 0), d))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            for _, _, d in scored[:3]:
                sid = str(d["_id"])
                if sid not in seen_ids:
                    seen_ids.add(sid)
                    exact_docs.append(d)

        if exact_docs:
            if hint_words and len(exact_docs) > 1:
                exact_docs.sort(key=lambda d: (sum(1 for h in hint_words if h in (d.get("title") or "").lower()), d.get("views", 0)), reverse=True)
            return [_serialize_card(d, bot_u) for d in exact_docs[:3]], [], False, [], ""

        sugg_docs = []
        all_toks = list(dict.fromkeys([w for g in search_groups for w in g]))
        if all_toks:
            or_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in all_toks[:5]]
            try:
                for d in await ctx.videos_col.find({**base_f, "$or": or_c}).sort("views", -1).limit(3).to_list(3):
                    sid = str(d["_id"])
                    if sid not in seen_ids:
                        seen_ids.add(sid)
                        sugg_docs.append(d)
            except Exception:
                pass
        if not sugg_docs and (all_toks or _MEDIA_INTENT_RE.search(query)):
            try:
                for d in await ctx.videos_col.find(base_f).sort("views", -1).limit(2).to_list(2):
                    sid = str(d["_id"])
                    if sid not in seen_ids:
                        seen_ids.add(sid)
                        sugg_docs.append(d)
            except Exception:
                pass

        backup_titles = []
        if all_toks:
            try:
                idx_and = [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in all_toks[:3]]
                for ix in await index_col.find({"$and": idx_and}).limit(4).to_list(4):
                    ct = str(ix.get("clean_title") or ix.get("display_name") or "").strip()
                    if ct and ct not in backup_titles:
                        backup_titles.append(ct)
            except Exception:
                pass

        is_missing = bool(all_toks or extra_hint or _MEDIA_INTENT_RE.search(query))
        return [], [_serialize_card(d, bot_u) for d in sugg_docs[:2]], is_missing, backup_titles, ""

    def _derive_req_title(user_text: str, extra_hint: str, backup_titles: list) -> str:
        if backup_titles:
            return backup_titles[0][:75]
        if extra_hint:
            return extra_hint[:75]
        cw = _clean_search_words(user_text)
        if cw:
            return " ".join(cw)[:75]
        return re.sub(r"\s+", " ", (user_text or "").strip())[:50]

    # ---------------- 1) LIVE CHAT CARDS + LIVE STREAMING + PROMO REDEEM ----------------
    async def smart_get_cached_chat_messages():
        cc = main_ns.get("CHAT_CACHE")
        if isinstance(cc, dict) and cc.get("data") is not None and time.time() < cc.get("expires", 0):
            return cc["data"]
        docs = await ctx.chat_col.find().sort("created_at", -1).limit(50).to_list(50)
        docs.reverse()
        bot_u = await _get_bot_username()
        msgs = []
        for d in docs:
            cards = d.get("cards") or _CHAT_CARDS_MAP.get(d.get("text", "")) or []
            if not cards and d.get("role") == "ai":
                s_nums = [int(x) for x in re.findall(r"#(\d{1,5})\b", d.get("text") or "")][:2]
                if s_nums:
                    found_s = await ctx.videos_col.find({"serial_num": {"$in": s_nums}, "is_published": {"$ne": False}, "is_18": {"$ne": True}}).to_list(2)
                    cards = [_serialize_card(sd, bot_u) for sd in found_s]
            msgs.append({
                "id": str(d["_id"]),
                "user_id": d["user_id"],
                "name": d.get("name", "User"),
                "role": d.get("role", "user"),
                "avatar": d.get("avatar", ""),
                "reply_to_name": d.get("reply_to_name", ""),
                "reply_to_text": d.get("reply_to_text", ""),
                "text": d.get("text", ""),
                "cards": cards,
                "ts": d["created_at"].replace(tzinfo=timezone.utc).isoformat()
            })
        if isinstance(cc, dict):
            cc["data"], cc["expires"] = msgs, time.time() + 4
        return msgs

    async def _generate_chat_reply_with_live_draft(cfg: dict, sys_p: str, hist: list, bot_name: str, bot_avatar: str, bot_u: str, mini_app_url: str) -> str:
        gem_keys, pref_mdl = _get_gemini_keys_from_cfg(cfg)
        if gem_keys:
            _LIVE_CHAT_DRAFT.update({"active": True, "text": "", "name": bot_name, "avatar": bot_avatar, "updated_at": time.time()})
            final_txt = ""
            try:
                async for partial, is_done, _ in _stream_gemini_direct(gem_keys, pref_mdl, sys_p, hist, max_tokens=450, temperature=0.85):
                    if partial:
                        clean_p = _strip_unauthorized_urls(partial, bot_u, mini_app_url)
                        final_txt = clean_p
                        _LIVE_CHAT_DRAFT["text"] = clean_p
                        _LIVE_CHAT_DRAFT["updated_at"] = time.time()
            finally:
                _LIVE_CHAT_DRAFT["active"] = False
                _LIVE_CHAT_DRAFT["updated_at"] = time.time()
            if final_txt:
                return final_txt

        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        if keys and callable(main_ns.get("call_groq_chat")):
            txt, _, _ = await main_ns["call_groq_chat"](keys, sys_p, hist, max_tokens=450, temperature=0.85)
            return _strip_unauthorized_urls(txt or "", bot_u, mini_app_url)
        return ""

    async def smart_maybe_trigger_ai_reply(user_name: str, user_text: str):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_chat_cards", True):
            return await orig_trigger_ai(user_name, user_text)
        lock = main_ns["get_ai_lock"]()
        if lock.locked():
            return
        async with lock:
            try:
                cfg = await main_ns["get_cached_settings"]()
                if not cfg.get("chat_enabled", True) or not cfg.get("ai_chat_enabled", True):
                    return
                gem_keys, _ = _get_gemini_keys_from_cfg(cfg)
                groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
                if not gem_keys and not groq_keys:
                    return
                ai_state = main_ns["AI_STATE"]
                if (time.time() - ai_state["last_reply_ts"]) < max(3, int(cfg.get("ai_cooldown_sec", 8))):
                    return

                bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
                bot_avatar = (cfg.get("ai_bot_avatar") or "").strip()
                bot_style = (cfg.get("ai_bot_style") or "মিষ্টি, মজার ও রোমান্টিক").strip()
                extra_rules = str(pc.get("extra_ai_rules") or "").strip()
                bot_u = await _get_bot_username()

                exact_cards, sugg_cards, is_missing, backup_titles, cat_sum = await _smart_find_movies_and_suggestions(
                    user_text, cfg, bot_u, allow_18=False
                )
                extra_hint = ""
                if not exact_cards and not cat_sum:
                    extra_hint = await _extract_title_hint_with_ai(user_text, cfg)
                    if extra_hint:
                        exact_cards, sugg_cards, is_missing, backup_titles, cat_sum = await _smart_find_movies_and_suggestions(
                            user_text, cfg, bot_u, extra_hint=extra_hint, allow_18=False
                        )

                cat = await main_ns["get_catalog_for_ai"](include_18=False)
                cat_txt = cat_sum or (", ".join(f"#{c['serial']} {c['title']}" for c in cat[:30]))
                rec = await ctx.chat_col.find().sort("created_at", -1).limit(6).to_list(6)
                rec.reverse()
                hist = [
                    {"role": "assistant" if d.get("role") == "ai" else "user", "content": d.get("text", "") if d.get("role") == "ai" else f"[{d.get('name', 'User')}]: {d.get('text', '')}"}
                    for d in rec if (d.get("text") or "").strip()
                ] or [{"role": "user", "content": f"[{user_name}]: {user_text}"}]

                exact_str = ", ".join(f"#{c['serial']} {c['title']}" for c in exact_cards) if exact_cards else "None"
                sugg_str = ", ".join(f"#{c['serial']} {c['title']}" for c in sugg_cards) if sugg_cards else "None"
                backup_str = ", ".join(backup_titles) if backup_titles else "None"

                sys_p = (
                    f"You are '{bot_name}', a warm Bangladeshi girl in a movie app chat. Style: {bot_style}. {extra_rules}\n"
                    f"AUTO-TONE: Automatically match the user's mood (romantic/bold/flirty -> romantic & sweet; funny -> playful; movie request -> smart & helpful). NEVER offer mode menus.\n"
                    f"STRICT DATABASE RULES:\n"
                    f"1) Exact DB Match: [{exact_str}]. Suggestions: [{sugg_str}]. Backup Index: [{backup_str}]. Catalog: [{cat_txt}].\n"
                    f"2) NEVER invent or output ANY external website name or URL (no third-party sites ever!).\n"
                    f"3) Start with @{user_name}, reply naturally in spoken Bangladeshi Bengali (1-3 short lines).\n"
                    f"4) If Exact DB Match != None: tell user to tap the card below.\n"
                    f"5) If Exact DB Match == None and user asked for a movie/series: clearly say it's not in our database yet (mention Backup Index if not None) and tell them to tap the Request button below (also mention suggestions if Suggestions != None)."
                )

                ai_reply = await _generate_chat_reply_with_live_draft(
                    cfg, sys_p, hist, bot_name, bot_avatar, bot_u, ctx.mini_app_url or ""
                )
                if not ai_reply:
                    return
                ai_reply = re.sub(r"\[REQ:[^\]]*\]", "", ai_reply, flags=re.I).strip()
                ai_reply = re.sub(r"^\[.*?\]:\s*", "", ai_reply).strip()
                if not ai_reply.startswith(f"@{user_name}"):
                    ai_reply = f"@{user_name} {ai_reply}".strip()
                ai_reply = ai_reply[:480]

                cards_payload = []
                if exact_cards:
                    cards_payload.extend(exact_cards[:2])
                else:
                    if sugg_cards:
                        cards_payload.extend(sugg_cards[:2])
                    if is_missing or any(h in user_text.lower() for h in ("মুভি", "সিরিজ", "movie", "series", "চাই", "দাও", "আছে", "নাকি", "link", "chai", "লাগবে")):
                        req_q = _derive_req_title(user_text, extra_hint, backup_titles)
                        if len(req_q) >= 2:
                            cards_payload.append({"kind": "request", "query": req_q})

                await ctx.chat_col.insert_one({
                    "user_id": -1,
                    "name": bot_name[:28],
                    "role": "ai",
                    "avatar": bot_avatar,
                    "reply_to_name": user_name[:28],
                    "reply_to_text": user_text[:80],
                    "text": ai_reply,
                    "cards": cards_payload,
                    "created_at": datetime.now(timezone.utc)
                })
                if cards_payload:
                    if len(_CHAT_CARDS_MAP) > 150:
                        _CHAT_CARDS_MAP.clear()
                    _CHAT_CARDS_MAP[ai_reply] = cards_payload
                ai_state["last_reply_ts"] = time.time()
                ctx.clear_chat_cache()
            except Exception as ex:
                print(f"[AIBotMaster Chat Error] {ex}")

    if callable(orig_trigger_ai):
        main_ns["maybe_trigger_ai_reply"] = smart_maybe_trigger_ai_reply
    main_ns["get_cached_chat_messages"] = smart_get_cached_chat_messages

    @ctx.api_router.get("/ai_bot_master/live-draft")
    async def api_live_draft():
        now = time.time()
        if _LIVE_CHAT_DRAFT["active"] and (now - _LIVE_CHAT_DRAFT["updated_at"]) > 15:
            _LIVE_CHAT_DRAFT["active"] = False
        return {
            "active": bool(_LIVE_CHAT_DRAFT["active"]),
            "text": _LIVE_CHAT_DRAFT["text"] if _LIVE_CHAT_DRAFT["active"] else "",
            "name": _LIVE_CHAT_DRAFT["name"] or "তানহা",
            "avatar": _LIVE_CHAT_DRAFT["avatar"] or ""
        }

    @ctx.api_router.post("/ai_bot_master/quick-request")
    async def api_chat_quick_request(request: Request):
        b = await request.json()
        tu = ctx.verify_telegram_init_data(b.get("initData", ""))
        t = str(b.get("title") or "").strip()[:120]
        if len(t) < 2:
            raise HTTPException(400, "সঠিক নাম দিন!")
        created, sent_cnt = await _save_request_and_alert_all_admins(
            tu["id"],
            tu.get("first_name") or tu.get("username") or "User",
            t
        )
        return {"ok": True, "duplicate": not created, "sent_admins": sent_cnt}

    @ctx.api_router.post("/ai_bot_master/redeem-promo")
    async def api_redeem_promo(request: Request):
        b = await request.json()
        tu = ctx.verify_telegram_init_data(b.get("initData", ""))
        uid, code = tu["id"], re.sub(r"\s+", "", str(b.get("code") or "")).upper()
        if len(code) < 3:
            raise HTTPException(400, "সঠিক প্রোমো কোড দিন!")
        now = datetime.now(timezone.utc)
        p = await promos_col.find_one({"code": code, "active": True})
        if not p:
            raise HTTPException(404, "❌ প্রোমো কোডটি ভুল বা মেয়াদ শেষ!")
        if p.get("expires_at") and p["expires_at"].replace(tzinfo=timezone.utc) < now:
            raise HTTPException(400, "⏳ প্রোমো কোডটির মেয়াদ শেষ হয়ে গেছে!")
        if uid in (p.get("used_by") or []):
            raise HTTPException(400, "⚠️ আপনি এই কোডটি ইতিমধ্যেই ব্যবহার করেছেন!")
        upd = await promos_col.find_one_and_update(
            {"_id": p["_id"], "active": True, "used_by": {"$ne": uid}, "$expr": {"$lt": ["$uses", "$max_uses"]}},
            {"$inc": {"uses": 1}, "$addToSet": {"used_by": uid}}
        )
        if not upd:
            raise HTTPException(400, "😔 দুঃখিত, এই প্রোমো কোডের লিমিট শেষ হয়ে গেছে!")
        coins, vdays = int(p.get("coins") or 0), int(p.get("vip_days") or 0)
        u_doc = await ctx.users_col.find_one({"user_id": uid}) or {}
        u_upd = {}
        if coins > 0:
            u_upd["$inc"] = {"coins": coins}
        if vdays > 0:
            cur_v = u_doc.get("vip_until")
            base = cur_v.replace(tzinfo=timezone.utc) if (cur_v and cur_v.replace(tzinfo=timezone.utc) > now) else now
            u_upd["$set"] = {"vip_until": base + timedelta(days=vdays)}
        if u_upd:
            await ctx.users_col.update_one({"user_id": uid}, u_upd)
        _clear_user_cache(uid)
        fresh_u = await ctx.users_col.find_one({"user_id": uid}) or {}
        is_vip_now = bool(fresh_u.get("vip_until") and fresh_u["vip_until"].replace(tzinfo=timezone.utc) > now)
        parts_msg = ([f"{coins} কয়েন"] if coins > 0 else []) + ([f"{vdays} দিনের VIP"] if vdays > 0 else [])
        return {
            "ok": True,
            "coins": int(fresh_u.get("coins") or 0),
            "is_vip": is_vip_now,
            "msg": f"🎉 অভিনন্দন! আপনি {' ও '.join(parts_msg) or 'বোনাস'} পেয়েছেন!"
        }

    # ---------------- 2) CHANNEL DISCOVERY + SAFE CONFIRMATION TOOLS ----------------
    async def _discover_channels(cfg: dict) -> list:
        ch_set = []
        for s in (await ctx.get_data("ai_bot_master", "saved_channels", []) or []):
            if s and s not in ch_set:
                ch_set.append(str(s).strip())
        for k, v in (cfg or {}).items():
            if "channel" in str(k).lower():
                if isinstance(v, list):
                    for it in v:
                        cid = it.get("id") if isinstance(it, dict) else str(it).strip()
                        if cid and cid not in ch_set:
                            ch_set.append(cid)
                elif isinstance(v, str) and v.strip() and v.strip() not in ch_set:
                    ch_set.append(v.strip())
        return ch_set

    async def _run_db_query(cmd: dict) -> str:
        cname = str(cmd.get("collection") or "").strip().lower()
        all_cols = await db.list_collection_names()
        if cname == "list_collections":
            return json.dumps(all_cols, ensure_ascii=False)
        col = _get_col(cname, all_cols)
        if col is None:
            return f"Error: unknown collection '{cname}'."
        op = str(cmd.get("op") or "find").lower()
        try:
            if op == "count":
                return json.dumps({"count": await col.count_documents(_sanitize_mongo(cmd.get("filter") or {}))}, ensure_ascii=False)
            if op == "aggregate":
                clean_p = [st for st in _sanitize_mongo(cmd.get("pipeline") or []) if isinstance(st, dict) and not any(k in st for k in ("$out", "$merge"))]
                if not any("$limit" in st for st in clean_p):
                    clean_p.append({"$limit": 15})
                return json.dumps(await col.aggregate(clean_p).to_list(15), default=str, ensure_ascii=False)[:2400]
            flt, proj = _sanitize_mongo(cmd.get("filter") or {}), cmd.get("projection")
            if not proj and cname == "videos":
                proj = {"serial_num": 1, "title": 1, "category_name": 1, "views": 1, "is_published": 1, "thumbnail": 1, "protect_content": 1, "created_at": 1}
            elif not proj and cname == "users":
                proj = {"user_id": 1, "name": 1, "coins": 1, "total_refs": 1, "vip_until": 1, "chat_muted": 1, "is_blocked": 1, "last_ip": 1, "last_active": 1}
            elif not proj and cname == "settings":
                proj = {"groq_api_keys": 0}
            cur = col.find(flt, proj)
            if isinstance(cmd.get("sort"), list) and cmd["sort"]:
                cur = cur.sort([(s[0], int(s[1])) for s in cmd["sort"]])
            elif isinstance(cmd.get("sort"), dict) and cmd["sort"]:
                cur = cur.sort(list(cmd["sort"].items()))
            lim = min(15, max(1, int(cmd.get("limit") or 8)))
            return json.dumps(await cur.limit(lim).to_list(lim), default=str, ensure_ascii=False)[:2400]
        except Exception as ex:
            return f"DB Query Error: {ex}"

    async def _run_db_write(cmd: dict) -> tuple:
        cname = str(cmd.get("collection") or "").strip().lower()
        all_cols = await db.list_collection_names()
        col = _get_col(cname, all_cols)
        if col is None:
            return f"Error: unknown collection '{cname}'.", None, False
        op = str(cmd.get("op") or "update_one").lower()
        flt, upd, doc = _sanitize_mongo(cmd.get("filter") or {}), _sanitize_mongo(cmd.get("update") or {}), _sanitize_mongo(cmd.get("document") or {})
        if cname == "settings" and op != "update_one":
            return "Settings only allows update_one.", None, False

        upd_str = json.dumps(upd, default=str).lower()
        is_risky = op in ("delete_one", "delete_many", "update_many") or ("coins" in upd_str) or ("vip_until" in upd_str)
        if is_risky:
            cnt = await col.count_documents(flt) if flt or op != "delete_many" else 0
            if cnt == 0:
                return "ওই শর্তে ডাটাবেসে কোনো আইটেম পাওয়া যায়নি।", None, False
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "dyn_write", "cname": cname, "op": op, "filter": flt, "update": upd}
            return f"বস, {cname}-এর {cnt}টি ডাটায় পরিবর্তন ({op}) করতে চাচ্ছি। আগে কনফার্ম করবেন?", (cid, f"✅ হ্যাঁ, {cnt}টিতে দিন"), False

        if op == "update_one":
            if not flt and cname != "settings":
                return "কোন ডাটা আপডেট করব তার filter দাও।", None, False
            if cname == "settings":
                flt = {"_id": "global"}
            r = await col.update_one(flt, upd if any(k.startswith("$") for k in upd) else {"$set": upd})
            if cname == "videos":
                ctx.clear_feed_cache()
            elif cname == "chat":
                ctx.clear_chat_cache()
            elif cname == "settings" and isinstance(main_ns.get("SETTINGS_CACHE"), dict):
                main_ns["SETTINGS_CACHE"]["data"] = None
            return f"{cname}: matched={r.matched_count}, modified={r.modified_count}", None, (r.matched_count > 0)
        if op == "insert_one" and doc:
            await col.insert_one(doc)
            if cname == "chat":
                ctx.clear_chat_cache()
            return f"{cname}: নতুন ১টি ডাটা সেভ হয়েছে", None, True
        return "Invalid db_write operation.", None, False

    async def _build_morning_report() -> str:
        now, tb = datetime.now(timezone.utc), datetime.now(BD_TZ).strftime("%Y-%m-%d")
        tu = await ctx.users_col.count_documents({})
        a24 = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
        lv = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
        ads = await analytics_col.find().sort("date", -1).limit(3).to_list(3)
        td = next((d for d in ads if d.get("date") == tb), {})
        ht, hc = {}, {}
        for d in ads:
            for h, c in (d.get("hours") or {}).items():
                ht[h] = ht.get(h, 0) + c
            for h, c in (d.get("high_cpm_hours") or {}).items():
                hc[h] = hc.get(h, 0) + c
        bh, bc = max(ht, key=ht.get) if ht else "21", (max(hc, key=hc.get) if hc else "21")
        lbl = main_ns.get("hour_ampm_label") or (lambda h: f"{h}:00")
        ts = ", ".join(f"'{s['query']}' ({s.get('count', 1)})" for s in await silent_col.find().sort("count", -1).limit(3).to_list(3)) or "নেই"
        pw = await withdraw_col.count_documents({"status": "pending"})
        return f"লাইভ {lv} জন, ২৪ঘ অ্যাক্টিভ {a24} (মোট {tu})। আজ আনলক: Monetag {td.get('monetag',0)}, Direct {td.get('direct',0)}, Coin {td.get('coin',0)}। পিক সময় {lbl(int(bh))}, High-CPM {lbl(int(bc))}। না পাওয়া সার্চ: {ts}। পেন্ডিং Withdraw {pw}টি।"

    async def _run_fraud_check(target_uid: int = 0) -> str:
        if target_uid > 0:
            u = await ctx.users_col.find_one({"user_id": target_uid})
            if not u:
                return f"ইউজার {target_uid} খুঁজে পাইনি।"
            refs = await ctx.users_col.find({"referred_by": target_uid}, {"is_blocked": 1, "last_ip": 1}).to_list(100)
            tot_r = len(refs)
            if tot_r == 0:
                return f"ইউজার {u.get('name')} ({target_uid})-এর কোনো রেফার নেই।"
            blocked_r = sum(1 for r in refs if r.get("is_blocked"))
            same_ip_r = sum(1 for r in refs if u.get("last_ip") and r.get("last_ip") == u.get("last_ip"))
            risk = "🔴 HIGH RISK" if (blocked_r >= tot_r * 0.5 or same_ip_r >= 2) else "🟢 SAFE"
            return f"{risk}: {u.get('name')} ({target_uid}) — মোট রেফার {tot_r}, ব্লকড/ফেক {blocked_r}, একই IP {same_ip_r}।"

        p_ws = await withdraw_col.find({"status": "pending"}).sort("created_at", -1).limit(5).to_list(5)
        if not p_ws:
            top_r = await ctx.users_col.find({"total_refs": {"$gte": 3}}).sort("total_refs", -1).limit(5).to_list(5)
            if not top_r:
                return "এই মুহূর্তে কোনো পেন্ডিং Withdraw বা সন্দেহজনক রেফার নেই।"
            lines = []
            for u in top_r:
                refs = await ctx.users_col.find({"referred_by": u["user_id"]}, {"is_blocked": 1, "last_ip": 1}).to_list(100)
                blk = sum(1 for r in refs if r.get("is_blocked"))
                sip = sum(1 for r in refs if u.get("last_ip") and r.get("last_ip") == u.get("last_ip"))
                tag = "⚠️ সন্দেহজনক" if (blk >= max(2, len(refs) * 0.5) or sip >= 2) else "✅ ঠিক"
                lines.append(f"{u.get('name')} ({u['user_id']}): {len(refs)} রেফার, {blk} ব্লক, {sip} সেম-IP [{tag}]")
            return "টপ রেফারার চেক: " + " | ".join(lines)

        lines = []
        for w in p_ws:
            uid = w["user_id"]
            u = await ctx.users_col.find_one({"user_id": uid}) or {}
            refs = await ctx.users_col.find({"referred_by": uid}, {"is_blocked": 1, "last_ip": 1}).to_list(100)
            blk = sum(1 for r in refs if r.get("is_blocked"))
            sip = sum(1 for r in refs if u.get("last_ip") and r.get("last_ip") == u.get("last_ip"))
            tag = "🔴 ঝুঁকিপূর্ণ" if (blk >= max(2, len(refs) * 0.5) or sip >= 2) else "🟢 সেফ"
            lines.append(f"{w.get('name')} ({w.get('amount_bdt')}৳): {len(refs)} রেফার, {blk} ব্লক, {sip} সেম-IP [{tag}]")
        return "পেন্ডিং Withdraw অডিট: " + " | ".join(lines)

    async def _run_confirmed_action(p: dict) -> str:
        act = p.get("action")
        if act == "gift_users":
            uids, coins, vdays, reason, notify = p["uids"], p["coins"], p["vdays"], p["reason"], p["notify"]
            now = datetime.now(timezone.utc)
            if coins != 0:
                await ctx.users_col.update_many({"user_id": {"$in": uids}}, {"$inc": {"coins": coins}})
            if vdays > 0:
                for u_id in uids:
                    ud = await ctx.users_col.find_one({"user_id": u_id}, {"vip_until": 1}) or {}
                    cv = ud.get("vip_until")
                    base = cv.replace(tzinfo=timezone.utc) if (cv and cv.replace(tzinfo=timezone.utc) > now) else now
                    await ctx.users_col.update_one({"user_id": u_id}, {"$set": {"vip_until": base + timedelta(days=vdays)}})
            for u_id in uids:
                _clear_user_cache(u_id)
            gift_txt = p["gift_txt"]
            if notify:
                dm_txt = f"🎁 <b>অভিনন্দন! এডমিনের পক্ষ থেকে স্পেশাল গিফট!</b>\n\n{html.escape(reason)} আপনি <b>{html.escape(gift_txt)}</b> গিফট পেয়েছেন! ❤️\n\n👇 নিচের বাটনে চাপ দিয়ে এখনি দেখে নিন:"
                async def _ng():
                    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎬 অ্যাপ ওপেন করুন", web_app=WebAppInfo(url=ctx.mini_app_url))]]) if ctx.mini_app_url else None
                    for u_id in uids:
                        try:
                            await ctx.bot.send_message(u_id, dm_txt, parse_mode="HTML", reply_markup=kb)
                            await asyncio.sleep(0.06)
                        except Exception:
                            pass
                asyncio.create_task(_ng())
            return f"✅ <b>সম্পন্ন!</b> {len(uids)} জন ইউজারকে <b>{html.escape(gift_txt)}</b> গিফট করা হয়েছে এবং প্রত্যেকের ইনবক্সে নোটিফিকেশন পাঠানো হচ্ছে!"
        if act == "create_promo":
            code, coins, vdays, max_u, hrs = p["code"], p["coins"], p["vdays"], p["max_u"], p["hrs"]
            await promos_col.update_one(
                {"code": code},
                {"$set": {"code": code, "coins": coins, "vip_days": vdays, "max_uses": max_u, "expires_at": datetime.now(timezone.utc) + timedelta(hours=hrs), "active": True}, "$setOnInsert": {"uses": 0, "used_by": [], "created_at": datetime.now(timezone.utc)}},
                upsert=True
            )
            return f"🎁 প্রোমো কোড <code>{code}</code> তৈরি হয়েছে! ({coins} কয়েন / {vdays} দিন VIP, লিমিট: {max_u} জন)"
        if act == "post_to_channel":
            posted, errs = [], []
            for tgt in p["targets"]:
                try:
                    m = await ctx.bot.send_message(tgt, p["text"], parse_mode="HTML", reply_markup=p["kb"], disable_web_page_preview=True)
                    posted.append(f"{tgt} (msg #{m.message_id})")
                except Exception as ex:
                    errs.append(f"{tgt}: {ex}")
            if not posted:
                return f"❌ চ্যানেলে পোস্ট হয়নি: {' | '.join(errs)}"
            return f"✅ চ্যানেলে পোস্ট সম্পন্ন: {', '.join(posted)}"
        if act == "dyn_write":
            col = COL_MAP.get(p["cname"])
            if col is None:
                col = db[p["cname"]]
            if p["op"] == "update_many":
                r = await col.update_many(p["filter"], p["update"] if any(k.startswith("$") for k in p["update"]) else {"$set": p["update"]})
                res = f"✅ {r.modified_count}টি আপডেট করেছি!"
            elif p["op"] == "delete_one":
                r = await col.delete_one(p["filter"])
                res = f"🗑️ {r.deleted_count}টি ডিলিট করেছি!"
            elif p["op"] == "delete_many":
                r = await col.delete_many(p["filter"])
                res = f"🗑️ {r.deleted_count}টি ডিলিট করেছি!"
            else:
                res = "✅ সম্পন্ন!"
            ctx.clear_feed_cache()
            ctx.clear_chat_cache()
            if p["cname"] == "settings" and isinstance(main_ns.get("SETTINGS_CACHE"), dict):
                main_ns["SETTINGS_CACHE"]["data"] = None
            return res
        if act == "broadcast" and callable(main_ns.get("do_broadcast")):
            asyncio.create_task(main_ns["do_broadcast"](p.get("text", ""), ""))
            return "🚀 সবার কাছে ব্রডকাস্ট পাঠানো শুরু করেছি!"
        if act == "targeted_nudge":
            async def _sn():
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔥 অ্যাপে যান", web_app=WebAppInfo(url=ctx.mini_app_url))]]) if ctx.mini_app_url else None
                for uid in p.get("uids", []):
                    try:
                        await ctx.bot.send_message(int(uid), p.get("text", ""), parse_mode="HTML", reply_markup=kb)
                        await asyncio.sleep(0.06)
                    except Exception:
                        pass
            asyncio.create_task(_sn())
            return f"🎯 {len(p.get('uids', []))} জনকে মেসেজ পাঠানো শুরু করেছি!"
        return "সম্পন্ন হয়েছে!"

    @ctx.api_router.post("/ai_bot_master/confirm")
    async def api_admin_confirm_action(request: Request):
        b = await request.json()
        tu = ctx.verify_telegram_init_data(b.get("initData", ""))
        if tu["id"] not in ctx.ADMIN_IDS:
            raise HTTPException(403, "Unauthorized")
        p = _PENDING_CONFIRMS.pop(str(b.get("cid") or ""), None)
        if not p:
            raise HTTPException(404, "মেয়াদ শেষ!")
        rep = await _run_confirmed_action(p) if b.get("yes") else "❌ ঠিক আছে, বাতিল করলাম।"
        _, pc = await ctx.get_plugin_config("ai_bot_master")
        mp3 = await _text_to_female_voice_mp3(rep, str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
        return {"ok": True, "reply": rep, "audio_base64": base64.b64encode(mp3).decode("ascii") if mp3 else ""}

    async def _run_special_tool(act: str, cmd: dict, admin_uid: int, cfg: dict) -> tuple:
        if act == "missing_year":
            yr = re.sub(r"[^0-9]", "", str(cmd.get("year") or ""))[:4]
            if len(yr) != 4:
                return "ASK_BOSS: কোন সালের মিসিং মুভি দেখবে? (যেমন: ২০২৪ বা ২০২৫)", None, False
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if "smart_db_matcher" not in loaded:
                return "Smart DB Matcher প্লাগইন চালু নেই।", None, False
            dbm_mod = loaded["smart_db_matcher"]["module"]
            fn = getattr(dbm_mod.setup, "_start_missing_year", None)
            if callable(fn):
                asyncio.create_task(fn(admin_uid, yr))
                return f"{yr} সালের মিসিং মুভির কিউ আপনার টেলিগ্রাম বটে পাঠিয়ে দিয়েছি বস!", None, True
            return "Smart DB Matcher আপডেট করুন।", None, False

        if act == "fraud_check":
            return await _run_fraud_check(int(cmd.get("user_id") or 0)), None, False

        if act == "gift_users":
            coins, vdays = int(cmd.get("coins") or 0), int(cmd.get("vip_days") or 0)
            if coins <= 0 and vdays <= 0:
                return "ASK_BOSS: বসকে জিজ্ঞেস করো প্রতি জনকে কত কয়েন বা কয়দিনের VIP গিফট দেব, এবং কয়জনকে দেব।", None, False
            limit = min(50, max(1, int(cmd.get("limit") or 10)))
            hours = int(cmd.get("hours") or 0)
            criteria = str(cmd.get("criteria") or "most_active").lower()
            raw_uids = [int(x) for x in (cmd.get("user_ids") or []) if str(x).lstrip("-").isdigit()]
            reason = str(cmd.get("reason") or "অ্যাপে দারুণ অ্যাক্টিভ থাকার জন্য").strip()
            now = datetime.now(timezone.utc)

            if raw_uids:
                targets = await ctx.users_col.find({"user_id": {"$in": raw_uids}}, {"user_id": 1, "name": 1, "total_refs": 1}).limit(50).to_list(50)
            else:
                flt = {"is_blocked": {"$ne": True}}
                if hours > 0:
                    flt["last_active"] = {"$gte": now - timedelta(hours=hours)}
                sample = await ctx.users_col.find_one({}, {"_id": 0}) or {}
                if criteria == "most_unlocked" and "unlocked_videos" in sample:
                    pipe = [
                        {"$match": flt},
                        {"$addFields": {"_ul": {"$size": {"$ifNull": ["$unlocked_videos", []]}}}},
                        {"$sort": {"_ul": -1, "total_refs": -1, "last_active": -1}},
                        {"$limit": limit},
                        {"$project": {"user_id": 1, "name": 1, "total_refs": 1, "_ul": 1}}
                    ]
                    targets = await ctx.users_col.aggregate(pipe).to_list(limit)
                elif criteria == "most_refs":
                    targets = await ctx.users_col.find(flt, {"user_id": 1, "name": 1, "total_refs": 1}).sort([("total_refs", -1), ("last_active", -1)]).limit(limit).to_list(limit)
                elif criteria == "top_coins":
                    targets = await ctx.users_col.find(flt, {"user_id": 1, "name": 1, "coins": 1}).sort([("coins", -1), ("last_active", -1)]).limit(limit).to_list(limit)
                else:
                    targets = await ctx.users_col.find(flt, {"user_id": 1, "name": 1, "total_refs": 1, "last_active": 1}).sort([("total_refs", -1), ("coins", -1), ("last_active", -1)]).limit(limit).to_list(limit)

            if not targets:
                return "ওই শর্তে কোনো ইউজার পাওয়া যায়নি।", None, False
            uids = [int(t["user_id"]) for t in targets]
            gift_parts = ([f"{coins} কয়েন"] if coins > 0 else []) + ([f"{vdays} দিনের VIP"] if vdays > 0 else [])
            gift_txt = " ও ".join(gift_parts)
            total_cost_txt = f" (মোট {coins * len(uids)} কয়েন)" if coins > 0 else ""

            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {
                "action": "gift_users", "uids": uids, "coins": coins, "vdays": vdays,
                "reason": reason, "notify": bool(cmd.get("notify", True)), "gift_txt": gift_txt
            }
            preview_lines = "\n".join(f"• {t.get('name', 'User')} ({t['user_id']})" for t in targets[:8]) + (f"\n... ও আরও {len(targets)-8} জন" if len(targets) > 8 else "")
            return f"এই {len(targets)} জন ইউজারকে {gift_txt}{total_cost_txt} গিফট করব ও ইনবক্সে জানাবো?\n{preview_lines}", (cid, f"🎁 হ্যাঁ, {len(uids)} জনকে দিন"), False

        if act == "post_to_channel":
            text = str(cmd.get("text") or "").strip()
            if len(text) < 3:
                return "ERROR: post_to_channel requires non-empty 'text'.", None, False
            target = str(cmd.get("channel") or "").strip()
            chs = [target] if target else (await _discover_channels(cfg))
            if not chs:
                return "ERROR: No channels found! Ask Boss once for channel @username or -100 ID.", None, False
            btn_lbl = str(cmd.get("button_text") or "🎬 অ্যাপে গিয়ে দেখুন").strip()
            bot_u = await _get_bot_username()
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=btn_lbl, url=f"https://t.me/{bot_u}?start=app")]]) if (cmd.get("add_button", True) and bot_u) else None
            targets = [int(ch) if (ch.startswith("-100") or ch.lstrip("-").isdigit()) else (ch if ch.startswith("@") else f"@{ch}") for ch in chs]
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "post_to_channel", "targets": targets, "text": text, "kb": kb}
            return f"চ্যানেল ({', '.join(str(x) for x in targets)})-এ এই পোস্টটি পাঠাবো?\n\n{text[:220]}", (cid, "📢 হ্যাঁ, পোস্ট করুন"), False

        if act == "save_channel":
            ch = str(cmd.get("channel") or "").strip()
            if not ch:
                return "Channel ID/@username missing.", None, False
            saved = await ctx.get_data("ai_bot_master", "saved_channels", []) or []
            if ch not in saved:
                saved.append(ch)
                await ctx.set_data("ai_bot_master", "saved_channels", saved)
            return f"চ্যানেল '{ch}' স্থায়ীভাবে সেভ করেছি!", None, True

        if act == "learn_rule":
            rule = str(cmd.get("rule") or "").strip()[:180]
            if not rule:
                return "No rule text.", None, False
            rules = await ctx.get_data("ai_bot_master", "learned_rules", []) or []
            if rule not in rules:
                await ctx.set_data("ai_bot_master", "learned_rules", (rules + [rule])[-15:])
            return f"শিখে ও মনে রেখেছি: {rule}", None, True

        if act == "create_promo":
            coins, vdays = max(0, int(cmd.get("coins") or 0)), max(0, int(cmd.get("vip_days") or 0))
            if coins == 0 and vdays == 0:
                return "ASK_BOSS: প্রোমো কোডে কত কয়েন বা কয়দিনের VIP থাকবে এবং কতজন ব্যবহার করতে পারবে জিজ্ঞেস করো।", None, False
            code = re.sub(r"[^A-Z0-9]", "", str(cmd.get("code") or "").upper()) or f"GIFT{secrets.token_hex(2).upper()}"
            max_u, hrs = max(1, int(cmd.get("max_uses") or 50)), max(1, int(cmd.get("expire_hours") or 48))
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "create_promo", "code": code, "coins": coins, "vdays": vdays, "max_u": max_u, "hrs": hrs}
            cost_s = f" (মোট {coins * max_u} কয়েন)" if coins > 0 else ""
            return f"প্রোমো কোড '{code}' তৈরি করব? ({coins} কয়েন / {vdays} দিন VIP, লিমিট {max_u} জন{cost_s})", (cid, "🎁 হ্যাঁ, কোড তৈরি করুন"), False

        if act == "broadcast":
            t = str(cmd.get("text") or "").strip()
            if len(t) < 3:
                return "ব্রডকাস্টের লেখা খালি!", None, False
            tot_u = await ctx.users_col.count_documents({"is_blocked": {"$ne": True}})
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": t}
            return f"সব {tot_u} জন ইউজারের কাছে এই ব্রডকাস্ট পাঠাবো?\n\"{t[:160]}\"", (cid, f"🚀 হ্যাঁ, {tot_u} জনকে পাঠান"), False

        if act == "targeted_nudge":
            uids, txt = [int(x) for x in (cmd.get("uids") or [])[:200]], str(cmd.get("text") or "").strip()
            if uids and txt:
                cid = secrets.token_hex(4)
                _PENDING_CONFIRMS[cid] = {"action": "targeted_nudge", "uids": uids, "text": txt}
                return f"{len(uids)} জন ইউজারকে মেসেজ পাঠাবো?", (cid, f"🎯 {len(uids)} জনকে পাঠান"), False

        if act == "send_dm":
            uid_t, txt_t = int(cmd.get("user_id") or 0), str(cmd.get("text") or "").strip()
            if uid_t and txt_t:
                await ctx.bot.send_message(uid_t, txt_t, parse_mode="HTML")
                return f"SENT DM to user {uid_t}!", None, True

        if act == "search_db_upload":
            q = str(cmd.get("query") or "").strip()
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if "smart_db_matcher" not in loaded:
                return "Smart DB Matcher চালু নেই।", None, False
            dbm = loaded["smart_db_matcher"]["module"]
            _, pc = await ctx.get_plugin_config("smart_db_matcher")
            chs, kws = dbm._get_configured_channel_ids(pc), dbm._extract_keywords(q)
            ms = await index_col.find({**({"channel_id": {"$in": chs}} if chs else {}), "$and": [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in kws]}).sort([("quality_rank", 1), ("message_id", -1)]).limit(12).to_list(12) if kws else []
            if not ms:
                return f"ডাটাবেস চ্যানেলে '{q}' পাইনি।", None, False
            fd = [
                {
                    "channel_id": m["channel_id"], "message_id": m["message_id"], "file_id": m["file_id"],
                    "file_name": m.get("file_name", ""), "caption": m.get("caption", ""), "display_name": m.get("display_name", "Video"),
                    "file_size": m.get("file_size", 0), "duration": m.get("duration", 0), "quality": m.get("quality", ""),
                    "quality_rank": m.get("quality_rank", 0),
                    "lang_badge": dbm._detect_language(m.get("file_name", ""), m.get("caption", ""))[0],
                    "lang_tag": dbm._detect_language(m.get("file_name", ""), m.get("caption", ""))[1]
                }
                for m in ms
            ]
            fid = str(ObjectId())
            await ctx.set_data("smart_db_matcher", f"match_{fid}", {
                "req_id": fid, "req_user_id": 0, "req_user_name": "Boss", "req_title": q,
                "req_lang": dbm._detect_requested_language(q), "files": fd, "selected": list(range(len(fd))), "status": "pending"
            })
            await ctx.bot.send_message(
                admin_uid,
                f"🤖 <b>DB সার্চ:</b> {html.escape(q)} ({len(fd)} টি)",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"🔍 যাচাই ও আপলোড ({len(fd)})", callback_data=f"dbm_open:{fid}")]])
            )
            return f"ডাটাবেসে '{q}'-এর {len(fd)}টি ফাইল পেয়ে বটে কার্ড পাঠিয়েছি!", None, True

        if act in ("repost_video", "publish_video"):
            sn, q = int(cmd.get("serial") or 0), str(cmd.get("query") or "")
            v = await ctx.videos_col.find_one({"serial_num": sn} if sn else {"title": {"$regex": re.escape(q[:35]), "$options": "i"}})
            if not v:
                return "ভিডিওটি খুঁজে পাইনি।", None, False
            if act == "repost_video" and callable(main_ns.get("repost_video_doc")):
                await main_ns["repost_video_doc"](v, datetime.now(timezone.utc))
                return f"#{v.get('serial_num',0)} রিপোস্ট হয়েছে!", None, True
            now = datetime.now(timezone.utc)
            await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}})
            ctx.clear_feed_cache()
            if callable(main_ns.get("send_channel_notification")):
                await main_ns["send_channel_notification"](v)
            return f"#{v.get('serial_num',0)} পাবলিশ হয়েছে!", None, True

        if act == "fix_thumbs":
            broken = await ctx.videos_col.find({"$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}], "thumb_file_id": {"$exists": True, "$ne": ""}}).limit(15).to_list(15)
            if not broken:
                return "সব থাম্বনেইল ঠিক আছে!", None, False
            async def _bh():
                proc = main_ns.get("process_and_upload_thumb")
                if not callable(proc):
                    return
                for v in broken:
                    try:
                        u = await proc(v["thumb_file_id"])
                        if u:
                            await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"thumbnail": u}})
                    except Exception:
                        pass
                ctx.clear_feed_cache()
            asyncio.create_task(_bh())
            return f"{len(broken)}টি থাম্বনেইল ঠিক করা শুরু হয়েছে!", None, True

        if act == "business_advisor":
            return await _build_morning_report(), None, False
        if act == "toggle_plugin":
            pid, val = str(cmd.get("plugin_id") or ""), bool(cmd.get("value", True))
            if pid in (main_ns.get("LOADED_PLUGINS") or {}):
                await ctx.settings_col.update_one({"_id": "global"}, {"$set": {f"plugins_config.{pid}.enabled": val}}, upsert=True)
                if isinstance(main_ns.get("SETTINGS_CACHE"), dict):
                    main_ns["SETTINGS_CACHE"]["data"] = None
                return f"{pid} প্লাগইন {'ON' if val else 'OFF'} করা হয়েছে!", None, True
        return "", None, False

    # ---------------- 3) GEMINI LIVE NATIVE AUDIO WEBSOCKET (REAL HUMAN VOICE CALL) ----------------
    @ctx.api_router.websocket("/ai_bot_master/live-ws")
    async def ws_admin_gemini_live(websocket: WebSocket):
        await websocket.accept()
        g_ws = None
        aio_sess = None
        recv_task = None

        try:
            auth_raw = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
            auth_msg = json.loads(auth_raw)
            tg_user = ctx.verify_telegram_init_data(str(auth_msg.get("initData") or ""))
            admin_uid = int(tg_user["id"])
            if admin_uid not in ctx.ADMIN_IDS:
                await websocket.send_json({"type": "error", "msg": "শুধু অ্যাডমিন ব্যবহার করতে পারবেন!"})
                await websocket.close()
                return

            en, pc = await ctx.get_plugin_config("ai_bot_master")
            if not en or not pc.get("enable_live_voice", True):
                await websocket.send_json({"type": "fallback", "msg": "Live Voice বন্ধ আছে।"})
                await websocket.close()
                return

            cfg = await ctx.get_settings()
            gem_keys, _ = _get_gemini_keys_from_cfg(cfg)
            if not gem_keys:
                await websocket.send_json({"type": "fallback", "msg": "Gemini API Key সেট করা নেই! ব্যাকআপ মোডে চলুন।"})
                await websocket.close()
                return

            bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
            live_actor = str(pc.get("live_voice_actor") or "Aoede").strip() or "Aoede"
            extra_rules = str(pc.get("extra_ai_rules") or "").strip()
            mem_note = await ctx.get_data("ai_bot_master", f"mem_{admin_uid}", "")
            rules = await ctx.get_data("ai_bot_master", "learned_rules", []) or []
            now_bd = datetime.now(BD_TZ).strftime("%Y-%m-%d %I:%M %p")
            ch_list = await _discover_channels(cfg)

            live_sys_prompt = (
                f"You are '{bot_name}', Admin's warm, caring, natural-speaking Bangladeshi female partner & smart manager on a live phone call.\n"
                f"Speak naturally in expressive Bangladeshi Bengali (with human warmth, natural intonation, subtle affection, never robotic). "
                f"Keep voice replies concise, conversational and clear. BD Time: {now_bd}. Channels: {ch_list or 'None'}.\n"
                f"Memory: [{mem_note or 'None'}]. Rules: {rules}. {extra_rules}\n"
                f"You can run real database & bot tools via `jarvis_run_tool` whenever Boss asks to check stats, audit fraud, "
                f"check missing movies, gift coins/VIP, create promo codes, or post to channels. Never pretend you did an action without calling `jarvis_run_tool`!"
            )

            live_tools = [{
                "functionDeclarations": [
                    {
                        "name": "jarvis_run_tool",
                        "description": "Execute any Jarvis admin tool or database query/action.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "action": {
                                    "type": "STRING",
                                    "description": "One of: business_advisor, fraud_check, missing_year, gift_users, create_promo, post_to_channel, broadcast, search_db_upload, repost_video, publish_video, fix_thumbs, db_query, db_write, learn_rule, save_channel"
                                },
                                "params_json": {
                                    "type": "STRING",
                                    "description": "JSON string of parameters for the action, e.g. '{\"year\":\"2024\"}' or '{\"collection\":\"users\",\"op\":\"count\",\"filter\":{}}'"
                                }
                            },
                            "required": ["action"]
                        }
                    }
                ]
            }]

            # Google Gemini Live WebSocket কানেকশন
            live_models = await _get_gemini_live_audio_models(gem_keys[0])
            aio_sess = aiohttp.ClientSession()
            connected = False
            last_err = ""

            for key in gem_keys[:2]:
                for mdl in live_models:
                    ws_url = f"wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={key}"
                    try:
                        cand_ws = await aio_sess.ws_connect(ws_url, headers={"x-goog-api-key": key}, heartbeat=25.0)
                        setup_pkt = {
                            "setup": {
                                "model": f"models/{mdl}",
                                "generationConfig": {
                                    "responseModalities": ["AUDIO"],
                                    "speechConfig": {
                                        "voiceConfig": {
                                            "prebuiltVoiceConfig": {"voiceName": live_actor}
                                        }
                                    }
                                },
                                "systemInstruction": {"parts": [{"text": live_sys_prompt}]},
                                "tools": live_tools
                            }
                        }
                        await cand_ws.send_json(setup_pkt)
                        first_msg = await asyncio.wait_for(cand_ws.receive(), timeout=8.0)
                        if first_msg.type == aiohttp.WSMsgType.TEXT:
                            f_data = json.loads(first_msg.data)
                            if "setupComplete" in f_data or "serverContent" in f_data:
                                g_ws = cand_ws
                                connected = True
                                break
                        await cand_ws.close()
                    except Exception as ex:
                        last_err = str(ex)[:120]
                        try:
                            await cand_ws.close()
                        except Exception:
                            pass
                if connected:
                    break

            if not connected or g_ws is None:
                await websocket.send_json({"type": "fallback", "msg": f"Live API কানেক্ট হয়নি ({last_err or 'unavailable'}), ব্যাকআপ ভয়েস ব্যবহার করুন!"})
                await websocket.close()
                return

            await websocket.send_json({"type": "ready", "model": mdl})

            async def _google_to_browser():
                try:
                    async for msg in g_ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                break
                            continue
                        data = json.loads(msg.data)

                        sc = data.get("serverContent")
                        if isinstance(sc, dict):
                            if sc.get("interrupted"):
                                await websocket.send_json({"type": "interrupted"})
                            mt = sc.get("modelTurn") or {}
                            for part in mt.get("parts") or []:
                                inl = part.get("inlineData") or {}
                                if inl.get("data") and "audio" in (inl.get("mimeType") or "audio"):
                                    await websocket.send_json({"type": "audio", "data": inl["data"]})
                                elif part.get("text") and not part.get("thought"):
                                    await websocket.send_json({"type": "text", "who": bot_name, "text": part["text"]})
                            ot = (sc.get("outputTranscription") or {}).get("text")
                            if ot:
                                await websocket.send_json({"type": "text", "who": bot_name, "text": ot})
                            it = (sc.get("inputTranscription") or {}).get("text")
                            if it:
                                await websocket.send_json({"type": "text", "who": "আপনি", "text": it})
                            if sc.get("turnComplete"):
                                await websocket.send_json({"type": "turn_complete"})

                        tc = data.get("toolCall")
                        if isinstance(tc, dict):
                            fn_responses = []
                            for fc in tc.get("functionCalls") or []:
                                call_id = fc.get("id", "")
                                args = fc.get("args") or {}
                                act = str(args.get("action") or "").strip()
                                try:
                                    p_dict = json.loads(args.get("params_json") or "{}")
                                    if not isinstance(p_dict, dict):
                                        p_dict = {}
                                except Exception:
                                    p_dict = {}
                                p_dict["action"] = act

                                tool_res, conf = "", None
                                if act == "db_query":
                                    tool_res = await _run_db_query(p_dict)
                                elif act == "db_write":
                                    tool_res, conf, _ = await _run_db_write(p_dict)
                                else:
                                    tool_res, conf, _ = await _run_special_tool(act, p_dict, admin_uid, cfg)

                                if conf:
                                    await websocket.send_json({"type": "confirm", "cid": conf[0], "label": conf[1], "text": tool_res})
                                    tool_res = f"CONFIRMATION BUTTON SHOWN ON SCREEN: {tool_res}. Ask Boss to tap Confirm button."

                                fn_responses.append({
                                    "id": call_id,
                                    "name": fc.get("name", "jarvis_run_tool"),
                                    "response": {"result": str(tool_res or "Done")[:2000]}
                                })
                            if fn_responses:
                                await g_ws.send_json({"toolResponse": {"functionResponses": fn_responses}})
                except Exception as ex:
                    print(f"[Jarvis LiveWS Google->Browser End] {ex}")

            recv_task = asyncio.create_task(_google_to_browser())

            while True:
                raw_in = await websocket.receive_text()
                pkt = json.loads(raw_in)
                ptype = pkt.get("type")
                if ptype == "audio" and pkt.get("data"):
                    await g_ws.send_json({
                        "realtimeInput": {
                            "mediaChunks": [{"mimeType": "audio/pcm;rate=16000", "data": pkt["data"]}]
                        }
                    })
                elif ptype == "text" and pkt.get("text"):
                    await g_ws.send_json({
                        "clientContent": {
                            "turns": [{"role": "user", "parts": [{"text": str(pkt["text"])}]}],
                            "turnComplete": True
                        }
                    })
                elif ptype == "stop":
                    break

        except WebSocketDisconnect:
            pass
        except Exception as ex:
            try:
                await websocket.send_json({"type": "fallback", "msg": f"লাইভ সংযোগ বিচ্ছিন্ন ({str(ex)[:60]})"})
            except Exception:
                pass
        finally:
            if recv_task and not recv_task.done():
                recv_task.cancel()
            if g_ws is not None:
                try:
                    await g_ws.close()
                except Exception:
                    pass
            if aio_sess is not None:
                try:
                    await aio_sess.close()
                except Exception:
                    pass

    # ---------------- 4) JARVIS ADMIN AGENT (TEXT & FALLBACK VOICE) ----------------
    async def _run_jarvis_turn(admin_uid: int, txt_in: str, cfg: dict) -> tuple:
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai):
            return "এখনো কোনো Gemini বা Groq Key সেট করা নেই!", None

        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        hist = _LIVE_MEMORY.setdefault(admin_uid, [])
        mem_note = await ctx.get_data("ai_bot_master", f"mem_{admin_uid}", "")
        rules = await ctx.get_data("ai_bot_master", "learned_rules", []) or []
        ch_list = await _discover_channels(cfg)
        cols = await db.list_collection_names()
        sample_u = await ctx.users_col.find_one({}, {"_id": 0}) or {}
        u_fields = [k for k in sample_u.keys() if k not in ("ip", "token")]
        now_bd = datetime.now(BD_TZ).strftime("%Y-%m-%d %I:%M %p")
        plugins_s = ", ".join((main_ns.get("LOADED_PLUGINS") or {}).keys())

        sys_p = (
            f"You are '{bot_name}', Admin's caring Bangladeshi female partner & smart manager.\n"
            f"BD Time: {now_bd}. Channels: {ch_list or 'None'}. Collections: {cols}. User fields: {u_fields}. Plugins: [{plugins_s}].\n"
            f"Memory: [{mem_note or 'None'}]. Learned Rules: {rules}.\n"
            "STRICT SAFETY & HONESTY RULES:\n"
            "1) NEVER guess coin amounts, VIP days, or user counts! If Admin didn't specify how many coins/VIP or how many users, ASK him clearly in Bengali first before running gift_users or create_promo!\n"
            "2) Even when Admin specifies amounts, gift_users / create_promo / post_to_channel / broadcast will show a Confirm button with exact user list & total cost so Admin never loses coins by mistake.\n"
            "3) NEVER pretend you already sent/posted something in action='chat' if no tool ran.\n"
            "4) In emotional/casual talk, be genuinely warm, loving, comforting in natural Bangladeshi Bengali.\n"
            "TOOLS (Output ONLY 1 JSON per step):\n"
            "- missing_year: {\"action\":\"missing_year\",\"year\":\"2024\"}\n"
            "- fraud_check: {\"action\":\"fraud_check\",\"user_id\":0}\n"
            "- gift_users: {\"action\":\"gift_users\",\"criteria\":\"most_active|most_refs|most_unlocked|top_coins\",\"hours\":48,\"limit\":10,\"user_ids\":[],\"coins\":0,\"vip_days\":0,\"reason\":\"...\",\"notify\":true}\n"
            "- post_to_channel: {\"action\":\"post_to_channel\",\"text\":\"HTML post\",\"channel\":\"optional @id\",\"button_text\":\"🎬 অ্যাপ ওপেন করুন\",\"add_button\":true}\n"
            "- broadcast: {\"action\":\"broadcast\",\"text\":\"HTML message\"}\n"
            "- create_promo: {\"action\":\"create_promo\",\"code\":\"optional\",\"coins\":0,\"vip_days\":0,\"max_uses\":50,\"expire_hours\":48}\n"
            "- save_channel / learn_rule: {\"action\":\"save_channel\",\"channel\":\"...\"} | {\"action\":\"learn_rule\",\"rule\":\"...\"}\n"
            "- db_query: {\"action\":\"db_query\",\"collection\":\"users|videos|requests|withdraws|promos|chat|index|analytics|silent_searches|settings\",\"op\":\"find|count|aggregate\",\"filter\":{},\"pipeline\":[],\"sort\":[[\"field\",-1]],\"limit\":10}\n"
            "- db_write: {\"action\":\"db_write\",\"collection\":\"...\",\"op\":\"update_one|update_many|delete_one|insert_one\",\"filter\":{},\"update\":{\"$set\":{...}}}\n"
            "- Others: search_db_upload(query), repost_video(serial,query), publish_video(serial,query), fix_thumbs, business_advisor, targeted_nudge(uids,text), send_dm(user_id,text), toggle_plugin(plugin_id,value).\n"
            "- Final answer/chat: {\"action\":\"chat\",\"remember\":\"optional short memory\",\"reply\":\"Warm honest Bangladeshi Bengali reply (NO markdown)\"}."
        )

        turn_msgs = [*hist[-12:], {"role": "user", "content": txt_in}]
        reply_txt, confirm_info, proofs = "", None, []
        promise_pat = re.compile(r"(পাঠাচ্ছি|পোস্ট করছি|পোস্ট করে দি|পাঠিয়ে দি|তৈরি করছি|বানিয়ে দি|শেষ করছি|কাজ করছি|গুছিয়ে নি|করে দিচ্ছি|করে দেব|পাঠাবো|শুরু করছি|গিফট করছি)")

        for _step in range(5):
            raw, _, _ = await asyncio.wait_for(call_ai(keys, sys_p, turn_msgs, max_tokens=650, temperature=0.65), timeout=25.0)
            if not raw:
                reply_txt = "এই মুহূর্তে AI সার্ভারে একটু সমস্যা হচ্ছে, একটু পর আবার বলো?"
                break
            mj = re.search(r"\{[\s\S]*\}", raw)
            if not mj:
                reply_txt = re.sub(r"[`{}\"]+", "", raw).strip()[:500]
                break
            try:
                cmd = json.loads(mj.group(0))
            except Exception:
                reply_txt = re.sub(r"[`{}\"]+", "", raw).strip()[:500]
                break

            if cmd.get("remember"):
                new_m = f"{mem_note} | {str(cmd['remember']).strip()[:120]}".strip(" |")[-400:]
                await ctx.set_data("ai_bot_master", f"mem_{admin_uid}", new_m)

            act = str(cmd.get("action") or "chat")
            if act == "chat":
                cand = str(cmd.get("reply") or "").strip()
                if not proofs and _step < 3 and promise_pat.search(cand):
                    turn_msgs.append({"role": "assistant", "content": mj.group(0)})
                    turn_msgs.append({"role": "user", "content": "SYSTEM BLOCK: Do NOT claim you are doing/gifting/posting without calling a tool! Call the tool or ask Boss cleanly."})
                    continue
                reply_txt = cand
                break
            elif act == "db_query":
                res_s = await _run_db_query(cmd)
                turn_msgs.append({"role": "assistant", "content": mj.group(0)})
                turn_msgs.append({"role": "user", "content": f"TOOL_RESULT: {res_s}\nCall next tool or return final JSON action='chat'."})
                continue
            elif act == "db_write":
                res_w, conf, did = await _run_db_write(cmd)
                if did:
                    proofs.append(res_w)
                if conf:
                    reply_txt, confirm_info = res_w, conf
                    break
                turn_msgs.append({"role": "assistant", "content": mj.group(0)})
                turn_msgs.append({"role": "user", "content": f"TOOL_RESULT: {res_w}\nCall next tool or return final JSON action='chat'."})
                continue
            else:
                res_sp, conf, did = await _run_special_tool(act, cmd, admin_uid, cfg)
                if did:
                    proofs.append(res_sp)
                if conf:
                    reply_txt, confirm_info = res_sp, conf
                    break
                if res_sp:
                    turn_msgs.append({"role": "assistant", "content": mj.group(0)})
                    turn_msgs.append({"role": "user", "content": f"TOOL_RESULT: {res_sp}\nGive honest final JSON action='chat' telling Boss what happened."})
                    continue
                reply_txt = str(cmd.get("reply") or "কাজটি হয়ে গেছে!")
                break

        if not reply_txt:
            reply_txt = "কাজটি হয়ে গেছে!"
        if proofs:
            reply_txt = f"{reply_txt}\n\n✅ [সিস্টেম প্রমাণ: {' | '.join(proofs)}]"
        _LIVE_MEMORY[admin_uid] = (hist + [{"role": "user", "content": txt_in}, {"role": "assistant", "content": reply_txt}])[-16:]
        return reply_txt, confirm_info

    # ---------------- 5) FALLBACK VOICE API + BOT DM HANDLERS ----------------
    @ctx.api_router.post("/ai_bot_master/live-voice")
    async def api_admin_live_voice(request: Request):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_live_voice", True):
            raise HTTPException(400, "Live Voice বন্ধ আছে।")
        b = await request.json()
        uid = ctx.verify_telegram_init_data(b.get("initData", ""))["id"]
        if uid not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধু অ্যাডমিন!")
        cfg = await ctx.get_settings()
        ti, ab64 = str(b.get("text") or "").strip(), str(b.get("audio_base64") or "")
        if not ti and ab64:
            ab = base64.b64decode(ab64.split(",", 1)[1] if "," in ab64 else ab64)
            if len(ab) < 2500:
                return {"ok": True, "empty": True}
            ti = await _transcribe_audio_with_ai(ab, str(b.get("mime_type") or "audio/webm").split(";")[0], cfg)
            if not ti:
                return {"ok": True, "empty": True, "hint": "স্পষ্ট শুনতে পাইনি, আবার বলো!"}
        if not ti:
            raise HTTPException(400, "কথা শোনা যায়নি!")
        rep, conf = await asyncio.wait_for(_run_jarvis_turn(uid, ti, cfg), timeout=45.0)
        mp3 = await _text_to_female_voice_mp3(rep.split("\n\n✅ [সিস্টেম প্রমাণ:")[0], str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
        return {
            "ok": True, "empty": False, "transcript": ti, "reply": rep,
            "confirm": {"cid": conf[0], "label": conf[1]} if conf else None,
            "audio_base64": base64.b64encode(mp3).decode("ascii") if mp3 else ""
        }

    @ctx.bot_router.callback_query(F.data.startswith("abm_conf:"))
    async def cb_abm_confirm(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, ans, cid = call.data.split(":", 2)
        p = _PENDING_CONFIRMS.pop(cid, None)
        await call.message.edit_text((await _run_confirmed_action(p) if ans == "yes" else "❌ বাতিল করলাম।") if p else "⚠️ মেয়াদ শেষ!", parse_mode="HTML")
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("abm_dmreq:"))
    async def cb_abm_dm_request(call: types.CallbackQuery):
        rt = _DM_REQ_TOKENS.pop(call.data.split(":", 1)[1], "")
        if not rt:
            return await call.answer("⚠️ মেয়াদ শেষ! আবার মুভির নাম লিখুন।", show_alert=True)
        uid, uname = call.from_user.id, call.from_user.full_name or "User"
        created, sent_cnt = await _save_request_and_alert_all_admins(uid, uname, rt)
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        if not created:
            await call.answer("✅ আপনার এই রিকোয়েস্টটি একটু আগেই পাঠানো হয়েছে!", show_alert=True)
            return
        await call.message.answer(
            f"✅ <b>আপনার রিকোয়েস্ট এডমিনদের ({sent_cnt} জন) কাছে পাঠানো হয়েছে!</b>\n\n🎬 মুভি: <b>{html.escape(rt)}</b>\n🔔 আপলোড হলেই বট আপনাকে জানাবে। ❤️",
            parse_mode="HTML"
        )
        await call.answer("✅ রিকোয়েস্ট পাঠানো হয়েছে!")

    @ctx.bot_router.message(StateFilter(None), F.chat.type == "private", F.from_user.id.in_(ctx.ADMIN_IDS), F.voice | F.audio)
    async def handle_admin_bot_voice(message: types.Message):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_dm_ai", True):
            return
        m = message.voice or message.audio
        if not m or (m.file_size or 0) > 6 * 1024 * 1024:
            return await message.reply("⚠️ অডিও ৬ MB-র বেশি!")
        wm = await message.reply("🎧 শুনছি...")
        try:
            f = await ctx.bot.get_file(m.file_id)
            bio = io.BytesIO()
            await ctx.bot.download_file(f.file_path, bio)
            cfg = await ctx.get_settings()
            spoken = await _transcribe_audio_with_ai(bio.getvalue(), "audio/ogg", cfg)
            if not spoken:
                return await wm.edit_text("⚠️ কথা স্পষ্ট বুঝতে পারিনি, আবার বলো!")
            rep, conf = await asyncio.wait_for(_run_jarvis_turn(message.from_user.id, spoken, cfg), timeout=45.0)
            mp3 = await _text_to_female_voice_mp3(rep.split("\n\n✅ [সিস্টেম প্রমাণ:")[0], str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
            try:
                await wm.delete()
            except Exception:
                pass
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=conf[1], callback_data=f"abm_conf:yes:{conf[0]}"),
                InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{conf[0]}")
            ]]) if conf else None
            cap = f"🗣️ <i>{html.escape(spoken[:120])}</i>\n\n💖 {html.escape(rep)}"
            if mp3:
                await message.reply_voice(BufferedInputFile(mp3, filename="reply.mp3"), caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else:
                await message.reply(cap[:4000], parse_mode="HTML", reply_markup=kb)
        except Exception as ex:
            try:
                await wm.edit_text(f"❌ এরর: {html.escape(str(ex)[:150])}")
            except Exception:
                pass

    @ctx.bot_router.message(StateFilter(None), F.chat.type == "private", F.from_user.id.in_(ctx.ADMIN_IDS), F.text, ~F.text.startswith("/"))
    async def handle_admin_bot_text(message: types.Message):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        txt = (message.text or "").strip()
        if not en or not pc.get("enable_dm_ai", True) or not txt:
            return
        wm = await message.reply("💭 ভাবছি...")
        try:
            rep, conf = await asyncio.wait_for(_run_jarvis_turn(message.from_user.id, txt, await ctx.get_settings()), timeout=45.0)
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=conf[1], callback_data=f"abm_conf:yes:{conf[0]}"),
                InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{conf[0]}")
            ]]) if conf else None
            await wm.edit_text(f"💖 {html.escape(rep[:3900])}", parse_mode="HTML", reply_markup=kb)
        except Exception as ex:
            try:
                await wm.edit_text(f"❌ এরর হয়েছে: {html.escape(str(ex)[:150])}")
            except Exception:
                pass

    async def smart_cleanup_spam(message: types.Message):
        if message.from_user and message.from_user.id in ctx.ADMIN_IDS:
            return
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_dm_ai", True):
            return await orig_cleanup_spam(message)

        if pc.get("dm_delete_user_msg", False):
            try:
                await message.delete()
            except Exception:
                pass

        if message.chat.type != "private":
            return

        uid = message.from_user.id
        cd_map, now_ts = main_ns.get("BOT_NOTICE_COOLDOWN", {}), time.time()
        if (now_ts - cd_map.get(uid, 0)) < 2.5:
            return
        cd_map[uid] = now_ts

        raw_q = re.sub(r"\s+", " ", (message.text or "")).strip()
        if len(raw_q) < 1:
            return

        try:
            await ctx.bot.send_chat_action(message.chat.id, "typing")
        except Exception:
            pass

        cfg = await main_ns["get_cached_settings"]()
        bot_u = await _get_bot_username()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        bot_style = (cfg.get("ai_bot_style") or "মিষ্টি, মজার ও রোমান্টিক").strip()
        extra_rules = str(pc.get("extra_ai_rules") or "").strip()

        exact_cards, sugg_cards, is_missing, backup_titles, cat_sum = await _smart_find_movies_and_suggestions(
            raw_q, cfg, bot_u, allow_18=False
        )
        extra_hint = ""
        if not exact_cards and not cat_sum:
            extra_hint = await _extract_title_hint_with_ai(raw_q, cfg)
            if extra_hint:
                exact_cards, sugg_cards, is_missing, backup_titles, cat_sum = await _smart_find_movies_and_suggestions(
                    raw_q, cfg, bot_u, extra_hint=extra_hint, allow_18=False
                )

        uname = (message.from_user.first_name or "বন্ধু").strip()
        u_hist = _USER_DM_MEMORY[uid]
        u_hist.append({"role": "user", "content": f"[{uname}]: {raw_q}"})

        exact_str = ", ".join(f"#{c['serial']} {c['title']}" for c in exact_cards) if exact_cards else "None"
        sugg_str = ", ".join(f"#{c['serial']} {c['title']}" for c in sugg_cards) if sugg_cards else "None"
        backup_str = ", ".join(backup_titles) if backup_titles else "None"

        dm_sys_p = (
            f"You are '{bot_name}', talking privately with '{uname}' in Telegram inbox. Style: {bot_style}. {extra_rules}\n"
            f"AUTO-TONE: Adapt automatically to '{uname}'s tone (romantic/flirty/bold -> warm, sweet & romantic; playful -> fun; movie search -> smart & helpful). No mode menu.\n"
            f"STRICT DATABASE RULES:\n"
            f"1) Exact DB Match: [{exact_str}]. Suggestions: [{sugg_str}]. Backup Index: [{backup_str}]. Catalog: [{cat_sum or 'Available'}].\n"
            f"2) NEVER output ANY third-party website name or URL!\n"
            f"3) Keep reply concise, warm, natural Bangladeshi Bengali (1-3 lines).\n"
            f"4) If Exact DB Match != None: tell them to tap the watch button below.\n"
            f"5) If Exact DB Match == None and they asked for a movie/series: clearly tell them it's not in our database yet (mention Backup Index if not None) and tell them to tap the Request button below (also mention Suggestions if Suggestions != None)."
        )

        btns = []
        shown_cards = exact_cards if exact_cards else sugg_cards
        for c in shown_cards[:3]:
            st = f"#{c['serial']:02d} " if c.get("serial") else ""
            if ctx.mini_app_url:
                btns.append([InlineKeyboardButton(text=f"🎬 দেখুন: {st}{c['title'][:24]}", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={c['id']}"))])
            elif c.get("tg_url"):
                btns.append([InlineKeyboardButton(text=f"🎬 দেখুন: {st}{c['title'][:24]}", url=c["tg_url"])])

        if not exact_cards and (is_missing or any(h in raw_q.lower() for h in ("মুভি", "সিরিজ", "movie", "series", "চাই", "দাও", "আছে", "নাকি", "link", "chai", "লাগবে"))):
            cq = _derive_req_title(raw_q, extra_hint, backup_titles)
            if len(cq) >= 2:
                if len(_DM_REQ_TOKENS) > 500:
                    _DM_REQ_TOKENS.clear()
                rtok = secrets.token_hex(5)
                _DM_REQ_TOKENS[rtok] = cq[:100]
                btns.append([InlineKeyboardButton(text=f"📩 \"{cq[:24]}\" Request করুন", callback_data=f"abm_dmreq:{rtok}")])

        kb = InlineKeyboardMarkup(inline_keyboard=btns) if btns else None

        gem_keys, pref_mdl = _get_gemini_keys_from_cfg(cfg)
        sent_msg = None
        last_edit_ts = 0.0
        last_rendered = ""
        ai_txt = ""

        if gem_keys:
            async for partial, is_done, _ in _stream_gemini_direct(gem_keys, pref_mdl, dm_sys_p, list(u_hist), max_tokens=450, temperature=0.88):
                if partial:
                    clean_p = _strip_unauthorized_urls(partial, bot_u, ctx.mini_app_url or "")
                    ai_txt = clean_p
                    safe_h = html.escape(clean_p)[:3900]
                    now_t = time.time()
                    if sent_msg is None and (len(clean_p) >= 20 or is_done):
                        try:
                            sent_msg = await ctx.bot.send_message(message.chat.id, safe_h, parse_mode="HTML", disable_web_page_preview=True, reply_markup=kb if is_done else None)
                            last_edit_ts = now_t
                            last_rendered = safe_h
                        except Exception:
                            pass
                    elif sent_msg is not None and (is_done or (safe_h != last_rendered and (now_t - last_edit_ts) >= 0.9)):
                        try:
                            await sent_msg.edit_text(safe_h, parse_mode="HTML", disable_web_page_preview=True, reply_markup=kb if is_done else None)
                            last_edit_ts = now_t
                            last_rendered = safe_h
                        except Exception:
                            pass

        if not ai_txt:
            keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
            if keys and callable(main_ns.get("call_groq_chat")):
                txt, _, _ = await main_ns["call_groq_chat"](keys, dm_sys_p, list(u_hist), max_tokens=450, temperature=0.88)
                ai_txt = _strip_unauthorized_urls(txt or "", bot_u, ctx.mini_app_url or "")

        if ai_txt:
            u_hist.append({"role": "assistant", "content": ai_txt})
            if sent_msg is None:
                sent_msg = await ctx.bot.send_message(message.chat.id, html.escape(ai_txt[:3900]), parse_mode="HTML", disable_web_page_preview=True, reply_markup=kb)
        elif kb:
            sent_msg = await ctx.bot.send_message(message.chat.id, "🎬 নিচের অপশন থেকে বেছে নিন:", parse_mode="HTML", reply_markup=kb)
        else:
            if u_hist and u_hist[-1]["role"] == "user":
                u_hist.pop()

        del_sec = max(0, int(pc.get("dm_auto_delete_sec") or 0))
        del_fn = main_ns.get("_delete_after_delay")
        if del_sec > 0 and sent_msg and callable(del_fn):
            asyncio.create_task(del_fn(message.chat.id, sent_msg.message_id, del_sec))

    fb_router = main_ns.get("fallback_router")
    if fb_router and hasattr(fb_router, "message") and fb_router.message.handlers:
        fb_router.message.handlers[0].callback = smart_cleanup_spam

    setup._smart_get_chat = smart_get_cached_chat_messages
    setup._build_morning_report = _build_morning_report
    setup._silent_col = silent_col
    setup._run_jarvis = _run_jarvis_turn
    setup._save_req_all_admins = _save_request_and_alert_all_admins


async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    is_adm = user_doc.get("user_id") in getattr(get_client_widget, "_admin_ids", [])
    en_voice = bool(p_cfg.get("enable_live_voice", True)) and is_adm
    en_cards = bool(p_cfg.get("enable_chat_cards", True))
    en_promo = bool(p_cfg.get("enable_promo_system", True))
    ai_name = str(cfg.get("ai_bot_name") or "তানহা")
    header_html = (
        '<button id="abmLiveVoiceHeaderBtn" '
        'class="px-2.5 py-1 rounded-full bg-gradient-to-r from-pink-500/25 to-purple-500/25 '
        'border border-pink-400/50 text-[11px] font-extrabold text-pink-200 active:scale-95 transition">'
        '🎙️ Live</button>'
    ) if en_voice else ""

    js_tpl = r"""
    (function(){
      const EN_CARDS = __EN_CARDS__;
      const EN_VOICE = __EN_VOICE__;
      const EN_PROMO = __EN_PROMO__;
      const AI_NAME = __AI_NAME__;

      if (EN_PROMO) {
        const profSlot = document.getElementById("plugin-slot-profile_tools");
        if (profSlot && !document.getElementById("abmProfilePromoBox")) {
          const box = document.createElement("div");
          box.id = "abmProfilePromoBox";
          box.className = "p-3.5 rounded-2xl bg-amber-500/10 border border-amber-400/35 space-y-2";
          box.innerHTML =
            '<div class="text-xs font-extrabold text-amber-200">🎁 প্রোমো কোড ব্যবহার করুন</div>' +
            '<div class="flex gap-2">' +
            '<input id="abmPromoInp" type="text" placeholder="কোড লিখুন..." class="flex-1 min-w-0 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white uppercase font-bold focus:outline-none" />' +
            '<button id="abmPromoGo" class="px-3.5 py-2 rounded-xl bg-gradient-to-r from-amber-400 to-orange-500 text-black text-xs font-extrabold shrink-0">রিডিম</button>' +
            '</div>';
          profSlot.prepend(box);
          profSlot.classList.remove("hidden");
          box.querySelector("#abmPromoGo").onclick = async () => {
            const btn = box.querySelector("#abmPromoGo");
            const code = box.querySelector("#abmPromoInp").value.trim();
            if (!code) return VVPlugin.showToast("কোড লিখুন!", "error");
            btn.disabled = true;
            try {
              const res = await VVPlugin.api("/api/p/ai_bot_master/redeem-promo", "POST", {
                initData: window.Telegram.WebApp.initData,
                code
              });
              VVPlugin.showToast(res.msg, "success");
              box.querySelector("#abmPromoInp").value = "";
              if (res.coins !== undefined) VVPlugin.setCoins(res.coins);
              const u = VVPlugin.getUser();
              if (u && res.is_vip) {
                u.is_vip = true;
                const vb = document.getElementById("vipBadge");
                if (vb) vb.classList.remove("hidden");
                const pv = document.getElementById("profVip");
                if (pv) {
                  pv.innerText = "👑 Active VIP Member";
                  pv.className = "inline-block mt-0.5 px-2.5 py-0.5 rounded-full bg-amber-400/20 border border-amber-400/40 text-[11px] font-bold text-amber-300";
                }
              }
            } catch (e) {
              VVPlugin.showToast(e.message, "error");
            }
            btn.disabled = false;
          };
        }
      }

      if (EN_CARDS && typeof window.fetchChatMessages === "function" && !window.__abmChatUpgraded) {
        window.__abmChatUpgraded = true;
        let abmMsgs = [];
        let abmRenderedIds = new Set();
        let abmReadingOld = false;
        let abmUnreadBtn = null;
        let abmDraftPoll = null;
        let lastSentAt = 0;
        let seenAiIds = new Set();

        const openVid = (id) => {
          if (typeof closeAllModals === "function") closeAllModals();
          VVPlugin.openVideo(id);
        };

        function formatMsgText(raw) {
          let s = VVPlugin.esc(raw || "");
          s = s.replace(/(^|\s)(https?:\/\/[^\s<]+)/g, function(_, pre, url) {
            const vm = url.match(/(?:[?&]vid=|start=vid_)([a-f0-9]{24})/i);
            if (vm) {
              return pre + '<button onclick="if(typeof closeAllModals===\'function\')closeAllModals();VVPlugin.openVideo(\'' + vm[1] + '\')" class="inline-flex items-center gap-1 my-0.5 px-2 py-0.5 rounded-lg bg-cyan-400/20 border border-cyan-400/40 text-cyan-200 text-[11px] font-bold">▶ দেখুন</button>';
            }
            return pre + '<a href="' + url + '" target="_blank" class="text-cyan-300 underline break-all">' + url + '</a>';
          });
          s = s.replace(/\*\*([^\*\n]+)\*\*/g, '<b class="text-white font-bold">$1</b>');
          return s.replace(/\n/g, "<br>");
        }

        function ensureUnreadPill(box) {
          if (abmUnreadBtn && document.body.contains(abmUnreadBtn)) return abmUnreadBtn;
          const btn = document.createElement("button");
          btn.id = "abmChatNewMsgPill";
          btn.className = "hidden fixed bottom-20 right-4 z-[60] px-3 py-1.5 rounded-full bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[11px] font-extrabold shadow-xl active:scale-95 transition";
          btn.innerText = "⬇️ নতুন মেসেজ";
          btn.onclick = () => {
            abmReadingOld = false;
            box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
            btn.classList.add("hidden");
          };
          const modal = document.getElementById("chatModal");
          if (modal) modal.appendChild(btn);
          abmUnreadBtn = btn;
          return btn;
        }

        function attachScrollGuard(box) {
          if (!box || box.__abmGuarded) return;
          box.__abmGuarded = true;
          box.addEventListener("scroll", () => {
            abmReadingOld = (box.scrollHeight - box.scrollTop - box.clientHeight) > 90;
            if (!abmReadingOld && abmUnreadBtn) abmUnreadBtn.classList.add("hidden");
          }, { passive: true });
        }

        function buildCardsWrap(m) {
          if (!Array.isArray(m.cards) || !m.cards.length) return null;
          const bu = (VVPlugin.getConfig() || {}).bot_username || "";
          const wrap = document.createElement("div");
          wrap.className = "abm-chat-cards space-y-1.5 pt-2";
          m.cards.forEach(c => {
            if (c.kind === "movie") {
              const st = c.serial ? "#" + String(c.serial).padStart(2, "0") + " " : "";
              const lk = c.tg_url || (bu ? "https://t.me/" + bu + "?start=vid_" + c.id : "");
              const dv = document.createElement("div");
              dv.className = "rounded-xl bg-black/60 border border-cyan-400/50 overflow-hidden shadow-lg";
              const b = document.createElement("button");
              b.className = "w-full p-2 flex items-center gap-2.5 text-left active:scale-[0.98] transition";
              b.innerHTML =
                '<img src="' + VVPlugin.esc(c.thumbnail || "") + '" class="w-14 h-9 rounded-lg object-cover bg-white/10 shrink-0" />' +
                '<div class="min-w-0 flex-1">' +
                '<div class="text-[11px] font-extrabold text-white truncate">' + st + VVPlugin.esc(c.title) + '</div>' +
                '<div class="text-[10px] text-cyan-300 underline font-bold mt-0.5">🔗 এখানে ক্লিক করে পোস্টে যান (' + c.parts_count + ' ফাইল) →</div>' +
                '</div>' +
                '<span class="px-2.5 py-1.5 rounded-lg bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[10px] font-extrabold shrink-0">▶ দেখুন</span>';
              b.onclick = () => openVid(c.id);
              dv.appendChild(b);
              if (lk) {
                const lr = document.createElement("div");
                lr.className = "px-2.5 py-1.5 bg-white/5 border-t border-white/10 flex items-center justify-between gap-2 text-[10px]";
                lr.innerHTML =
                  '<span class="text-cyan-300 truncate underline cursor-pointer">' + VVPlugin.esc(lk) + '</span>' +
                  '<button type="button" class="text-gray-200 font-bold shrink-0 px-1.5 py-0.5 rounded bg-white/10">📋 Copy</button>';
                lr.querySelector("span").onclick = () => openVid(c.id);
                lr.querySelector("button").onclick = (ev) => {
                  ev.stopPropagation();
                  navigator.clipboard.writeText(lk);
                  VVPlugin.showToast("লিংক কপি হয়েছে!", "success");
                };
                dv.appendChild(lr);
              }
              wrap.appendChild(dv);
            } else if (c.kind === "request") {
              const rb = document.createElement("button");
              rb.className = "w-full py-2 px-3 rounded-xl bg-gradient-to-r from-purple-500/35 to-pink-500/35 border border-purple-400/50 text-[11px] font-extrabold text-purple-100 active:scale-[0.98] transition";
              rb.innerText = '📩 "' + c.query + '" এডমিনের কাছে Request করুন';
              rb.onclick = async () => {
                rb.disabled = true;
                try {
                  const res = await VVPlugin.api("/api/p/ai_bot_master/quick-request", "POST", {
                    initData: window.Telegram.WebApp.initData,
                    title: c.query
                  });
                  const cnt = Number(res.sent_admins || 0);
                  rb.innerText = cnt > 0
                    ? "✅ " + cnt + " জন এডমিনের কাছে রিকোয়েস্ট গেছে!"
                    : "✅ রিকোয়েস্ট লিস্টে সেভ হয়েছে!";
                  VVPlugin.showToast(
                    cnt > 0 ? (cnt + " জন এডমিনের কাছে রিকোয়েস্ট পাঠানো হয়েছে!") : "রিকোয়েস্ট পাঠানো হয়েছে!",
                    "success"
                  );
                } catch (e) {
                  VVPlugin.showToast(e.message, "error");
                  rb.disabled = false;
                }
              };
              wrap.appendChild(rb);
            }
          });
          return wrap;
        }

        function buildMsgEl(m, idx) {
          const USER = VVPlugin.getUser() || {};
          const CONFIG = VVPlugin.getConfig() || {};
          const t = new Date(m.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
          const isMe = m.user_id === USER.id;
          const isAdm = m.role === "admin";
          const isAi = m.role === "ai";
          const isVip = m.role === "vip";

          const badge = isAdm
            ? '<span class="px-1.5 py-0.5 rounded bg-cyan-400 text-black text-[9px] font-bold">👑 ADMIN</span>'
            : (isAi
              ? '<span class="px-1.5 py-0.5 rounded bg-pink-400/90 text-black text-[9px] font-bold">💖</span>'
              : (isVip ? '<span class="px-1.5 py-0.5 rounded bg-amber-400 text-black text-[9px] font-bold">👑 VIP</span>' : ""));

          const cardCls = isAdm
            ? "bg-gradient-to-r from-cyan-500/20 to-purple-500/20 border-cyan-400/40"
            : (isAi
              ? "bg-gradient-to-r from-pink-500/15 to-purple-500/15 border-pink-400/35"
              : (isMe ? "bg-white/10 border-white/15" : "bg-white/5 border-white/10"));

          const aiAv = m.avatar || CONFIG.ai_bot_avatar || "";
          const avHtml = isAi
            ? (aiAv
              ? '<img src="' + VVPlugin.esc(aiAv) + '" class="w-9 h-9 rounded-full object-cover border border-pink-400/60 shrink-0 shadow"/>'
              : '<div class="w-9 h-9 rounded-full bg-gradient-to-tr from-pink-500 to-purple-500 flex items-center justify-center text-sm shrink-0 shadow">👩</div>')
            : "";

          const rq = m.reply_to_name
            ? '<div class="text-[10px] text-gray-300 bg-black/30 border-l-2 ' + (isAi ? "border-pink-400" : "border-cyan-400") + ' px-2 py-1 rounded-r-lg mb-1 truncate">↩️ <b>' + VVPlugin.esc(m.reply_to_name) + ':</b> ' + VVPlugin.esc(m.reply_to_text) + '</div>'
            : "";

          const admTools = USER.is_admin
            ? '<div class="flex items-center gap-1"><button onclick="adminDelChatMsg(\'' + m.id + '\')" class="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300">🗑️</button>' +
              (!isAdm && !isAi && m.user_id > 0 ? '<button onclick="adminMuteChatUser(' + m.user_id + ')" class="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">🚫</button>' : "") +
              '</div>'
            : "";

          const el = document.createElement("div");
          el.setAttribute("data-msg-id", String(m.id));
          el.className = "rounded-2xl p-3 border " + cardCls + " flex items-start gap-2.5";
          el.innerHTML =
            avHtml +
            '<div class="flex-1 min-w-0 space-y-1">' +
            '<div class="flex items-center justify-between gap-2">' +
            '<div class="flex items-center gap-1.5 text-xs font-bold ' + (isAdm ? "text-cyan-300" : (isAi ? "text-pink-300" : "text-white")) + ' truncate">' +
            '<span class="truncate">' + VVPlugin.esc(m.name) + '</span>' + badge +
            '</div>' +
            '<div class="flex items-center gap-1.5 shrink-0">' +
            '<span class="text-[10px] text-gray-400">' + t + '</span>' +
            '<button onclick="replyChatByIdx(' + idx + ')" class="text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-cyan-300 font-semibold">↩️</button>' +
            admTools +
            '</div></div>' +
            rq +
            '<div class="text-xs text-gray-100 leading-relaxed break-words select-text">' + formatMsgText(m.text) + '</div>' +
            '</div>';

          const cw = buildCardsWrap(m);
          if (cw) (el.querySelector(".flex-1") || el).appendChild(cw);
          return el;
        }

        function removeDraft() {
          const d = document.getElementById("abmAiDraftBubble");
          if (d) d.remove();
        }

        function upsertDraft(draft) {
          const box = document.getElementById("chatMessagesBox");
          if (!box) return;
          if (!draft || !draft.active || !draft.text) {
            removeDraft();
            return;
          }
          let el = document.getElementById("abmAiDraftBubble");
          if (!el) {
            el = document.createElement("div");
            el.id = "abmAiDraftBubble";
            el.className = "rounded-2xl p-3 border bg-gradient-to-r from-pink-500/15 to-purple-500/15 border-pink-400/40 flex items-start gap-2.5";
            const avH = draft.avatar
              ? '<img src="' + VVPlugin.esc(draft.avatar) + '" class="w-9 h-9 rounded-full object-cover border border-pink-400/60 shrink-0 shadow"/>'
              : '<div class="w-9 h-9 rounded-full bg-gradient-to-tr from-pink-500 to-purple-500 flex items-center justify-center text-sm shrink-0 shadow">👩</div>';
            el.innerHTML =
              avH +
              '<div class="flex-1 min-w-0 space-y-1">' +
              '<div class="flex items-center gap-1.5 text-xs font-bold text-pink-300">' +
              '<span>' + VVPlugin.esc(draft.name || AI_NAME) + '</span>' +
              '<span class="px-1.5 py-0.5 rounded bg-pink-400/90 text-black text-[9px] font-bold">💖 Live</span>' +
              '</div>' +
              '<div id="abmAiDraftTxt" class="text-xs text-gray-100 leading-relaxed break-words"></div>' +
              '</div>';
            box.appendChild(el);
          } else if (box.lastElementChild !== el) {
            box.appendChild(el);
          }
          const tEl = document.getElementById("abmAiDraftTxt");
          if (tEl) {
            tEl.innerHTML = formatMsgText(draft.text) + '<span class="inline-block w-1.5 h-3.5 ml-1 bg-pink-400 animate-pulse align-middle"></span>';
          }
          if (!abmReadingOld) box.scrollTop = box.scrollHeight;
        }

        window.replyChatByIdx = function(idx) {
          const m = abmMsgs[idx];
          if (!m) return;
          const rn = document.getElementById("chatReplyName");
          const rt = document.getElementById("chatReplyText");
          const rb = document.getElementById("chatReplyBar");
          if (rn) rn.innerText = m.name || "User";
          if (rt) rt.innerText = (m.text || "").slice(0, 70);
          if (rb) rb.classList.remove("hidden");
          window.__abmReply = { name: m.name || "User", text: (m.text || "").slice(0, 70) };
          const inp = document.getElementById("chatTextInput");
          if (inp) inp.focus();
        };

        const origClrRep = window.clearChatReply;
        window.clearChatReply = function() {
          window.__abmReply = { name: "", text: "" };
          if (typeof origClrRep === "function") origClrRep();
        };

        window.fetchChatMessages = async function(forceScroll=false) {
          try {
            const USER = VVPlugin.getUser() || {};
            const data = await VVPlugin.api("/api/chat/messages");
            const msgs = data.messages || [];
            abmMsgs = msgs;
            const box = document.getElementById("chatMessagesBox");
            if (!box) return;
            attachScrollGuard(box);
            const pill = ensureUnreadPill(box);

            const closed = !data.enabled && !USER.is_admin;
            const cb = document.getElementById("chatClosedBanner");
            const ciw = document.getElementById("chatInputWrap");
            if (cb) cb.classList.toggle("hidden", !closed);
            if (ciw) ciw.classList.toggle("hidden", closed);

            if (!msgs.length) {
              abmRenderedIds.clear();
              box.innerHTML = '<p class="text-xs text-gray-400 text-center py-10">এখনো কোনো মেসেজ নেই। প্রথম মেসেজটি আপনিই লিখুন!</p>';
              return;
            }

            const nearBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 90;
            const emptyP = box.querySelector("p.text-center");
            if (emptyP) emptyP.remove();

            const newIdSet = new Set(msgs.map(x => String(x.id)));
            let needsRebuild = false;
            for (const oid of abmRenderedIds) {
              if (!newIdSet.has(oid)) {
                needsRebuild = true;
                break;
              }
            }

            if (needsRebuild) {
              const savedTop = box.scrollTop;
              abmRenderedIds.clear();
              const dNode = document.getElementById("abmAiDraftBubble");
              box.innerHTML = "";
              msgs.forEach((m, idx) => {
                abmRenderedIds.add(String(m.id));
                if (m.role === "ai") seenAiIds.add(m.id);
                box.appendChild(buildMsgEl(m, idx));
              });
              if (dNode) box.appendChild(dNode);
              if (forceScroll || (!abmReadingOld && nearBottom)) box.scrollTop = box.scrollHeight;
              else box.scrollTop = savedTop;
              return;
            }

            let added = false;
            const dNode = document.getElementById("abmAiDraftBubble");
            msgs.forEach((m, idx) => {
              const id = String(m.id);
              if (m.role === "ai") seenAiIds.add(m.id);
              if (!abmRenderedIds.has(id)) {
                abmRenderedIds.add(id);
                const el = buildMsgEl(m, idx);
                if (dNode && dNode.parentNode === box) box.insertBefore(el, dNode);
                else box.appendChild(el);
                added = true;
              }
            });

            if (added) {
              if (forceScroll || (!abmReadingOld && nearBottom)) {
                abmReadingOld = false;
                box.scrollTop = box.scrollHeight;
                pill.classList.add("hidden");
              } else if (abmReadingOld) {
                pill.classList.remove("hidden");
              }
            } else if (forceScroll) {
              abmReadingOld = false;
              box.scrollTop = box.scrollHeight;
              pill.classList.add("hidden");
            }
          } catch (e) {
            console.error(e);
          }
        };

        function watchDraft() {
          clearInterval(abmDraftPoll);
          let tries = 0;
          let saw = false;
          abmDraftPoll = setInterval(async () => {
            tries++;
            const cm = document.getElementById("chatModal");
            if (!cm || cm.classList.contains("hidden") || tries > 45) {
              clearInterval(abmDraftPoll);
              removeDraft();
              return;
            }
            try {
              const d = await VVPlugin.api("/api/p/ai_bot_master/live-draft");
              if (d && d.active) {
                saw = true;
                upsertDraft(d);
              } else if (saw) {
                clearInterval(abmDraftPoll);
                removeDraft();
                await window.fetchChatMessages(false);
              }
            } catch {}
          }, 260);
        }

        const origOpen = window.openChatModal;
        window.openChatModal = async function() {
          abmReadingOld = false;
          abmRenderedIds.clear();
          const box = document.getElementById("chatMessagesBox");
          if (box) box.innerHTML = '<p class="text-xs text-gray-400 text-center py-8">চ্যাট লোড হচ্ছে...</p>';
          const hb = document.getElementById("headerChatBtn");
          if (hb) hb.innerText = "💬 Chat";
          if (typeof origOpen === "function") await origOpen.apply(this, arguments);
        };

        window.sendChatMessage = async function() {
          const inp = document.getElementById("chatTextInput");
          const btn = document.getElementById("chatSendBtn");
          const errEl = document.getElementById("chatErrMsg");
          const text = (inp ? inp.value : "").trim();
          if (!text) return;
          if (errEl) errEl.classList.add("hidden");
          if (btn) btn.disabled = true;
          const rep = window.__abmReply || { name: "", text: "" };
          try {
            await VVPlugin.api("/api/chat/send", "POST", {
              initData: window.Telegram.WebApp.initData,
              text,
              reply_to_name: rep.name,
              reply_to_text: rep.text
            });
            lastSentAt = Date.now();
            if (inp) inp.value = "";
            window.clearChatReply();
            if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
              window.Telegram.WebApp.HapticFeedback.impactOccurred("light");
            }
            await window.fetchChatMessages(true);
            watchDraft();
          } catch (e) {
            if (errEl) {
              errEl.innerText = e.message;
              errEl.classList.remove("hidden");
            }
            if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
              window.Telegram.WebApp.HapticFeedback.notificationOccurred("error");
            }
          }
          if (btn) btn.disabled = false;
        };

        setInterval(async () => {
          if (!lastSentAt || (Date.now() - lastSentAt) > 90000) return;
          const m = document.getElementById("chatModal");
          if (m && !m.classList.contains("hidden")) return;
          try {
            const un = (VVPlugin.getUser() || {}).name || "";
            const d = await VVPlugin.api("/api/chat/messages");
            const fa = (d.messages || []).find(x => x.role === "ai" && x.id && !seenAiIds.has(x.id) && (!un || (x.text || "").includes(un)));
            if (fa) {
              seenAiIds.add(fa.id);
              lastSentAt = 0;
              VVPlugin.showToast("💬 " + AI_NAME + " চ্যাটে উত্তর দিয়েছে!", "success");
              const hb = document.getElementById("headerChatBtn");
              if (hb) hb.innerHTML = '💬 Chat <span class="inline-block w-2 h-2 rounded-full bg-rose-500 animate-ping ml-0.5"></span>';
            }
          } catch {}
        }, 6000);
      }

      if (EN_VOICE) {
        const hBtn = document.getElementById("abmLiveVoiceHeaderBtn");
        let liveWs = null, liveActive = false, inCtx = null, outCtx = null, micStream = null, micProc = null;
        let nextPlayTime = 0, activeOutSources = [], liveMuted = false;

        let holdMode = false, rec = null, chunks = [], audEl = null, spoken = false, raf = null, fbCtx = null;

        const setUI = (st, sb, rc) => {
          const a = document.getElementById("abmVoiceState"), b = document.getElementById("abmVoiceSub"), o = document.getElementById("abmVoiceOrb");
          if (a) a.innerText = st;
          if (b) b.innerText = sb || "";
          if (o) o.className = "w-24 h-24 rounded-full flex items-center justify-center text-4xl shadow-2xl transition-all duration-300 " + rc;
        };

        const appendLog = (who, txt, cls) => {
          const lg = document.getElementById("abmVoiceLog");
          if (!lg || !txt) return;
          lg.classList.remove("hidden");
          const row = document.createElement("div");
          row.className = cls || "text-pink-200 mt-1";
          row.innerHTML = "<b>" + VVPlugin.esc(who) + ":</b> " + VVPlugin.esc(txt);
          lg.appendChild(row);
          lg.scrollTop = lg.scrollHeight;
        };

        const showConfirmUI = (cid, label, text) => {
          const cb = document.getElementById("abmConfirmBox");
          if (!cb || !cid) return;
          if (text) appendLog(AI_NAME, text, "text-amber-200 mt-1");
          cb.innerHTML =
            '<div class="grid grid-cols-2 gap-2">' +
            '<button id="abmConfYes" class="py-2 rounded-xl bg-emerald-400 text-black font-extrabold text-xs">' + VVPlugin.esc(label || "✅ কনফার্ম") + '</button>' +
            '<button id="abmConfNo" class="py-2 rounded-xl bg-rose-500/30 border border-rose-400/50 text-rose-200 font-bold text-xs">❌ বাতিল</button>' +
            '</div>';
          cb.classList.remove("hidden");
          const rc = async (yes) => {
            cb.classList.add("hidden");
            const cr = await VVPlugin.api("/api/p/ai_bot_master/confirm", "POST", { initData: window.Telegram.WebApp.initData, cid, yes });
            appendLog(AI_NAME, cr.reply, "text-emerald-300 mt-1");
            if (!liveActive && cr.audio_base64) await playB64(cr.audio_base64);
          };
          document.getElementById("abmConfYes").onclick = () => rc(true);
          document.getElementById("abmConfNo").onclick = () => rc(false);
        };

        function clearOutAudio() {
          activeOutSources.forEach(src => { try { src.stop(); } catch {} });
          activeOutSources = [];
          if (outCtx) nextPlayTime = outCtx.currentTime;
        }

        function playPcm24kBase64(b64) {
          if (!outCtx) return;
          if (outCtx.state === "suspended") outCtx.resume().catch(() => {});
          const bin = atob(b64);
          const len = bin.length;
          const bytes = new Uint8Array(len);
          for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
          const view = new DataView(bytes.buffer);
          const numSamples = Math.floor(len / 2);
          if (!numSamples) return;
          const floatBuf = new Float32Array(numSamples);
          for (let i = 0; i < numSamples; i++) {
            floatBuf[i] = view.getInt16(i * 2, true) / 32768.0;
          }
          const audioBuf = outCtx.createBuffer(1, numSamples, 24000);
          audioBuf.copyToChannel(floatBuf, 0);
          const src = outCtx.createBufferSource();
          src.buffer = audioBuf;
          src.connect(outCtx.destination);
          const startAt = Math.max(outCtx.currentTime + 0.02, nextPlayTime);
          src.start(startAt);
          nextPlayTime = startAt + audioBuf.duration;
          activeOutSources.push(src);
          src.onended = () => {
            activeOutSources = activeOutSources.filter(s => s !== src);
            if (activeOutSources.length === 0 && liveActive) {
              setUI("🟢 লাইভ কল চলছে...", "কথা বলো (যেকোনো সময় থামাতে পারো)", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
            }
          };
          setUI("🔊 " + AI_NAME + " বলছে...", "সরাসরি মানুষের কণ্ঠে উত্তর দিচ্ছে", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
        }

        function downsampleTo16kPcmB64(float32Arr, inRate) {
          const outRate = 16000;
          let resampled;
          if (inRate === outRate) {
            resampled = float32Arr;
          } else {
            const ratio = inRate / outRate;
            const newLen = Math.round(float32Arr.length / ratio);
            resampled = new Float32Array(newLen);
            for (let i = 0; i < newLen; i++) {
              const pos = i * ratio;
              const idx = Math.floor(pos);
              const frac = pos - idx;
              const s0 = float32Arr[idx] || 0;
              const s1 = float32Arr[Math.min(idx + 1, float32Arr.length - 1)] || 0;
              resampled[i] = s0 + frac * (s1 - s0);
            }
          }
          const pcm = new Int16Array(resampled.length);
          for (let i = 0; i < resampled.length; i++) {
            const clamped = Math.max(-1, Math.min(1, resampled[i]));
            pcm[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7FFF;
          }
          const u8 = new Uint8Array(pcm.buffer);
          let bin = "";
          for (let i = 0; i < u8.length; i += 8192) {
            bin += String.fromCharCode.apply(null, u8.subarray(i, i + 8192));
          }
          return btoa(bin);
        }

        const stopAllCalls = (closeMod) => {
          liveActive = false;
          holdMode = false;
          cancelAnimationFrame(raf);
          clearOutAudio();
          try { if (liveWs && liveWs.readyState <= 1) { liveWs.send(JSON.stringify({ type: "stop" })); liveWs.close(); } } catch {}
          try { if (micProc) { micProc.disconnect(); micProc = null; } } catch {}
          try { if (rec && rec.state !== "inactive") rec.stop(); } catch {}
          try { if (micStream) { micStream.getTracks().forEach(t => t.stop()); micStream = null; } } catch {}
          try { if (inCtx) { inCtx.close(); inCtx = null; } } catch {}
          try { if (outCtx) { outCtx.close(); outCtx = null; } } catch {}
          try { if (fbCtx) { fbCtx.close(); fbCtx = null; } } catch {}
          try { if (audEl) { audEl.pause(); audEl = null; } } catch {}
          liveWs = null; rec = null;
          const scb = document.getElementById("abmStartCallBtn");
          const htb = document.getElementById("abmHoldTalkBtn");
          const stp = document.getElementById("abmStopCallBtn");
          const fsb = document.getElementById("abmForceSendBtn");
          if (scb) scb.classList.remove("hidden");
          if (htb) htb.classList.remove("hidden");
          if (stp) stp.classList.add("hidden");
          if (fsb) fsb.classList.add("hidden");
          if (closeMod) VVPlugin.closeModal();
        };

        async function startGeminiLiveCall() {
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            VVPlugin.showToast("মাইক সাপোর্ট নেই!", "error");
            return;
          }
          setUI("🟡 কানেক্ট হচ্ছে...", "Gemini Live মানুষের কণ্ঠ প্রস্তুত হচ্ছে", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {
            micStream = await navigator.mediaDevices.getUserMedia({
              audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
            });
            const AC = window.AudioContext || window.webkitAudioContext;
            inCtx = new AC({ sampleRate: 16000 });
            outCtx = new AC({ sampleRate: 24000 });
            if (inCtx.state === "suspended") await inCtx.resume();
            if (outCtx.state === "suspended") await outCtx.resume();
            nextPlayTime = outCtx.currentTime;

            const proto = location.protocol === "https:" ? "wss:" : "ws:";
            const wsUrl = proto + "//" + location.host + "/api/p/ai_bot_master/live-ws";
            liveWs = new WebSocket(wsUrl);

            liveWs.onopen = () => {
              liveWs.send(JSON.stringify({ type: "auth", initData: window.Telegram.WebApp.initData }));
            };

            liveWs.onmessage = (ev) => {
              try {
                const pkt = JSON.parse(ev.data);
                if (pkt.type === "ready") {
                  liveActive = true;
                  document.getElementById("abmStartCallBtn")?.classList.add("hidden");
                  document.getElementById("abmHoldTalkBtn")?.classList.add("hidden");
                  document.getElementById("abmStopCallBtn")?.classList.remove("hidden");
                  setUI("🟢 লাইভ কল চলছে!", "সরাসরি কথা বলো — একদম মানুষের মতো শুনছে", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
                  const src = inCtx.createMediaStreamSource(micStream);
                  micProc = inCtx.createScriptProcessor(2048, 1, 1);
                  micProc.onaudioprocess = (e) => {
                    if (!liveActive || liveMuted || !liveWs || liveWs.readyState !== 1) return;
                    const ch0 = e.inputBuffer.getChannelData(0);
                    const b64 = downsampleTo16kPcmB64(ch0, inCtx.sampleRate);
                    liveWs.send(JSON.stringify({ type: "audio", data: b64 }));
                  };
                  src.connect(micProc);
                  micProc.connect(inCtx.destination);
                } else if (pkt.type === "audio" && pkt.data) {
                  playPcm24kBase64(pkt.data);
                } else if (pkt.type === "interrupted") {
                  clearOutAudio();
                  setUI("🟢 শুনছি...", "বলো...", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
                } else if (pkt.type === "text" && pkt.text) {
                  appendLog(pkt.who || AI_NAME, pkt.text, pkt.who === "আপনি" ? "text-cyan-300 mt-1" : "text-pink-200 mt-1");
                } else if (pkt.type === "confirm" && pkt.cid) {
                  showConfirmUI(pkt.cid, pkt.label, pkt.text);
                } else if (pkt.type === "fallback" || pkt.type === "error") {
                  VVPlugin.showToast(pkt.msg || "ব্যাকআপ মোডে চালু হয়েছে", "info");
                  stopAllCalls(false);
                  setUI("💖 ব্যাকআপ মোড প্রস্তুত", "🎙️ ধরে কথা বলুন বা নিচে লিখুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
                }
              } catch {}
            };

            liveWs.onerror = () => {
              if (liveActive) {
                stopAllCalls(false);
                setUI("💖 প্রস্তুত", "আবার কল করুন বা ধরে কথা বলুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
              }
            };
          } catch (e) {
            VVPlugin.showToast(e.message || "মাইক চালু করা যায়নি", "error");
            stopAllCalls(false);
          }
        }

        const playB64 = async (b64) => {
          if (!b64) {
            setUI("💖 প্রস্তুত", "কথা বলো...", "bg-gradient-to-tr from-cyan-500 to-purple-600");
            return;
          }
          setUI("🔊 " + AI_NAME + " বলছে...", "", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
          const a = new Audio("data:audio/mp3;base64," + b64);
          audEl = a;
          a.onended = () => { audEl = null; setUI("💖 প্রস্তুত", "কথা বলো...", "bg-gradient-to-tr from-cyan-500 to-purple-600"); };
          a.onerror = () => { audEl = null; };
          await a.play().catch(() => {});
        };

        const sendVT = async (pl) => {
          if (liveActive && liveWs && liveWs.readyState === 1 && pl.text) {
            appendLog("আপনি", pl.text, "text-cyan-300 mt-1");
            liveWs.send(JSON.stringify({ type: "text", text: pl.text }));
            return;
          }
          setUI("🟡 কাজ করছি...", "অপেক্ষা করো...", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {
            const res = await VVPlugin.api("/api/p/ai_bot_master/live-voice", "POST", { initData: window.Telegram.WebApp.initData, ...pl });
            if (res.empty) {
              if (res.hint) VVPlugin.showToast(res.hint, "info");
              setUI("💖 প্রস্তুত", "স্পষ্ট বলো", "bg-gradient-to-tr from-cyan-500 to-purple-600");
              return;
            }
            appendLog("আপনি", res.transcript, "text-cyan-300 mt-1");
            appendLog(AI_NAME, res.reply, "text-pink-200 mt-1");
            if (res.confirm && res.confirm.cid) {
              showConfirmUI(res.confirm.cid, res.confirm.label, "");
            } else {
              document.getElementById("abmConfirmBox")?.classList.add("hidden");
            }
            await playB64(res.audio_base64);
          } catch (e) {
            VVPlugin.showToast(e.message, "error");
            setUI("💖 প্রস্তুত", "আবার বলো", "bg-gradient-to-tr from-cyan-500 to-purple-600");
          }
        };

        const startHoldCycle = async () => {
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            VVPlugin.showToast("মাইক সাপোর্ট নেই!", "error");
            return;
          }
          if (!micStream) {
            micStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
          }
          chunks = [];
          const mm = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : (MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "");
          rec = mm ? new MediaRecorder(micStream, { mimeType: mm }) : new MediaRecorder(micStream);
          rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
          rec.onstop = () => {
            if (!chunks.length) return;
            const bl = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
            const rd = new FileReader();
            rd.onloadend = () => { holdMode = false; sendVT({ audio_base64: rd.result, mime_type: bl.type || "audio/webm" }); };
            rd.readAsDataURL(bl);
          };
          rec.start(200);
          setUI("🟢 শুনছি...", "বলা শেষে ছেড়ে দাও", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
        };

        if (hBtn) {
          hBtn.onclick = () => {
            VVPlugin.openModal(
              "💖 " + AI_NAME + " (Live Call)",
              '<div class="flex flex-col items-center space-y-2.5 py-1 text-center">' +
              '<div id="abmVoiceOrb" class="w-24 h-24 rounded-full bg-gradient-to-tr from-cyan-500 to-purple-600 flex items-center justify-center text-4xl shadow-2xl transition-all">👩</div>' +
              '<div><div id="abmVoiceState" class="text-sm font-extrabold text-white">💖 প্রস্তুত আছি!</div>' +
              '<div id="abmVoiceSub" class="text-[11px] text-gray-300 mt-0.5">আসল মানুষের কণ্ঠে Live কল বা Jarvis অর্ডার</div></div>' +
              '<div id="abmVoiceLog" class="hidden w-full p-2.5 rounded-2xl bg-black/50 border border-white/10 text-left text-[11px] max-h-36 overflow-y-auto"></div>' +
              '<div id="abmConfirmBox" class="hidden w-full"></div>' +
              '<div class="w-full grid grid-cols-2 gap-2">' +
              '<button id="abmStartCallBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black font-extrabold text-xs shadow-lg">📞 Live Call (Human)</button>' +
              '<button id="abmHoldTalkBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-purple-500 to-pink-500 text-white font-extrabold text-xs shadow-lg select-none">🎙️ ধরে কথা বলুন</button>' +
              '<button id="abmStopCallBtn" class="hidden col-span-2 py-2.5 rounded-xl bg-rose-500 text-white font-extrabold text-xs">🔴 কল কাটুন</button>' +
              '</div>' +
              '<div class="w-full flex gap-1.5 pt-1 border-t border-white/10">' +
              '<input id="abmTextCmdInp" type="text" placeholder="অর্ডার দাও (যেমন: ২০২৪ সালের মিসিং মুভি দেখাও)..." class="flex-1 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none" />' +
              '<button id="abmTextCmdBtn" class="px-3 py-2 rounded-xl bg-pink-500 text-white text-xs font-bold">পাঠান</button>' +
              '</div></div>'
            );
            document.getElementById("abmStartCallBtn").onclick = startGeminiLiveCall;
            document.getElementById("abmStopCallBtn").onclick = () => stopAllCalls(true);

            const hb = document.getElementById("abmHoldTalkBtn");
            const bh = async (ev) => {
              ev.preventDefault();
              if (liveActive) return;
              holdMode = true;
              hb.innerText = "🔴 শুনছি... ছাড়ো";
              await startHoldCycle();
            };
            const eh = (ev) => {
              ev.preventDefault();
              hb.innerText = "🎙️ ধরে কথা বলুন";
              if (holdMode && rec && rec.state === "recording") {
                try { rec.stop(); } catch {}
              }
            };
            hb.addEventListener("touchstart", bh, { passive: false });
            hb.addEventListener("touchend", eh, { passive: false });
            hb.addEventListener("mousedown", bh);
            hb.addEventListener("mouseup", eh);

            const stc = () => {
              const i = document.getElementById("abmTextCmdInp");
              const t = i.value.trim();
              if (!t) return;
              i.value = "";
              sendVT({ text: t });
            };
            document.getElementById("abmTextCmdBtn").onclick = stc;
            document.getElementById("abmTextCmdInp").onkeydown = (e) => { if (e.key === "Enter") stc(); };

            const oc = window.closeAllModals;
            if (typeof oc === "function" && !oc._abmHooked) {
              window.closeAllModals = function() {
                stopAllCalls(false);
                return oc.apply(this, arguments);
              };
              window.closeAllModals._abmHooked = true;
            }
          };
        }
      }
    })();
    """
    return {
        "slot": "header",
        "html": header_html,
        "script": js_tpl.replace("__EN_CARDS__", "true" if en_cards else "false").replace("__EN_VOICE__", "true" if en_voice else "false").replace("__EN_PROMO__", "true" if en_promo else "false").replace("__AI_NAME__", json.dumps(ai_name))
    }


async def on_startup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    get_client_widget._admin_ids = list(ctx.ADMIN_IDS)
    if hasattr(setup, "_smart_get_chat"):
        main_ns["get_cached_chat_messages"] = setup._smart_get_chat
        ctx.clear_chat_cache()
    try:
        await setup._silent_col.create_index("query", unique=True)
        await setup._silent_col.create_index([("count", -1)])
        await ctx.users_col.database["abm_promos"].create_index("code", unique=True)
    except Exception:
        pass

    for r in ctx.app.router.routes:
        r_path = getattr(r, "path", "")
        if r_path == "/api/videos" and hasattr(r, "dependant") and r.dependant.call and not getattr(r.dependant.call, "_abm_wrapped", False):
            orig = r.dependant.call

            @functools.wraps(orig)
            async def wrapped_v(**values):
                res = await orig(**values)
                try:
                    q, pg = str(values.get("q") or "").strip(), int(values.get("page") or 1)
                    if q and pg == 1 and len(q) >= 2 and isinstance(res, dict) and not (res.get("latest") or []):
                        await setup._silent_col.update_one({"query": q.lower()[:60]}, {"$inc": {"count": 1}, "$set": {"last_at": datetime.now(timezone.utc)}}, upsert=True)
                except Exception:
                    pass
                return res

            wrapped_v._abm_wrapped = True
            r.dependant.call = wrapped_v

        elif r_path == "/api/request-video" and hasattr(r, "dependant") and r.dependant.call and not getattr(r.dependant.call, "_abm_req_wrapped", False):
            orig_req = r.dependant.call

            @functools.wraps(orig_req)
            async def wrapped_req(**values):
                res = await orig_req(**values)
                try:
                    req_obj = next((v for v in values.values() if isinstance(v, Request)), None)
                    if req_obj is not None:
                        b = await req_obj.json()
                        title = str(b.get("title") or "").strip()
                        tu = ctx.verify_telegram_init_data(b.get("initData", ""))
                        if title:
                            all_adms = await ctx.users_col.find({"is_admin": True}, {"user_id": 1}).to_list(100)
                            ctx_set = {int(x) for x in (ctx.ADMIN_IDS or [])}
                            bot_obj = ctx.bot or main_ns.get("bot")
                            for d in all_adms:
                                aid = int(d.get("user_id") or 0)
                                if aid and aid not in ctx_set and bot_obj:
                                    try:
                                        await bot_obj.send_message(aid, f"📩 <b>নতুন মুভি রিকোয়েস্ট:</b>\n👤 {html.escape(tu.get('first_name', 'User'))}\n🎬 <b>{html.escape(title)}</b>", parse_mode="HTML")
                                    except Exception:
                                        pass
                except Exception:
                    pass
                return res

            wrapped_req._abm_req_wrapped = True
            r.dependant.call = wrapped_req

    async def _autonomous_loop():
        await asyncio.sleep(60)
        while True:
            try:
                en, pc = await ctx.get_plugin_config("ai_bot_master")
                if en:
                    nb = datetime.now(BD_TZ)
                    if pc.get("daily_morning_report", False) and nb.hour == 9 and nb.minute >= 30 and await ctx.get_data("ai_bot_master", "last_morning_date", "") != nb.strftime("%Y-%m-%d"):
                        await ctx.set_data("ai_bot_master", "last_morning_date", nb.strftime("%Y-%m-%d"))
                        rep = await setup._build_morning_report()
                        mp3 = await _text_to_female_voice_mp3(rep, str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
                        for aid in ctx.ADMIN_IDS:
                            try:
                                if mp3:
                                    await ctx.bot.send_voice(aid, BufferedInputFile(mp3, filename="morning.mp3"), caption=f"☀️ <b>সকালের রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                                else:
                                    await ctx.bot.send_message(aid, f"☀️ <b>সকালের রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                            except Exception:
                                pass
                    if pc.get("proactive_care", True) and 9 <= nb.hour <= 22:
                        last_p = float(await ctx.get_data("ai_bot_master", "last_proactive_ts", 0) or 0)
                        if (time.time() - last_p) >= 21600:
                            db_l = ctx.users_col.database
                            wp = await db_l["withdraw_requests"].count_documents({"status": "pending"})
                            bt = await ctx.videos_col.count_documents({"$or": [{"thumbnail": ""}, {"thumbnail": None}], "thumb_file_id": {"$exists": True, "$ne": ""}})
                            if wp >= 3 or bt >= 5:
                                await ctx.set_data("ai_bot_master", "last_proactive_ts", time.time())
                                cfg = await ctx.get_settings()
                                rep, _ = await setup._run_jarvis(ctx.ADMIN_IDS[0], f"SYSTEM AUTO-CHECK: পেন্ডিং Withdraw {wp}টি ও নষ্ট থাম্বনেইল {bt}টি জমেছে। সংক্ষেপে আদর করে এটা জানাও।", cfg)
                                for aid in ctx.ADMIN_IDS:
                                    try:
                                        await ctx.bot.send_message(aid, f"💖 {html.escape(rep)}", parse_mode="HTML")
                                    except Exception:
                                        pass
            except Exception as ex:
                print(f"[AutonomousLoop Error] {ex}")
            await asyncio.sleep(120)

    asyncio.create_task(_autonomous_loop())
