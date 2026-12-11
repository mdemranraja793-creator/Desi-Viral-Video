import io, re, json, html, time, base64, asyncio, secrets, functools, urllib.parse
from datetime import datetime, timedelta, timezone
import httpx
from bson import ObjectId
from fastapi import Request, HTTPException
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
    "name": "🎙️ Jarvis v5.6 (Full Control, Promo Fix & Fraud Guard)",
    "version": "5.6",
    "description": "সঠিক #profileView প্রোমো বক্স, Jarvis থেকে /missing <সাল>, ফেক-রেফার চেক, কয়েন/VIP/পোস্ট কনফার্ম, স্থায়ী মেমরি ও DM মুভি লিংক।",
    "default_enabled": True,
    "ui_slot": "header",
    "config_schema": [
        {"key": "enable_live_voice", "label": "🎙️ Admin Live Voice Call চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "enable_chat_cards", "label": "💬 চ্যাটে ক্লিকেবল মুভি কার্ড ও অটো-রিকোয়েস্ট দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_dm_ai", "label": "🤖 বট DM-এ ইউজার মুভি লিংক ও Jarvis চালু?", "type": "boolean", "default": True},
        {"key": "enable_promo_system", "label": "🎁 শুধুমাত্র প্রোফাইলের ভেতর প্রোমো কোড দেখাবে?", "type": "boolean", "default": True},
        {"key": "proactive_care", "label": "💖 নিজে থেকেই বসের খোঁজ ও গুরুত্বপূর্ণ অ্যালার্ট পাঠাবে?", "type": "boolean", "default": True},
        {"key": "dm_auto_delete_sec", "label": "⏳ বট DM মুভি রেজাল্ট কত সেকেন্ড পর ডিলিট হবে?", "type": "number", "default": 60},
        {"key": "daily_morning_report", "label": "☀️ প্রতিদিন সকাল ৯:৩০-এ AI রিপোর্ট পাঠাবে?", "type": "boolean", "default": False},
        {"key": "voice_name", "label": "মেয়ে কণ্ঠ (bn-BD-NabanitaNeural বা bn-IN-TanishaaNeural)", "type": "text", "default": "bn-BD-NabanitaNeural"}
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_CHAT_CARDS_MAP, _LIVE_MEMORY, _PENDING_CONFIRMS, _DM_REQ_TOKENS = {}, {}, {}, {}

STOP_WORDS = {
    "movie", "movies", "film", "full", "hd", "download", "video", "series", "web", "season", "episode",
    "please", "plz", "pls", "vai", "bhai", "bro", "sir", "ache", "ase", "naki", "dao", "den", "chai",
    "kothay", "dekhbo", "lagbe", "pabo", "link", "ta", "ti", "ekta", "kono", "ki", "kore", "hobe", "din",
    "amar", "amake", "part", "chapter", "new", "মুভি", "মুভিটা", "ভিডিও", "ভিডিওটা", "সিরিজ", "সিরিজটা",
    "আছে", "নাকি", "দাও", "দেন", "চাই", "ভাই", "কোথায়", "দেখব", "দেখবো", "প্লিজ", "একটা", "ভালো",
    "নতুন", "ফুল", "লিংক", "লাগবে", "পাবো", "হবে", "দিন", "আমার", "আমাকে", "কোনো", "কি", "পার্ট"
}
HINT_WORDS = {"hindi", "hin", "bangla", "bengali", "english", "eng", "tamil", "telugu", "malayalam", "kannada", "korean", "dual", "audio", "dubbed", "sub", "esub", "4k", "1080p", "720p", "480p", "360p", "হিন্দি", "বাংলা", "ইংলিশ", "ডাবিং"}

def _split_query_words(text: str) -> tuple:
    s = re.sub(r"[?!.,।@#$%^&*()_\-+=\[\]{}:;\"'<>~`/\\|]+", " ", (text or "").lower())
    core, hints = [], []
    for w in s.split():
        if w in STOP_WORDS: continue
        if w in HINT_WORDS: hints.append(w)
        elif len(w) >= 2 or w.isdigit(): core.append(w)
    return core[:5], hints[:3]

def _clean_search_words(text: str) -> list:
    return _split_query_words(text)[0]

def _norm_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9\u0980-\u09ff]+", "", (text or "").lower())

def _sanitize_mongo(obj):
    if isinstance(obj, dict):
        if set(obj.keys()) == {"$oid"} and ObjectId.is_valid(str(obj["$oid"])): return ObjectId(str(obj["$oid"]))
        if set(obj.keys()) == {"$hours_ago"}: return datetime.now(timezone.utc) - timedelta(hours=float(obj["$hours_ago"]))
        if set(obj.keys()) == {"$days_ago"}: return datetime.now(timezone.utc) - timedelta(days=float(obj["$days_ago"]))
        if set(obj.keys()) == {"$date"}:
            try: return datetime.fromisoformat(str(obj["$date"]).replace("Z", "+00:00"))
            except Exception: return obj
        return {k: (ObjectId(v) if k == "_id" and isinstance(v, str) and ObjectId.is_valid(v) else _sanitize_mongo(v)) for k, v in obj.items()}
    if isinstance(obj, list): return [_sanitize_mongo(x) for x in obj]
    return obj

async def _text_to_female_voice_mp3(text: str, voice_name: str = "bn-BD-NabanitaNeural") -> bytes:
    clean = re.sub(r"\s+", " ", re.sub(r"[*_`#\[\]<>|•]+", " ", re.sub(r"https?://\S+", "", text or ""))).strip()[:650]
    if not clean: return b""
    if HAS_EDGE_TTS:
        async def _run_edge():
            comm = edge_tts.Communicate(clean, voice_name.strip() or "bn-BD-NabanitaNeural", rate="+5%", pitch="+2Hz")
            chunks = [c["data"] async for c in comm.stream() if c.get("type") == "audio"]
            return b"".join(chunks)
        try:
            data = await asyncio.wait_for(_run_edge(), timeout=12.0)
            if len(data) > 500: return data
        except Exception as ex: print(f"[EdgeTTS Warn] {ex}")
    try:
        parts, cur = [], ""
        for w in clean.split():
            if len(cur) + len(w) + 1 <= 170: cur = f"{cur} {w}".strip()
            else:
                if cur: parts.append(cur)
                cur = w
        if cur: parts.append(cur)
        out = []
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            for p in parts[:4]:
                r = await client.get(f"https://translate.google.com/translate_tts?ie=UTF-8&q={urllib.parse.quote(p)}&tl=bn&client=tw-ob", headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and len(r.content) > 400: out.append(r.content)
        return b"".join(out)
    except Exception: return b""

async def _transcribe_audio_with_ai(audio_bytes: bytes, mime_type: str, cfg: dict, main_ns: dict) -> str:
    loaded = main_ns.get("LOADED_PLUGINS") or {}
    if "gemini_ai" in loaded:
        gem_mod = loaded["gemini_ai"]["module"]
        p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
        gem_keys = gem_mod._parse_keys(p_saved.get("gemini_keys", ""))
        if gem_keys:
            b64_a = base64.b64encode(audio_bytes).decode("ascii")
            models = list(dict.fromkeys([str(p_saved.get("preferred_model") or "gemini-2.5-flash").strip(), "gemini-2.5-flash", "gemini-flash-latest"]))
            async with httpx.AsyncClient(timeout=15.0) as client:
                for key in gem_keys[:2]:
                    for mdl in models:
                        try:
                            r = await client.post(
                                f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent",
                                headers={"Content-Type": "application/json", "X-goog-api-key": key},
                                json={"contents": [{"role": "user", "parts": [{"text": "Transcribe ONLY exact Bangladeshi Bengali/English spoken words. If silent, return EMPTY."}, {"inline_data": {"mime_type": mime_type, "data": b64_a}}]}], "generationConfig": {"temperature": 0.0, "maxOutputTokens": 250}}
                            )
                            if r.status_code == 200:
                                parts = (((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
                                txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                                if txt and txt.upper() != "EMPTY" and not re.search(r"[þðæøåÞÐÆØÅ¿¡]", txt): return txt
                        except Exception: pass
    groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip() and k != "__gemini_fallback__"]
    if groq_keys:
        ext = "ogg" if "ogg" in mime_type else ("mp4" if "mp4" in mime_type else "webm")
        bn_prompt = "বাংলাদেশে কথা হচ্ছে। গিফট, কয়েন, ভিআইপি, ইউজার, চ্যানেল, পোস্ট, ব্রডকাস্ট, প্রোমো কোড, মিসিং মুভি, সুমি।"
        async with httpx.AsyncClient(timeout=15.0) as client:
            for key in groq_keys[:2]:
                for w_mdl in ("whisper-large-v3", "whisper-large-v3-turbo"):
                    try:
                        r = await client.post("https://api.groq.com/openai/v1/audio/transcriptions", headers={"Authorization": f"Bearer {key}"}, data={"model": w_mdl, "language": "bn", "temperature": "0", "prompt": bn_prompt}, files={"file": (f"voice.{ext}", audio_bytes, mime_type)})
                        if r.status_code == 200:
                            txt = (r.json() or {}).get("text", "").strip()
                            if txt and txt != bn_prompt and not re.search(r"[þðæøåÞÐÆØÅ¿¡]", txt): return txt
                    except Exception: pass
    return ""

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_trigger_ai = main_ns.get("maybe_trigger_ai_reply")
    orig_cleanup_spam = main_ns.get("cleanup_spam")
    db = ctx.users_col.database
    requests_col, withdraw_col, index_col, analytics_col, silent_col, promos_col = db["video_requests"], db["withdraw_requests"], db["channel_index"], db["ad_analytics"], db["silent_searches"], db["abm_promos"]
    COL_MAP = {"users": ctx.users_col, "videos": ctx.videos_col, "settings": ctx.settings_col, "chat": ctx.chat_col, "requests": requests_col, "withdraws": withdraw_col, "index": index_col, "analytics": analytics_col, "silent_searches": silent_col, "promos": promos_col}

    def _get_col(cname: str, all_cols: list):
        col = COL_MAP.get(cname)
        if col is None and cname in all_cols: col = db[cname]
        return col

    def _clear_user_cache(uid: int):
        fn = getattr(ctx, "clear_user_cache", None) or main_ns.get("clear_user_cache")
        if callable(fn):
            try: fn(uid)
            except Exception: pass
        uc = main_ns.get("USER_CACHE")
        if isinstance(uc, dict): uc.pop(uid, None); uc.pop(str(uid), None)

    def _serialize_card(d: dict) -> dict:
        vid_id = str(d["_id"])
        bot_u = (main_ns.get("BOT_USERNAME") or ctx.bot_username or "").strip()
        return {"kind": "movie", "id": vid_id, "serial": d.get("serial_num", 0), "title": d.get("title", ""), "thumbnail": d.get("thumbnail", ""), "parts_count": len(d.get("parts") or []), "tg_url": f"https://t.me/{bot_u}?start=vid_{vid_id}" if bot_u else ""}

    async def _find_movies_anywhere(query: str, cfg: dict, allow_18: bool = False, limit: int = 3) -> list:
        q = (query or "").strip()
        if len(q) < 2: return []
        base_f = {"is_published": {"$ne": False}}
        if not allow_18: base_f["is_18"] = {"$ne": True}
        m_ser = re.search(r"#(\d{1,5})\b", q)
        if m_ser or q.isdigit():
            doc = await ctx.videos_col.find_one({**base_f, "serial_num": int(m_ser.group(1) if m_ser else q)})
            if doc: return [_serialize_card(doc)]
        core_words, hint_words = _split_query_words(q)
        strong_words, num_words = [w for w in core_words if len(w) >= 2 and not w.isdigit()], [w for w in core_words if w.isdigit()]
        if not strong_words: return []
        docs = await ctx.videos_col.find({**base_f, "$and": [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in core_words[:4]]}).sort("created_at", -1).limit(12).to_list(12)
        if not docs:
            q_comp = _norm_alnum("".join(core_words))
            all_docs = await ctx.videos_col.find(base_f, {"serial_num": 1, "title": 1, "thumbnail": 1, "parts": 1, "views": 1}).sort("created_at", -1).limit(400).to_list(400)
            scored = []
            for d in all_docs:
                t_raw = d.get("title") or ""
                t_norm, t_low = _norm_alnum(t_raw), t_raw.lower()
                if num_words and not all(nw in t_norm for nw in num_words): continue
                hs = sum(1 for h in hint_words if h in t_low)
                if q_comp and len(q_comp) >= 3 and q_comp in t_norm: scored.append((10 + hs, d.get("views", 0), d))
                elif all(_norm_alnum(w) in t_norm for w in strong_words): scored.append((5 + hs, d.get("views", 0), d))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            docs = [x[2] for x in scored[:limit]]
        elif hint_words and len(docs) > 1:
            docs.sort(key=lambda d: (sum(1 for h in hint_words if h in (d.get("title") or "").lower()), d.get("views", 0)), reverse=True)
        if not docs and cfg.get("groq_api_keys") and (any(ord(c) > 127 for c in q) or len(strong_words) == 1):
            ai_s = main_ns.get("ai_smart_movie_search")
            if callable(ai_s):
                try:
                    ai_docs = (await ai_s(" ".join(core_words), allow_18=allow_18, cfg=cfg))[:limit]
                    if num_words: ai_docs = [d for d in ai_docs if all(nw in _norm_alnum(d.get("title", "")) for nw in num_words)]
                    docs = ai_docs
                except Exception: pass
        return [_serialize_card(d) for d in docs[:limit]]

    # ---------------- 1) LIVE CHAT CARDS + PROMO REDEEM API ----------------
    async def smart_get_cached_chat_messages():
        cc = main_ns.get("CHAT_CACHE")
        if isinstance(cc, dict) and cc.get("data") is not None and time.time() < cc.get("expires", 0): return cc["data"]
        docs = await ctx.chat_col.find().sort("created_at", -1).limit(50).to_list(50); docs.reverse()
        msgs = []
        for d in docs:
            cards = d.get("cards") or _CHAT_CARDS_MAP.get(d.get("text", "")) or []
            if not cards and d.get("role") == "ai":
                s_nums = [int(x) for x in re.findall(r"#(\d{1,5})\b", d.get("text") or "")][:2]
                if s_nums: cards = [_serialize_card(sd) for sd in await ctx.videos_col.find({"serial_num": {"$in": s_nums}, "is_published": {"$ne": False}, "is_18": {"$ne": True}}).to_list(2)]
            msgs.append({"id": str(d["_id"]), "user_id": d["user_id"], "name": d.get("name", "User"), "role": d.get("role", "user"), "avatar": d.get("avatar", ""), "reply_to_name": d.get("reply_to_name", ""), "reply_to_text": d.get("reply_to_text", ""), "text": d.get("text", ""), "cards": cards, "ts": d["created_at"].replace(tzinfo=timezone.utc).isoformat()})
        if isinstance(cc, dict): cc["data"], cc["expires"] = msgs, time.time() + 4
        return msgs

    async def smart_maybe_trigger_ai_reply(user_name: str, user_text: str):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_chat_cards", True): return await orig_trigger_ai(user_name, user_text)
        lock = main_ns["get_ai_lock"]()
        if lock.locked(): return
        async with lock:
            try:
                cfg = await main_ns["get_cached_settings"]()
                if not cfg.get("chat_enabled", True) or not cfg.get("ai_chat_enabled", True): return
                keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
                if not keys: return
                ai_state = main_ns["AI_STATE"]
                if (time.time() - ai_state["last_reply_ts"]) < max(3, int(cfg.get("ai_cooldown_sec", 8))): return
                bot_name = (cfg.get("ai_bot_name") or "সুমি").strip()
                found_cards = await _find_movies_anywhere(user_text, cfg, allow_18=False, limit=2) if (_clean_search_words(user_text) and len(user_text.strip()) >= 2) else []
                cat = await main_ns["get_catalog_for_ai"](include_18=False)
                cat_txt = ", ".join(f"#{c['serial']} {c['title']}" for c in cat[:35])
                rec = await ctx.chat_col.find().sort("created_at", -1).limit(6).to_list(6); rec.reverse()
                hist = [{"role": "assistant" if d.get("role") == "ai" else "user", "content": d.get("text", "") if d.get("role") == "ai" else f"[{d.get('name', 'User')}]: {d.get('text', '')}"} for d in rec if (d.get("text") or "").strip()] or [{"role": "user", "content": f"[{user_name}]: {user_text}"}]
                f_info = ", ".join(f"#{c['serial']} {c['title']}" for c in found_cards) if found_cards else "None"
                sys_p = f"You are '{bot_name}', a warm Bangladeshi girl in a movie app chat. Style: {cfg.get('ai_bot_style', 'মিষ্টি ও মজার')}. Matched: [{f_info}]. Catalog: [{cat_txt}]. Start with @{user_name}, reply warmly in Bengali (1-2 lines). If Matched!=None (or found #serial in Catalog), say tap link/card below. If missing movie requested, say tap Request below + [REQ: name]. Casual chat -> no [REQ]."
                ai_reply, _, _ = await main_ns["call_groq_chat"](keys, sys_p, hist, max_tokens=350, temperature=0.85)
                if not ai_reply: return
                req_tag = ""
                m_req = re.search(r"\[REQ:\s*([^\]]+)\]", ai_reply, flags=re.I)
                if m_req: req_tag, ai_reply = m_req.group(1).strip()[:60], re.sub(r"\s*\[REQ:[^\]]*\]", "", ai_reply, flags=re.I).strip()
                ai_reply = re.sub(r"^\[.*?\]:\s*", "", ai_reply).strip()
                if not ai_reply.startswith(f"@{user_name}"): ai_reply = f"@{user_name} {ai_reply}".strip()
                ai_reply = ai_reply[:360]
                if not found_cards:
                    s_nums = [int(s) for s in re.findall(r"#(\d{1,5})\b", ai_reply)][:2]
                    if s_nums: found_cards = [_serialize_card(sd) for sd in await ctx.videos_col.find({"serial_num": {"$in": s_nums}, "is_published": {"$ne": False}, "is_18": {"$ne": True}}).to_list(2)]
                cards_payload = found_cards[:2] if found_cards else []
                if not cards_payload and (req_tag or any(p in ai_reply.lower() for p in ("আপলোড হয়নি", "নেই", "নাই", "রিকোয়েস্ট", "পাওয়া যায়নি", "আসেনি", "request")) or any(h in user_text.lower() for h in ("মুভি", "সিরিজ", "movie", "series", "চাই", "দাও", "আছে", "নাকি", "link", "chai", "লাগবে"))):
                    cq = req_tag or (" ".join(_clean_search_words(user_text)) or user_text[:40])
                    if len(cq.strip()) >= 2: cards_payload = [{"kind": "request", "query": cq.strip()}]
                await ctx.chat_col.insert_one({"user_id": -1, "name": bot_name[:28], "role": "ai", "avatar": (cfg.get("ai_bot_avatar") or "").strip(), "reply_to_name": user_name[:28], "reply_to_text": user_text[:80], "text": ai_reply, "cards": cards_payload, "created_at": datetime.now(timezone.utc)})
                if cards_payload:
                    if len(_CHAT_CARDS_MAP) > 150: _CHAT_CARDS_MAP.clear()
                    _CHAT_CARDS_MAP[ai_reply] = cards_payload
                ai_state["last_reply_ts"] = time.time(); ctx.clear_chat_cache()
            except Exception as ex: print(f"[AIBotMaster Chat Error] {ex}")

    if callable(orig_trigger_ai): main_ns["maybe_trigger_ai_reply"] = smart_maybe_trigger_ai_reply
    main_ns["get_cached_chat_messages"] = smart_get_cached_chat_messages

    @ctx.api_router.post("/ai_bot_master/quick-request")
    async def api_chat_quick_request(request: Request):
        b = await request.json(); tu = ctx.verify_telegram_init_data(b.get("initData", ""))
        t = str(b.get("title") or "").strip()[:120]
        if len(t) < 2: raise HTTPException(400, "সঠিক নাম দিন!")
        await requests_col.insert_one({"user_id": tu["id"], "name": tu.get("first_name", "User"), "title": t, "created_at": datetime.now(timezone.utc)})
        return {"ok": True}

    @ctx.api_router.post("/ai_bot_master/redeem-promo")
    async def api_redeem_promo(request: Request):
        b = await request.json(); tu = ctx.verify_telegram_init_data(b.get("initData", ""))
        uid, code = tu["id"], re.sub(r"\s+", "", str(b.get("code") or "")).upper()
        if len(code) < 3: raise HTTPException(400, "সঠিক প্রোমো কোড দিন!")
        now = datetime.now(timezone.utc)
        p = await promos_col.find_one({"code": code, "active": True})
        if not p: raise HTTPException(404, "❌ প্রোমো কোডটি ভুল বা মেয়াদ শেষ!")
        if p.get("expires_at") and p["expires_at"].replace(tzinfo=timezone.utc) < now: raise HTTPException(400, "⏳ প্রোমো কোডটির মেয়াদ শেষ হয়ে গেছে!")
        if uid in (p.get("used_by") or []): raise HTTPException(400, "⚠️ আপনি এই কোডটি ইতিমধ্যেই ব্যবহার করেছেন!")
        upd = await promos_col.find_one_and_update(
            {"_id": p["_id"], "active": True, "used_by": {"$ne": uid}, "$expr": {"$lt": ["$uses", "$max_uses"]}},
            {"$inc": {"uses": 1}, "$addToSet": {"used_by": uid}}
        )
        if not upd: raise HTTPException(400, "😔 দুঃখিত, এই প্রোমো কোডের লিমিট শেষ হয়ে গেছে!")
        coins, vdays = int(p.get("coins") or 0), int(p.get("vip_days") or 0)
        u_doc = await ctx.users_col.find_one({"user_id": uid}) or {}
        u_upd = {}
        if coins > 0: u_upd["$inc"] = {"coins": coins}
        if vdays > 0:
            cur_v = u_doc.get("vip_until")
            base = cur_v.replace(tzinfo=timezone.utc) if (cur_v and cur_v.replace(tzinfo=timezone.utc) > now) else now
            u_upd["$set"] = {"vip_until": base + timedelta(days=vdays)}
        if u_upd: await ctx.users_col.update_one({"user_id": uid}, u_upd)
        _clear_user_cache(uid)
        fresh_u = await ctx.users_col.find_one({"user_id": uid}) or {}
        is_vip_now = bool(fresh_u.get("vip_until") and fresh_u["vip_until"].replace(tzinfo=timezone.utc) > now)
        parts_msg = ([f"{coins} কয়েন"] if coins > 0 else []) + ([f"{vdays} দিনের VIP"] if vdays > 0 else [])
        return {"ok": True, "coins": int(fresh_u.get("coins") or 0), "is_vip": is_vip_now, "msg": f"🎉 অভিনন্দন! আপনি {' ও '.join(parts_msg) or 'বোনাস'} পেয়েছেন!"}

    # ---------------- 2) CHANNEL DISCOVERY + SAFE CONFIRMATION TOOLS ----------------
    async def _discover_channels(cfg: dict) -> list:
        ch_set = []
        for s in (await ctx.get_data("ai_bot_master", "saved_channels", []) or []):
            if s and s not in ch_set: ch_set.append(str(s).strip())
        for k, v in (cfg or {}).items():
            if "channel" in str(k).lower():
                if isinstance(v, list):
                    for it in v:
                        cid = it.get("id") if isinstance(it, dict) else str(it).strip()
                        if cid and cid not in ch_set: ch_set.append(cid)
                elif isinstance(v, str) and v.strip() and v.strip() not in ch_set: ch_set.append(v.strip())
        return ch_set

    async def _run_db_query(cmd: dict) -> str:
        cname = str(cmd.get("collection") or "").strip().lower()
        all_cols = await db.list_collection_names()
        if cname == "list_collections": return json.dumps(all_cols, ensure_ascii=False)
        col = _get_col(cname, all_cols)
        if col is None: return f"Error: unknown collection '{cname}'."
        op = str(cmd.get("op") or "find").lower()
        try:
            if op == "count": return json.dumps({"count": await col.count_documents(_sanitize_mongo(cmd.get("filter") or {}))}, ensure_ascii=False)
            if op == "aggregate":
                clean_p = [st for st in _sanitize_mongo(cmd.get("pipeline") or []) if isinstance(st, dict) and not any(k in st for k in ("$out", "$merge"))]
                if not any("$limit" in st for st in clean_p): clean_p.append({"$limit": 15})
                return json.dumps(await col.aggregate(clean_p).to_list(15), default=str, ensure_ascii=False)[:2400]
            flt, proj = _sanitize_mongo(cmd.get("filter") or {}), cmd.get("projection")
            if not proj and cname == "videos": proj = {"serial_num": 1, "title": 1, "category_name": 1, "views": 1, "is_published": 1, "thumbnail": 1, "protect_content": 1, "created_at": 1}
            elif not proj and cname == "users": proj = {"user_id": 1, "name": 1, "coins": 1, "total_refs": 1, "vip_until": 1, "chat_muted": 1, "is_blocked": 1, "last_ip": 1, "last_active": 1}
            elif not proj and cname == "settings": proj = {"groq_api_keys": 0}
            cur = col.find(flt, proj)
            if isinstance(cmd.get("sort"), list) and cmd["sort"]: cur = cur.sort([(s[0], int(s[1])) for s in cmd["sort"]])
            elif isinstance(cmd.get("sort"), dict) and cmd["sort"]: cur = cur.sort(list(cmd["sort"].items()))
            lim = min(15, max(1, int(cmd.get("limit") or 8)))
            return json.dumps(await cur.limit(lim).to_list(lim), default=str, ensure_ascii=False)[:2400]
        except Exception as ex: return f"DB Query Error: {ex}"

    async def _run_db_write(cmd: dict) -> tuple:
        cname = str(cmd.get("collection") or "").strip().lower()
        all_cols = await db.list_collection_names()
        col = _get_col(cname, all_cols)
        if col is None: return f"Error: unknown collection '{cname}'.", None, False
        op = str(cmd.get("op") or "update_one").lower()
        flt, upd, doc = _sanitize_mongo(cmd.get("filter") or {}), _sanitize_mongo(cmd.get("update") or {}), _sanitize_mongo(cmd.get("document") or {})
        if cname == "settings" and op != "update_one": return "Settings only allows update_one.", None, False

        upd_str = json.dumps(upd, default=str).lower()
        is_risky = op in ("delete_one", "delete_many", "update_many") or ("coins" in upd_str) or ("vip_until" in upd_str)
        if is_risky:
            cnt = await col.count_documents(flt) if flt or op != "delete_many" else 0
            if cnt == 0: return "ওই শর্তে ডাটাবেসে কোনো আইটেম পাওয়া যায়নি।", None, False
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "dyn_write", "cname": cname, "op": op, "filter": flt, "update": upd}
            return f"বস, {cname}-এর {cnt}টি ডাটায় পরিবর্তন ({op}) করতে চাচ্ছি। আগে কনফার্ম করবেন?", (cid, f"✅ হ্যাঁ, {cnt}টিতে দিন"), False

        if op == "update_one":
            if not flt and cname != "settings": return "কোন ডাটা আপডেট করব তার filter দাও।", None, False
            if cname == "settings": flt = {"_id": "global"}
            r = await col.update_one(flt, upd if any(k.startswith("$") for k in upd) else {"$set": upd})
            if cname == "videos": ctx.clear_feed_cache()
            elif cname == "chat": ctx.clear_chat_cache()
            elif cname == "settings" and isinstance(main_ns.get("SETTINGS_CACHE"), dict): main_ns["SETTINGS_CACHE"]["data"] = None
            return f"{cname}: matched={r.matched_count}, modified={r.modified_count}", None, (r.matched_count > 0)
        if op == "insert_one" and doc:
            await col.insert_one(doc)
            if cname == "chat": ctx.clear_chat_cache()
            return f"{cname}: নতুন ১টি ডাটা সেভ হয়েছে", None, True
        return "Invalid db_write operation.", None, False

    async def _build_morning_report() -> str:
        now, tb = datetime.now(timezone.utc), datetime.now(BD_TZ).strftime("%Y-%m-%d")
        tu, a24, lv = await ctx.users_col.count_documents({}), await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}}), await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
        ads = await analytics_col.find().sort("date", -1).limit(3).to_list(3)
        td = next((d for d in ads if d.get("date") == tb), {})
        ht, hc = {}, {}
        for d in ads:
            for h, c in (d.get("hours") or {}).items(): ht[h] = ht.get(h, 0) + c
            for h, c in (d.get("high_cpm_hours") or {}).items(): hc[h] = hc.get(h, 0) + c
        bh, bc = max(ht, key=ht.get) if ht else "21", (max(hc, key=hc.get) if hc else "21")
        lbl = main_ns.get("hour_ampm_label") or (lambda h: f"{h}:00")
        ts = ", ".join(f"'{s['query']}' ({s.get('count', 1)})" for s in await silent_col.find().sort("count", -1).limit(3).to_list(3)) or "নেই"
        return f"লাইভ {lv} জন, ২৪ঘ অ্যাক্টিভ {a24} (মোট {tu})। আজ আনলক: Monetag {td.get('monetag',0)}, Direct {td.get('direct',0)}, Coin {td.get('coin',0)}। পিক সময় {lbl(int(bh))}, High-CPM {lbl(int(bc))}। না পাওয়া সার্চ: {ts}। পেন্ডিং Withdraw {await withdraw_col.count_documents({'status': 'pending'})}টি।"

    async def _run_fraud_check(target_uid: int = 0) -> str:
        if target_uid > 0:
            u = await ctx.users_col.find_one({"user_id": target_uid})
            if not u: return f"ইউজার {target_uid} খুঁজে পাইনি।"
            refs = await ctx.users_col.find({"referred_by": target_uid}, {"is_blocked": 1, "last_ip": 1, "last_active": 1, "created_at": 1}).to_list(100)
            tot_r = len(refs)
            if tot_r == 0: return f"ইউজার {u.get('name')} ({target_uid})-এর কোনো রেফার নেই।"
            blocked_r = sum(1 for r in refs if r.get("is_blocked"))
            same_ip_r = sum(1 for r in refs if u.get("last_ip") and r.get("last_ip") == u.get("last_ip"))
            risk = "🔴 HIGH RISK" if (blocked_r >= tot_r * 0.5 or same_ip_r >= 2) else "🟢 SAFE"
            return f"{risk}: {u.get('name')} ({target_uid}) — মোট রেফার {tot_r}, ব্লকড/ফেক {blocked_r}, একই IP {same_ip_r}।"

        p_ws = await withdraw_col.find({"status": "pending"}).sort("created_at", -1).limit(5).to_list(5)
        if not p_ws:
            top_r = await ctx.users_col.find({"total_refs": {"$gte": 3}}).sort("total_refs", -1).limit(5).to_list(5)
            if not top_r: return "এই মুহূর্তে কোনো পেন্ডিং Withdraw বা সন্দেহজনক রেফার নেই।"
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
            if coins != 0: await ctx.users_col.update_many({"user_id": {"$in": uids}}, {"$inc": {"coins": coins}})
            if vdays > 0:
                for u_id in uids:
                    ud = await ctx.users_col.find_one({"user_id": u_id}, {"vip_until": 1}) or {}
                    cv = ud.get("vip_until")
                    base = cv.replace(tzinfo=timezone.utc) if (cv and cv.replace(tzinfo=timezone.utc) > now) else now
                    await ctx.users_col.update_one({"user_id": u_id}, {"$set": {"vip_until": base + timedelta(days=vdays)}})
            for u_id in uids: _clear_user_cache(u_id)
            gift_txt = p["gift_txt"]
            if notify:
                dm_txt = f"🎁 <b>অভিনন্দন! এডমিনের পক্ষ থেকে স্পেশাল গিফট!</b>\n\n{html.escape(reason)} আপনি <b>{html.escape(gift_txt)}</b> গিফট পেয়েছেন! ❤️\n\n👇 নিচের বাটনে চাপ দিয়ে এখনি দেখে নিন:"
                async def _ng():
                    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎬 অ্যাপ ওপেন করুন", web_app=WebAppInfo(url=ctx.mini_app_url))]]) if ctx.mini_app_url else None
                    for u_id in uids:
                        try: await ctx.bot.send_message(u_id, dm_txt, parse_mode="HTML", reply_markup=kb); await asyncio.sleep(0.06)
                        except Exception: pass
                asyncio.create_task(_ng())
            return f"✅ <b>সম্পন্ন!</b> {len(uids)} জন ইউজারকে <b>{html.escape(gift_txt)}</b> গিফট করা হয়েছে এবং প্রত্যেকের ইনবক্সে নোটিফিকেশন পাঠানো হচ্ছে!"
        if act == "create_promo":
            code, coins, vdays, max_u, hrs = p["code"], p["coins"], p["vdays"], p["max_u"], p["hrs"]
            await promos_col.update_one({"code": code}, {"$set": {"code": code, "coins": coins, "vip_days": vdays, "max_uses": max_u, "expires_at": datetime.now(timezone.utc) + timedelta(hours=hrs), "active": True}, "$setOnInsert": {"uses": 0, "used_by": [], "created_at": datetime.now(timezone.utc)}}, upsert=True)
            return f"🎁 প্রোমো কোড <code>{code}</code> তৈরি হয়েছে! ({coins} কয়েন / {vdays} দিন VIP, লিমিট: {max_u} জন) — ইউজাররা প্রোফাইলের ভেতর থেকে রিডিম করতে পারবে।"
        if act == "post_to_channel":
            posted, errs = [], []
            for tgt in p["targets"]:
                try:
                    m = await ctx.bot.send_message(tgt, p["text"], parse_mode="HTML", reply_markup=p["kb"], disable_web_page_preview=True)
                    posted.append(f"{tgt} (msg #{m.message_id})")
                except Exception as ex: errs.append(f"{tgt}: {ex}")
            if not posted: return f"❌ চ্যানেলে পোস্ট হয়নি: {' | '.join(errs)}"
            return f"✅ চ্যানেলে পোস্ট সম্পন্ন: {', '.join(posted)}"
        if act == "dyn_write":
            col = COL_MAP.get(p["cname"])
            if col is None: col = db[p["cname"]]
            if p["op"] == "update_many": r = await col.update_many(p["filter"], p["update"] if any(k.startswith("$") for k in p["update"]) else {"$set": p["update"]}); res = f"✅ {r.modified_count}টি আপডেট করেছি!"
            elif p["op"] == "delete_one": r = await col.delete_one(p["filter"]); res = f"🗑️ {r.deleted_count}টি ডিলিট করেছি!"
            elif p["op"] == "delete_many": r = await col.delete_many(p["filter"]); res = f"🗑️ {r.deleted_count}টি ডিলিট করেছি!"
            else: res = "✅ সম্পন্ন!"
            ctx.clear_feed_cache(); ctx.clear_chat_cache()
            if p["cname"] == "settings" and isinstance(main_ns.get("SETTINGS_CACHE"), dict): main_ns["SETTINGS_CACHE"]["data"] = None
            return res
        if act == "broadcast" and callable(main_ns.get("do_broadcast")):
            asyncio.create_task(main_ns["do_broadcast"](p.get("text", ""), "")); return "🚀 সবার কাছে ব্রডকাস্ট পাঠানো শুরু করেছি!"
        if act == "targeted_nudge":
            async def _sn():
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔥 অ্যাপে যান", web_app=WebAppInfo(url=ctx.mini_app_url))]]) if ctx.mini_app_url else None
                for uid in p.get("uids", []):
                    try: await ctx.bot.send_message(int(uid), p.get("text", ""), parse_mode="HTML", reply_markup=kb); await asyncio.sleep(0.06)
                    except Exception: pass
            asyncio.create_task(_sn()); return f"🎯 {len(p.get('uids', []))} জনকে মেসেজ পাঠানো শুরু করেছি!"
        return "সম্পন্ন হয়েছে!"

    @ctx.api_router.post("/ai_bot_master/confirm")
    async def api_admin_confirm_action(request: Request):
        b = await request.json(); tu = ctx.verify_telegram_init_data(b.get("initData", ""))
        if tu["id"] not in ctx.ADMIN_IDS: raise HTTPException(403, "Unauthorized")
        p = _PENDING_CONFIRMS.pop(str(b.get("cid") or ""), None)
        if not p: raise HTTPException(404, "মেয়াদ শেষ!")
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
            return "Smart DB Matcher আপডেট করুন (v1.6)।", None, False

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
                if hours > 0: flt["last_active"] = {"$gte": now - timedelta(hours=hours)}
                sample = await ctx.users_col.find_one({}, {"_id": 0}) or {}
                if criteria == "most_unlocked" and "unlocked_videos" in sample:
                    pipe = [{"$match": flt}, {"$addFields": {"_ul": {"$size": {"$ifNull": ["$unlocked_videos", []]}}}}, {"$sort": {"_ul": -1, "total_refs": -1, "last_active": -1}}, {"$limit": limit}, {"$project": {"user_id": 1, "name": 1, "total_refs": 1, "_ul": 1}}]
                    targets = await ctx.users_col.aggregate(pipe).to_list(limit)
                elif criteria == "most_refs":
                    targets = await ctx.users_col.find(flt, {"user_id": 1, "name": 1, "total_refs": 1}).sort([("total_refs", -1), ("last_active", -1)]).limit(limit).to_list(limit)
                elif criteria == "top_coins":
                    targets = await ctx.users_col.find(flt, {"user_id": 1, "name": 1, "coins": 1}).sort([("coins", -1), ("last_active", -1)]).limit(limit).to_list(limit)
                else:
                    targets = await ctx.users_col.find(flt, {"user_id": 1, "name": 1, "total_refs": 1, "last_active": 1}).sort([("total_refs", -1), ("coins", -1), ("last_active", -1)]).limit(limit).to_list(limit)

            if not targets: return "ওই শর্তে কোনো ইউজার পাওয়া যায়নি।", None, False
            uids = [int(t["user_id"]) for t in targets]
            gift_parts = ([f"{coins} কয়েন"] if coins > 0 else []) + ([f"{vdays} দিনের VIP"] if vdays > 0 else [])
            gift_txt = " ও ".join(gift_parts)
            total_cost_txt = f" (মোট {coins * len(uids)} কয়েন)" if coins > 0 else ""

            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "gift_users", "uids": uids, "coins": coins, "vdays": vdays, "reason": reason, "notify": bool(cmd.get("notify", True)), "gift_txt": gift_txt}
            preview_lines = "\n".join(f"• {t.get('name', 'User')} ({t['user_id']})" for t in targets[:8]) + (f"\n... ও আরও {len(targets)-8} জন" if len(targets) > 8 else "")
            return f"এই {len(targets)} জন ইউজারকে {gift_txt}{total_cost_txt} গিফট করব ও ইনবক্সে জানাবো?\n{preview_lines}", (cid, f"🎁 হ্যাঁ, {len(uids)} জনকে দিন"), False

        if act == "post_to_channel":
            text = str(cmd.get("text") or "").strip()
            if len(text) < 3: return "ERROR: post_to_channel requires non-empty 'text'.", None, False
            target = str(cmd.get("channel") or "").strip()
            chs = [target] if target else (await _discover_channels(cfg))
            if not chs: return "ERROR: No channels found! Ask Boss once for channel @username or -100 ID.", None, False
            btn_lbl = str(cmd.get("button_text") or "🎬 অ্যাপে গিয়ে দেখুন").strip()
            bot_u = (main_ns.get("BOT_USERNAME") or ctx.bot_username or "").strip()
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=btn_lbl, url=f"https://t.me/{bot_u}?start=app")]]) if (cmd.get("add_button", True) and bot_u) else None
            targets = [int(ch) if (ch.startswith("-100") or ch.lstrip("-").isdigit()) else (ch if ch.startswith("@") else f"@{ch}") for ch in chs]
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "post_to_channel", "targets": targets, "text": text, "kb": kb}
            return f"চ্যানেল ({', '.join(str(x) for x in targets)})-এ এই পোস্টটি পাঠাবো?\n\n{text[:220]}", (cid, "📢 হ্যাঁ, পোস্ট করুন"), False

        if act == "save_channel":
            ch = str(cmd.get("channel") or "").strip()
            if not ch: return "Channel ID/@username missing.", None, False
            saved = await ctx.get_data("ai_bot_master", "saved_channels", []) or []
            if ch not in saved: saved.append(ch); await ctx.set_data("ai_bot_master", "saved_channels", saved)
            return f"চ্যানেল '{ch}' স্থায়ীভাবে সেভ করেছি!", None, True

        if act == "learn_rule":
            rule = str(cmd.get("rule") or "").strip()[:180]
            if not rule: return "No rule text.", None, False
            rules = await ctx.get_data("ai_bot_master", "learned_rules", []) or []
            if rule not in rules: await ctx.set_data("ai_bot_master", "learned_rules", (rules + [rule])[-15:])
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
            if len(t) < 3: return "ব্রডকাস্টের লেখা খালি!", None, False
            tot_u = await ctx.users_col.count_documents({"is_blocked": {"$ne": True}})
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": t}
            return f"সব {tot_u} জন ইউজারের কাছে এই ব্রডকাস্ট পাঠাবো?\n\"{t[:160]}\"", (cid, f"🚀 হ্যাঁ, {tot_u} জনকে পাঠান"), False

        if act == "targeted_nudge":
            uids, txt = [int(x) for x in (cmd.get("uids") or [])[:200]], str(cmd.get("text") or "").strip()
            if uids and txt:
                cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "targeted_nudge", "uids": uids, "text": txt}
                return f"{len(uids)} জন ইউজারকে মেসেজ পাঠাবো?", (cid, f"🎯 {len(uids)} জনকে পাঠান"), False

        if act == "send_dm":
            uid_t, txt_t = int(cmd.get("user_id") or 0), str(cmd.get("text") or "").strip()
            if uid_t and txt_t:
                await ctx.bot.send_message(uid_t, txt_t, parse_mode="HTML")
                return f"SENT DM to user {uid_t}!", None, True

        if act == "search_db_upload":
            q = str(cmd.get("query") or "").strip()
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if "smart_db_matcher" not in loaded: return "Smart DB Matcher চালু নেই।", None, False
            dbm = loaded["smart_db_matcher"]["module"]
            _, pc = await ctx.get_plugin_config("smart_db_matcher")
            chs, kws = dbm._get_configured_channel_ids(pc), dbm._extract_keywords(q)
            ms = await index_col.find({**({"channel_id": {"$in": chs}} if chs else {}), "$and": [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in kws]}).sort([("quality_rank", 1), ("message_id", -1)]).limit(12).to_list(12) if kws else []
            if not ms: return f"ডাটাবেস চ্যানেলে '{q}' পাইনি।", None, False
            fd = [{"channel_id": m["channel_id"], "message_id": m["message_id"], "file_id": m["file_id"], "file_name": m.get("file_name",""), "caption": m.get("caption",""), "display_name": m.get("display_name","Video"), "file_size": m.get("file_size",0), "duration": m.get("duration",0), "quality": m.get("quality",""), "quality_rank": m.get("quality_rank",0), "lang_badge": dbm._detect_language(m.get("file_name",""), m.get("caption",""))[0], "lang_tag": dbm._detect_language(m.get("file_name",""), m.get("caption",""))[1]} for m in ms]
            fid = str(ObjectId())
            await ctx.set_data("smart_db_matcher", f"match_{fid}", {"req_id": fid, "req_user_id": 0, "req_user_name": "Boss", "req_title": q, "req_lang": dbm._detect_requested_language(q), "files": fd, "selected": list(range(len(fd))), "status": "pending"})
            await ctx.bot.send_message(admin_uid, f"🤖 <b>DB সার্চ:</b> {html.escape(q)} ({len(fd)} টি)", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"🔍 যাচাই ও আপলোড ({len(fd)})", callback_data=f"dbm_open:{fid}")]]))
            return f"ডাটাবেসে '{q}'-এর {len(fd)}টি ফাইল পেয়ে বটে কার্ড পাঠিয়েছি!", None, True

        if act in ("repost_video", "publish_video"):
            sn, q = int(cmd.get("serial") or 0), str(cmd.get("query") or "")
            v = await ctx.videos_col.find_one({"serial_num": sn} if sn else {"title": {"$regex": re.escape(q[:35]), "$options": "i"}})
            if not v: return "ভিডিওটি খুঁজে পাইনি।", None, False
            if act == "repost_video" and callable(main_ns.get("repost_video_doc")):
                await main_ns["repost_video_doc"](v, datetime.now(timezone.utc)); return f"#{v.get('serial_num',0)} রিপোস্ট হয়েছে!", None, True
            now = datetime.now(timezone.utc)
            await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}})
            ctx.clear_feed_cache()
            if callable(main_ns.get("send_channel_notification")): await main_ns["send_channel_notification"](v)
            return f"#{v.get('serial_num',0)} পাবলিশ হয়েছে!", None, True

        if act == "fix_thumbs":
            broken = await ctx.videos_col.find({"$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}], "thumb_file_id": {"$exists": True, "$ne": ""}}).limit(15).to_list(15)
            if not broken: return "সব থাম্বনেইল ঠিক আছে!", None, False
            async def _bh():
                proc = main_ns.get("process_and_upload_thumb")
                if not callable(proc): return
                for v in broken:
                    try:
                        u = await proc(v["thumb_file_id"])
                        if u: await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"thumbnail": u}})
                    except Exception: pass
                ctx.clear_feed_cache()
            asyncio.create_task(_bh()); return f"{len(broken)}টি থাম্বনেইল ঠিক করা শুরু হয়েছে!", None, True

        if act == "business_advisor": return await _build_morning_report(), None, False
        if act == "toggle_plugin":
            pid, val = str(cmd.get("plugin_id") or ""), bool(cmd.get("value", True))
            if pid in (main_ns.get("LOADED_PLUGINS") or {}):
                await ctx.settings_col.update_one({"_id": "global"}, {"$set": {f"plugins_config.{pid}.enabled": val}}, upsert=True)
                if isinstance(main_ns.get("SETTINGS_CACHE"), dict): main_ns["SETTINGS_CACHE"]["data"] = None
                return f"{pid} প্লাগইন {'ON' if val else 'OFF'} করা হয়েছে!", None, True
        return "", None, False

    # ---------------- 3) SAFE & CARING SELF-LEARNING AGENT ----------------
    async def _run_jarvis_turn(admin_uid: int, txt_in: str, cfg: dict) -> tuple:
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai): return "এখনো কোনো Gemini বা Groq Key সেট করা নেই!", None

        bot_name = (cfg.get("ai_bot_name") or "সুমি").strip()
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
            "- missing_year: {\"action\":\"missing_year\",\"year\":\"2024\"} -> show missing movies of that year from DB channel index with TMDB posters 1-by-1!\n"
            "- fraud_check: {\"action\":\"fraud_check\",\"user_id\":0} -> audit fake/blocked/same-IP referrals on pending withdraws or top referrers!\n"
            "- gift_users: {\"action\":\"gift_users\",\"criteria\":\"most_active|most_refs|most_unlocked|top_coins\",\"hours\":48,\"limit\":10,\"user_ids\":[],\"coins\":0,\"vip_days\":0,\"reason\":\"...\",\"notify\":true}\n"
            "- post_to_channel: {\"action\":\"post_to_channel\",\"text\":\"HTML post\",\"channel\":\"optional @id\",\"button_text\":\"🎬 অ্যাপ ওপেন করুন\",\"add_button\":true}\n"
            "- broadcast: {\"action\":\"broadcast\",\"text\":\"HTML message\"}\n"
            "- create_promo: {\"action\":\"create_promo\",\"code\":\"optional\",\"coins\":0,\"vip_days\":0,\"max_uses\":50,\"expire_hours\":48}\n"
            "- save_channel / learn_rule: {\"action\":\"save_channel\",\"channel\":\"...\"} | {\"action\":\"learn_rule\",\"rule\":\"...\"}\n"
            "- db_query: {\"action\":\"db_query\",\"collection\":\"users|videos|requests|withdraws|promos|chat|index|analytics|silent_searches|settings\",\"op\":\"find|count|aggregate\",\"filter\":{},\"pipeline\":[],\"sort\":[[\"field\",-1]],\"limit\":10} (supports {\"$hours_ago\":N}, {\"$days_ago\":N})\n"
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
            try: cmd = json.loads(mj.group(0))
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
                if did: proofs.append(res_w)
                if conf: reply_txt, confirm_info = res_w, conf; break
                turn_msgs.append({"role": "assistant", "content": mj.group(0)})
                turn_msgs.append({"role": "user", "content": f"TOOL_RESULT: {res_w}\nCall next tool or return final JSON action='chat'."})
                continue
            else:
                res_sp, conf, did = await _run_special_tool(act, cmd, admin_uid, cfg)
                if did: proofs.append(res_sp)
                if conf: reply_txt, confirm_info = res_sp, conf; break
                if res_sp:
                    turn_msgs.append({"role": "assistant", "content": mj.group(0)})
                    turn_msgs.append({"role": "user", "content": f"TOOL_RESULT: {res_sp}\nGive honest final JSON action='chat' telling Boss what happened."})
                    continue
                reply_txt = str(cmd.get("reply") or "কাজটি হয়ে গেছে!")
                break

        if not reply_txt: reply_txt = "কাজটি হয়ে গেছে!"
        if proofs: reply_txt = f"{reply_txt}\n\n✅ [সিস্টেম প্রমাণ: {' | '.join(proofs)}]"
        _LIVE_MEMORY[admin_uid] = (hist + [{"role": "user", "content": txt_in}, {"role": "assistant", "content": reply_txt}])[-16:]
        return reply_txt, confirm_info

    # ---------------- 4) LIVE VOICE API + BOT DM HANDLERS ----------------
    @ctx.api_router.post("/ai_bot_master/live-voice")
    async def api_admin_live_voice(request: Request):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_live_voice", True): raise HTTPException(400, "Live Voice বন্ধ আছে।")
        b = await request.json(); uid = ctx.verify_telegram_init_data(b.get("initData", ""))["id"]
        if uid not in ctx.ADMIN_IDS: raise HTTPException(403, "শুধু অ্যাডমিন!")
        cfg = await ctx.get_settings()
        ti, ab64 = str(b.get("text") or "").strip(), str(b.get("audio_base64") or "")
        if not ti and ab64:
            ab = base64.b64decode(ab64.split(",", 1)[1] if "," in ab64 else ab64)
            if len(ab) < 2500: return {"ok": True, "empty": True}
            ti = await _transcribe_audio_with_ai(ab, str(b.get("mime_type") or "audio/webm").split(";")[0], cfg, main_ns)
            if not ti: return {"ok": True, "empty": True, "hint": "স্পষ্ট শুনতে পাইনি, আবার বলো!"}
        if not ti: raise HTTPException(400, "কথা শোনা যায়নি!")
        rep, conf = await asyncio.wait_for(_run_jarvis_turn(uid, ti, cfg), timeout=45.0)
        mp3 = await _text_to_female_voice_mp3(rep.split("\n\n✅ [সিস্টেম প্রমাণ:")[0], str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
        return {"ok": True, "empty": False, "transcript": ti, "reply": rep, "confirm": {"cid": conf[0], "label": conf[1]} if conf else None, "audio_base64": base64.b64encode(mp3).decode("ascii") if mp3 else ""}

    @ctx.bot_router.callback_query(F.data.startswith("abm_conf:"))
    async def cb_abm_confirm(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, ans, cid = call.data.split(":", 2)
        p = _PENDING_CONFIRMS.pop(cid, None)
        await call.message.edit_text((await _run_confirmed_action(p) if ans == "yes" else "❌ বাতিল করলাম।") if p else "⚠️ মেয়াদ শেষ!", parse_mode="HTML")
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("abm_dmreq:"))
    async def cb_abm_dm_request(call: types.CallbackQuery):
        rt = _DM_REQ_TOKENS.pop(call.data.split(":", 1)[1], "")
        if not rt: return await call.answer("⚠️ মেয়াদ শেষ! আবার মুভির নাম লিখুন।", show_alert=True)
        uid, uname = call.from_user.id, call.from_user.full_name or "User"
        if not await requests_col.find_one({"user_id": uid, "title": {"$regex": f"^{re.escape(rt[:40])}$", "$options": "i"}, "created_at": {"$gte": datetime.now(timezone.utc) - timedelta(minutes=5)}}):
            await requests_col.insert_one({"user_id": uid, "name": uname, "title": rt[:120], "created_at": datetime.now(timezone.utc)})
        try:
            await call.message.edit_text(f"✅ <b>আপনার রিকোয়েস্ট এডমিনের কাছে পাঠানো হয়েছে!</b>\n\n🎬 মুভি: <b>{html.escape(rt)}</b>\n🔔 আপলোড হলেই বট আপনাকে জানাবে। ❤️\n\n⏳ <i>(১৫ সেকেন্ড পর মুছে যাবে)</i>", parse_mode="HTML")
            if callable(main_ns.get("_delete_after_delay")): asyncio.create_task(main_ns["_delete_after_delay"](call.message.chat.id, call.message.message_id, 15))
        except Exception: pass
        await call.answer("✅ রিকোয়েস্ট পাঠানো হয়েছে!")

    @ctx.bot_router.message(StateFilter(None), F.chat.type == "private", F.from_user.id.in_(ctx.ADMIN_IDS), F.voice | F.audio)
    async def handle_admin_bot_voice(message: types.Message):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_dm_ai", True): return
        m = message.voice or message.audio
        if not m or (m.file_size or 0) > 6 * 1024 * 1024: return await message.reply("⚠️ অডিও ৬ MB-র বেশি!")
        wm = await message.reply("🎧 শুনছি...")
        try:
            f = await ctx.bot.get_file(m.file_id); bio = io.BytesIO(); await ctx.bot.download_file(f.file_path, bio)
            cfg = await ctx.get_settings()
            spoken = await _transcribe_audio_with_ai(bio.getvalue(), "audio/ogg", cfg, main_ns)
            if not spoken: return await wm.edit_text("⚠️ কথা স্পষ্ট বুঝতে পারিনি, আবার বলো!")
            rep, conf = await asyncio.wait_for(_run_jarvis_turn(message.from_user.id, spoken, cfg), timeout=45.0)
            mp3 = await _text_to_female_voice_mp3(rep.split("\n\n✅ [সিস্টেম প্রমাণ:")[0], str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
            try: await wm.delete()
            except Exception: pass
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=conf[1], callback_data=f"abm_conf:yes:{conf[0]}"), InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{conf[0]}")]]) if conf else None
            cap = f"🗣️ <i>{html.escape(spoken[:120])}</i>\n\n💖 {html.escape(rep)}"
            if mp3: await message.reply_voice(BufferedInputFile(mp3, filename="reply.mp3"), caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else: await message.reply(cap[:4000], parse_mode="HTML", reply_markup=kb)
        except Exception as ex:
            try: await wm.edit_text(f"❌ এরর: {html.escape(str(ex)[:150])}")
            except Exception: pass

    @ctx.bot_router.message(StateFilter(None), F.chat.type == "private", F.from_user.id.in_(ctx.ADMIN_IDS), F.text, ~F.text.startswith("/"))
    async def handle_admin_bot_text(message: types.Message):
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        txt = (message.text or "").strip()
        if not en or not pc.get("enable_dm_ai", True) or not txt: return
        wm = await message.reply("💭 ভাবছি...")
        try:
            rep, conf = await asyncio.wait_for(_run_jarvis_turn(message.from_user.id, txt, await ctx.get_settings()), timeout=45.0)
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=conf[1], callback_data=f"abm_conf:yes:{conf[0]}"), InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{conf[0]}")]]) if conf else None
            await wm.edit_text(f"💖 {html.escape(rep[:3900])}", parse_mode="HTML", reply_markup=kb)
        except Exception as ex:
            try: await wm.edit_text(f"❌ এরর হয়েছে: {html.escape(str(ex)[:150])}")
            except Exception: pass

    async def smart_cleanup_spam(message: types.Message):
        if message.from_user and message.from_user.id in ctx.ADMIN_IDS: return
        en, pc = await ctx.get_plugin_config("ai_bot_master")
        if not en or not pc.get("enable_dm_ai", True): return await orig_cleanup_spam(message)
        try: await message.delete()
        except Exception: pass
        if message.chat.type != "private" or not ctx.mini_app_url: return
        uid, cd_map, now_ts = message.from_user.id, main_ns.get("BOT_NOTICE_COOLDOWN", {}), time.time()
        if (now_ts - cd_map.get(uid, 0)) < 4: return
        cd_map[uid] = now_ts
        raw_q = re.sub(r"\s+", " ", (message.text or "")).strip()
        cfg = await main_ns["get_cached_settings"]()
        cards = await _find_movies_anywhere(raw_q, cfg, allow_18=False, limit=3) if len(raw_q) >= 2 else []
        del_fn, del_sec = main_ns.get("_delete_after_delay"), max(15, int(pc.get("dm_auto_delete_sec") or 60))
        cq = (" ".join(_clean_search_words(raw_q)) or raw_q[:60]).strip()
        if len(_DM_REQ_TOKENS) > 400: _DM_REQ_TOKENS.clear()
        rtok = secrets.token_hex(5) if len(cq) >= 2 else ""
        if rtok: _DM_REQ_TOKENS[rtok] = cq[:100]
        if cards:
            lines, btns = ["💡 <b>এই মুভিটি অলরেডি আপলোড করা আছে!</b>\n👇 <i>নিচের লিংকে ক্লিক করে সরাসরি মুভিটি দেখে নিন:</i>\n"], []
            for c in cards:
                st = f"#{c['serial']:02d} " if c.get("serial") else ""
                lines.append(f"🎬 <b>{st}{html.escape(c['title'])}</b>\n" + (f"🔗 {c['tg_url']}\n" if c.get("tg_url") else ""))
                btns.append([InlineKeyboardButton(text=f"🎬 দেখুন: {st}{c['title'][:24]}", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={c['id']}"))])
            if rtok: btns.append([InlineKeyboardButton(text="❌ এটি না? এডমিনের কাছে Request করুন", callback_data=f"abm_dmreq:{rtok}")])
            lines.append(f"⏳ <i>({del_sec} সেকেন্ড পর বট পরিষ্কার রাখতে মেসেজটি ডিলিট হবে)</i>")
            sent = await ctx.bot.send_message(message.chat.id, "\n".join(lines), parse_mode="HTML", disable_web_page_preview=True, reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
            if callable(del_fn): asyncio.create_task(del_fn(message.chat.id, sent.message_id, del_sec))
        else:
            btns = ([InlineKeyboardButton(text=f"📩 \"{cq[:22]}\" Request করুন", callback_data=f"abm_dmreq:{rtok}")] if rtok else [])
            kb = InlineKeyboardMarkup(inline_keyboard=([btns] if btns else []) + [[InlineKeyboardButton(text="🔍 অ্যাপে গিয়ে খুঁজুন", web_app=WebAppInfo(url=ctx.mini_app_url))]])
            sent = await ctx.bot.send_message(message.chat.id, f"❌ <b>'{html.escape(raw_q[:45])}'</b> মুভিটি এখনো আমাদের অ্যাপে পাওয়া যায়নি!\n\n👇 নিচের <b>Request</b> বাটনে চাপ দিয়ে সরাসরি এডমিনের কাছে রিকোয়েস্ট পাঠান:\n\n⏳ <i>(২৫ সেকেন্ড পর মুছে যাবে)</i>", parse_mode="HTML", reply_markup=kb)
            if callable(del_fn): asyncio.create_task(del_fn(message.chat.id, sent.message_id, 25))

    fb_router = main_ns.get("fallback_router")
    if fb_router and hasattr(fb_router, "message") and fb_router.message.handlers:
        fb_router.message.handlers[0].callback = smart_cleanup_spam
    setup._smart_get_chat, setup._build_morning_report, setup._silent_col, setup._run_jarvis = smart_get_cached_chat_messages, _build_morning_report, silent_col, _run_jarvis_turn

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    is_adm = user_doc.get("user_id") in getattr(get_client_widget, "_admin_ids", [])
    en_voice, en_cards, en_promo = bool(p_cfg.get("enable_live_voice", True)) and is_adm, bool(p_cfg.get("enable_chat_cards", True)), bool(p_cfg.get("enable_promo_system", True))
    ai_name = str(cfg.get("ai_bot_name") or "সুমি")
    header_html = '<button id="abmLiveVoiceHeaderBtn" class="px-2.5 py-1 rounded-full bg-gradient-to-r from-pink-500/25 to-purple-500/25 border border-pink-400/50 text-[11px] font-extrabold text-pink-200 active:scale-95 transition">🎙️ Live</button>' if en_voice else ""
    js_tpl = """
    (function(){
      const EN_CARDS = __EN_CARDS__, EN_VOICE = __EN_VOICE__, EN_PROMO = __EN_PROMO__, AI_NAME = __AI_NAME__;
      if (EN_PROMO) {
        const profSlot = document.getElementById("plugin-slot-profile_tools");
        if (profSlot && !document.getElementById("abmProfilePromoBox")) {
          const box = document.createElement("div");
          box.id = "abmProfilePromoBox";
          box.className = "p-3.5 rounded-2xl bg-amber-500/10 border border-amber-400/35 space-y-2";
          box.innerHTML = '<div class="text-xs font-extrabold text-amber-200">🎁 প্রোমো কোড ব্যবহার করুন</div><div class="flex gap-2"><input id="abmPromoInp" type="text" placeholder="কোড লিখুন..." class="flex-1 min-w-0 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white uppercase font-bold focus:outline-none" /><button id="abmPromoGo" class="px-3.5 py-2 rounded-xl bg-gradient-to-r from-amber-400 to-orange-500 text-black text-xs font-extrabold shrink-0">রিডিম</button></div>';
          profSlot.prepend(box);
          profSlot.classList.remove("hidden");
          box.querySelector("#abmPromoGo").onclick = async () => {
            const btn = box.querySelector("#abmPromoGo"), code = box.querySelector("#abmPromoInp").value.trim();
            if (!code) return VVPlugin.showToast("কোড লিখুন!", "error");
            btn.disabled = true;
            try {
              const res = await VVPlugin.api("/api/p/ai_bot_master/redeem-promo", "POST", { initData: window.Telegram.WebApp.initData, code });
              VVPlugin.showToast(res.msg, "success");
              box.querySelector("#abmPromoInp").value = "";
              if (res.coins !== undefined) VVPlugin.setCoins(res.coins);
              const u = VVPlugin.getUser();
              if (u && res.is_vip) {
                u.is_vip = true;
                const vb = document.getElementById("vipBadge"); if (vb) vb.classList.remove("hidden");
                const pv = document.getElementById("profVip"); if (pv) { pv.innerText = "👑 Active VIP Member"; pv.className = "inline-block mt-0.5 px-2.5 py-0.5 rounded-full bg-amber-400/20 border border-amber-400/40 text-[11px] font-bold text-amber-300"; }
              }
            } catch (e) { VVPlugin.showToast(e.message, "error"); }
            btn.disabled = false;
          };
        }
      }
      if (EN_CARDS && typeof window.fetchChatMessages === "function") {
        let lastSentAt = 0, seenAiIds = new Set();
        const openVid = (id) => { if (typeof closeAllModals === "function") closeAllModals(); VVPlugin.openVideo(id); };
        function decorateChatCards(forceScroll) {
          const box = document.getElementById("chatMessagesBox");
          if (!box || typeof LAST_CHAT_MSGS === "undefined" || !Array.isArray(LAST_CHAT_MSGS) || box.children.length !== LAST_CHAT_MSGS.length) return;
          const bu = (VVPlugin.getConfig() || {}).bot_username || "";
          let added = false;
          for (let i = 0; i < LAST_CHAT_MSGS.length; i++) {
            const m = LAST_CHAT_MSGS[i], el = box.children[i];
            if (m && m.role === "ai" && m.id) seenAiIds.add(m.id);
            if (!m || !el || !Array.isArray(m.cards) || !m.cards.length || el.querySelector(".abm-chat-cards")) continue;
            const wrap = document.createElement("div"); wrap.className = "abm-chat-cards space-y-1.5 pt-2";
            m.cards.forEach(c => {
              added = true;
              if (c.kind === "movie") {
                const st = c.serial ? '#' + String(c.serial).padStart(2,'0') + ' ' : '', lk = c.tg_url || (bu ? "https://t.me/" + bu + "?start=vid_" + c.id : "");
                const dv = document.createElement("div"); dv.className = "rounded-xl bg-black/60 border border-cyan-400/50 overflow-hidden shadow-lg";
                const b = document.createElement("button"); b.className = "w-full p-2 flex items-center gap-2.5 text-left active:scale-[0.98] transition";
                b.innerHTML = '<img src="' + VVPlugin.esc(c.thumbnail || '') + '" class="w-14 h-9 rounded-lg object-cover bg-white/10 shrink-0" /><div class="min-w-0 flex-1"><div class="text-[11px] font-extrabold text-white truncate">' + st + VVPlugin.esc(c.title) + '</div><div class="text-[10px] text-cyan-300 underline font-bold mt-0.5">🔗 এখানে ক্লিক করে পোস্টে যান (' + c.parts_count + ' ফাইল) →</div></div><span class="px-2.5 py-1.5 rounded-lg bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[10px] font-extrabold shrink-0">▶ দেখুন</span>';
                b.onclick = () => openVid(c.id); dv.appendChild(b);
                if (lk) {
                  const lr = document.createElement("div"); lr.className = "px-2.5 py-1.5 bg-white/5 border-t border-white/10 flex items-center justify-between gap-2 text-[10px]";
                  lr.innerHTML = '<span class="text-cyan-300 truncate underline cursor-pointer">' + VVPlugin.esc(lk) + '</span><button type="button" class="text-gray-200 font-bold shrink-0 px-1.5 py-0.5 rounded bg-white/10">📋 Copy</button>';
                  lr.querySelector("span").onclick = () => openVid(c.id);
                  lr.querySelector("button").onclick = (ev) => { ev.stopPropagation(); navigator.clipboard.writeText(lk); VVPlugin.showToast("লিংক কপি হয়েছে!", "success"); };
                  dv.appendChild(lr);
                }
                wrap.appendChild(dv);
              } else if (c.kind === "request") {
                const rb = document.createElement("button"); rb.className = "w-full py-2 px-3 rounded-xl bg-gradient-to-r from-purple-500/35 to-pink-500/35 border border-purple-400/50 text-[11px] font-extrabold text-purple-100 active:scale-[0.98] transition";
                rb.innerText = '📩 "' + c.query + '" এডমিনের কাছে Request করুন';
                rb.onclick = async () => { rb.disabled = true; try { await VVPlugin.api("/api/p/ai_bot_master/quick-request", "POST", { initData: window.Telegram.WebApp.initData, title: c.query }); rb.innerText = "✅ রিকোয়েস্ট পাঠানো হয়েছে!"; VVPlugin.showToast("রিকোয়েস্ট পাঠানো হয়েছে!", "success"); } catch (e) { VVPlugin.showToast(e.message, "error"); rb.disabled = false; } };
                wrap.appendChild(rb);
              }
            });
            (el.querySelector(".flex-1") || el).appendChild(wrap);
          }
          if (added && forceScroll) box.scrollTop = box.scrollHeight;
        }
        const _of = window.fetchChatMessages; window.fetchChatMessages = async function(fs) { await _of.apply(this, arguments); decorateChatCards(fs); };
        if (typeof window.sendChatMessage === "function") { const _os = window.sendChatMessage; window.sendChatMessage = async function() { lastSentAt = Date.now(); return await _os.apply(this, arguments); }; }
        setInterval(async () => {
          if (!lastSentAt || (Date.now() - lastSentAt) > 90000) return;
          const m = document.getElementById("chatModal"); if (m && !m.classList.contains("hidden")) return;
          try {
            const un = (VVPlugin.getUser() || {}).name || "", d = await VVPlugin.api("/api/chat/messages");
            const fa = (d.messages || []).find(x => x.role === "ai" && x.id && !seenAiIds.has(x.id) && (!un || (x.text || "").includes(un)));
            if (fa) { seenAiIds.add(fa.id); lastSentAt = 0; VVPlugin.showToast("💬 " + AI_NAME + " চ্যাটে উত্তর দিয়েছে!", "success"); const hb = document.getElementById("headerChatBtn"); if (hb) hb.innerHTML = '💬 Chat <span class="inline-block w-2 h-2 rounded-full bg-rose-500 animate-ping ml-0.5"></span>'; }
          } catch {}
        }, 6000);
        if (typeof window.openChatModal === "function") { const _oo = window.openChatModal; window.openChatModal = async function() { const hb = document.getElementById("headerChatBtn"); if (hb) hb.innerText = "💬 Chat"; return await _oo.apply(this, arguments); }; }
      }
      if (EN_VOICE) {
        const hBtn = document.getElementById("abmLiveVoiceHeaderBtn");
        let callActive = false, holdMode = false, stream = null, actx = null, rec = null, chunks = [], audEl = null, spoken = false, raf = null;
        const stopCall = (cu) => { callActive = false; holdMode = false; cancelAnimationFrame(raf); try { if (rec && rec.state !== "inactive") rec.stop(); } catch {} try { if (stream) stream.getTracks().forEach(t => t.stop()); } catch {} try { if (actx) actx.close(); } catch {} try { if (audEl) { audEl.pause(); audEl = null; } } catch {} rec = null; stream = null; actx = null; if (cu) VVPlugin.closeModal(); };
        const setUI = (st, sb, rc) => { const a = document.getElementById("abmVoiceState"), b = document.getElementById("abmVoiceSub"), o = document.getElementById("abmVoiceOrb"); if (a) a.innerText = st; if (b) b.innerText = sb || ""; if (o) o.className = "w-24 h-24 rounded-full flex items-center justify-center text-4xl shadow-2xl transition-all duration-300 " + rc; };
        const playB64 = async (b64, rc) => {
          if (!b64) { if (rc && callActive) startCycle(); else setUI("💖 প্রস্তুত", "কথা বলো...", "bg-gradient-to-tr from-cyan-500 to-purple-600"); return; }
          setUI("🔊 " + AI_NAME + " বলছে...", "", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
          const a = new Audio("data:audio/mp3;base64," + b64); audEl = a;
          a.onended = () => { audEl = null; if (rc && callActive) startCycle(); else setUI("💖 প্রস্তুত", "কথা বলো...", "bg-gradient-to-tr from-cyan-500 to-purple-600"); };
          a.onerror = () => { audEl = null; if (rc && callActive) startCycle(); };
          await a.play().catch(() => { if (rc && callActive) startCycle(); });
        };
        const sendVT = async (pl) => {
          setUI("🟡 কাজ করছি...", "অপেক্ষা করো...", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {
            const res = await VVPlugin.api("/api/p/ai_bot_master/live-voice", "POST", { initData: window.Telegram.WebApp.initData, ...pl });
            if (res.empty) { if (res.hint) VVPlugin.showToast(res.hint, "info"); if (callActive) startCycle(); else setUI("💖 প্রস্তুত", "স্পষ্ট বলো", "bg-gradient-to-tr from-cyan-500 to-purple-600"); return; }
            const lg = document.getElementById("abmVoiceLog"), cb = document.getElementById("abmConfirmBox");
            if (lg) { lg.innerHTML = '<div class="text-cyan-300"><b>আপনি:</b> ' + VVPlugin.esc(res.transcript) + '</div><div class="text-pink-200 mt-1"><b>' + AI_NAME + ':</b> ' + VVPlugin.esc(res.reply) + '</div>'; lg.classList.remove("hidden"); }
            if (cb) {
              if (res.confirm && res.confirm.cid) {
                cb.innerHTML = '<div class="grid grid-cols-2 gap-2"><button id="abmConfYes" class="py-2 rounded-xl bg-emerald-400 text-black font-extrabold text-xs">' + VVPlugin.esc(res.confirm.label || '✅ কনফার্ম') + '</button><button id="abmConfNo" class="py-2 rounded-xl bg-rose-500/30 border border-rose-400/50 text-rose-200 font-bold text-xs">❌ বাতিল</button></div>';
                cb.classList.remove("hidden");
                const rc = async (yes) => { cb.classList.add("hidden"); const cr = await VVPlugin.api("/api/p/ai_bot_master/confirm", "POST", { initData: window.Telegram.WebApp.initData, cid: res.confirm.cid, yes }); if (lg) lg.innerHTML += '<div class="text-emerald-300 mt-1"><b>' + AI_NAME + ':</b> ' + VVPlugin.esc(cr.reply) + '</div>'; await playB64(cr.audio_base64, callActive); };
                document.getElementById("abmConfYes").onclick = () => rc(true); document.getElementById("abmConfNo").onclick = () => rc(false);
              } else cb.classList.add("hidden");
            }
            await playB64(res.audio_base64, callActive);
          } catch (e) { VVPlugin.showToast(e.message, "error"); if (callActive) setTimeout(startCycle, 1200); else setUI("💖 প্রস্তুত", "আবার বলো", "bg-gradient-to-tr from-cyan-500 to-purple-600"); }
        };
        const startCycle = () => {
          if ((!callActive && !holdMode) || !stream || !actx) return;
          chunks = []; spoken = holdMode;
          const mm = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : (MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "");
          rec = mm ? new MediaRecorder(stream, { mimeType: mm }) : new MediaRecorder(stream);
          rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
          rec.onstop = () => { cancelAnimationFrame(raf); if ((!callActive && !holdMode) || !spoken || !chunks.length) { if (callActive) startCycle(); return; } const bl = new Blob(chunks, { type: rec.mimeType || "audio/webm" }), rd = new FileReader(); rd.onloadend = () => { if (!callActive && !holdMode) return; holdMode = false; sendVT({ audio_base64: rd.result, mime_type: bl.type || "audio/webm" }); }; rd.readAsDataURL(bl); };
          rec.start(200); setUI("🟢 শুনছি... মন খুলে বলো", holdMode ? "শেষে ছাড়ো" : "থামলেই উত্তর দেব", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
          if (holdMode) return;
          const src = actx.createMediaStreamSource(stream), an = actx.createAnalyser(); an.fftSize = 512; src.connect(an);
          const bf = new Uint8Array(an.frequencyBinCount), st0 = Date.now(); let llt = Date.now();
          const mon = () => { if (!callActive || !rec || rec.state !== "recording") return; an.getByteFrequencyData(bf); let sm = 0; for (let i = 2; i < 50; i++) sm += bf[i]; if ((sm / 48) > 12) { spoken = true; llt = Date.now(); } const nw = Date.now(); if ((spoken && (nw - llt) > 1800) || (nw - st0) > 14000) { try { rec.stop(); } catch {} return; } raf = requestAnimationFrame(mon); };
          raf = requestAnimationFrame(mon);
        };
        const initMic = async () => { if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { VVPlugin.showToast("মাইক সাপোর্ট নেই!", "error"); return false; } if (!stream) stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); if (!actx) { const AC = window.AudioContext || window.webkitAudioContext; actx = new AC(); } return true; };
        if (hBtn) {
          hBtn.onclick = () => {
            VVPlugin.openModal("💖 " + AI_NAME + " (Jarvis)", '<div class="flex flex-col items-center space-y-2.5 py-1 text-center"><div id="abmVoiceOrb" class="w-24 h-24 rounded-full bg-gradient-to-tr from-cyan-500 to-purple-600 flex items-center justify-center text-4xl shadow-2xl transition-all">👩</div><div><div id="abmVoiceState" class="text-sm font-extrabold text-white">💖 প্রস্তুত আছি!</div><div id="abmVoiceSub" class="text-[11px] text-gray-300 mt-0.5">মিসিং মুভি, গিফট, চ্যানেল পোস্ট, প্রোমো কোড—যা বলবে হিসাব করে করব</div></div><div id="abmVoiceLog" class="hidden w-full p-2.5 rounded-2xl bg-black/50 border border-white/10 text-left text-[11px] max-h-32 overflow-y-auto"></div><div id="abmConfirmBox" class="hidden w-full"></div><div class="w-full grid grid-cols-2 gap-2"><button id="abmStartCallBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black font-extrabold text-xs shadow-lg">📞 লাইভ কল</button><button id="abmHoldTalkBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-purple-500 to-pink-500 text-white font-extrabold text-xs shadow-lg select-none">🎙️ ধরে কথা বলুন</button><button id="abmForceSendBtn" class="hidden py-2.5 rounded-xl bg-amber-400 text-black font-extrabold text-xs">📤 এখনই পাঠান</button><button id="abmStopCallBtn" class="hidden py-2.5 rounded-xl bg-rose-500 text-white font-extrabold text-xs">🔴 কল কাটুন</button></div><div class="w-full flex gap-1.5 pt-1 border-t border-white/10"><input id="abmTextCmdInp" type="text" placeholder="অর্ডার দাও (যেমন: ২০২৪ সালের মিসিং মুভি দেখাও)..." class="flex-1 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none" /><button id="abmTextCmdBtn" class="px-3 py-2 rounded-xl bg-pink-500 text-white text-xs font-bold">পাঠান</button></div></div>');
            document.getElementById("abmStartCallBtn").onclick = async () => { if (!(await initMic())) return; callActive = true; holdMode = false; document.getElementById("abmStartCallBtn").classList.add("hidden"); document.getElementById("abmHoldTalkBtn").classList.add("hidden"); document.getElementById("abmStopCallBtn").classList.remove("hidden"); document.getElementById("abmForceSendBtn").classList.remove("hidden"); startCycle(); };
            document.getElementById("abmStopCallBtn").onclick = () => stopCall(true);
            document.getElementById("abmForceSendBtn").onclick = () => { if (rec && rec.state === "recording") { spoken = true; try { rec.stop(); } catch {} } };
            const hb = document.getElementById("abmHoldTalkBtn");
            const bh = async (ev) => { ev.preventDefault(); if (callActive || !(await initMic())) return; holdMode = true; spoken = true; hb.innerText = "🔴 শুনছি... ছাড়ো"; startCycle(); };
            const eh = (ev) => { ev.preventDefault(); hb.innerText = "🎙️ ধরে কথা বলুন"; if (holdMode && rec && rec.state === "recording") try { rec.stop(); } catch {} };
            hb.addEventListener("touchstart", bh, { passive: false }); hb.addEventListener("touchend", eh, { passive: false }); hb.addEventListener("mousedown", bh); hb.addEventListener("mouseup", eh);
            const stc = () => { const i = document.getElementById("abmTextCmdInp"), t = i.value.trim(); if (!t) return; i.value = ""; sendVT({ text: t }); };
            document.getElementById("abmTextCmdBtn").onclick = stc; document.getElementById("abmTextCmdInp").onkeydown = (e) => { if (e.key === "Enter") stc(); };
            const oc = window.closeAllModals;
            if (typeof oc === "function" && !oc._abmHooked) { window.closeAllModals = function() { stopCall(false); return oc.apply(this, arguments); }; window.closeAllModals._abmHooked = true; }
          };
        }
      }
    })();
    """
    return {"slot": "header", "html": header_html, "script": js_tpl.replace("__EN_CARDS__", "true" if en_cards else "false").replace("__EN_VOICE__", "true" if en_voice else "false").replace("__EN_PROMO__", "true" if en_promo else "false").replace("__AI_NAME__", json.dumps(ai_name))}

async def on_startup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    get_client_widget._admin_ids = list(ctx.ADMIN_IDS)
    if hasattr(setup, "_smart_get_chat"):
        main_ns["get_cached_chat_messages"] = setup._smart_get_chat; ctx.clear_chat_cache()
    try:
        await setup._silent_col.create_index("query", unique=True)
        await setup._silent_col.create_index([("count", -1)])
        await ctx.users_col.database["abm_promos"].create_index("code", unique=True)
    except Exception: pass
    for r in ctx.app.router.routes:
        if getattr(r, "path", "") == "/api/videos" and hasattr(r, "dependant") and r.dependant.call and not getattr(r.dependant.call, "_abm_wrapped", False):
            orig = r.dependant.call
            @functools.wraps(orig)
            async def wrapped_v(**values):
                res = await orig(**values)
                try:
                    q, pg = str(values.get("q") or "").strip(), int(values.get("page") or 1)
                    if q and pg == 1 and len(q) >= 2 and isinstance(res, dict) and not (res.get("latest") or []):
                        await setup._silent_col.update_one({"query": q.lower()[:60]}, {"$inc": {"count": 1}, "$set": {"last_at": datetime.now(timezone.utc)}}, upsert=True)
                except Exception: pass
                return res
            wrapped_v._abm_wrapped = True; r.dependant.call = wrapped_v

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
                                if mp3: await ctx.bot.send_voice(aid, BufferedInputFile(mp3, filename="morning.mp3"), caption=f"☀️ <b>সকালের রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                                else: await ctx.bot.send_message(aid, f"☀️ <b>সকালের রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                            except Exception: pass
                    if pc.get("proactive_care", True) and 9 <= nb.hour <= 22:
                        last_p = float(await ctx.get_data("ai_bot_master", "last_proactive_ts", 0) or 0)
                        if (time.time() - last_p) >= 21600:
                            db = ctx.users_col.database
                            wp = await db["withdraw_requests"].count_documents({"status": "pending"})
                            bt = await ctx.videos_col.count_documents({"$or": [{"thumbnail": ""}, {"thumbnail": None}], "thumb_file_id": {"$exists": True, "$ne": ""}})
                            if wp >= 3 or bt >= 5:
                                await ctx.set_data("ai_bot_master", "last_proactive_ts", time.time())
                                cfg = await ctx.get_settings()
                                rep, _ = await setup._run_jarvis(ctx.ADMIN_IDS[0], f"SYSTEM AUTO-CHECK: পেন্ডিং Withdraw {wp}টি ও নষ্ট থাম্বনেইল {bt}টি জমেছে। সংক্ষেপে আদর করে এটা জানাও।", cfg)
                                for aid in ctx.ADMIN_IDS:
                                    try: await ctx.bot.send_message(aid, f"💖 {html.escape(rep)}", parse_mode="HTML")
                                    except Exception: pass
            except Exception as ex: print(f"[AutonomousLoop Error] {ex}")
            await asyncio.sleep(120)
    asyncio.create_task(_autonomous_loop())
