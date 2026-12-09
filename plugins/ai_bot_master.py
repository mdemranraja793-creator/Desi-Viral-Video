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
    "name": "🎙️ AI Live Voice & Super Jarvis",
    "version": "3.2",
    "description": "বট DM-এ সঠিক মুভি লিংক + ১-ক্লিক রিকোয়েস্ট (১ মিনিটে ডিলিট), চ্যাটে পোস্টার লিংক কার্ড, Admin Live Voice ও ১২টি সুপার AI ক্ষমতা।",
    "default_enabled": True,
    "ui_slot": "header",
    "config_schema": [
        {"key": "enable_live_voice", "label": "🎙️ Admin Live Voice Call চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "enable_chat_cards", "label": "💬 চ্যাটে ক্লিকেবল মুভি কার্ড ও অটো-রিকোয়েস্ট দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_dm_ai", "label": "🤖 বট DM-এ ইউজার মুভি লিংক ও Admin কমান্ড চালু?", "type": "boolean", "default": True},
        {"key": "dm_auto_delete_sec", "label": "⏳ বট DM মুভি রেজাল্ট কত সেকেন্ড পর ডিলিট হবে?", "type": "number", "default": 60},
        {"key": "daily_morning_report", "label": "☀️ প্রতিদিন সকাল ৯:৩০-এ Admin-কে AI রিপোর্ট পাঠাবে?", "type": "boolean", "default": False},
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
HINT_WORDS = {
    "hindi", "hin", "bangla", "bengali", "english", "eng", "tamil", "telugu", "malayalam",
    "kannada", "korean", "dual", "audio", "dubbed", "sub", "esub", "4k", "1080p", "720p", "480p", "360p",
    "হিন্দি", "বাংলা", "ইংলিশ", "ডাবিং"
}

def _split_query_words(text: str) -> tuple:
    s = re.sub(r"[?!.,।@#$%^&*()_\-+=\[\]{}:;\"'<>~`/\\|]+", " ", (text or "").lower())
    core, hints = [], []
    for w in s.split():
        if w in STOP_WORDS:
            continue
        if w in HINT_WORDS:
            hints.append(w)
        elif len(w) >= 2 or w.isdigit():
            core.append(w)
    return core[:5], hints[:3]

def _clean_search_words(text: str) -> list:
    return _split_query_words(text)[0]

def _norm_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9\u0980-\u09ff]+", "", (text or "").lower())

async def _text_to_female_voice_mp3(text: str, voice_name: str = "bn-BD-NabanitaNeural") -> bytes:
    clean = re.sub(r"\s+", " ", re.sub(r"[*_`#\[\]<>|•]+", " ", re.sub(r"https?://\S+", "", text or ""))).strip()[:450]
    if not clean:
        return b""
    if HAS_EDGE_TTS:
        try:
            comm = edge_tts.Communicate(clean, voice_name.strip() or "bn-BD-NabanitaNeural", rate="+6%", pitch="+2Hz")
            chunks = [c["data"] async for c in comm.stream() if c.get("type") == "audio"]
            if len(b"".join(chunks)) > 500:
                return b"".join(chunks)
        except Exception as ex:
            print(f"[EdgeTTS Warn] {ex}")
    try:
        parts, cur = [], ""
        for w in clean.split():
            if len(cur) + len(w) + 1 <= 170:
                cur = f"{cur} {w}".strip()
            else:
                if cur: parts.append(cur)
                cur = w
        if cur: parts.append(cur)
        out = []
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            for p in parts[:3]:
                r = await client.get(f"https://translate.google.com/translate_tts?ie=UTF-8&q={urllib.parse.quote(p)}&tl=bn&client=tw-ob", headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and len(r.content) > 400:
                    out.append(r.content)
        return b"".join(out)
    except Exception:
        return b""

async def _transcribe_audio_with_ai(audio_bytes: bytes, mime_type: str, cfg: dict, main_ns: dict) -> str:
    loaded = main_ns.get("LOADED_PLUGINS") or {}
    if "gemini_ai" in loaded:
        gem_mod = loaded["gemini_ai"]["module"]
        p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
        gem_keys = gem_mod._parse_keys(p_saved.get("gemini_keys", ""))
        if gem_keys:
            b64_a = base64.b64encode(audio_bytes).decode("ascii")
            models = list(dict.fromkeys([str(p_saved.get("preferred_model") or "gemini-2.5-flash").strip(), "gemini-2.5-flash", "gemini-flash-latest"]))
            async with httpx.AsyncClient(timeout=18.0) as client:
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
                                if txt and txt.upper() != "EMPTY" and not re.search(r"[þðæøåÞÐÆØÅ¿¡]", txt):
                                    return txt
                        except Exception:
                            pass
    groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip() and k != "__gemini_fallback__"]
    if groq_keys:
        ext = "ogg" if "ogg" in mime_type else ("mp4" if "mp4" in mime_type else "webm")
        bn_prompt = "বাংলাদেশে কথা হচ্ছে। মুভি, ভিডিও, আজকে, কতজন, ইউজার, লাইভ, ফরওয়ার্ড, লক, আনলক, থাম্বনেইল, রিকোয়েস্ট, রিপোস্ট, পাবলিশ, ডিলিট, কয়েন, ভিআইপি, মেইনটেন্যান্স, ব্রডকাস্ট, ডাটাবেস, অডিট, সুমি।"
        async with httpx.AsyncClient(timeout=18.0) as client:
            for key in groq_keys[:2]:
                for w_mdl in ("whisper-large-v3", "whisper-large-v3-turbo"):
                    try:
                        r = await client.post("https://api.groq.com/openai/v1/audio/transcriptions", headers={"Authorization": f"Bearer {key}"}, data={"model": w_mdl, "language": "bn", "temperature": "0", "prompt": bn_prompt}, files={"file": (f"voice.{ext}", audio_bytes, mime_type)})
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
    requests_col, withdraw_col, index_col, analytics_col, silent_col = db["video_requests"], db["withdraw_requests"], db["channel_index"], db["ad_analytics"], db["silent_searches"]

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
            sn = int(m_ser.group(1) if m_ser else q)
            doc = await ctx.videos_col.find_one({**base_f, "serial_num": sn})
            if doc: return [_serialize_card(doc)]

        core_words, hint_words = _split_query_words(q)
        strong_words = [w for w in core_words if len(w) >= 2 and not w.isdigit()]
        num_words = [w for w in core_words if w.isdigit()]
        if not strong_words: return []

        and_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in core_words[:4]]
        docs = await ctx.videos_col.find({**base_f, "$and": and_c}).sort("created_at", -1).limit(12).to_list(12)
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
            ai_search = main_ns.get("ai_smart_movie_search")
            if callable(ai_search):
                try:
                    ai_docs = (await ai_search(" ".join(core_words), allow_18=allow_18, cfg=cfg))[:limit]
                    if num_words: ai_docs = [d for d in ai_docs if all(nw in _norm_alnum(d.get("title", "")) for nw in num_words)]
                    docs = ai_docs
                except Exception:
                    pass
        return [_serialize_card(d) for d in docs[:limit]]

    async def smart_get_cached_chat_messages():
        cc = main_ns.get("CHAT_CACHE")
        if isinstance(cc, dict) and cc.get("data") is not None and time.time() < cc.get("expires", 0):
            return cc["data"]
        docs = await ctx.chat_col.find().sort("created_at", -1).limit(50).to_list(50)
        docs.reverse()
        msgs = []
        for d in docs:
            cards = d.get("cards") or _CHAT_CARDS_MAP.get(d.get("text", "")) or []
            if not cards and d.get("role") == "ai":
                s_nums = [int(x) for x in re.findall(r"#(\d{1,5})\b", d.get("text") or "")][:2]
                if s_nums:
                    s_docs = await ctx.videos_col.find({"serial_num": {"$in": s_nums}, "is_published": {"$ne": False}, "is_18": {"$ne": True}}).to_list(2)
                    cards = [_serialize_card(sd) for sd in s_docs]
            msgs.append({"id": str(d["_id"]), "user_id": d["user_id"], "name": d.get("name", "User"), "role": d.get("role", "user"), "avatar": d.get("avatar", ""), "reply_to_name": d.get("reply_to_name", ""), "reply_to_text": d.get("reply_to_text", ""), "text": d.get("text", ""), "cards": cards, "ts": d["created_at"].replace(tzinfo=timezone.utc).isoformat()})
        if isinstance(cc, dict):
            cc["data"], cc["expires"] = msgs, time.time() + 4
        return msgs

    async def smart_maybe_trigger_ai_reply(user_name: str, user_text: str):
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_chat_cards", True):
            return await orig_trigger_ai(user_name, user_text)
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
                rec = await ctx.chat_col.find().sort("created_at", -1).limit(6).to_list(6)
                rec.reverse()
                hist = [{"role": "assistant" if d.get("role") == "ai" else "user", "content": d.get("text", "") if d.get("role") == "ai" else f"[{d.get('name', 'User')}]: {d.get('text', '')}"} for d in rec if (d.get("text") or "").strip()] or [{"role": "user", "content": f"[{user_name}]: {user_text}"}]

                f_info = ", ".join(f"#{c['serial']} {c['title']}" for c in found_cards) if found_cards else "None"
                sys_p = (
                    f"You are '{bot_name}', a warm Bangladeshi girl in a movie app chat. Style: {cfg.get('ai_bot_style', 'মিষ্টি ও মজার')}.\n"
                    f"VIP={cfg.get('vip_coin_price', 50)} coins. Sound issue -> download & play in VLC/MX Player.\n"
                    f"Matched: [{f_info}]. Catalog: [{cat_txt}].\n"
                    f"1) Reply casually in spoken Bengali using 'তুমি' (1-2 short sentences). Start directly with @{user_name}.\n"
                    f"2) If Matched!=None (or found in Catalog, cite #serial): say it's uploaded and to tap the clickable link/card right below!\n"
                    f"3) If user asked for a movie/series NOT in Matched/Catalog: say it's not uploaded yet and to tap the Request button below, and append [REQ: movie name] at end.\n"
                    f"4) For normal chat/greeting, never add [REQ:...]."
                )
                ai_reply, _, _ = await main_ns["call_groq_chat"](keys, sys_p, hist, max_tokens=350, temperature=0.85)
                if not ai_reply: return

                req_tag = ""
                m_req = re.search(r"\[REQ:\s*([^\]]+)\]", ai_reply, flags=re.I)
                if m_req:
                    req_tag = m_req.group(1).strip()[:60]
                    ai_reply = re.sub(r"\s*\[REQ:[^\]]*\]", "", ai_reply, flags=re.I).strip()
                ai_reply = re.sub(r"^\[.*?\]:\s*", "", ai_reply).strip()
                if not ai_reply.startswith(f"@{user_name}"): ai_reply = f"@{user_name} {ai_reply}".strip()
                ai_reply = ai_reply[:360]

                if not found_cards:
                    s_nums = [int(s) for s in re.findall(r"#(\d{1,5})\b", ai_reply)][:2]
                    if s_nums:
                        s_docs = await ctx.videos_col.find({"serial_num": {"$in": s_nums}, "is_published": {"$ne": False}, "is_18": {"$ne": True}}).to_list(2)
                        found_cards = [_serialize_card(sd) for sd in s_docs]

                cards_payload = found_cards[:2] if found_cards else []
                if not cards_payload:
                    low_t = user_text.lower()
                    if req_tag or any(p in ai_reply.lower() for p in ("আপলোড হয়নি", "নেই", "নাই", "রিকোয়েস্ট", "পাওয়া যায়নি", "আসেনি", "request")) or any(h in low_t for h in ("মুভি", "সিরিজ", "movie", "series", "চাই", "দাও", "আছে", "নাকি", "link", "chai", "লাগবে")):
                        cq = req_tag or (" ".join(_clean_search_words(user_text)) or user_text[:40])
                        if len(cq.strip()) >= 2: cards_payload = [{"kind": "request", "query": cq.strip()}]

                await ctx.chat_col.insert_one({"user_id": -1, "name": bot_name[:28], "role": "ai", "avatar": (cfg.get("ai_bot_avatar") or "").strip(), "reply_to_name": user_name[:28], "reply_to_text": user_text[:80], "text": ai_reply, "cards": cards_payload, "created_at": datetime.now(timezone.utc)})
                if cards_payload:
                    if len(_CHAT_CARDS_MAP) > 150: _CHAT_CARDS_MAP.clear()
                    _CHAT_CARDS_MAP[ai_reply] = cards_payload
                ai_state["last_reply_ts"] = time.time()
                ctx.clear_chat_cache()
            except Exception as ex:
                print(f"[AIBotMaster Chat Error] {ex}")

    if callable(orig_trigger_ai): main_ns["maybe_trigger_ai_reply"] = smart_maybe_trigger_ai_reply
    main_ns["get_cached_chat_messages"] = smart_get_cached_chat_messages

    @ctx.api_router.post("/ai_bot_master/quick-request")
    async def api_chat_quick_request(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        title = str(body.get("title") or "").strip()[:120]
        if len(title) < 2: raise HTTPException(400, "সঠিক নাম দিন!")
        await requests_col.insert_one({"user_id": tg_user["id"], "name": tg_user.get("first_name", "User"), "title": title, "created_at": datetime.now(timezone.utc)})
        return {"ok": True}

    async def _find_videos_app(query: str = "", serial: int = 0, limit: int = 5) -> list:
        if serial and int(serial) > 0:
            d = await ctx.videos_col.find_one({"serial_num": int(serial)})
            return [d] if d else []
        words = _clean_search_words(query)
        cond = {"$and": [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:3]]} if words else ({"title": {"$regex": re.escape(query[:40]), "$options": "i"}} if query else {})
        return await ctx.videos_col.find(cond).sort("created_at", -1).limit(limit).to_list(limit)

    async def _build_morning_report() -> str:
        now, today_bd = datetime.now(timezone.utc), datetime.now(BD_TZ).strftime("%Y-%m-%d")
        tot_u = await ctx.users_col.count_documents({})
        act_24 = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
        live_u = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
        ads = await analytics_col.find().sort("date", -1).limit(3).to_list(3)
        td = next((d for d in ads if d.get("date") == today_bd), {})
        ht, hc = {}, {}
        for d in ads:
            for h, c in (d.get("hours") or {}).items(): ht[h] = ht.get(h, 0) + c
            for h, c in (d.get("high_cpm_hours") or {}).items(): hc[h] = hc.get(h, 0) + c
        bh = max(ht, key=ht.get) if ht else "21"
        bc = max(hc, key=hc.get) if hc else bh
        lbl = main_ns["hour_ampm_label"]
        top_s = await silent_col.find().sort("count", -1).limit(3).to_list(3)
        sil_t = ", ".join(f"'{s['query']}' ({s.get('count', 1)})" for s in top_s) or "নেই"
        wp = await withdraw_col.count_documents({"status": "pending"})
        return f"বস, রিপোর্ট: লাইভ {live_u}, ২৪ঘ অ্যাক্টিভ {act_24} (মোট {tot_u})। আজ আনলক: Monetag {td.get('monetag',0)}, Direct {td.get('direct',0)}, Coin {td.get('coin',0)}। পিক সময় {lbl(int(bh))}, High-CPM {lbl(int(bc))}। না পাওয়া সার্চ: {sil_t}। পেন্ডিং Withdraw {wp}টি।"

    async def _run_confirmed_action(p: dict) -> str:
        act = p.get("action")
        if act == "delete_video" and ObjectId.is_valid(p.get("vid_id", "")):
            await ctx.videos_col.delete_one({"_id": ObjectId(p["vid_id"])}); ctx.clear_feed_cache()
            return f"🗑️ '{p.get('title')}' ডিলিট করে দিয়েছি বস।"
        if act == "clear_requests":
            r = await requests_col.delete_many({}); return f"🧹 {r.deleted_count}টি রিকোয়েস্ট ক্লিয়ার করেছি বস।"
        if act == "clear_chat":
            await ctx.chat_col.delete_many({}); ctx.clear_chat_cache(); return "🧹 চ্যাট ক্লিয়ার করেছি বস।"
        if act == "broadcast" and callable(main_ns.get("do_broadcast")):
            asyncio.create_task(main_ns["do_broadcast"](p.get("text", ""), "")); return "🚀 ব্রডকাস্ট শুরু করেছি বস!"
        if act == "targeted_nudge":
            async def _sn():
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔥 অ্যাপে যান", web_app=WebAppInfo(url=ctx.mini_app_url))]]) if ctx.mini_app_url else None
                for u_id in p.get("uids", []):
                    try: await ctx.bot.send_message(int(u_id), p.get("text", ""), parse_mode="HTML", reply_markup=kb); await asyncio.sleep(0.06)
                    except Exception: pass
            asyncio.create_task(_sn()); return f"🎯 {len(p.get('uids', []))} জন ইউজারকে মেসেজ পাঠানো শুরু করেছি!"
        if act == "auto_schedule":
            for it in p.get("items", []):
                if ObjectId.is_valid(it["id"]): await ctx.videos_col.update_one({"_id": ObjectId(it["id"])}, {"$set": {"is_published": False, "publish_at": datetime.fromisoformat(it["pub_iso"])}})
            ctx.clear_feed_cache(); return f"📅 {len(p.get('items', []))}টি ভিডিও অটো-শিডিউল করেছি বস!"
        if act == "bulk_organize":
            for u in p.get("updates", []):
                if ObjectId.is_valid(u["id"]): await ctx.videos_col.update_one({"_id": ObjectId(u["id"])}, {"$set": u["set"]})
            ctx.clear_feed_cache(); return f"🏷️ {len(p.get('updates', []))}টি ভিডিওর ক্যাটাগরি/টাইটেল আপডেট করেছি!"
        return "সম্পন্ন হয়েছে বস।"

    @ctx.api_router.post("/ai_bot_master/confirm")
    async def api_admin_confirm_action(request: Request):
        body = await request.json()
        tg_u = ctx.verify_telegram_init_data(body.get("initData", ""))
        if tg_u["id"] not in ctx.ADMIN_IDS: raise HTTPException(403, "Unauthorized")
        p = _PENDING_CONFIRMS.pop(str(body.get("cid") or ""), None)
        if not p: raise HTTPException(404, "মেয়াদ শেষ!")
        rep = await _run_confirmed_action(p) if body.get("yes") else "❌ বাতিল করা হয়েছে বস।"
        _, pc = await ctx.get_plugin_config("ai_bot_master")
        mp3 = await _text_to_female_voice_mp3(rep, str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
        return {"ok": True, "reply": rep, "audio_base64": base64.b64encode(mp3).decode("ascii") if mp3 else ""}

    async def _execute_admin_command(cmd: dict, admin_uid: int, cfg: dict) -> tuple:
        act = str(cmd.get("action") or "chat")
        sc, keys, call_ai = main_ns.get("SETTINGS_CACHE"), [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()], main_ns.get("call_groq_chat")

        if act == "stats":
            now = datetime.now(timezone.utc)
            return f"বস, লাইভ {await ctx.users_col.count_documents({'last_active': {'$gte': now - timedelta(minutes=5)}})}, ২৪ঘ {await ctx.users_col.count_documents({'last_active': {'$gte': now - timedelta(hours=24)}})}, মোট ইউজার {await ctx.users_col.count_documents({})}, ভিডিও {await ctx.videos_col.count_documents({'is_published': {'$ne': False}})}টি, রিকোয়েস্ট {await requests_col.count_documents({})}টি, পেন্ডিং Withdraw {await withdraw_col.count_documents({'status': 'pending'})}টি।", None
        if act == "business_advisor": return await _build_morning_report(), None
        if act == "silent_searches":
            docs = await silent_col.find().sort("count", -1).limit(8).to_list(8)
            if not docs: return "বস, এখনো ব্যর্থ সার্চ জমা হয়নি।", None
            pts = [f"'{d['query']}' ({d.get('count',1)} বার{' — 📦 DB-তে আছে!' if await index_col.find_one({'search_text': {'$regex': re.escape(d['query'][:25]), '$options': 'i'}}) else ''})" for d in docs]
            return "বস, না পাওয়া টপ সার্চ: " + " | ".join(pts), None
        if act == "request_clusters":
            reqs = await requests_col.find().sort("created_at", -1).limit(40).to_list(40)
            if not reqs: return "বস, পেন্ডিং রিকোয়েস্ট নেই।", None
            cl = {}
            for r in reqs: cl.setdefault(" ".join(_clean_search_words(r.get("title", ""))) or r.get("title", "").lower()[:20], []).append(r.get("title", ""))
            return "বস, বেশি চাহিদার রিকোয়েস্ট: " + " | ".join(f"{a[0]} ({len(a)} বার)" for a in sorted(cl.values(), key=len, reverse=True)[:5]), None
        if act == "library_audit":
            docs = await ctx.videos_col.find({}, {"serial_num": 1, "title": 1, "content_type": 1, "parts": 1, "thumbnail": 1}).limit(500).to_list(500)
            nm, mep, bt = {}, [], 0
            for d in docs:
                sn, ps = d.get("serial_num", 0), d.get("parts") or []
                if not d.get("thumbnail"): bt += 1
                k = re.sub(r"[^a-z0-9]+", "", (d.get("title") or "").lower())
                if len(k) >= 4: nm.setdefault(k, []).append(f"#{sn}")
                if d.get("content_type") == "series" and len(ps) >= 2:
                    bs = {}
                    for p in ps:
                        if not p.get("is_season_complete") and (p.get("ep_num") or p.get("part_num")):
                            bs.setdefault(int(p.get("season") or 1), set()).add(int(p.get("ep_num") or p.get("part_num")))
                    for s, eps in bs.items():
                        ms = [str(x) for x in range(1, max(eps)) if x not in eps]
                        if ms: mep.append(f"#{sn} S{s:02d} (Ep {','.join(ms[:3])})")
            return f"বস, {len(docs)}টি অডিট: ডুপ্লিকেট {', '.join(' & '.join(v) for v in nm.values() if len(v)>1)[:4] or 'নেই'} | মিসিং {', '.join(mep[:4]) or 'নেই'} | নষ্ট থাম্বনেইল {bt}টি।", None
        if act == "health_watchdog":
            bt = await ctx.videos_col.count_documents({"$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}], "thumb_file_id": {"$exists": True, "$ne": ""}})
            return f"বস, হেলথ: নষ্ট থাম্বনেইল {bt}টি, সর্বশেষ AI এরর: {(main_ns.get('AI_STATE') or {}).get('last_error', '')[:50] or 'নেই'}।", None
        if act == "abuse_radar":
            uid_c = int(cmd.get("user_id") or 0)
            if uid_c:
                u = await ctx.users_col.find_one({"user_id": uid_c})
                if not u: return f"বস, {uid_c} পাওয়া যায়নি।", None
                refs = await ctx.users_col.find({"referred_by": uid_c}).to_list(100)
                blk, sip = sum(1 for r in refs if r.get("is_blocked")), sum(1 for r in refs if u.get("last_ip") and r.get("last_ip") == u.get("last_ip"))
                return f"বস, {u.get('name')} ({uid_c}): {len(refs)} রেফারের {blk}টি ব্লকড ও {sip}টি একই IP-র।", None
            gr = await ctx.users_col.aggregate([{"$match": {"last_ip": {"$exists": True, "$ne": ""}}}, {"$group": {"_id": "$last_ip", "cnt": {"$sum": 1}, "uids": {"$push": "$user_id"}}}, {"$match": {"cnt": {"$gte": 3}}}, {"$sort": {"cnt": -1}}, {"$limit": 3}]).to_list(3)
            return ("🚨 বস, একই IP-তে মাল্টিপল অ্যাকাউন্ট: " + ", ".join(f"{g['_id']} ({g['cnt']})" for g in gr)) if gr else "বস, একই IP-তে সন্দেহজনক অ্যাকাউন্ট নেই!", None
        if act == "chat_xray":
            cd = await ctx.chat_col.find({"user_id": {"$gt": 0}}).sort("created_at", -1).limit(50).to_list(50)
            if not cd: return "বস, চ্যাটে বিশ্লেষণের মেসেজ নেই।", None
            if keys and callable(call_ai):
                ans, _, _ = await call_ai(keys, "Summarize user complaints, requests & spammers in 2 short Bengali sentences.", [{"role": "user", "content": "\n".join(f"[{d.get('user_id')}] {d.get('text')}" for d in cd[:40])}], max_tokens=280, temperature=0.4)
                if ans: return f"বস, চ্যাট X-Ray: {ans.strip()}", None
            return f"বস, সাম্প্রতিক {len(cd)}টি মেসেজ আছে।", None
        if act == "vip_sniper":
            vp = int(cfg.get("vip_coin_price") or 50)
            nv = await ctx.users_col.find({"coins": {"$gte": max(10, vp - 10), "$lt": vp}, "is_blocked": {"$ne": True}}, {"user_id": 1}).limit(150).to_list(150)
            ch = await ctx.users_col.find({"last_active": {"$lte": datetime.now(timezone.utc) - timedelta(days=3)}, "total_refs": {"$gte": 1}, "is_blocked": {"$ne": True}}, {"user_id": 1}).limit(150).to_list(150)
            uids = list({u["user_id"] for u in nv + ch})
            if not uids: return "বস, টার্গেট করার মতো ইউজার কম আছে।", None
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "targeted_nudge", "uids": uids, "text": "👑 আপনার অ্যাকাউন্টে প্রায় VIP-র সমান কয়েন আছে! অ্যাপে ঢুকে কাজ করলেই ফ্রি VIP পাবেন!"}
            return f"বস, {len(uids)} জন VIP-র কাছাকাছি ও অফলাইন ইউজার পেয়েছি। মেসেজ পাঠাবো?", (cid, f"🎯 {len(uids)} জনকে পাঠান")
        if act == "ai_broadcast_draft":
            tv = await ctx.videos_col.find({"is_published": {"$ne": False}, "is_18": {"$ne": True}}).sort("views", -1).limit(5).to_list(5)
            titles = ", ".join(f"#{v.get('serial_num',0)} {v['title']}" for v in tv)
            draft = f"🔥 আজকের হট মুভি: {titles[:100]}! এখনি দেখুন!"
            if keys and callable(call_ai):
                ans, _, _ = await call_ai(keys, "Write 2 short exciting Bengali broadcast lines promoting these movies.", [{"role": "user", "content": titles or "Movies"}], max_tokens=200, temperature=0.8)
                if ans: draft = ans.strip()[:350]
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": draft}
            return f"বস, ড্রাফট:\n\"{draft}\"\nপাঠাবো?", (cid, "🚀 ব্রডকাস্ট পাঠান")
        if act == "auto_schedule":
            dr = await ctx.videos_col.find({"is_published": False, "$or": [{"publish_at": {"$exists": False}}, {"publish_at": None}]}).sort("created_at", 1).limit(10).to_list(10)
            if not dr: return "বস, কোনো ড্রাফট ভিডিও নেই।", None
            nb = datetime.now(BD_TZ)
            its = [{"id": str(d["_id"]), "pub_iso": (nb + timedelta(days=i+1)).replace(hour=21, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()} for i, d in enumerate(dr)]
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "auto_schedule", "items": its}
            return f"বস, {len(its)}টি ড্রাফট আগামী দিনগুলোর রাত ৯টায় শিডিউল করব?", (cid, f"📅 {len(its)}টি শিডিউল করুন")
        if act == "bulk_organize":
            ms = await ctx.videos_col.find({"$or": [{"category": ""}, {"category": {"$exists": False}}]}).sort("created_at", -1).limit(15).to_list(15)
            if not ms or not keys or not callable(call_ai): return "বস, সাজানোর মতো ক্যাটাগরি-ছাড়া ভিডিও নেই।", None
            cmap = {c["id"]: c["name"] for c in main_ns["get_cfg_categories"](cfg)}
            ans, _, _ = await call_ai(keys, f"Categorize into [{', '.join(cmap)}] & clean titles. JSON array ONLY: [{{'id':'...','cat':'id','title':'...'}}]", [{"role": "user", "content": "\n".join(f"{m['_id']} | {m['title']}" for m in ms)}], max_tokens=600, temperature=0.2)
            upds, ma = [], re.search(r"\[[\s\S]*\]", ans or "")
            if ma:
                try:
                    for it in json.loads(ma.group(0)):
                        if it.get("cat") in cmap and it.get("id"): upds.append({"id": it["id"], "set": {"category": it["cat"], "category_name": cmap[it["cat"]], **({"title": str(it["title"])[:100]} if it.get("title") else {})}})
                except Exception: pass
            if not upds: return "বস, স্পষ্ট ম্যাচ পাইনি।", None
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "bulk_organize", "updates": upds}
            return f"বস, {len(upds)}টি ভিডিওর ক্যাটাগরি/টাইটেল রেডি করেছি। সেভ করব?", (cid, f"🏷️ {len(upds)}টি সেভ করুন")
        if act == "list_videos":
            vs = await _find_videos_app(limit=6)
            return ("বস, শেষ ৬টি: " + " | ".join(f"#{v.get('serial_num',0)} {v['title'][:28]}" for v in vs)) if vs else "ভিডিও নেই।", None
        if act == "search_movie":
            vs = await _find_videos_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), limit=4)
            return ("বস, অ্যাপে আছে: " + ", ".join(f"#{v.get('serial_num',0)} {v['title']}" for v in vs)) if vs else "বস, অ্যাপে পাইনি।", None
        if act == "search_db_upload":
            q = str(cmd.get("query") or "").strip()
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if "smart_db_matcher" not in loaded: return "বস, Smart DB Matcher চালু নেই।", None
            dbm = loaded["smart_db_matcher"]["module"]
            _, pc = await ctx.get_plugin_config("smart_db_matcher")
            chs, kws = dbm._get_configured_channel_ids(pc), dbm._extract_keywords(q)
            ms = await index_col.find({**({"channel_id": {"$in": chs}} if chs else {}), "$and": [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in kws]}).sort([("quality_rank", 1), ("message_id", -1)]).limit(12).to_list(12) if kws else []
            if not ms: return f"বস, ডাটাবেস চ্যানেলে '{q}' পাইনি।", None
            fd = [{"channel_id": m["channel_id"], "message_id": m["message_id"], "file_id": m["file_id"], "file_name": m.get("file_name",""), "caption": m.get("caption",""), "display_name": m.get("display_name","Video"), "file_size": m.get("file_size",0), "duration": m.get("duration",0), "quality": m.get("quality",""), "quality_rank": m.get("quality_rank",0), "lang_badge": dbm._detect_language(m.get("file_name",""), m.get("caption",""))[0], "lang_tag": dbm._detect_language(m.get("file_name",""), m.get("caption",""))[1]} for m in ms]
            fid = str(ObjectId())
            await ctx.set_data("smart_db_matcher", f"match_{fid}", {"req_id": fid, "req_user_id": 0, "req_user_name": "Boss", "req_title": q, "req_lang": dbm._detect_requested_language(q), "files": fd, "selected": list(range(len(fd))), "status": "pending"})
            await ctx.bot.send_message(admin_uid, f"🤖 <b>Jarvis DB সার্চ:</b> {html.escape(q)} ({len(fd)} টি)", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"🔍 যাচাই ও আপলোড ({len(fd)})", callback_data=f"dbm_open:{fid}")]]))
            return f"বস, '{q}'-এর {len(fd)}টি ফাইল পেয়ে বটে আপলোড কার্ড পাঠিয়েছি!", None
        if act == "repost_video":
            vs = await _find_videos_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), limit=1)
            if not vs: return "ভিডিও পাইনি।", None
            await main_ns["repost_video_doc"](vs[0], datetime.now(timezone.utc)); return f"জি বস, #{vs[0].get('serial_num',0)} রিপোস্ট করেছি!", None
        if act == "publish_video":
            vs = await _find_videos_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), limit=1)
            if not vs: return "ভিডিও পাইনি।", None
            now = datetime.now(timezone.utc)
            await ctx.videos_col.update_one({"_id": vs[0]["_id"]}, {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}})
            ctx.clear_feed_cache(); await main_ns["send_channel_notification"](vs[0]); return f"জি বস, #{vs[0].get('serial_num',0)} পাবলিশ করেছি!", None
        if act == "rename_video":
            vs = await _find_videos_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), limit=1)
            nt = str(cmd.get("new_title") or "").strip()[:120]
            if not vs or len(nt) < 2: return "সঠিক নাম ও ভিডিও বলুন।", None
            await ctx.videos_col.update_one({"_id": vs[0]["_id"]}, {"$set": {"title": nt}}); ctx.clear_feed_cache(); return f"জি বস, নাম '{nt}' করেছি!", None
        if act == "delete_video":
            vs = await _find_videos_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), limit=1)
            if not vs: return "ভিডিও পাইনি।", None
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "delete_video", "vid_id": str(vs[0]["_id"]), "title": vs[0]["title"]}
            return f"বস, #{vs[0].get('serial_num',0)} '{vs[0]['title']}' ডিলিট করবেন?", (cid, "🗑️ হ্যাঁ, ডিলিট করুন")
        if act == "forward_lock":
            val, sn = bool(cmd.get("value", True)), int(cmd.get("serial") or 0)
            if sn > 0: await ctx.videos_col.update_one({"serial_num": sn}, {"$set": {"protect_content": val}}); return f"জি বস, #{sn} লক={val} করেছি।", None
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"plugins_config.forward_guard.enabled": True, "plugins_config.forward_guard.force_lock_all": val}}, upsert=True)
            if isinstance(sc, dict): sc["data"] = None
            r = await ctx.videos_col.update_many({}, {"$set": {"protect_content": val}}); return f"জি বস, সব {r.modified_count}টি ভিডিও {'Lock' if val else 'Unlock'} করেছি।", None
        if act == "list_requests":
            rs = await requests_col.find().sort("created_at", -1).limit(8).to_list(8)
            return ("বস, রিকোয়েস্ট: " + ", ".join(r.get("title", "") for r in rs)) if rs else "রিকোয়েস্ট নেই।", None
        if act == "clear_requests":
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "clear_requests"}
            return "বস, সব রিকোয়েস্ট ক্লিয়ার করবেন?", (cid, "🧹 সব রিকোয়েস্ট ক্লিয়ার")
        if act == "list_withdraws":
            ws = await withdraw_col.find({"status": "pending"}).sort("created_at", -1).limit(6).to_list(6)
            return ("বস, পেন্ডিং Withdraw: " + ", ".join(f"{w.get('name')} ({w.get('amount_bdt')}৳)" for w in ws)) if ws else "পেন্ডিং Withdraw নেই।", None
        if act == "scan_status":
            job = await ctx.get_data("smart_db_matcher", "scan_job", {}) or {}
            return f"বস, ইনডেক্স {await index_col.count_documents({})}টি। স্ক্যান: {job.get('cur_id',0)}/{job.get('end_id',0)}।", None
        if act in ("user_info", "give_coins", "give_vip", "mute_user"):
            t_uid = cmd.get("user_id")
            if not isinstance(t_uid, int): return "বস, ইউজারের আইডি দিন।", None
            u = await ctx.users_col.find_one({"user_id": t_uid})
            if not u: return f"বস, {t_uid} পাওয়া যায়নি।", None
            if act == "user_info": return f"বস, {u.get('name')} ({t_uid}): কয়েন {u.get('coins',0)}, রেফার {u.get('total_refs',0)}, মিউট={bool(u.get('chat_muted'))}।", None
            if act == "give_coins":
                amt = int(cmd.get("amount") or 0)
                await ctx.users_col.update_one({"user_id": t_uid}, {"$inc": {"coins": amt}}); return f"জি বস, {t_uid}-এ {amt} কয়েন আপডেট করেছি।", None
            if act == "give_vip":
                days = int(cmd.get("days") or 1)
                nv = None if days <= 0 else ((u["vip_until"].replace(tzinfo=timezone.utc) if u.get("vip_until") and u["vip_until"].replace(tzinfo=timezone.utc) > datetime.now(timezone.utc) else datetime.now(timezone.utc)) + timedelta(days=days))
                await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"vip_until": nv}}); return f"জি বস, {t_uid}-এর VIP আপডেট করেছি।", None
            if act == "mute_user":
                val = bool(cmd.get("value", True))
                await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"chat_muted": val}})
                if val: await ctx.chat_col.delete_many({"user_id": t_uid}); ctx.clear_chat_cache()
                return f"জি বস, {t_uid} মিউট={val} করেছি।", None
        if act == "send_chat":
            mt = str(cmd.get("text") or "").strip()[:400]
            if mt: await ctx.chat_col.insert_one({"user_id": 0, "name": "Admin", "role": "admin", "text": mt, "created_at": datetime.now(timezone.utc)}); ctx.clear_chat_cache(); return "জি বস, চ্যাটে পাঠিয়েছি।", None
        if act == "clear_chat":
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "clear_chat"}
            return "বস, চ্যাট ক্লিয়ার করবেন?", (cid, "🧹 চ্যাট ক্লিয়ার")
        if act == "set_setting":
            k, v = str(cmd.get("key") or ""), cmd.get("value")
            if k == "viral_mode_active": await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"plugins_config.viral_auto_post.viral_mode_active": bool(v)}}, upsert=True)
            elif k in {"maintenance_mode", "chat_enabled", "mystery_box_enabled", "free_hour_enabled", "ai_chat_enabled"}: await ctx.settings_col.update_one({"_id": "global"}, {"$set": {k: bool(v)}}, upsert=True)
            elif k in {"vip_coin_price", "unlock_all_coin_price", "ad_timer", "daily_coin_reward"} and isinstance(v, (int, float)): await ctx.settings_col.update_one({"_id": "global"}, {"$set": {k: max(1, int(v))}}, upsert=True)
            elif k == "welcome_notice" and isinstance(v, str): await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"welcome_notice": v.strip()[:250]}}, upsert=True)
            else: return "সেটিংস বুঝতে পারিনি।", None
            if isinstance(sc, dict): sc["data"] = None
            return f"জি বস, {k} আপডেট করেছি!", None
        if act == "toggle_plugin":
            pid, val = str(cmd.get("plugin_id") or ""), bool(cmd.get("value", True))
            if pid not in (main_ns.get("LOADED_PLUGINS") or {}): return "প্লাগইন পাইনি।", None
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {f"plugins_config.{pid}.enabled": val}}, upsert=True)
            if isinstance(sc, dict): sc["data"] = None
            return f"জি বস, {pid} {'ON' if val else 'OFF'} করেছি।", None
        if act == "fix_thumbs":
            broken = await ctx.videos_col.find({"$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}], "thumb_file_id": {"$exists": True, "$ne": ""}}).limit(15).to_list(15)
            if not broken: return "বস, সব থাম্বনেইল ঠিক আছে!", None
            async def _bh():
                for v in broken:
                    try:
                        u = await main_ns["process_and_upload_thumb"](v["thumb_file_id"])
                        if u: await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"thumbnail": u}})
                    except Exception: pass
                ctx.clear_feed_cache()
            asyncio.create_task(_bh()); return f"জি বস, {len(broken)}টি থাম্বনেইল ঠিক করা শুরু করেছি।", None
        if act == "broadcast":
            t = str(cmd.get("text") or "").strip()
            if len(t) < 3: return "ব্রডকাস্ট টেক্সট বলুন।", None
            cid = secrets.token_hex(4); _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": t}
            return f"বস, পাঠাবো?\n\"{t[:120]}\"", (cid, "🚀 ব্রডকাস্ট পাঠান")
        return "", None

    async def _run_jarvis_turn(admin_uid: int, txt_in: str, cfg: dict) -> tuple:
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai): return "বস, কোনো Gemini বা Groq Key নেই!", None
        bot_name = (cfg.get("ai_bot_name") or "সুমি").strip()
        hist = _LIVE_MEMORY.setdefault(admin_uid, [])
        sys_p = (
            f"You are '{bot_name}', Boss's loyal Bangladeshi female AI Jarvis. Plugins: [{', '.join((main_ns.get('LOADED_PLUGINS') or {}).keys())}].\n"
            'Return ONLY 1 JSON: {"action":"...","reply":"Short spoken Bengali reply (NO markdown)"}\n'
            "Actions: stats|business_advisor|silent_searches|request_clusters|library_audit|health_watchdog|abuse_radar(user_id?)|chat_xray|vip_sniper|ai_broadcast_draft|auto_schedule|bulk_organize|list_videos|search_movie(query,serial)|search_db_upload(query)|repost_video(query,serial)|publish_video(query,serial)|rename_video(query,serial,new_title)|delete_video(query,serial)|forward_lock(value,serial?)|list_requests|clear_requests|list_withdraws|scan_status|fix_thumbs|broadcast(text)|user_info(user_id)|give_coins(user_id,amount)|give_vip(user_id,days)|mute_user(user_id,value)|send_chat(text)|clear_chat|toggle_plugin(plugin_id,value)|set_setting(key,value)|chat."
        )
        raw, _, _ = await call_ai(keys, sys_p, [*hist[-6:], {"role": "user", "content": txt_in}], max_tokens=500, temperature=0.5)
        if not raw: return "দুঃখিত বস, AI সংযোগ পাচ্ছি না।", None
        reply_txt, confirm_info = "", None
        mj = re.search(r"\{[\s\S]*\}", raw)
        if mj:
            try:
                cmd = json.loads(mj.group(0))
                if cmd.get("action", "chat") != "chat":
                    reply_txt, confirm_info = await _execute_admin_command(cmd, admin_uid, cfg)
                reply_txt = reply_txt or cmd.get("reply", "")
            except Exception: pass
        if not reply_txt: reply_txt = re.sub(r"[`{}\"]+", "", raw).strip()[:280]
        _LIVE_MEMORY[admin_uid] = (hist + [{"role": "user", "content": txt_in}, {"role": "assistant", "content": reply_txt}])[-10:]
        return reply_txt, confirm_info

    @ctx.api_router.post("/ai_bot_master/live-voice")
    async def api_admin_live_voice(request: Request):
        enabled, pc = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not pc.get("enable_live_voice", True): raise HTTPException(400, "Live Voice বন্ধ আছে।")
        body = await request.json()
        uid = ctx.verify_telegram_init_data(body.get("initData", ""))["id"]
        if uid not in ctx.ADMIN_IDS: raise HTTPException(403, "শুধু অ্যাডমিন!")
        cfg = await ctx.get_settings()
        text_inp, audio_b64 = str(body.get("text") or "").strip(), str(body.get("audio_base64") or "")
        if not text_inp and audio_b64:
            ab = base64.b64decode(audio_b64.split(",", 1)[1] if "," in audio_b64 else audio_b64)
            if len(ab) < 2500: return {"ok": True, "empty": True}
            text_inp = await _transcribe_audio_with_ai(ab, str(body.get("mime_type") or "audio/webm").split(";")[0], cfg, main_ns)
            if not text_inp: return {"ok": True, "empty": True, "hint": "স্পষ্ট শুনতে পাইনি, আবার বলুন!"}
        if not text_inp: raise HTTPException(400, "কথা শোনা যায়নি!")
        rep, conf = await _run_jarvis_turn(uid, text_inp, cfg)
        mp3 = await _text_to_female_voice_mp3(rep, str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
        return {"ok": True, "empty": False, "transcript": text_inp, "reply": rep, "confirm": {"cid": conf[0], "label": conf[1]} if conf else None, "audio_base64": base64.b64encode(mp3).decode("ascii") if mp3 else ""}

    @ctx.bot_router.callback_query(F.data.startswith("abm_conf:"))
    async def cb_abm_confirm(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, ans, cid = call.data.split(":", 2)
        p = _PENDING_CONFIRMS.pop(cid, None)
        await call.message.edit_text((await _run_confirmed_action(p) if ans == "yes" else "❌ বাতিল করা হয়েছে।") if p else "⚠️ মেয়াদ শেষ!", parse_mode="HTML")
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

    @ctx.bot_router.message(StateFilter(None), F.from_user & F.from_user.id.in_(ctx.ADMIN_IDS), F.voice | F.audio)
    async def handle_admin_bot_voice(message: types.Message):
        enabled, pc = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not pc.get("enable_dm_ai", True): return
        m = message.voice or message.audio
        if not m or (m.file_size or 0) > 6 * 1024 * 1024: return await message.reply("⚠️ অডিও ৬ MB-র বেশি!")
        wm = await message.reply("🎧 শুনছি বস...")
        try:
            f = await ctx.bot.get_file(m.file_id); bio = io.BytesIO(); await ctx.bot.download_file(f.file_path, bio)
            cfg = await ctx.get_settings()
            spoken = await _transcribe_audio_with_ai(bio.getvalue(), "audio/ogg", cfg, main_ns)
            if not spoken: return await wm.edit_text("⚠️ কথা স্পষ্ট বুঝতে পারিনি, আবার বলুন বস!")
            rep, conf = await _run_jarvis_turn(message.from_user.id, spoken, cfg)
            mp3 = await _text_to_female_voice_mp3(rep, str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
            try: await wm.delete()
            except Exception: pass
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=conf[1], callback_data=f"abm_conf:yes:{conf[0]}"), InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{conf[0]}")]]) if conf else None
            cap = f"🗣️ <i>{html.escape(spoken[:120])}</i>\n\n👩 <b>উত্তর:</b> {html.escape(rep)}"
            if mp3: await message.reply_voice(BufferedInputFile(mp3, filename="reply.mp3"), caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else: await message.reply(cap, parse_mode="HTML", reply_markup=kb)
        except Exception as ex:
            await wm.edit_text(f"❌ এরর: {html.escape(str(ex)[:120])}")

    @ctx.bot_router.message(StateFilter(None), F.from_user & F.from_user.id.in_(ctx.ADMIN_IDS), F.text & ~F.text.startswith("/"))
    async def handle_admin_bot_text(message: types.Message):
        enabled, pc = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not pc.get("enable_dm_ai", True) or not (message.text or "").strip(): return
        rep, conf = await _run_jarvis_turn(message.from_user.id, message.text.strip(), await ctx.get_settings())
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=conf[1], callback_data=f"abm_conf:yes:{conf[0]}"), InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{conf[0]}")]]) if conf else None
        await message.reply(f"👩 <b>Jarvis:</b> {html.escape(rep)}", parse_mode="HTML", reply_markup=kb)

    async def smart_cleanup_spam(message: types.Message):
        if message.from_user and message.from_user.id in ctx.ADMIN_IDS: return
        enabled, pc = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not pc.get("enable_dm_ai", True): return await orig_cleanup_spam(message)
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
    setup._smart_get_chat, setup._build_morning_report, setup._silent_col = smart_get_cached_chat_messages, _build_morning_report, silent_col

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    is_adm = user_doc.get("user_id") in getattr(get_client_widget, "_admin_ids", [])
    en_voice, en_cards = bool(p_cfg.get("enable_live_voice", True)) and is_adm, bool(p_cfg.get("enable_chat_cards", True))
    ai_name = str(cfg.get("ai_bot_name") or "সুমি")
    header_html = '<button id="abmLiveVoiceHeaderBtn" class="px-2.5 py-1 rounded-full bg-gradient-to-r from-pink-500/25 to-purple-500/25 border border-pink-400/50 text-[11px] font-extrabold text-pink-200 active:scale-95 transition">🎙️ Live</button>' if en_voice else ""

    js_tpl = """
    (function(){
      const EN_CARDS = __EN_CARDS__, EN_VOICE = __EN_VOICE__, AI_NAME = __AI_NAME__;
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
                const st = c.serial ? '#' + String(c.serial).padStart(2,'0') + ' ' : '';
                const lk = c.tg_url || (bu ? "https://t.me/" + bu + "?start=vid_" + c.id : "");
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
                const rb = document.createElement("button");
                rb.className = "w-full py-2 px-3 rounded-xl bg-gradient-to-r from-purple-500/35 to-pink-500/35 border border-purple-400/50 text-[11px] font-extrabold text-purple-100 active:scale-[0.98] transition";
                rb.innerText = '📩 "' + c.query + '" এডমিনের কাছে Request করুন';
                rb.onclick = async () => {
                  rb.disabled = true;
                  try { await VVPlugin.api("/api/p/ai_bot_master/quick-request", "POST", { initData: window.Telegram.WebApp.initData, title: c.query }); rb.innerText = "✅ রিকোয়েস্ট পাঠানো হয়েছে!"; VVPlugin.showToast("রিকোয়েস্ট এডমিনের কাছে পাঠানো হয়েছে!", "success"); }
                  catch (e) { VVPlugin.showToast(e.message, "error"); rb.disabled = false; }
                };
                wrap.appendChild(rb);
              }
            });
            (el.querySelector(".flex-1") || el).appendChild(wrap);
          }
          if (added && forceScroll) box.scrollTop = box.scrollHeight;
        }
        const _of = window.fetchChatMessages;
        window.fetchChatMessages = async function(fs) { await _of.apply(this, arguments); decorateChatCards(fs); };
        if (typeof window.sendChatMessage === "function") {
          const _os = window.sendChatMessage;
          window.sendChatMessage = async function() { lastSentAt = Date.now(); return await _os.apply(this, arguments); };
        }
        setInterval(async () => {
          if (!lastSentAt || (Date.now() - lastSentAt) > 90000) return;
          const m = document.getElementById("chatModal");
          if (m && !m.classList.contains("hidden")) return;
          try {
            const un = (VVPlugin.getUser() || {}).name || "", d = await VVPlugin.api("/api/chat/messages");
            const fa = (d.messages || []).find(x => x.role === "ai" && x.id && !seenAiIds.has(x.id) && (!un || (x.text || "").includes(un)));
            if (fa) {
              seenAiIds.add(fa.id); lastSentAt = 0; VVPlugin.showToast("💬 " + AI_NAME + " চ্যাটে উত্তর দিয়েছে!", "success");
              const hb = document.getElementById("headerChatBtn"); if (hb) hb.innerHTML = '💬 Chat <span class="inline-block w-2 h-2 rounded-full bg-rose-500 animate-ping ml-0.5"></span>';
            }
          } catch {}
        }, 6000);
        if (typeof window.openChatModal === "function") {
          const _oo = window.openChatModal;
          window.openChatModal = async function() { const hb = document.getElementById("headerChatBtn"); if (hb) hb.innerText = "💬 Chat"; return await _oo.apply(this, arguments); };
        }
      }
      if (EN_VOICE) {
        const hBtn = document.getElementById("abmLiveVoiceHeaderBtn");
        let callActive = false, holdMode = false, stream = null, actx = null, rec = null, chunks = [], audEl = null, spoken = false, raf = null;
        const stopCall = (closeUi) => {
          callActive = false; holdMode = false; cancelAnimationFrame(raf);
          try { if (rec && rec.state !== "inactive") rec.stop(); } catch {}
          try { if (stream) stream.getTracks().forEach(t => t.stop()); } catch {}
          try { if (actx) actx.close(); } catch {}
          try { if (audEl) { audEl.pause(); audEl = null; } } catch {}
          rec = null; stream = null; actx = null; if (closeUi) VVPlugin.closeModal();
        };
        const setUI = (st, sb, rc) => {
          const a = document.getElementById("abmVoiceState"), b = document.getElementById("abmVoiceSub"), o = document.getElementById("abmVoiceOrb");
          if (a) a.innerText = st; if (b) b.innerText = sb || "";
          if (o) o.className = "w-24 h-24 rounded-full flex items-center justify-center text-4xl shadow-2xl transition-all duration-300 " + rc;
        };
        const playB64 = async (b64, resCall) => {
          if (!b64) { if (resCall && callActive) startCycle(); else setUI("🎙️ প্রস্তুত", "বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600"); return; }
          setUI("🔊 " + AI_NAME + " কথা বলছে...", "", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
          const a = new Audio("data:audio/mp3;base64," + b64); audEl = a;
          a.onended = () => { audEl = null; if (resCall && callActive) startCycle(); else setUI("🎙️ প্রস্তুত", "বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600"); };
          a.onerror = () => { audEl = null; if (resCall && callActive) startCycle(); };
          await a.play().catch(() => { if (resCall && callActive) startCycle(); });
        };
        const sendVT = async (pl) => {
          setUI("🟡 ভাবছি ও কাজ করছি...", "অপেক্ষা করুন...", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {
            const res = await VVPlugin.api("/api/p/ai_bot_master/live-voice", "POST", { initData: window.Telegram.WebApp.initData, ...pl });
            if (res.empty) { if (res.hint) VVPlugin.showToast(res.hint, "info"); if (callActive) startCycle(); else setUI("🎙️ প্রস্তুত", "স্পষ্ট বলুন", "bg-gradient-to-tr from-cyan-500 to-purple-600"); return; }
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
          } catch (e) { VVPlugin.showToast(e.message, "error"); if (callActive) setTimeout(startCycle, 1200); else setUI("🎙️ প্রস্তুত", "আবার চেষ্টা করুন", "bg-gradient-to-tr from-cyan-500 to-purple-600"); }
        };
        const startCycle = () => {
          if ((!callActive && !holdMode) || !stream || !actx) return;
          chunks = []; spoken = holdMode;
          const mm = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : (MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "");
          rec = mm ? new MediaRecorder(stream, { mimeType: mm }) : new MediaRecorder(stream);
          rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
          rec.onstop = () => {
            cancelAnimationFrame(raf);
            if ((!callActive && !holdMode) || !spoken || !chunks.length) { if (callActive) startCycle(); return; }
            const bl = new Blob(chunks, { type: rec.mimeType || "audio/webm" }), rd = new FileReader();
            rd.onloadend = () => { if (!callActive && !holdMode) return; holdMode = false; sendVT({ audio_base64: rd.result, mime_type: bl.type || "audio/webm" }); };
            rd.readAsDataURL(bl);
          };
          rec.start(200); setUI("🟢 শুনছি... কথা বলুন", holdMode ? "কথা শেষে ছাড়ুন" : "কথা শেষে ~২ সেকেন্ড থামুন", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
          if (holdMode) return;
          const src = actx.createMediaStreamSource(stream), an = actx.createAnalyser(); an.fftSize = 512; src.connect(an);
          const bf = new Uint8Array(an.frequencyBinCount), st0 = Date.now(); let llt = Date.now();
          const mon = () => {
            if (!callActive || !rec || rec.state !== "recording") return;
            an.getByteFrequencyData(bf); let sm = 0; for (let i = 2; i < 50; i++) sm += bf[i];
            if ((sm / 48) > 12) { spoken = true; llt = Date.now(); }
            const nw = Date.now();
            if ((spoken && (nw - llt) > 1800) || (nw - st0) > 14000) { try { rec.stop(); } catch {} return; }
            raf = requestAnimationFrame(mon);
          };
          raf = requestAnimationFrame(mon);
        };
        const initMic = async () => {
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { VVPlugin.showToast("মাইক সাপোর্ট নেই!", "error"); return false; }
          if (!stream) stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
          if (!actx) { const AC = window.AudioContext || window.webkitAudioContext; actx = new AC(); }
          return true;
        };
        if (hBtn) {
          hBtn.onclick = () => {
            VVPlugin.openModal("🎙️ " + AI_NAME + " Live (Super Jarvis)",
              '<div class="flex flex-col items-center space-y-2.5 py-1 text-center">' +
                '<div id="abmVoiceOrb" class="w-24 h-24 rounded-full bg-gradient-to-tr from-cyan-500 to-purple-600 flex items-center justify-center text-4xl shadow-2xl transition-all">👩</div>' +
                '<div><div id="abmVoiceState" class="text-sm font-extrabold text-white">🎙️ Jarvis প্রস্তুত</div><div id="abmVoiceSub" class="text-[11px] text-gray-300 mt-0.5">লাইভ কল করুন বা ধরে রেখে বলুন!</div></div>' +
                '<div id="abmVoiceLog" class="hidden w-full p-2.5 rounded-2xl bg-black/50 border border-white/10 text-left text-[11px] max-h-28 overflow-y-auto"></div>' +
                '<div id="abmConfirmBox" class="hidden w-full"></div>' +
                '<div class="w-full grid grid-cols-2 gap-2">' +
                  '<button id="abmStartCallBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black font-extrabold text-xs shadow-lg">📞 লাইভ কল</button>' +
                  '<button id="abmHoldTalkBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-purple-500 to-pink-500 text-white font-extrabold text-xs shadow-lg select-none">🎙️ ধরে কথা বলুন</button>' +
                  '<button id="abmForceSendBtn" class="hidden py-2.5 rounded-xl bg-amber-400 text-black font-extrabold text-xs">📤 এখনই পাঠান</button>' +
                  '<button id="abmStopCallBtn" class="hidden py-2.5 rounded-xl bg-rose-500 text-white font-extrabold text-xs">🔴 কল কাটুন</button>' +
                '</div>' +
                '<div class="w-full flex gap-1.5 pt-1 border-t border-white/10"><input id="abmTextCmdInp" type="text" placeholder="লিখে অর্ডার দিন (যেমন: লাইব্রেরি অডিট করো)..." class="flex-1 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none" /><button id="abmTextCmdBtn" class="px-3 py-2 rounded-xl bg-pink-500 text-white text-xs font-bold">পাঠান</button></div>' +
              '</div>'
            );
            document.getElementById("abmStartCallBtn").onclick = async () => { if (!(await initMic())) return; callActive = true; holdMode = false; document.getElementById("abmStartCallBtn").classList.add("hidden"); document.getElementById("abmHoldTalkBtn").classList.add("hidden"); document.getElementById("abmStopCallBtn").classList.remove("hidden"); document.getElementById("abmForceSendBtn").classList.remove("hidden"); startCycle(); };
            document.getElementById("abmStopCallBtn").onclick = () => stopCall(true);
            document.getElementById("abmForceSendBtn").onclick = () => { if (rec && rec.state === "recording") { spoken = true; try { rec.stop(); } catch {} } };
            const hb = document.getElementById("abmHoldTalkBtn");
            const bh = async (ev) => { ev.preventDefault(); if (callActive || !(await initMic())) return; holdMode = true; spoken = true; hb.innerText = "🔴 শুনছি... ছাড়ুন"; startCycle(); };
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
    return {"slot": "header", "html": header_html, "script": js_tpl.replace("__EN_CARDS__", "true" if en_cards else "false").replace("__EN_VOICE__", "true" if en_voice else "false").replace("__AI_NAME__", json.dumps(ai_name))}

async def on_startup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    get_client_widget._admin_ids = list(ctx.ADMIN_IDS)
    if hasattr(setup, "_smart_get_chat"):
        main_ns["get_cached_chat_messages"] = setup._smart_get_chat
        ctx.clear_chat_cache()
    try:
        await setup._silent_col.create_index("query", unique=True)
        await setup._silent_col.create_index([("count", -1)])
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
            wrapped_v._abm_wrapped = True
            r.dependant.call = wrapped_v
    async def _mr_loop():
        await asyncio.sleep(45)
        while True:
            try:
                en, pc = await ctx.get_plugin_config("ai_bot_master")
                if en and pc.get("daily_morning_report", False):
                    nb = datetime.now(BD_TZ)
                    if nb.hour == 9 and nb.minute >= 30 and await ctx.get_data("ai_bot_master", "last_morning_date", "") != nb.strftime("%Y-%m-%d"):
                        await ctx.set_data("ai_bot_master", "last_morning_date", nb.strftime("%Y-%m-%d"))
                        rep = await setup._build_morning_report()
                        mp3 = await _text_to_female_voice_mp3(rep, str(pc.get("voice_name") or "bn-BD-NabanitaNeural"))
                        for aid in ctx.ADMIN_IDS:
                            try:
                                if mp3: await ctx.bot.send_voice(aid, BufferedInputFile(mp3, filename="morning.mp3"), caption=f"☀️ <b>সকালের বিজনেস রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                                else: await ctx.bot.send_message(aid, f"☀️ <b>সকালের বিজনেস রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                            except Exception: pass
            except Exception as ex: print(f"[MorningReport Error] {ex}")
            await asyncio.sleep(60)
    asyncio.create_task(_mr_loop())
