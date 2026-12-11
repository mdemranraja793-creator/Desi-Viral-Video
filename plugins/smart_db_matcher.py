import re, html, asyncio
from datetime import datetime, timedelta, timezone
import httpx
from bson import ObjectId
from pymongo import UpdateOne

from fastapi import Request, HTTPException
from aiogram import F, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, BufferedInputFile
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest, TelegramForbiddenError

PLUGIN_META = {
    "id": "smart_db_matcher",
    "name": "🗄️ Smart DB Auto-Matcher",
    "version": "1.6",
    "description": "/missing <সাল> দিয়ে TMDB পোস্টারসহ মিসিং মুভি ১টা ১টা করে আপলোড, রিকোয়েস্ট অ্যালার্ট, কুইক রিপ্লাই ও চ্যানেল ইনডেক্স।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "db_channels", "label": "ডাটাবেস চ্যানেল ID (-100..., প্রতি লাইনে একটি)", "type": "textarea", "default": ""},
        {"key": "auto_expire_minutes", "label": "রিকোয়েস্ট অটো-ডিলিট (মিনিট, 0 = বন্ধ)", "type": "number", "default": 0},
        {"key": "ai_match", "label": "Groq AI দিয়ে বাংলা/ভুল বানান ম্যাচ করবে?", "type": "boolean", "default": True},
        {"key": "notify_requester", "label": "আপলোড হলে রিকোয়েস্ট করা ইউজারকে জানাবে?", "type": "boolean", "default": True}
    ]
}

class DbMatcherState(StatesGroup):
    waiting_thumb = State()
    waiting_title = State()
    waiting_admin_reply = State()

WAITING_ADDDB_ADMINS = set()
SCAN_CONTROL = {"stop": False, "task": None}

STOP_WORDS = {
    "movie", "movies", "full", "hd", "hindi", "hin", "bangla", "bengali", "dubbed", "dub",
    "english", "eng", "tamil", "telugu", "dual", "audio", "sub", "esub",
    "download", "video", "series", "web", "season", "episode", "please",
    "plz", "pls", "vai", "bhai", "bro", "sir", "upload", "need", "want",
    "মুভি", "ভিডিও", "সিরিজ", "চাই", "দিন", "দেন", "ভাই", "আপলোড", "করুন", "হিন্দি", "বাংলা", "ইংলিশ"
}

NOISE_TOKENS_RE = re.compile(
    r"(?i)\b(?:4k|2160p|1440p|1080p|720p|480p|360p|240p|fhd|hdrip|hdcam|camrip|predvd|dvdscr|"
    r"web[\s\-]*dl|webrip|bluray|brrip|x264|x265|hevc|10bit|aac|dd5|atmos|esub|esubs|hcsub|"
    r"hindi|hin|bangla|bengali|english|eng|tamil|tam|telugu|tel|malayalam|kannada|korean|"
    r"dual[\s\-]*audio|multi[\s\-]*audio|dubbed|uncut|full[\s\-]*movie|mkv|mp4|avi|sample|"
    r"s\d{1,2}e\d{1,3}|s\d{1,2}|e\d{1,3}|ep\d{1,3}|part\s*\d+|season\s*\d+|episode\s*\d+)\b"
)

def _normalize_text(text: str) -> str:
    s = re.sub(r"[._\-|/\[\](){}:;,+]+", " ", (text or "").lower())
    return re.sub(r"\s+", " ", s).strip()

def _extract_keywords(query: str) -> list:
    norm = _normalize_text(query)
    words = [w for w in norm.split() if len(w) >= 2 and w not in STOP_WORDS]
    if not words:
        words = [w for w in norm.split() if len(w) >= 1]
    return words[:6]

def _extract_clean_movie_title(file_name: str, caption: str, year_hint: str = "") -> tuple:
    raw = (file_name or "").strip()
    if not raw or re.match(r"^(?:vid|video|img|mov|file|document)[\s_\-\d]*$", re.sub(r"\.[a-z0-9]{2,4}$", "", raw, flags=re.I), flags=re.I):
        raw = (caption or "").splitlines()[0] if caption else raw
    s = re.sub(r"\.[a-z0-9]{2,4}$", "", raw, flags=re.I)
    s = re.sub(r"[._|]+", " ", s)
    s = re.sub(r"@[A-Za-z0-9_]+", " ", s)
    if year_hint:
        m_y = re.search(rf"\b{re.escape(year_hint)}\b", s)
        if m_y:
            s = s[:m_y.start()]
    s = NOISE_TOKENS_RE.sub(" ", s)
    s = re.sub(r"[\[\](){}\-]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    clean_title = s[:75].strip() or "Untitled Movie"
    key = re.sub(r"[^a-z0-9\s]", "", clean_title.lower()).strip()
    key = re.sub(r"\s+", " ", key)
    if year_hint and key:
        key = f"{key} {year_hint}"
    return clean_title, (key or clean_title.lower())

def _detect_language(file_name: str, caption: str) -> tuple:
    raw = f"{file_name or ''} {caption or ''}"
    norm = f" {_normalize_text(raw)} "

    has_hin = bool(re.search(r"(?i)(?:hindi|হিন্দি)", raw) or re.search(r"\bhin\b", norm))
    has_ban = bool(re.search(r"(?i)(?:bangla|bengali|বাংলা)", raw) or re.search(r"\b(?:ban|ben)\b", norm))
    has_eng = bool(re.search(r"(?i)english", raw) or re.search(r"\beng\b", norm))
    has_tam = bool(re.search(r"\b(?:tamil|tam)\b", norm))
    has_tel = bool(re.search(r"\b(?:telugu|tel)\b", norm))
    has_mal = bool(re.search(r"\b(?:malayalam|mal)\b", norm))
    has_kan = bool(re.search(r"\b(?:kannada|kan)\b", norm))
    has_kor = bool(re.search(r"\b(?:korean|kor)\b", norm))
    has_jap = bool(re.search(r"\b(?:japanese|jap)\b", norm))
    has_chi = bool(re.search(r"\b(?:chinese|mandarin)\b", norm))
    has_pun = bool(re.search(r"\bpunjabi\b", norm))
    has_dual = bool(re.search(r"\b(?:dual\s*audio|multi\s*audio|dual)\b", norm))
    has_sub = bool(re.search(r"\b(?:esub|esubs|eng\s*sub|subtitle|subtitles|hcsub|sub)\b", norm))

    lang_count = sum([has_hin, has_ban, has_eng, has_tam, has_tel, has_mal, has_kan, has_kor, has_jap, has_chi, has_pun])

    if has_dual or lang_count >= 2:
        if has_hin and has_ban:
            return "🎧 Dual (Hin+Ban)", "Hindi + Bangla"
        if has_hin and has_eng:
            return "🎧 Dual (Hin+Eng)", "Dual Audio"
        if has_hin:
            return "🎧 Multi (Hindi+)", "Hindi + Dual"
        if has_ban:
            return "🎧 Multi (Bangla+)", "Bangla + Dual"
        return "🎧 Dual Audio", "Dual Audio"

    badge, tag = "", ""
    if has_hin:
        badge, tag = "🇮🇳 Hindi", "Hindi"
    elif has_ban:
        badge, tag = "🇧🇩 Bangla", "Bangla"
    elif has_eng:
        badge, tag = "🇺🇸 English", "English"
    elif has_tam:
        badge, tag = "Tamil", "Tamil"
    elif has_tel:
        badge, tag = "Telugu", "Telugu"
    elif has_mal:
        badge, tag = "Malayalam", "Malayalam"
    elif has_kan:
        badge, tag = "Kannada", "Kannada"
    elif has_kor:
        badge, tag = "🇰🇷 Korean", "Korean"
    elif has_jap:
        badge, tag = "🇯🇵 Japanese", "Japanese"
    elif has_chi:
        badge, tag = "🇨🇳 Chinese", "Chinese"
    elif has_pun:
        badge, tag = "Punjabi", "Punjabi"

    if badge and has_sub:
        return f"{badge} +Sub", tag
    if badge:
        return badge, tag
    if has_sub:
        return "📝 ESub", "ESub"
    return "❓ অজানা", ""

def _detect_requested_language(query: str) -> str:
    q = f" {_normalize_text(query)} "
    if re.search(r"(?i)(?:hindi|হিন্দি)", query) or re.search(r"\bhin\b", q):
        return "Hindi"
    if re.search(r"(?i)(?:bangla|bengali|বাংলা)", query) or re.search(r"\bban\b", q):
        return "Bangla"
    if re.search(r"(?i)(?:english|ইংলিশ)", query) or re.search(r"\beng\b", q):
        return "English"
    if re.search(r"\bdual\b", q):
        return "Dual"
    if re.search(r"\btamil\b", q):
        return "Tamil"
    if re.search(r"\btelugu\b", q):
        return "Telugu"
    if re.search(r"\bkorean\b", q):
        return "Korean"
    return ""

def _get_configured_channel_ids(p_cfg: dict) -> list:
    raw = str(p_cfg.get("db_channels") or "")
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if s and s.lstrip("-").isdigit():
            out.append(int(s))
    return out

def _extract_forward_channel(message: types.Message):
    origin = getattr(message, "forward_origin", None)
    if origin and getattr(origin, "type", "") == "channel":
        chat = getattr(origin, "chat", None)
        if chat:
            return chat.id, (getattr(chat, "title", "") or str(chat.id)), origin.message_id

    f_chat = getattr(message, "forward_from_chat", None)
    f_mid = getattr(message, "forward_from_message_id", None)
    if f_chat and f_mid:
        return f_chat.id, (getattr(f_chat, "title", "") or str(f_chat.id)), f_mid

    txt = (message.text or message.caption or "").strip()
    m = re.search(r"t\.me/c/(\d+)/(\d+)", txt)
    if m:
        ch_id = int(f"-100{m.group(1)}")
        return ch_id, str(ch_id), int(m.group(2))
    return None, "", 0

def _build_video_doc(channel_id: int, message_id: int, msg: types.Message, detect_quality_fn):
    v = getattr(msg, "video", None)
    if not v:
        return None
    f_name = getattr(v, "file_name", "") or ""
    cap = getattr(msg, "caption", "") or ""
    f_size = round((getattr(v, "file_size", 0) or 0) / (1024 * 1024), 2)
    dur = getattr(v, "duration", 0) or 0
    w = getattr(v, "width", 0) or 0
    h = getattr(v, "height", 0) or 0
    q_lbl, q_rnk = detect_quality_fn(f_name, cap, w, h)
    lang_badge, lang_tag = _detect_language(f_name, cap)
    display_name = (f_name or cap.splitlines()[0] if cap else "") or f"Video #{message_id}"
    search_txt = _normalize_text(f"{f_name} {cap}")
    m_yr = re.search(r"\b(19[7-9]\d|20[0-3]\d)\b", search_txt)
    return {
        "channel_id": int(channel_id),
        "message_id": int(message_id),
        "file_id": v.file_id,
        "file_name": f_name[:180],
        "caption": cap[:500],
        "display_name": display_name[:120],
        "search_text": search_txt[:700],
        "year": int(m_yr.group(1)) if m_yr else 0,
        "file_size": f_size,
        "duration": dur,
        "quality": q_lbl,
        "quality_rank": q_rnk,
        "lang_badge": lang_badge,
        "lang_tag": lang_tag,
        "indexed_at": datetime.now(timezone.utc)
    }

def _format_age_bn(dt: datetime) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    mins = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 60))
    if mins < 1:
        return "এইমাত্র"
    if mins < 60:
        return f"{mins} মি. আগে"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs} ঘ. আগে"
    return f"{hrs // 24} দিন আগে"

async def _safe_update_msg(msg: types.Message, text: str, kb=None, long_text_new_msg: bool = False):
    try:
        if msg.photo:
            if long_text_new_msg or len(text) > 950:
                try:
                    await msg.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await msg.answer(text, parse_mode="HTML", reply_markup=kb)
            else:
                await msg.edit_caption(caption=text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        await msg.answer(text, parse_mode="HTML", reply_markup=kb)

async def _lookup_tmdb_poster(title: str, year: str, api_key: str) -> dict:
    if not api_key or not title:
        return {}
    key = api_key.strip()
    headers = {"Accept": "application/json"}
    params = {"query": title, "include_adult": "false", "language": "en-US", "page": 1}
    if year:
        params["year"] = year
    if len(key) > 45 and "." in key:
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get("https://api.themoviedb.org/3/search/multi", headers=headers, params=params)
            if r.status_code != 200 and year:
                params.pop("year", None)
                r = await client.get("https://api.themoviedb.org/3/search/multi", headers=headers, params=params)
            if r.status_code != 200:
                return {}
            for item in (r.json() or {}).get("results") or []:
                if item.get("media_type") not in ("movie", "tv"):
                    continue
                t_name = (item.get("title") or item.get("name") or "").strip()
                p_path = item.get("poster_path") or ""
                dt = item.get("release_date") or item.get("first_air_date") or ""
                yr = dt[:4] if len(dt) >= 4 else year
                rating = round(float(item.get("vote_average") or 0), 1)
                if t_name and p_path:
                    return {
                        "title": f"{t_name} ({yr})" if (yr and yr not in t_name) else t_name,
                        "poster_url": f"https://image.tmdb.org/t/p/w500{p_path}",
                        "rating": rating
                    }
    except Exception:
        pass
    return {}

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    db = ctx.users_col.database
    index_col = db["channel_index"]
    requests_col = db["video_requests"]
    detect_quality_fn = main_ns["detect_video_quality"]

    async def _get_tmdb_key() -> str:
        loaded = main_ns.get("LOADED_PLUGINS") or {}
        if "tmdb_request" in loaded:
            _, t_cfg = await ctx.get_plugin_config("tmdb_request")
            k = str(t_cfg.get("tmdb_api_key") or "").strip()
            if k:
                return k
        if "cinema_extras" in loaded:
            _, c_cfg = await ctx.get_plugin_config("cinema_extras")
            k = str(c_cfg.get("tmdb_api_key") or "").strip()
            if k:
                return k
        return ""

    # ---------------- MINI APP API FOR LIVE REQUEST LIST ----------------
    @ctx.api_router.get("/smart_db_matcher/requests")
    async def api_list_user_requests(request: Request):
        init_data = request.headers.get("x-init-data", "")
        tg_user = ctx.verify_telegram_init_data(init_data)
        is_adm = tg_user["id"] in ctx.ADMIN_IDS

        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        exp_mins = int(p_cfg.get("auto_expire_minutes") or 0)
        if exp_mins > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=exp_mins)
            await requests_col.delete_many({"dbm_checked": True, "created_at": {"$lte": cutoff}})

        docs = await requests_col.find().sort("created_at", -1).limit(30).to_list(30)
        items = [
            {
                "id": str(d["_id"]),
                "title": d.get("title", ""),
                "name": d.get("name", "User"),
                "poster_url": d.get("poster_url", ""),
                "age": _format_age_bn(d.get("created_at")),
                "matched": int(d.get("dbm_match_count", 0))
            }
            for d in docs
        ]
        return {"items": items, "is_admin": is_adm, "auto_expire_minutes": exp_mins}

    @ctx.api_router.post("/smart_db_matcher/requests/clear")
    async def api_clear_user_requests(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        if tg_user["id"] not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধু অ্যাডমিন ডিলিট করতে পারবেন!")
        req_id = str(body.get("req_id") or "")
        if req_id == "all":
            await requests_col.delete_many({})
        elif ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        return {"ok": True}

    async def _ensure_channel_saved(ch_id: int):
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        existing = _get_configured_channel_ids(p_cfg)
        if ch_id not in existing:
            existing.append(ch_id)
            new_str = "\n".join(str(x) for x in existing)
            await ctx.settings_col.update_one(
                {"_id": "global"},
                {"$set": {"plugins_config.smart_db_matcher.db_channels": new_str, "plugins_config.smart_db_matcher.enabled": True}},
                upsert=True
            )
            sc = main_ns.get("SETTINGS_CACHE")
            if isinstance(sc, dict):
                sc["data"] = None

    async def _flush_index_batch(docs: list):
        if not docs:
            return
        ops = [
            UpdateOne({"channel_id": d["channel_id"], "message_id": d["message_id"]}, {"$set": d}, upsert=True)
            for d in docs
        ]
        try:
            await index_col.bulk_write(ops, ordered=False)
        except Exception as ex:
            print(f"[SmartDB BulkWrite Error] {ex}")

    async def _run_scan_job(job: dict):
        SCAN_CONTROL["stop"] = False
        ch_id = int(job["channel_id"])
        cur_id = int(job["cur_id"])
        end_id = int(job["end_id"])
        scanned = int(job.get("scanned", 0))
        vids_found = int(job.get("videos_found", 0))
        admin_id = int(job.get("admin_id", ctx.ADMIN_IDS[0] if ctx.ADMIN_IDS else 0))

        dump_chat = main_ns.get("STORAGE_CHANNEL_ID") or admin_id
        batch_docs = []
        del_ids = []

        try:
            while cur_id <= end_id:
                if SCAN_CONTROL["stop"]:
                    await _flush_index_batch(batch_docs)
                    if del_ids:
                        try:
                            await ctx.bot.delete_messages(dump_chat, del_ids)
                        except Exception:
                            pass
                    job.update({"active": False, "cur_id": cur_id, "scanned": scanned, "videos_found": vids_found})
                    await ctx.set_data("smart_db_matcher", "scan_job", job)
                    if admin_id:
                        await ctx.bot.send_message(admin_id, f"🛑 স্ক্যান থামানো হয়েছে (#{cur_id} পর্যন্ত)। মোট পাওয়া Video: <b>{vids_found} টি</b>", parse_mode="HTML")
                    return

                try:
                    fwd = await ctx.bot.forward_message(chat_id=dump_chat, from_chat_id=ch_id, message_id=cur_id, disable_notification=True)
                    del_ids.append(fwd.message_id)
                    if fwd.video:
                        doc = _build_video_doc(ch_id, cur_id, fwd, detect_quality_fn)
                        if doc:
                            batch_docs.append(doc)
                            vids_found += 1
                except TelegramRetryAfter as ra:
                    await asyncio.sleep(ra.retry_after + 2)
                    continue
                except TelegramBadRequest:
                    pass
                except Exception as ex:
                    print(f"[SmartDB Scan Skip {cur_id}] {ex}")

                scanned += 1
                cur_id += 1

                if len(del_ids) >= 15:
                    try:
                        await ctx.bot.delete_messages(dump_chat, del_ids)
                    except Exception:
                        for mid in del_ids:
                            try:
                                await ctx.bot.delete_message(dump_chat, mid)
                            except Exception:
                                pass
                    del_ids.clear()

                if len(batch_docs) >= 20 or (scanned % 25 == 0):
                    await _flush_index_batch(batch_docs)
                    batch_docs.clear()
                    job.update({"active": True, "cur_id": cur_id, "scanned": scanned, "videos_found": vids_found})
                    await ctx.set_data("smart_db_matcher", "scan_job", job)

                await asyncio.sleep(2.2)

            await _flush_index_batch(batch_docs)
            if del_ids:
                try:
                    await ctx.bot.delete_messages(dump_chat, del_ids)
                except Exception:
                    pass
            job.update({"active": False, "cur_id": cur_id, "scanned": scanned, "videos_found": vids_found})
            await ctx.set_data("smart_db_matcher", "scan_job", job)
            if admin_id:
                await ctx.bot.send_message(
                    admin_id,
                    f"🎉 <b>চ্যানেল স্ক্যান সম্পন্ন হয়েছে!</b>\n\n"
                    f"• চ্যানেল: <code>{ch_id}</code>\n"
                    f"• মোট চেক করা হয়েছে: <b>{scanned}</b> টি মেসেজ\n"
                    f"• মোট Video সেভ হয়েছে: <b>{vids_found} টি</b> (শুধুমাত্র Video ফাইল)",
                    parse_mode="HTML"
                )
        except Exception as e:
            print(f"[SmartDB Scan Critical Error] {e}")

    def _start_scan_bg(job: dict):
        if SCAN_CONTROL["task"] and not SCAN_CONTROL["task"].done():
            SCAN_CONTROL["stop"] = True
        SCAN_CONTROL["task"] = asyncio.create_task(_run_scan_job(job))

    async def _handle_adddb_forward(message: types.Message):
        WAITING_ADDDB_ADMINS.discard(message.from_user.id)
        ch_id, ch_title, last_mid = _extract_forward_channel(message)
        if not ch_id or not last_mid:
            await message.reply(
                "⚠️ <b>চ্যানেল আইডি পাওয়া যায়নি!</b>\n\n"
                "অনুগ্রহ করে চ্যানেল থেকে <b>Hide sender name ছাড়া</b> সাধারণভাবে শেষ ভিডিওটি Forward করুন অথবা ওই মেসেজের <code>t.me/c/...</code> লিংক পাঠান।",
                parse_mode="HTML"
            )
            return

        try:
            chat_info = await ctx.bot.get_chat(ch_id)
            ch_title = chat_info.title or ch_title
        except Exception:
            await message.reply(f"❌ বটটি চ্যানেল <code>{ch_id}</code>-এ অ্যাক্সেস পাচ্ছে না! আগে বটকে Admin বানান।", parse_mode="HTML")
            return

        await _ensure_channel_saved(ch_id)
        if message.video:
            doc = _build_video_doc(ch_id, last_mid, message, detect_quality_fn)
            if doc:
                await _flush_index_batch([doc])

        last_1000_start = max(1, last_mid - 999)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"🚀 পুরো চ্যানেল স্ক্যান (1 → {last_mid})", callback_data=f"dbm_scan:all:{ch_id}:{last_mid}")],
            [InlineKeyboardButton(text=f"⚡ শেষ ১০০০ পোস্ট স্ক্যান ({last_1000_start} → {last_mid})", callback_data=f"dbm_scan:1k:{ch_id}:{last_mid}")],
            [InlineKeyboardButton(text="🟢 শুধু নতুন পোস্ট অটো-সেভ রাখুন", callback_data="dbm_scan:none:0:0")]
        ])
        await message.reply(
            f"✅ <b>ডাটাবেস চ্যানেল যুক্ত হয়েছে!</b>\n\n📢 নাম: <b>{html.escape(ch_title)}</b>\n🆔 আইডি: <code>{ch_id}</code>\n🔢 শেষ মেসেজ: <b>#{last_mid}</b>",
            parse_mode="HTML", reply_markup=kb
        )

    async def dbm_outer_middleware(handler, event: types.Message, data: dict):
        if event.from_user and event.from_user.id in WAITING_ADDDB_ADMINS:
            if event.text and event.text.startswith("/"):
                WAITING_ADDDB_ADMINS.discard(event.from_user.id)
                return await handler(event, data)
            await _handle_adddb_forward(event)
            return None
        return await handler(event, data)

    ctx.dp.message.outer_middleware(dbm_outer_middleware)

    @ctx.bot_router.channel_post()
    async def on_db_channel_post(message: types.Message):
        if not message.video:
            return
        enabled, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        if not enabled:
            return
        db_chs = _get_configured_channel_ids(p_cfg)
        if message.chat.id not in db_chs:
            return
        doc = _build_video_doc(message.chat.id, message.message_id, message, detect_quality_fn)
        if doc:
            await _flush_index_batch([doc])

    @ctx.bot_router.message(Command("adddb"))
    async def cmd_adddb(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        WAITING_ADDDB_ADMINS.add(message.from_user.id)
        await message.reply("📥 <b>ডাটাবেস চ্যানেল যুক্ত করুন:</b>\nশেষ ভিডিওটি Forward করুন (অথবা <code>t.me/c/...</code> লিংক দিন)।\n<i>(বাতিল করতে /cancel লিখুন)</i>", parse_mode="HTML")

    @ctx.bot_router.message(Command("cancel"))
    async def cmd_cancel_dbm(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        WAITING_ADDDB_ADMINS.discard(message.from_user.id)
        if (await state.get_state() or "").startswith("DbMatcherState"):
            await state.clear()
            await message.reply("❌ বাতিল করা হয়েছে।")

    @ctx.bot_router.message(Command("scanstatus"))
    async def cmd_scanstatus(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        job = await ctx.get_data("smart_db_matcher", "scan_job", {}) or {}
        total_idx = await index_col.count_documents({})
        if not job:
            await message.reply(f"📊 মোট ইনডেক্স করা Video: <b>{total_idx} টি</b>\nকোনো স্ক্যান হিস্ট্রি নেই।", parse_mode="HTML")
            return
        tot = max(1, (job.get("end_id", 1) - job.get("start_id", 1) + 1))
        done = max(0, job.get("cur_id", 1) - job.get("start_id", 1))
        pct = min(100, round((done / tot) * 100, 1))
        st = "🟢 চলমান" if job.get("active") else "⏸️ থামানো/সম্পন্ন"
        await message.reply(
            f"📊 <b>ডাটাবেস স্ক্যান স্ট্যাটাস:</b>\n• স্ট্যাটাস: <b>{st}</b>\n• চ্যানেল: <code>{job.get('channel_id')}</code>\n• প্রগ্রেস: <b>{done}/{tot} ({pct}%)</b>\n• মোট ইনডেক্সড Video: <b>{total_idx} টি</b>",
            parse_mode="HTML"
        )

    @ctx.bot_router.message(Command("stopscan"))
    async def cmd_stopscan(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        SCAN_CONTROL["stop"] = True
        await message.reply("⏳ স্ক্যান থামানোর নির্দেশ দেওয়া হয়েছে...")

    @ctx.bot_router.message(Command("dbstats"))
    async def cmd_dbstats(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        chs = _get_configured_channel_ids(p_cfg)
        tot = await index_col.count_documents({})
        await message.reply(f"🗄️ <b>Smart DB Stats</b>\n• যুক্ত চ্যানেল: <b>{len(chs)} টি</b>\n• চ্যানেল লিস্ট: <code>{', '.join(str(c) for c in chs) or 'নেই'}</code>\n• মোট ইনডেক্সড Video: <b>{tot} টি</b>", parse_mode="HTML")

    @ctx.bot_router.callback_query(F.data.startswith("dbm_scan:"))
    async def cb_dbm_scan(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, mode, ch_str, last_str = call.data.split(":", 3)
        if mode == "none":
            await call.message.edit_text("✅ চ্যানেলটি যুক্ত আছে। নতুন সব Video অটো-ইনডেক্স হবে।")
            await call.answer()
            return
        ch_id, last_mid = int(ch_str), int(last_str)
        start_id = 1 if mode == "all" else max(1, last_mid - 999)
        if SCAN_CONTROL["task"] and not SCAN_CONTROL["task"].done():
            await call.answer("⚠️ একটি স্ক্যান ইতিমধ্যেই চলছে! /stopscan দিয়ে আগে থামান।", show_alert=True)
            return
        job = {"active": True, "channel_id": ch_id, "start_id": start_id, "cur_id": start_id, "end_id": last_mid, "scanned": 0, "videos_found": 0, "admin_id": call.from_user.id}
        await ctx.set_data("smart_db_matcher", "scan_job", job)
        _start_scan_bg(job)
        est_mins = max(1, round(((last_mid - start_id + 1) * 2.3) / 60))
        await call.message.edit_text(f"🚀 <b>স্ক্যান শুরু হয়েছে!</b> (#{start_id} → #{last_mid}, ~{est_mins} মিনিট)। প্রগ্রেস দেখতে: /scanstatus", parse_mode="HTML")
        await call.answer()

    # ---------------- YEAR-BY-YEAR MISSING MOVIES QUEUE (/missing <year>) ----------------
    def _serialize_matched_files(matches: list) -> list:
        files_data = []
        for m in matches[:12]:
            lb, lt = _detect_language(m.get("file_name", ""), m.get("caption", ""))
            files_data.append({
                "channel_id": m["channel_id"],
                "message_id": m["message_id"],
                "file_id": m["file_id"],
                "file_name": m.get("file_name", ""),
                "caption": m.get("caption", ""),
                "display_name": m.get("display_name", "Video"),
                "file_size": m.get("file_size", 0),
                "duration": m.get("duration", 0),
                "quality": m.get("quality", ""),
                "quality_rank": m.get("quality_rank", 0),
                "lang_badge": lb,
                "lang_tag": lt
            })
        return files_data

    async def _build_missing_queue_for_year(admin_uid: int, year_str: str) -> list:
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        db_chs = _get_configured_channel_ids(p_cfg)
        y_int = int(year_str)

        base_f = {"channel_id": {"$in": db_chs}} if db_chs else {}
        try:
            docs = await index_col.find(
                {**base_f, "$or": [{"year": y_int}, {"$text": {"$search": year_str}}]}
            ).sort("message_id", -1).limit(1500).to_list(1500)
        except Exception:
            docs = await index_col.find(
                {**base_f, "search_text": {"$regex": rf"\b{re.escape(year_str)}\b"}}
            ).sort("message_id", -1).limit(1000).to_list(1000)

        if not docs:
            return []

        live_docs = await ctx.videos_col.find({}, {"title": 1}).to_list(4000)
        live_norm_titles = [_normalize_text(d.get("title", "")) for d in live_docs if d.get("title")]
        skipped_keys = set(await ctx.get_data("smart_db_matcher", "missing_skipped", []) or [])

        groups = {}
        for m in docs:
            clean_t, g_key = _extract_clean_movie_title(m.get("file_name", ""), m.get("caption", ""), year_str)
            if g_key in skipped_keys:
                continue
            if g_key not in groups:
                groups[g_key] = {"clean_title": clean_t, "g_key": g_key, "files": []}
            if len(groups[g_key]["files"]) < 12:
                groups[g_key]["files"].append(m)

        queue = []
        for g_key, g in groups.items():
            kws = _extract_keywords(g["clean_title"])
            if not kws:
                continue
            check_kws = kws[:3]
            if any(all(w in lt for w in check_kws) for lt in live_norm_titles):
                continue
            g["files"].sort(key=lambda x: ((x.get("quality_rank") or 9999), -(x.get("message_id") or 0)))
            queue.append({
                "g_key": g_key,
                "clean_title": g["clean_title"],
                "year": year_str,
                "files": _serialize_matched_files(g["files"])
            })

        await ctx.set_data("smart_db_matcher", f"missing_q_{admin_uid}", queue)
        return queue

    async def _show_next_missing_movie(admin_uid: int):
        queue = await ctx.get_data("smart_db_matcher", f"missing_q_{admin_uid}", []) or []
        if not queue:
            await ctx.bot.send_message(admin_uid, "🎉 <b>অভিনন্দন! এই সালের আর কোনো মিসিং মুভি বাকি নেই!</b>", parse_mode="HTML")
            return

        item = queue[0]
        total_left = len(queue)
        files_data = item["files"]
        year_str = item["year"]
        clean_t = item["clean_title"]

        tmdb_key = await _get_tmdb_key()
        tmdb_info = await _lookup_tmdb_poster(clean_t, year_str, tmdb_key)
        display_title = tmdb_info.get("title") or f"{clean_t} ({year_str})"
        poster_url = tmdb_info.get("poster_url") or ""
        rating = tmdb_info.get("rating") or 0

        fake_req_id = str(ObjectId())
        match_doc = {
            "req_id": fake_req_id,
            "req_user_id": 0,
            "req_user_name": f"Missing {year_str}",
            "req_title": display_title,
            "req_lang": "",
            "from_missing": True,
            "missing_g_key": item["g_key"],
            "missing_admin_uid": admin_uid,
            "missing_poster_url": poster_url,
            "files": files_data,
            "selected": list(range(len(files_data))),
            "status": "pending"
        }
        await ctx.set_data("smart_db_matcher", f"match_{fake_req_id}", match_doc)

        langs = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
        quals = " • ".join(dict.fromkeys(f["quality"] for f in files_data if f.get("quality"))) or "HD"
        rate_str = f" • ⭐ {rating}" if rating else ""

        cap = (
            f"📋 <b>{year_str} সালের মিসিং মুভি (বাকি: {total_left} টি)</b>\n\n"
            f"🎬 <b>{html.escape(display_title)}</b>{rate_str}\n"
            f"📦 ডাটাবেসে পাওয়া গেছে: <b>{len(files_data)}টি Video</b>\n"
            f"🗣️ ভাষা: <b>{html.escape(langs or '❓ অজানা')}</b>\n"
            f"🎞️ কোয়ালিটি: <code>{html.escape(quals)}</code>\n\n"
            f"নিচ থেকে ১ ক্লিকে যাচাই ও আপলোড করুন 👇"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"🔍 যাচাই ও আপলোড ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")],
            [
                InlineKeyboardButton(text="⏭️ স্কিপ / লিস্ট থেকে সরান", callback_data=f"dbm_ms_skip:{fake_req_id}"),
                InlineKeyboardButton(text="🛑 কিউ বন্ধ করুন", callback_data="dbm_ms_stop")
            ]
        ])

        try:
            if poster_url:
                await ctx.bot.send_photo(admin_uid, photo=poster_url, caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else:
                await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)
        except Exception:
            await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)

    async def _start_missing_year_flow(admin_uid: int, year_str: str, reply_target=None):
        wait_txt = f"🔍 <b>{year_str} সালের মিসিং মুভি</b> লাখো ডাটাবেস থেকে খোঁজা হচ্ছে..."
        wait_m = await (reply_target.reply(wait_txt, parse_mode="HTML") if reply_target else ctx.bot.send_message(admin_uid, wait_txt, parse_mode="HTML"))
        queue = await _build_missing_queue_for_year(admin_uid, year_str)
        try:
            await wait_m.delete()
        except Exception:
            pass
        if not queue:
            await ctx.bot.send_message(admin_uid, f"✅ <b>{year_str} সালের সব ইনডেক্সড মুভি ইতিমধ্যেই আপনার অ্যাপে আপলোড করা আছে!</b>", parse_mode="HTML")
            return
        await _show_next_missing_movie(admin_uid)

    setup._start_missing_year = _start_missing_year_flow

    @ctx.bot_router.message(Command("missing"))
    async def cmd_missing_year(message: types.Message, command: CommandObject):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        arg = (command.args or "").strip()
        m_y = re.search(r"\b(19[89]\d|20[0-3]\d)\b", arg)
        if not m_y:
            cur_yr = datetime.now().year
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text=f"📅 {cur_yr}", callback_data=f"dbm_ms_yr:{cur_yr}"),
                    InlineKeyboardButton(text=f"📅 {cur_yr - 1}", callback_data=f"dbm_ms_yr:{cur_yr - 1}")
                ],
                [
                    InlineKeyboardButton(text=f"📅 {cur_yr - 2}", callback_data=f"dbm_ms_yr:{cur_yr - 2}"),
                    InlineKeyboardButton(text=f"📅 {cur_yr - 3}", callback_data=f"dbm_ms_yr:{cur_yr - 3}")
                ]
            ])
            await message.reply("🗓️ <b>কোন সালের মিসিং মুভি দেখতে চান?</b>\nনিচের বাটনে চাপ দিন অথবা লিখুন: <code>/missing 2024</code>", parse_mode="HTML", reply_markup=kb)
            return
        await _start_missing_year_flow(message.from_user.id, m_y.group(1), reply_target=message)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_ms_yr:"))
    async def cb_dbm_missing_year(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        yr = call.data.split(":", 1)[1]
        await call.message.edit_text(f"🔍 <b>{yr} সালের</b> মিসিং মুভি খোঁজা হচ্ছে...", parse_mode="HTML")
        await call.answer()
        await _start_missing_year_flow(call.from_user.id, yr)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_ms_skip:"))
    async def cb_dbm_missing_skip(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        admin_uid = call.from_user.id
        if match_doc and match_doc.get("missing_g_key"):
            g_key = match_doc["missing_g_key"]
            skipped = list(await ctx.get_data("smart_db_matcher", "missing_skipped", []) or [])
            if g_key not in skipped:
                skipped.append(g_key)
                await ctx.set_data("smart_db_matcher", "missing_skipped", skipped[-1000:])
            queue = list(await ctx.get_data("smart_db_matcher", f"missing_q_{admin_uid}", []) or [])
            queue = [q for q in queue if q.get("g_key") != g_key]
            await ctx.set_data("smart_db_matcher", f"missing_q_{admin_uid}", queue)

        await _safe_update_msg(call.message, "⏭️ স্কিপ করে লিস্ট থেকে সরানো হয়েছে। পরের মুভি আসছে...")
        await call.answer()
        await _show_next_missing_movie(admin_uid)

    @ctx.bot_router.callback_query(F.data == "dbm_ms_stop")
    async def cb_dbm_missing_stop(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        await ctx.set_data("smart_db_matcher", f"missing_q_{call.from_user.id}", [])
        await _safe_update_msg(call.message, "🛑 মিসিং মুভি কিউ বন্ধ করা হয়েছে। আবার দেখতে <code>/missing 2024</code> লিখুন।")
        await call.answer()

    # ---------------- ADMIN QUICK REPLY & CUSTOM REPLY HANDLERS ----------------
    async def _get_req_meta(req_id: str) -> dict:
        meta = await ctx.get_data("smart_db_matcher", f"reqmeta_{req_id}")
        if isinstance(meta, dict) and meta.get("user_id"):
            return meta
        if ObjectId.is_valid(req_id):
            doc = await requests_col.find_one({"_id": ObjectId(req_id)})
            if doc:
                return {"user_id": doc.get("user_id"), "name": doc.get("name", "User"), "title": doc.get("title", "")}
        return {}

    @ctx.bot_router.callback_query(F.data.startswith("dbm_rep:"))
    async def cb_dbm_reply_menu(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        meta = await _get_req_meta(req_id)
        if not meta or not meta.get("user_id"):
            await call.answer("⚠️ এই রিকোয়েস্টের ইউজার তথ্য পাওয়া যায়নি!", show_alert=True)
            return

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎬 এখনো OTT/HD রিলিজ হয়নি", callback_data=f"dbm_qr:unreleased:{req_id}")],
            [InlineKeyboardButton(text="⏳ শীঘ্রই আপলোড করা হবে", callback_data=f"dbm_qr:soon:{req_id}")],
            [InlineKeyboardButton(text="❌ পাওয়া যায়নি / সঠিক নাম দিন", callback_data=f"dbm_qr:notfound:{req_id}")],
            [InlineKeyboardButton(text="✏️ নিজে লিখে উত্তর দিন (Text/Photo)", callback_data=f"dbm_qr:custom:{req_id}")],
            [InlineKeyboardButton(text="❌ বন্ধ করুন", callback_data=f"dbm_qr:close:{req_id}")]
        ])
        await call.message.answer(
            f"💬 <b>ইউজারকে উত্তর দিন:</b>\n👤 ইউজার: <b>{html.escape(str(meta.get('name', 'User')))}</b> (<code>{meta['user_id']}</code>)\n🎬 রিকোয়েস্ট: <b>{html.escape(str(meta.get('title', '')))}</b>",
            parse_mode="HTML", reply_markup=kb
        )
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_qr:"))
    async def cb_dbm_quick_reply(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, mode, req_id = call.data.split(":", 2)
        if mode == "close":
            try:
                await call.message.delete()
            except Exception:
                await call.message.edit_text("❌ বন্ধ করা হয়েছে।")
            await call.answer()
            return

        meta = await _get_req_meta(req_id)
        target_uid = meta.get("user_id")
        req_title = str(meta.get("title") or "মুভিটি")
        if not target_uid:
            await call.answer("⚠️ ইউজার পাওয়া যায়নি!", show_alert=True)
            return

        if mode == "custom":
            await state.set_state(DbMatcherState.waiting_admin_reply)
            await state.update_data(reply_uid=int(target_uid), reply_title=req_title, reply_req_id=req_id)
            await call.message.edit_text(
                f"✏️ <b>{html.escape(str(meta.get('name', 'User')))}</b>-কে পাঠানোর জন্য আপনার উত্তর লিখুন (বা ছবি পাঠান):\n🎬 <b>{html.escape(req_title)}</b>\n<i>(বাতিল করতে /cancel)</i>",
                parse_mode="HTML"
            )
            await call.answer()
            return

        safe_t = html.escape(req_title)
        presets = {
            "unreleased": f"📢 <b>রিকোয়েস্ট আপডেট:</b>\n\nআপনার রিকোয়েস্ট করা <b>{safe_t}</b> এখনো অফিশিয়ালি OTT বা HD-তে রিলিজ হয়নি! রিলিজ হওয়া মাত্রই অ্যাপে পেয়ে যাবেন। ❤️",
            "soon": f"⏳ <b>রিকোয়েস্ট আপডেট:</b>\n\nআপনার রিকোয়েস্ট করা <b>{safe_t}</b> আপলোড লিস্টে যুক্ত হয়েছে! খুব শীঘ্রই অ্যাপে পেয়ে যাবেন। ❤️",
            "notfound": f"⚠️ <b>রিকোয়েস্ট আপডেট:</b>\n\nদুঃখিত! আপনার রিকোয়েস্ট করা <b>{safe_t}</b> এই মুহূর্তে পাওয়া যায়নি। সঠিক ইংরেজি নাম ও সাল লিখে আবার রিকোয়েস্ট করুন! 🙏"
        }
        msg_to_user = presets.get(mode)
        if not msg_to_user:
            await call.answer()
            return

        try:
            await ctx.bot.send_message(int(target_uid), msg_to_user, parse_mode="HTML")
            kb_done = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗑️ রিকোয়েস্টটি লিস্ট থেকে মুছুন", callback_data=f"dbm_done:{req_id}")]])
            await call.message.edit_text(f"✅ <b>উত্তর পাঠানো হয়েছে!</b>\n👤 ইউজার: <code>{target_uid}</code>", parse_mode="HTML", reply_markup=kb_done)
            await call.answer("✅ পাঠানো হয়েছে!")
        except TelegramForbiddenError:
            await call.message.edit_text("⚠️ ইউজারটি বট ব্লক করেছে বা এখনো বটে /start দেয়নি!")
            await call.answer("পাঠানো যায়নি!", show_alert=True)
        except Exception as ex:
            await call.answer(f"❌ এরর: {str(ex)[:60]}", show_alert=True)

    @ctx.bot_router.message(DbMatcherState.waiting_admin_reply)
    async def handle_dbm_custom_reply(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        data = await state.get_data()
        target_uid = data.get("reply_uid")
        req_title = str(data.get("reply_title") or "")
        req_id = str(data.get("reply_req_id") or "")
        await state.clear()
        if not target_uid:
            return

        header = f"💬 <b>রিকোয়েস্ট উত্তর ({html.escape(req_title)}):</b>\n\n"
        try:
            if message.photo:
                await ctx.bot.send_photo(int(target_uid), photo=message.photo[-1].file_id, caption=(header + html.escape(message.caption or ""))[:1024], parse_mode="HTML")
            elif message.text:
                await ctx.bot.send_message(int(target_uid), text=header + html.escape(message.text), parse_mode="HTML")
            else:
                await ctx.bot.send_message(int(target_uid), text=header.strip(), parse_mode="HTML")
                await ctx.bot.copy_message(int(target_uid), message.chat.id, message.message_id)
            kb_done = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗑️ রিকোয়েস্টটি লিস্ট থেকে মুছুন", callback_data=f"dbm_done:{req_id}")]]) if req_id else None
            await message.reply("✅ আপনার উত্তর ইউজারের কাছে পাঠানো হয়েছে!", reply_markup=kb_done)
        except TelegramForbiddenError:
            await message.reply("⚠️ ইউজারটি বট ব্লক করেছে বা এখনো বটে /start দেয়নি!")
        except Exception as ex:
            await message.reply(f"❌ পাঠানো যায়নি: {html.escape(str(ex)[:120])}")

    # ---------------- REQUEST SEARCH & LANGUAGE-AWARE MATCHING ----------------
    async def _search_index_for_title(title: str, p_cfg: dict, cfg: dict) -> tuple:
        db_chs = _get_configured_channel_ids(p_cfg)
        base_filter = {"channel_id": {"$in": db_chs}} if db_chs else {}
        req_lang = _detect_requested_language(title)
        kws = _extract_keywords(title)
        matches = []

        if kws:
            and_conds = [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in kws]
            q = {**base_filter, "$and": and_conds}
            matches = await index_col.find(q).sort([("quality_rank", 1), ("message_id", -1)]).limit(25).to_list(25)

        if not matches and p_cfg.get("ai_match", True) and cfg.get("groq_api_keys"):
            call_groq = main_ns.get("call_groq_chat")
            if callable(call_groq):
                keys = [str(k).strip() for k in cfg.get("groq_api_keys", []) if str(k).strip()]
                if keys:
                    ai_txt, _, _ = await call_groq(
                        keys,
                        "Translate/correct this movie request into 1-3 short English movie title keywords only. Omit language words and year. No punctuation.",
                        [{"role": "user", "content": title}],
                        max_tokens=30, temperature=0.1
                    )
                    ai_kws = _extract_keywords(ai_txt)
                    if ai_kws:
                        and_conds = [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in ai_kws]
                        q = {**base_filter, "$and": and_conds}
                        matches = await index_col.find(q).sort([("quality_rank", 1), ("message_id", -1)]).limit(25).to_list(25)

        def _sort_key(m):
            lb, lt = _detect_language(m.get("file_name", ""), m.get("caption", ""))
            lang_prio = 1
            if req_lang:
                low_req = req_lang.lower()
                if low_req in lt.lower() or low_req in lb.lower():
                    lang_prio = 0
            elif "hindi" in lt.lower() or "bangla" in lt.lower() or "dual" in lt.lower():
                lang_prio = 0
            return (lang_prio, m.get("quality_rank") or 9999, -(m.get("message_id", 0)))

        matches.sort(key=_sort_key)
        return matches[:12], req_lang

    def _build_verify_ui(match_doc: dict):
        req_id = match_doc["req_id"]
        files = match_doc["files"]
        sel = set(match_doc["selected"])
        req_lang = match_doc.get("req_lang", "")
        btns, lines = [], []
        for idx, f in enumerate(files):
            mark = "✅" if idx in sel else "❌"
            q_val = f.get("quality") or ""
            lb = f.get("lang_badge") or "❓ অজানা"
            sz = round(f.get("file_size", 0))
            meta_str = " | ".join(x for x in [q_val, lb] if x)
            lines.append(
                f"<b>{idx+1}.</b> {html.escape(f['display_name'][:52])}\n"
                f"   🗣️ <b>{html.escape(lb)}</b> • 🎞️ {html.escape(q_val or 'HD')} • 📦 {sz} MB"
            )
            btns.append([
                InlineKeyboardButton(text=f"{mark} {idx+1}. [{meta_str}] ({sz}MB)"[:48], callback_data=f"dbm_tog:{req_id}:{idx}"),
                InlineKeyboardButton(text="👁️ দেখুন", callback_data=f"dbm_prev:{req_id}:{idx}")
            ])

        last_row = [InlineKeyboardButton(text=f"🚀 কনফার্ম — আপলোড ({len(sel)} টি)", callback_data=f"dbm_go:{req_id}")]
        if match_doc.get("from_missing"):
            last_row.append(InlineKeyboardButton(text="⏭️ স্কিপ", callback_data=f"dbm_ms_skip:{req_id}"))
        else:
            last_row.append(InlineKeyboardButton(text="💬 রিপ্লাই", callback_data=f"dbm_rep:{req_id}"))
            last_row.append(InlineKeyboardButton(text="❌ বাতিল", callback_data=f"dbm_ign:{req_id}"))
        btns.append(last_row)

        lang_hint = f" (🎯 ইউজার চেয়েছে: <b>{html.escape(req_lang)}</b>)" if req_lang else ""
        txt = (
            f"🔍 <b>ফাইল ও ভাষা যাচাই করুন:</b>\n"
            f"🎬 <b>{html.escape(match_doc['req_title'])}</b>{lang_hint}\n"
            f"👤 উৎস: {html.escape(match_doc['req_user_name'])}\n\n"
            f"{chr(10).join(lines)[:2800]}\n\n"
            f"<i>সন্দেহ থাকলে 👁️ চাপুন অথবা ভুল ভাষার ফাইল ট্যাপ করে ❌ করুন 👇</i>"
        )
        return txt, InlineKeyboardMarkup(inline_keyboard=btns)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_recheck:"))
    async def cb_dbm_recheck(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        req = await requests_col.find_one({"_id": ObjectId(req_id)}) if ObjectId.is_valid(req_id) else None
        if not req:
            await call.answer("❌ রিকোয়েস্টটি ইতিমধ্যেই ডিলিট/সম্পন্ন হয়েছে!", show_alert=True)
            return
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        cfg = await ctx.get_settings()
        matches, req_lang = await _search_index_for_title(req.get("title", ""), p_cfg, cfg)
        if not matches:
            await call.answer("⚠️ এখনো ডাটাবেস চ্যানেলে কোনো ম্যাচ পাওয়া যায়নি!", show_alert=True)
            return
        files_data = _serialize_matched_files(matches)
        match_doc = {
            "req_id": req_id, "req_user_id": req.get("user_id"), "req_user_name": req.get("name", "User"),
            "req_title": req.get("title", ""), "req_lang": req_lang,
            "files": files_data, "selected": list(range(len(files_data))), "status": "pending"
        }
        await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        await requests_col.update_one({"_id": req["_id"]}, {"$set": {"dbm_match_count": len(files_data)}})
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer(f"✅ {len(files_data)}টি ফাইল পাওয়া গেছে!")

    @ctx.bot_router.callback_query(F.data.startswith("dbm_done:"))
    async def cb_dbm_done(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        if ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        await _safe_update_msg(call.message, "✅ রিকোয়েস্টটি লিস্ট থেকে ডান/রিমুভ করা হয়েছে।")
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_open:"))
    async def cb_dbm_open(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc:
            await call.answer("❌ ডেটা পাওয়া যায়নি!", show_alert=True)
            return
        if match_doc.get("status") == "done":
            await call.answer("✅ এটি ইতিমধ্যেই আপলোড হয়ে গেছে!", show_alert=True)
            return
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_tog:"))
    async def cb_dbm_tog(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, req_id, idx_s = call.data.split(":", 2)
        idx = int(idx_s)
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc or match_doc.get("status") == "done":
            await call.answer("⚠️ ইতিমধ্যেই সম্পন্ন বা বাতিল হয়েছে!", show_alert=True)
            return
        sel = set(match_doc["selected"])
        sel.remove(idx) if idx in sel else sel.add(idx)
        match_doc["selected"] = sorted(sel)
        await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_prev:"))
    async def cb_dbm_prev(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, req_id, idx_s = call.data.split(":", 2)
        idx = int(idx_s)
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc or idx >= len(match_doc["files"]):
            await call.answer("❌ ফাইল পাওয়া যায়নি!", show_alert=True)
            return
        f = match_doc["files"][idx]
        try:
            await ctx.bot.copy_message(
                chat_id=call.from_user.id, from_chat_id=f["channel_id"], message_id=f["message_id"],
                caption=f"👁️ <b>প্রিভিউ #{idx+1}:</b> {html.escape(f['display_name'])}\n🗣️ ভাষা: <b>{html.escape(f.get('lang_badge') or '❓')}</b> • 📦 {f.get('file_size', 0)} MB",
                parse_mode="HTML"
            )
            await call.answer("✅ প্রিভিউ পাঠানো হয়েছে!")
        except Exception as ex:
            await call.answer(f"❌ প্রিভিউ পাঠানো যায়নি: {str(ex)[:60]}", show_alert=True)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_ign:"))
    async def cb_dbm_ign(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if match_doc:
            match_doc["status"] = "ignored"
            await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        if ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        await _safe_update_msg(call.message, "🗑️ রিকোয়েস্টটি বাতিল ও রিমুভ করা হয়েছে।")
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_go:"))
    async def cb_dbm_go(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc:
            await call.answer("❌ ডেটা পাওয়া যায়নি!", show_alert=True)
            return
        if match_doc.get("status") == "done":
            await call.answer("✅ আরেকজন এডমিন ইতিমধ্যেই এটি আপলোড করে দিয়েছেন!", show_alert=True)
            return
        sel = match_doc.get("selected") or []
        if not sel:
            await call.answer("⚠️ অন্তত ১টি ফাইল সিলেক্ট করুন!", show_alert=True)
            return

        storage_id = main_ns.get("STORAGE_CHANNEL_ID")
        if not storage_id:
            await call.answer("❌ STORAGE_CHANNEL_ID সেট করা নেই!", show_alert=True)
            return

        await _safe_update_msg(call.message, "⏳ বাছাই করা ফাইলগুলো Storage Channel-এ কপি করা হচ্ছে...")
        await call.answer()

        copied_parts, sel_langs = [], []
        for idx in sel:
            if idx >= len(match_doc["files"]):
                continue
            f = match_doc["files"][idx]
            try:
                copied = await ctx.bot.copy_message(chat_id=storage_id, from_chat_id=f["channel_id"], message_id=f["message_id"])
                lt = f.get("lang_tag") or ""
                if lt and lt not in sel_langs:
                    sel_langs.append(lt)
                copied_parts.append({
                    "file_id": f["file_id"], "message_id": copied.message_id,
                    "file_size": f.get("file_size", 0), "duration": f.get("duration", 0),
                    "quality": f.get("quality", ""), "quality_rank": f.get("quality_rank", 0),
                    "file_name": f.get("file_name", ""), "caption": f.get("caption", "")
                })
                await asyncio.sleep(0.3)
            except Exception as ex:
                print(f"[SmartDB Copy Error] {ex}")

        if not copied_parts:
            await call.message.answer("❌ ফাইলগুলো কপি করা যায়নি! চ্যানেলে বটের পারমিশন চেক করুন।")
            return

        lang_summary = sel_langs[0] if len(sel_langs) == 1 else (" / ".join(sel_langs[:2]) if sel_langs else "")
        await state.update_data(
            dbm_req_id=req_id,
            dbm_req_uid=match_doc.get("req_user_id"),
            dbm_req_title=match_doc.get("req_title", "Untitled"),
            dbm_lang_tag=lang_summary,
            dbm_parts=copied_parts,
            dbm_from_missing=bool(match_doc.get("from_missing")),
            dbm_missing_g_key=match_doc.get("missing_g_key", ""),
            dbm_missing_admin_uid=match_doc.get("missing_admin_uid") or call.from_user.id,
            dbm_missing_poster_url=match_doc.get("missing_poster_url", "")
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🎬 Movie", callback_data="dbm_type:movie"),
                InlineKeyboardButton(text="📺 Web Series", callback_data="dbm_type:series")
            ],
            [
                InlineKeyboardButton(text="🎥 সাধারণ ভিডিও", callback_data="dbm_type:video"),
                InlineKeyboardButton(text="❌ বাতিল", callback_data="dbm_ign:" + req_id)
            ]
        ])
        lang_txt = f"\n🗣️ শনাক্তকৃত ভাষা: <b>{html.escape(lang_summary)}</b>" if lang_summary else ""
        msg_txt = f"✅ <b>{len(copied_parts)}টি ফাইল</b> প্রস্তুত!{lang_txt}\n\nএটি কোন ধরনের কনটেন্ট?"
        if call.message.photo:
            await call.message.answer(msg_txt, parse_mode="HTML", reply_markup=kb)
        else:
            await call.message.edit_text(msg_txt, parse_mode="HTML", reply_markup=kb)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_type:"))
    async def cb_dbm_type(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        ctype = call.data.split(":", 1)[1]
        await state.update_data(dbm_ctype=ctype, dbm_cat="", dbm_cat_name="", dbm_is18=False)
        cfg = await ctx.get_settings()
        cats = main_ns["get_cfg_categories"](cfg)
        btns, row = [], []
        for c in cats:
            prefix = "🔞 " if c.get("is_18") else "📂 "
            row.append(InlineKeyboardButton(text=f"{prefix}{c['name']}", callback_data=f"dbm_cat:{c['id']}"))
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([InlineKeyboardButton(text="🟡 Skip Category", callback_data="dbm_cat:skip")])
        await call.message.edit_text("📂 <b>Category</b> সিলেক্ট করুন:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_cat:"))
    async def cb_dbm_cat(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        cat_id = call.data.split(":", 1)[1]
        if cat_id != "skip":
            cfg = await ctx.get_settings()
            cats = main_ns["get_cfg_categories"](cfg)
            cat_obj = next((c for c in cats if c.get("id") == cat_id), None)
            if cat_obj:
                await state.update_data(dbm_cat=cat_obj["id"], dbm_cat_name=cat_obj["name"], dbm_is18=bool(cat_obj.get("is_18", False)))

        data = await state.get_data()
        await state.set_state(DbMatcherState.waiting_thumb)
        rows = []
        if data.get("dbm_missing_poster_url"):
            rows.append([InlineKeyboardButton(text="🖼️ TMDB পোস্টারটাই ব্যবহার করুন", callback_data="dbm_use_tmdb_thumb")])
        rows.append([InlineKeyboardButton(text="🟡 Skip Thumbnail", callback_data="dbm_skip_thumb")])
        await call.message.edit_text("🖼️ এখন মুভির <b>Thumbnail ছবি</b> পাঠান (অথবা নিচের বাটন চাপুন):", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        await call.answer()

    async def _ask_title_step(target_msg, state: FSMContext, edit_mode: bool):
        data = await state.get_data()
        sug_title = str(data.get("dbm_req_title") or "Untitled").strip()
        lang_tag = str(data.get("dbm_lang_tag") or "").strip()
        await state.set_state(DbMatcherState.waiting_title)

        rows = []
        if lang_tag and lang_tag.lower() not in sug_title.lower():
            titled_with_lang = f"{sug_title} ({lang_tag})"
            rows.append([InlineKeyboardButton(text=f"✅ \"{titled_with_lang[:30]}\" ব্যবহার করুন", callback_data="dbm_use_title_lang")])
            rows.append([InlineKeyboardButton(text=f"📝 \"{sug_title[:28]}\" (ভাষা ছাড়া)", callback_data="dbm_use_req_title")])
        else:
            rows.append([InlineKeyboardButton(text=f"✅ \"{sug_title[:28]}\" ব্যবহার করুন", callback_data="dbm_use_req_title")])

        kb = InlineKeyboardMarkup(inline_keyboard=rows)
        lang_note = f"\n🗣️ ভাষা: <b>{html.escape(lang_tag)}</b>" if lang_tag else ""
        txt = f"✏️ এখন মুভির <b>Title</b> লিখুন{lang_note}\n(অথবা নিচের রেডি বাটনে চাপুন):"
        if edit_mode:
            await target_msg.edit_text(txt, parse_mode="HTML", reply_markup=kb)
        else:
            await target_msg.reply(txt, parse_mode="HTML", reply_markup=kb)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_use_tmdb_thumb")
    async def cb_dbm_use_tmdb_thumb(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        p_url = str(data.get("dbm_missing_poster_url") or "").strip()
        if not p_url:
            await call.answer("পোস্টার পাওয়া যায়নি!", show_alert=True)
            return
        await call.message.edit_text("⏳ TMDB পোস্টার প্রসেসিং ও সেভ হচ্ছে...")
        await call.answer()
        thumb_url, fid, thumb_mid = "", "", None
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                r = await client.get(p_url)
                if r.status_code == 200 and len(r.content) > 1000:
                    raw_bytes = r.content
                    proc_bytes = await asyncio.to_thread(main_ns["process_image_bytes_to_webp"], raw_bytes)
                    try:
                        thumb_url = await main_ns["upload_to_any_cdn"](proc_bytes)
                    except Exception:
                        thumb_url = p_url
                    storage_id = main_ns.get("STORAGE_CHANNEL_ID")
                    if storage_id:
                        try:
                            sent_p = await ctx.bot.send_photo(storage_id, photo=BufferedInputFile(raw_bytes, filename="tmdb.jpg"))
                            fid = sent_p.photo[-1].file_id
                            thumb_mid = sent_p.message_id
                        except Exception:
                            pass
        except Exception:
            thumb_url = p_url
        await state.update_data(dbm_thumb=thumb_url or p_url, dbm_thumb_fid=fid, dbm_thumb_mid=thumb_mid)
        await _ask_title_step(call.message, state, edit_mode=True)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_skip_thumb")
    async def cb_dbm_skip_thumb(call: types.CallbackQuery, state: FSMContext):
        await state.update_data(dbm_thumb="", dbm_thumb_fid="", dbm_thumb_mid=None)
        await _ask_title_step(call.message, state, edit_mode=True)
        await call.answer()

    @ctx.bot_router.message(DbMatcherState.waiting_thumb, F.photo | F.document)
    async def handle_dbm_thumb(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        if message.photo:
            fid, is_p = message.photo[-1].file_id, True
        elif message.document and (message.document.mime_type or "").startswith("image/"):
            fid, is_p = message.document.file_id, False
        else:
            await message.reply("⚠️ অনুগ্রহ করে একটি ছবি পাঠান অথবা Skip চাপুন।")
            return

        wait_m = await message.reply("⏳ Thumbnail প্রসেসিং ও সেভ হচ্ছে...")
        try:
            thumb_url = await main_ns["process_and_upload_thumb"](fid)
        except Exception:
            thumb_url = ""

        storage_id = main_ns.get("STORAGE_CHANNEL_ID")
        thumb_mid = None
        if storage_id:
            try:
                if is_p:
                    c = await ctx.bot.copy_message(storage_id, message.chat.id, message.message_id)
                    thumb_mid = c.message_id
                else:
                    s = await ctx.bot.send_photo(storage_id, photo=fid)
                    fid, thumb_mid = s.photo[-1].file_id, s.message_id
            except Exception:
                pass

        await state.update_data(dbm_thumb=thumb_url, dbm_thumb_fid=fid, dbm_thumb_mid=thumb_mid)
        await _ask_title_step(wait_m, state, edit_mode=True)

    async def _publish_final_movie(target_msg, state: FSMContext, title: str, edit_mode: bool):
        data = await state.get_data()
        req_id = data.get("dbm_req_id", "")
        req_uid = data.get("dbm_req_uid")
        ctype = data.get("dbm_ctype", "movie")
        raw_parts = data.get("dbm_parts") or []
        from_missing = bool(data.get("dbm_from_missing"))
        m_g_key = str(data.get("dbm_missing_g_key") or "")
        m_admin_uid = data.get("dbm_missing_admin_uid")
        await state.clear()

        if not raw_parts:
            txt = "⚠️ কোনো ফাইল পাওয়া যায়নি!"
            await (target_msg.edit_text(txt) if edit_mode else target_msg.reply(txt))
            return

        upsert_movie = main_ns["upsert_movie_part"]
        clean_part = main_ns["clean_part_for_db"]
        fmt_title = main_ns["format_part_title"]

        if ctype == "movie":
            final_parts = []
            for p in raw_parts:
                final_parts, _, _ = upsert_movie(final_parts, clean_part({**p, "part_num": 1, "title": ""}), sort_parts=True)
        elif ctype == "series":
            append_series = main_ns["append_series_part"]
            sort_series = main_ns["sort_series_parts_order"]
            final_parts, cur_s, ep_cur = [], 1, 1
            for p in raw_parts:
                final_parts, _, cur_s, ep_cur = append_series(final_parts, p, "auto", cur_s, ep_cur)
            final_parts = sort_series(final_parts)
        else:
            final_parts = []
            for i, p in enumerate(raw_parts, start=1):
                item = dict(p)
                item["part_num"] = i
                item["title"] = fmt_title(ctype, i, item.get("quality", ""), item.get("file_size", 0))
                final_parts.append(clean_part(item))

        now = datetime.now(timezone.utc)
        last_v = await ctx.videos_col.find_one({"serial_num": {"$exists": True}}, sort=[("serial_num", -1)])
        next_serial = (last_v["serial_num"] + 1) if last_v else 1

        doc = {
            "serial_num": next_serial,
            "title": title,
            "content_type": ctype,
            "series_mode": "auto" if ctype == "series" else "",
            "category": data.get("dbm_cat", ""),
            "category_name": data.get("dbm_cat_name", ""),
            "is_18": bool(data.get("dbm_is18", False)),
            "thumbnail": data.get("dbm_thumb", ""),
            "thumb_file_id": data.get("dbm_thumb_fid", ""),
            "thumb_msg_id": data.get("dbm_thumb_mid"),
            "parts": final_parts,
            "protect_content": False,
            "is_published": True,
            "views": 0,
            "repost_count": 0,
            "last_viewed_at": now,
            "created_at": now,
            "original_created_at": now
        }
        res = await ctx.videos_col.insert_one(doc)
        vid_id = str(res.inserted_id)
        doc["_id"] = res.inserted_id
        ctx.clear_feed_cache()

        try:
            await main_ns["send_channel_notification"](doc)
        except Exception:
            pass

        if req_id:
            match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
            if match_doc:
                match_doc["status"] = "done"
                await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
            if ObjectId.is_valid(req_id):
                await requests_col.delete_one({"_id": ObjectId(req_id)})

        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        if p_cfg.get("notify_requester", True) and req_uid and ctx.mini_app_url:
            try:
                kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🟢 এখনই দেখুন (Watch Now)", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={vid_id}"))
                ]])
                await ctx.bot.send_message(
                    int(req_uid),
                    f"🎉 <b>সুখবর! আপনার রিকোয়েস্ট করা মুভিটি আপলোড হয়েছে!</b>\n\n🎬 <b>#{next_serial:02d} {html.escape(title)}</b>\n👇 নিচের বাটনে চাপ দিয়ে এখনই দেখুন:",
                    parse_mode="HTML", reply_markup=kb
                )
            except Exception:
                pass

        done_txt = (
            f"🎉 <b>সফলভাবে পোস্ট হয়েছে!</b>\n\n"
            f"🎬 <b>#{next_serial:02d} {html.escape(title)}</b>\n"
            f"📦 মোট ফাইল: <b>{len(final_parts)} টি</b>\n"
            f"✅ মিনি অ্যাপ ও নোটিফিকেশন চ্যানেলে পাঠানো হয়েছে!"
        )
        if edit_mode:
            await target_msg.edit_text(done_txt, parse_mode="HTML")
        else:
            await target_msg.reply(done_txt, parse_mode="HTML")

        # Auto-remove from Missing Year Queue and show next missing movie automatically!
        if from_missing and m_admin_uid:
            queue = list(await ctx.get_data("smart_db_matcher", f"missing_q_{m_admin_uid}", []) or [])
            if m_g_key:
                queue = [q for q in queue if q.get("g_key") != m_g_key]
            elif queue:
                queue.pop(0)
            await ctx.set_data("smart_db_matcher", f"missing_q_{m_admin_uid}", queue)
            await asyncio.sleep(0.8)
            await _show_next_missing_movie(int(m_admin_uid))

    @ctx.bot_router.callback_query(DbMatcherState.waiting_title, F.data == "dbm_use_title_lang")
    async def cb_dbm_use_title_lang(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        sug = str(data.get("dbm_req_title") or "Untitled").strip()
        lt = str(data.get("dbm_lang_tag") or "").strip()
        title = f"{sug} ({lt})" if (lt and lt.lower() not in sug.lower()) else sug
        await _publish_final_movie(call.message, state, title, edit_mode=True)
        await call.answer()

    @ctx.bot_router.callback_query(DbMatcherState.waiting_title, F.data == "dbm_use_req_title")
    async def cb_dbm_use_req_title(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        title = str(data.get("dbm_req_title") or "Untitled").strip()
        await _publish_final_movie(call.message, state, title, edit_mode=True)
        await call.answer()

    @ctx.bot_router.message(DbMatcherState.waiting_title, F.text)
    async def handle_dbm_title_text(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        title = message.text.strip()
        if len(title) < 2:
            await message.reply("⚠️ সঠিক টাইটেল লিখুন!")
            return
        await _publish_final_movie(message, state, title, edit_mode=False)

    # ---------------- BACKGROUND REQUEST WATCHER (EVERY 5s) ----------------
    async def _send_admin_alert(poster_url: str, txt: str, kb: InlineKeyboardMarkup):
        for aid in ctx.ADMIN_IDS:
            try:
                if poster_url:
                    await ctx.bot.send_photo(aid, photo=poster_url, caption=txt[:1000], parse_mode="HTML", reply_markup=kb)
                else:
                    await ctx.bot.send_message(aid, text=txt, parse_mode="HTML", reply_markup=kb)
            except Exception:
                try:
                    await ctx.bot.send_message(aid, text=txt, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass

    async def _request_watcher_loop():
        await asyncio.sleep(5)
        while True:
            try:
                enabled, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
                if enabled:
                    exp_mins = int(p_cfg.get("auto_expire_minutes") or 0)
                    if exp_mins > 0:
                        cutoff = datetime.now(timezone.utc) - timedelta(minutes=exp_mins)
                        await requests_col.delete_many({"dbm_checked": True, "created_at": {"$lte": cutoff}})

                    new_reqs = await requests_col.find({"dbm_checked": {"$ne": True}}).sort("created_at", -1).limit(5).to_list(5)
                    cfg = await ctx.get_settings() if new_reqs else None
                    for req in new_reqs:
                        r_title = (req.get("title") or "").strip()
                        r_uid = req.get("user_id")
                        r_name = req.get("name", "User")
                        poster_url = (req.get("poster_url") or "").strip()
                        tmdb_rating = req.get("tmdb_rating") or 0
                        req_id = str(req["_id"])
                        await requests_col.update_one({"_id": req["_id"]}, {"$set": {"dbm_checked": True}})

                        if len(r_title) < 2:
                            continue

                        await ctx.set_data("smart_db_matcher", f"reqmeta_{req_id}", {"user_id": r_uid, "name": r_name, "title": r_title})

                        kws = _extract_keywords(r_title)
                        already_live = None
                        if kws:
                            and_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in kws[:3]]
                            already_live = await ctx.videos_col.find_one({"is_published": {"$ne": False}, "$and": and_c})

                        if already_live:
                            if p_cfg.get("notify_requester", True) and r_uid and ctx.mini_app_url:
                                try:
                                    kb_u = InlineKeyboardMarkup(inline_keyboard=[[
                                        InlineKeyboardButton(text="🎬 এখনই দেখুন", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={str(already_live['_id'])}"))
                                    ]])
                                    await ctx.bot.send_message(int(r_uid), f"💡 <b>{html.escape(already_live['title'])}</b> ইতিমধ্যেই আমাদের অ্যাপে রয়েছে! 👇", parse_mode="HTML", reply_markup=kb_u)
                                except Exception:
                                    pass
                            kb_a = InlineKeyboardMarkup(inline_keyboard=[[
                                InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"),
                                InlineKeyboardButton(text="✅ ডান / রিমুভ", callback_data=f"dbm_done:{req_id}")
                            ]])
                            txt_a = f"📩 <b>নতুন মুভি রিকোয়েস্ট:</b>\n👤 {html.escape(r_name)} (<code>{r_uid}</code>)\n🎬 <b>{html.escape(r_title)}</b>\n\n💡 <i>অ্যাপে পাওয়া গেছে ও ইউজারকে পাঠানো হয়েছে।</i>"
                            await _send_admin_alert(poster_url, txt_a, kb_a)
                            continue

                        matches, req_lang = await _search_index_for_title(r_title, p_cfg, cfg)
                        rate_line = f" • ⭐ {tmdb_rating}" if tmdb_rating else ""
                        if matches:
                            files_data = _serialize_matched_files(matches)
                            match_doc = {
                                "req_id": req_id, "req_user_id": r_uid, "req_user_name": r_name,
                                "req_title": r_title, "req_lang": req_lang,
                                "files": files_data, "selected": list(range(len(files_data))), "status": "pending"
                            }
                            await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
                            await requests_col.update_one({"_id": req["_id"]}, {"$set": {"dbm_match_count": len(files_data)}})

                            langs_found = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
                            kb = InlineKeyboardMarkup(inline_keyboard=[
                                [InlineKeyboardButton(text=f"🔍 ভাষা ও ফাইল যাচাই ({len(files_data)} টি)", callback_data=f"dbm_open:{req_id}")],
                                [
                                    InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"),
                                    InlineKeyboardButton(text="❌ ডিলিট", callback_data=f"dbm_ign:{req_id}")
                                ]
                            ])
                            alert_txt = (
                                f"📩 <b>নতুন মুভি রিকোয়েস্ট ম্যাচ পাওয়া গেছে!</b>\n\n"
                                f"👤 ইউজার: <b>{html.escape(r_name)}</b> (<code>{r_uid}</code>)\n"
                                f"🎬 খুঁজেছে: <b>{html.escape(r_title)}</b>{rate_line}\n"
                                f"📦 পাওয়া গেছে: <b>{len(files_data)}টি Video ফাইল</b>\n"
                                f"🗣️ ভাষা: <b>{html.escape(langs_found or '❓ অজানা')}</b>\n\n"
                                f"যাচাই করে ১ ক্লিকে পোস্ট করতে নিচের বাটনে চাপুন 👇"
                            )
                        else:
                            kb = InlineKeyboardMarkup(inline_keyboard=[
                                [
                                    InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"),
                                    InlineKeyboardButton(text="🔄 আবার খুঁজুন", callback_data=f"dbm_recheck:{req_id}")
                                ],
                                [InlineKeyboardButton(text="✅ ডান / মুছে দিন", callback_data=f"dbm_done:{req_id}")]
                            ])
                            alert_txt = (
                                f"📩 <b>নতুন মুভি রিকোয়েস্ট এসেছে!</b>\n\n"
                                f"👤 ইউজার: <b>{html.escape(r_name)}</b> (<code>{r_uid}</code>)\n"
                                f"🎬 চেয়েছে: <b>{html.escape(r_title)}</b>{rate_line}\n"
                                f"⚠️ আপনার ডাটাবেস চ্যানেলের ইনডেক্সে এখনো কোনো ম্যাচ পাওয়া যায়নি।"
                            )

                        await _send_admin_alert(poster_url, alert_txt, kb)
            except Exception as e:
                print(f"[SmartDB Watcher Error] {e}")
            await asyncio.sleep(5)

    setup._start_scan_bg = _start_scan_bg
    setup._watcher_fn = _request_watcher_loop
    setup._index_col = index_col

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    widget_html = """
    <button id="plgDbmReqListBtn" class="w-full py-3 rounded-2xl glass border border-purple-400/35 text-xs font-bold text-purple-300 active:scale-[0.98] transition">
      📋 সব মুভি রিকোয়েস্ট লিস্ট দেখুন
    </button>
    """
    widget_script = """
    async function openDbmRequestListModal() {
      VVPlugin.openModal('📋 রিকোয়েস্ট লিস্ট', '<p class="text-xs text-gray-400 text-center py-6">লোড হচ্ছে...</p>');
      try {
        const res = await VVPlugin.api('/api/p/smart_db_matcher/requests');
        const items = res.items || [];
        const isAdm = Boolean(res.is_admin);
        const expNote = res.auto_expire_minutes > 0
          ? `<div class="text-[10px] text-amber-300 bg-amber-500/10 border border-amber-400/20 px-2.5 py-1.5 rounded-xl">⏳ রিকোয়েস্টগুলো ${res.auto_expire_minutes} মিনিট পর অটোমেটিক ক্লিয়ার হয়</div>`
          : '';
        const admClearAll = (isAdm && items.length)
          ? `<button id="dbmAdmClearAllBtn" class="w-full py-2 rounded-xl bg-rose-500/20 border border-rose-400/35 text-rose-300 text-xs font-bold">🧹 সব রিকোয়েস্ট ক্লিয়ার করুন</button>`
          : '';
        const rows = items.length ? items.map(r => `
          <div class="p-2.5 rounded-xl bg-black/40 border border-white/10 flex items-center justify-between gap-2.5">
            ${r.poster_url ? `<img src="${VVPlugin.esc(r.poster_url)}" class="w-9 h-12 rounded-lg object-cover shrink-0 border border-white/10"/>` : ''}
            <div class="min-w-0 flex-1">
              <div class="text-xs font-bold text-white truncate">🎬 ${VVPlugin.esc(r.title)}</div>
              <div class="text-[10px] text-gray-400">👤 ${VVPlugin.esc(r.name)} • ${VVPlugin.esc(r.age)}${r.matched > 0 ? ` • <span class="text-emerald-400">📦 ${r.matched} টি ম্যাচ</span>` : ''}</div>
            </div>
            ${isAdm ? `<button data-dbm-del="${VVPlugin.esc(r.id)}" class="px-2 py-1 rounded-lg bg-rose-500/20 text-rose-300 text-[11px] font-bold shrink-0">🗑️</button>` : ''}
          </div>
        `).join('') : '<p class="text-xs text-gray-400 text-center py-6">বর্তমানে কোনো পেন্ডিং রিকোয়েস্ট নেই।</p>';

        const body = document.getElementById('pluginModalBody');
        if (!body) return;
        body.innerHTML = `
          ${expNote}
          ${admClearAll}
          <div class="space-y-2 max-h-64 overflow-y-auto">${rows}</div>
          <button id="dbmNewReqFromListBtn" class="w-full py-2.5 rounded-xl bg-gradient-to-r from-purple-500 to-pink-500 text-white text-xs font-bold">+ নতুন মুভি রিকোয়েস্ট করুন</button>
        `;

        if (isAdm) {
          const clrBtn = document.getElementById('dbmAdmClearAllBtn');
          if (clrBtn) {
            clrBtn.onclick = async () => {
              await VVPlugin.api('/api/p/smart_db_matcher/requests/clear', 'POST', {
                initData: window.Telegram.WebApp.initData, req_id: 'all'
              });
              VVPlugin.showToast('সব রিকোয়েস্ট ক্লিয়ার হয়েছে!', 'success');
              openDbmRequestListModal();
            };
          }
          body.querySelectorAll('[data-dbm-del]').forEach(b => {
            b.onclick = async () => {
              await VVPlugin.api('/api/p/smart_db_matcher/requests/clear', 'POST', {
                initData: window.Telegram.WebApp.initData, req_id: b.getAttribute('data-dbm-del')
              });
              openDbmRequestListModal();
            };
          });
        }
        const addBtn = document.getElementById('dbmNewReqFromListBtn');
        if (addBtn) {
          addBtn.onclick = () => {
            VVPlugin.closeModal();
            if (typeof openRequestModal === 'function') openRequestModal();
          };
        }
      } catch (e) {
        VVPlugin.showToast(e.message, 'error');
      }
    }

    const profBtn = document.getElementById('plgDbmReqListBtn');
    if (profBtn) profBtn.onclick = openDbmRequestListModal;

    const reqCard = document.querySelector('#requestModal .glass');
    if (reqCard && !document.getElementById('dbmReqModalListBtn')) {
      const listBtn = document.createElement('button');
      listBtn.id = 'dbmReqModalListBtn';
      listBtn.className = 'w-full py-2.5 rounded-2xl bg-white/10 border border-white/10 text-xs font-bold text-cyan-300 active:scale-[0.98] transition';
      listBtn.innerText = '📋 পেন্ডিং রিকোয়েস্ট লিস্ট দেখুন';
      listBtn.onclick = () => {
        if (typeof goBackOneStep === 'function') goBackOneStep();
        setTimeout(openDbmRequestListModal, 120);
      };
      reqCard.appendChild(listBtn);
    }
    """
    return {"slot": "profile_tools", "html": widget_html, "script": widget_script}

async def on_startup(ctx):
    index_col = setup._index_col
    try:
        await index_col.create_index([("channel_id", 1), ("message_id", 1)], unique=True)
        await index_col.create_index("search_text")
        await index_col.create_index("year")
        await index_col.create_index([("search_text", "text")], name="search_text_txt")
    except Exception:
        pass

    asyncio.create_task(setup._watcher_fn())

    job = await ctx.get_data("smart_db_matcher", "scan_job", {})
    if isinstance(job, dict) and job.get("active") and job.get("cur_id", 1) <= job.get("end_id", 0):
        print(f"[SmartDB] Resuming channel scan {job.get('channel_id')} from #{job.get('cur_id')}")
        setup._start_scan_bg(job)
