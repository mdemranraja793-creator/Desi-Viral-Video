import io, re, json, html, time, base64, asyncio, secrets, urllib.parse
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
    "name": "🎙️ AI Live Voice & Full Bot Master",
    "version": "2.0",
    "description": "A-to-Z ফুল সিস্টেম কন্ট্রোল (বট DM টেক্সট/ভয়েস + মিনি অ্যাপ Live Voice/Hold-to-Talk) এবং চ্যাটে ক্লিকেবল মুভি কার্ড।",
    "default_enabled": True,
    "ui_slot": "header",
    "config_schema": [
        {"key": "enable_live_voice", "label": "🎙️ Admin Live Voice Call চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "enable_chat_cards", "label": "💬 চ্যাটে ক্লিকেবল মুভি কার্ড দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_dm_ai", "label": "🤖 বট DM-এ Admin কমান্ড ও ইউজার সার্চ চালু?", "type": "boolean", "default": True},
        {"key": "voice_name", "label": "মেয়ে কণ্ঠ (bn-BD-NabanitaNeural বা bn-IN-TanishaaNeural)", "type": "text", "default": "bn-BD-NabanitaNeural"}
    ]
}

_CHAT_CARDS_MAP = {}
_LIVE_MEMORY = {}
_PENDING_CONFIRMS = {}

STOP_WORDS = {
    "movie", "movies", "full", "hd", "hindi", "bangla", "bengali", "dubbed", "english",
    "download", "video", "series", "web", "season", "episode", "please", "plz", "vai",
    "bhai", "bro", "sir", "ache", "ase", "naki", "dao", "den", "chai", "kothay", "dekhbo",
    "মুভি", "ভিডিও", "সিরিজ", "আছে", "নাকি", "দাও", "দেন", "চাই", "ভাই", "কোথায়", "দেখব", "প্লিজ", "একটা", "ভালো"
}

def _clean_search_words(text: str) -> list:
    s = re.sub(r"[?!.,।@#$%^&*()_\-+=\[\]{}:;\"'<>~`/\\|]+", " ", (text or "").lower())
    words = [w for w in s.split() if len(w) >= 2 and w not in STOP_WORDS]
    return words[:5]

def _is_whisper_hallucination(txt: str) -> bool:
    if not txt or len(txt.strip()) < 2:
        return True
    # Reject Nordic/Icelandic/weird diacritic hallucinations when user speaks Bengali/English
    if re.search(r"[þðæøåÞÐÆØÅ¿¡]", txt):
        return True
    return False

async def _text_to_female_voice_mp3(text: str, voice_name: str = "bn-BD-NabanitaNeural") -> bytes:
    clean = re.sub(r"https?://\S+", "", text or "")
    clean = re.sub(r"[*_`#\[\]<>|•]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()[:450]
    if not clean:
        return b""

    if HAS_EDGE_TTS:
        try:
            comm = edge_tts.Communicate(clean, voice_name.strip() or "bn-BD-NabanitaNeural", rate="+6%", pitch="+2Hz")
            chunks = []
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    chunks.append(chunk["data"])
            audio_data = b"".join(chunks)
            if len(audio_data) > 500:
                return audio_data
        except Exception as ex:
            print(f"[EdgeTTS Warn] {ex}")

    try:
        parts = []
        words = clean.split()
        cur = ""
        for w in words:
            if len(cur) + len(w) + 1 <= 170:
                cur = f"{cur} {w}".strip()
            else:
                if cur:
                    parts.append(cur)
                cur = w
        if cur:
            parts.append(cur)

        out = []
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            for p in parts[:3]:
                u = f"https://translate.google.com/translate_tts?ie=UTF-8&q={urllib.parse.quote(p)}&tl=bn&client=tw-ob"
                r = await client.get(u, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and len(r.content) > 400:
                    out.append(r.content)
        return b"".join(out)
    except Exception as ex:
        print(f"[FallbackTTS Warn] {ex}")
        return b""

async def _transcribe_audio_with_ai(audio_bytes: bytes, mime_type: str, cfg: dict, main_ns: dict) -> str:
    # 1) Try Gemini Native Audio first
    loaded = main_ns.get("LOADED_PLUGINS") or {}
    if "gemini_ai" in loaded:
        gem_mod = loaded["gemini_ai"]["module"]
        p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
        gem_keys = gem_mod._parse_keys(p_saved.get("gemini_keys", ""))
        if gem_keys:
            b64_audio = base64.b64encode(audio_bytes).decode("ascii")
            pref_mdl = str(p_saved.get("preferred_model") or "gemini-2.5-flash").strip()
            models = []
            for m in (pref_mdl, "gemini-2.5-flash", "gemini-flash-latest"):
                if m and m not in models:
                    models.append(m)
            async with httpx.AsyncClient(timeout=18.0) as client:
                for key in gem_keys[:2]:
                    for mdl in models:
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                        payload = {
                            "contents": [{
                                "role": "user",
                                "parts": [
                                    {"text": "The speaker is speaking Bangladeshi Bengali (with occasional English movie names/tech words like video, movie, lock, forward, coins, VIP, broadcast, thumbnail, database). Transcribe ONLY the exact spoken words accurately in Bengali/English script. If silent or unclear noise, return EMPTY."},
                                    {"inline_data": {"mime_type": mime_type, "data": b64_audio}}
                                ]
                            }],
                            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 250}
                        }
                        try:
                            r = await client.post(url, headers={"Content-Type": "application/json", "X-goog-api-key": key}, json=payload)
                            if r.status_code == 200:
                                cands = (r.json() or {}).get("candidates") or []
                                if cands:
                                    parts = ((cands[0].get("content") or {}).get("parts")) or []
                                    txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                                    if txt and txt.upper() != "EMPTY" and not _is_whisper_hallucination(txt):
                                        return txt
                        except Exception:
                            pass

    # 2) Fallback: Groq full whisper-large-v3 (far better for Bengali than turbo!)
    groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip() and k != "__gemini_fallback__"]
    if groq_keys:
        ext = "ogg" if "ogg" in mime_type else ("mp4" if "mp4" in mime_type else "webm")
        bn_prompt = "বাংলাদেশে কথা হচ্ছে। মুভি, ভিডিও, আজকে, কতজন, ইউজার, লাইভ, ফরওয়ার্ড, লক, আনলক, থাম্বনেইল, রিকোয়েস্ট, রিপোস্ট, পাবলিশ, ডিলিট, কয়েন, ভিআইপি, মেইনটেন্যান্স, ব্রডকাস্ট, ডাটাবেস চ্যানেল, আপলোড, সুমি।"
        async with httpx.AsyncClient(timeout=18.0) as client:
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
                            if txt and txt != bn_prompt and not _is_whisper_hallucination(txt):
                                return txt
                    except Exception:
                        pass
    return ""

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_get_chat_msgs = main_ns.get("get_cached_chat_messages")
    orig_trigger_ai = main_ns.get("maybe_trigger_ai_reply")
    orig_cleanup_spam = main_ns.get("cleanup_spam")
    db = ctx.users_col.database
    requests_col = db["video_requests"]
    withdraw_col = db["withdraw_requests"]
    index_col = db["channel_index"]

    # ---------------- SHARED VIDEO & DB FINDERS ----------------
    async def _find_videos_in_app(query: str = "", serial: int = 0, include_drafts: bool = True, limit: int = 5) -> list:
        if serial and int(serial) > 0:
            doc = await ctx.videos_col.find_one({"serial_num": int(serial)})
            return [doc] if doc else []
        q = (query or "").strip()
        if not q:
            return await ctx.videos_col.find().sort("created_at", -1).limit(limit).to_list(limit)
        words = _clean_search_words(q)
        cond = {} if include_drafts else {"is_published": {"$ne": False}}
        if words:
            cond["$and"] = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:3]]
        else:
            cond["title"] = {"$regex": re.escape(q[:40]), "$options": "i"}
        return await ctx.videos_col.find(cond).sort("created_at", -1).limit(limit).to_list(limit)

    async def _find_movies_for_chat(query: str, cfg: dict) -> list:
        q = (query or "").strip()
        if len(q) < 2:
            return []
        words = _clean_search_words(q)
        docs = []
        if words:
            and_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:3]]
            docs = await ctx.videos_col.find({"is_published": {"$ne": False}, "is_18": {"$ne": True}, "$and": and_c}).sort("created_at", -1).limit(3).to_list(3)
        if not docs and cfg.get("groq_api_keys"):
            ai_search = main_ns.get("ai_smart_movie_search")
            if callable(ai_search):
                try:
                    docs = (await ai_search(q, allow_18=False, cfg=cfg))[:3]
                except Exception:
                    pass
        return [
            {
                "id": str(d["_id"]),
                "serial": d.get("serial_num", 0),
                "title": d.get("title", ""),
                "thumbnail": d.get("thumbnail", ""),
                "parts_count": len(d.get("parts") or [])
            }
            for d in docs
        ]

    # ---------------- 1) LIVE CHAT CARDS + AI ----------------
    async def smart_get_cached_chat_messages():
        msgs = await orig_get_chat_msgs()
        if not _CHAT_CARDS_MAP:
            return msgs
        out = []
        for m in msgs:
            extra = _CHAT_CARDS_MAP.get(m.get("text", ""))
            out.append({**m, "cards": extra} if extra else m)
        return out

    async def smart_maybe_trigger_ai_reply(user_name: str, user_text: str):
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_chat_cards", True):
            return await orig_trigger_ai(user_name, user_text)

        lock = main_ns["get_ai_lock"]()
        if lock.locked():
            return
        async with lock:
            try:
                cfg = await main_ns["get_cached_settings"]()
                if not cfg.get("chat_enabled", True) or not cfg.get("ai_chat_enabled", True):
                    return
                keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
                if not keys:
                    return

                ai_state = main_ns["AI_STATE"]
                cooldown = max(3, int(cfg.get("ai_cooldown_sec", 8)))
                if (time.time() - ai_state["last_reply_ts"]) < cooldown:
                    return

                bot_name = (cfg.get("ai_bot_name") or "সুমি").strip()
                bot_style = (cfg.get("ai_bot_style") or "মিষ্টি, মজার ও হালকা রোমান্টিক").strip()
                bot_avatar = (cfg.get("ai_bot_avatar") or "").strip()

                found_cards = []
                low_t = user_text.lower()
                movie_hints = ("movie", "series", "part", "season", "episode", "link", "chai", "ase", "ache", "dekh", "মুভি", "সিরিজ", "আছে", "দাও", "চাই", "লিংক", "পার্ট", "এপিসোড", "খুঁজ")
                if (any(h in low_t for h in movie_hints) or len(_clean_search_words(user_text)) >= 1) and len(user_text.strip()) >= 3:
                    found_cards = await _find_movies_for_chat(user_text, cfg)

                catalog = await main_ns["get_catalog_for_ai"](include_18=False)
                catalog_lines = ", ".join(f"#{c['serial']} {c['title']}" for c in catalog[:30])

                recent_docs = await ctx.chat_col.find().sort("created_at", -1).limit(6).to_list(6)
                recent_docs.reverse()
                history_msgs = []
                for d in recent_docs:
                    t = (d.get("text") or "").strip()
                    if not t:
                        continue
                    history_msgs.append({"role": "assistant" if d.get("role") == "ai" else "user", "content": t if d.get("role") == "ai" else f"[{d.get('name', 'User')}]: {t}"})
                if not recent_docs:
                    history_msgs.append({"role": "user", "content": f"[{user_name}]: {user_text}"})

                found_info = ", ".join(f"#{c['serial']} {c['title']}" for c in found_cards) if found_cards else "None"
                sys_prompt = (
                    f"You are '{bot_name}', a playful, charming Bangladeshi girl inside a Telegram movie app group chat. Style: {bot_style}.\n"
                    f"App rules: VIP={cfg.get('vip_coin_price', 50)} coins, Unlock All={cfg.get('unlock_all_coin_price', 30)} coins. No sound in Telegram -> download & play in VLC or MX Player.\n"
                    f"Matched movies for this query: [{found_info}]. Other movies: [{catalog_lines}].\n"
                    f"RULES:\n"
                    f"1) Talk casually using 'তুমি' in spoken Bangladeshi Bengali (1-2 short sentences, max 35 words).\n"
                    f"2) Begin immediately with @{user_name}.\n"
                    f"3) If Matched != None: tell them you found it and to tap the card right below your message!\n"
                    f"4) If user explicitly asked for a movie/series and Matched == None: tell them it's not uploaded yet and to tap the Request button below your message!"
                )
                ai_reply, _, _ = await main_ns["call_groq_chat"](keys, sys_prompt, history_msgs, max_tokens=350, temperature=0.85)
                if not ai_reply:
                    return

                ai_reply = re.sub(r"^\[.*?\]:\s*", "", ai_reply).strip()
                if not ai_reply.startswith(f"@{user_name}"):
                    ai_reply = f"@{user_name} {ai_reply}".strip()
                ai_reply = ai_reply[:360]

                cards_payload = []
                if found_cards:
                    cards_payload = [{"kind": "movie", **c} for c in found_cards[:2]]
                elif any(h in low_t for h in ("মুভি", "সিরিজ", "movie", "series", "চাই", "দাও", "আছে", "নাকি", "link", "chai")):
                    req_q = " ".join(_clean_search_words(user_text)) or user_text[:40]
                    cards_payload = [{"kind": "request", "query": req_q}]

                await ctx.chat_col.insert_one({
                    "user_id": -1, "name": bot_name[:28], "role": "ai", "avatar": bot_avatar,
                    "reply_to_name": user_name[:28], "reply_to_text": user_text[:80],
                    "text": ai_reply, "created_at": datetime.now(timezone.utc)
                })
                if cards_payload:
                    if len(_CHAT_CARDS_MAP) > 150:
                        _CHAT_CARDS_MAP.clear()
                    _CHAT_CARDS_MAP[ai_reply] = cards_payload

                ai_state["last_reply_ts"] = time.time()
                ctx.clear_chat_cache()
            except Exception as ex:
                print(f"[AIBotMaster Chat Error] {ex}")

    if callable(orig_get_chat_msgs):
        main_ns["get_cached_chat_messages"] = smart_get_cached_chat_messages
    if callable(orig_trigger_ai):
        main_ns["maybe_trigger_ai_reply"] = smart_maybe_trigger_ai_reply

    @ctx.api_router.post("/ai_bot_master/quick-request")
    async def api_chat_quick_request(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        title = str(body.get("title") or "").strip()[:120]
        if len(title) < 2:
            raise HTTPException(400, "সঠিক নাম দিন!")
        await requests_col.insert_one({
            "user_id": tg_user["id"],
            "name": tg_user.get("first_name", "User"),
            "title": title,
            "created_at": datetime.now(timezone.utc)
        })
        return {"ok": True}

    # ---------------- 2) FULL A-TO-Z ADMIN COMMAND EXECUTOR ----------------
    async def _run_confirmed_action(payload: dict) -> str:
        act = payload.get("action")
        if act == "delete_video":
            vid_id = payload.get("vid_id")
            if ObjectId.is_valid(vid_id):
                await ctx.videos_col.delete_one({"_id": ObjectId(vid_id)})
                ctx.clear_feed_cache()
                return f"🗑️ '{payload.get('title')}' ভিডিওটি ডিলিট করে দিয়েছি বস।"
        elif act == "clear_requests":
            r = await requests_col.delete_many({})
            return f"🧹 সব {r.deleted_count}টি রিকোয়েস্ট ক্লিয়ার করে দিয়েছি বস।"
        elif act == "clear_chat":
            await ctx.chat_col.delete_many({})
            ctx.clear_chat_cache()
            return "🧹 লাইভ চ্যাটের সব মেসেজ ডিলিট করে দিয়েছি বস।"
        elif act == "broadcast":
            text = payload.get("text", "")
            do_bc = main_ns.get("do_broadcast")
            if callable(do_bc) and text:
                asyncio.create_task(do_bc(text, ""))
                return "🚀 সব ইউজারের কাছে ব্রডকাস্ট পাঠানো শুরু করে দিয়েছি বস!"
        return "কাজটি সম্পন্ন হয়েছে বস।"

    @ctx.api_router.post("/ai_bot_master/confirm")
    async def api_admin_confirm_action(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        if tg_user["id"] not in ctx.ADMIN_IDS:
            raise HTTPException(403, "Unauthorized")
        cid = str(body.get("cid") or "")
        yes = bool(body.get("yes", False))
        p = _PENDING_CONFIRMS.pop(cid, None)
        if not p:
            raise HTTPException(404, "কনফার্মেশন মেয়াদ শেষ হয়ে গেছে!")
        reply_txt = await _run_confirmed_action(p) if yes else "❌ কাজটি বাতিল করা হয়েছে বস।"
        _, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        mp3 = await _text_to_female_voice_mp3(reply_txt, str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural"))
        return {"ok": True, "reply": reply_txt, "audio_base64": base64.b64encode(mp3).decode("ascii") if mp3 else ""}

    async def _execute_admin_command(cmd: dict, admin_uid: int) -> tuple:
        # Returns (reply_text, confirm_tuple_or_None) -> confirm_tuple = (cid, button_label)
        act = str(cmd.get("action") or "chat")
        sc = main_ns.get("SETTINGS_CACHE")

        if act == "stats":
            now = datetime.now(timezone.utc)
            tot_u = await ctx.users_col.count_documents({})
            live_u = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
            act_24 = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
            tot_v = await ctx.videos_col.count_documents({"is_published": {"$ne": False}})
            sched_v = await ctx.videos_col.count_documents({"is_published": False})
            reqs = await requests_col.count_documents({})
            w_pend = await withdraw_col.count_documents({"status": "pending"})
            return (
                f"বস, এখন {live_u} জন ইউজার লাইভ আছে। মোট ইউজার {tot_u} জন, ২৪ ঘণ্টায় অ্যাক্টিভ {act_24} জন। "
                f"মোট ভিডিও {tot_v} টি (শিডিউল {sched_v} টি), পেন্ডিং রিকোয়েস্ট {reqs} টি আর পেন্ডিং Withdraw {w_pend} টি।",
                None
            )

        if act == "list_videos":
            vids = await _find_videos_in_app(limit=6)
            if not vids:
                return "বস, এখনো কোনো ভিডিও আপলোড করা হয়নি।", None
            lines = [f"#{v.get('serial_num', 0)} {v['title'][:32]} (👁 {v.get('views', 0)})" for v in vids]
            return "বস, শেষ ৬টি ভিডিও হলো: " + " | ".join(lines), None

        if act == "search_movie":
            q = str(cmd.get("query") or "").strip()
            serial = int(cmd.get("serial") or 0)
            vids = await _find_videos_in_app(q, serial, include_drafts=True, limit=4)
            if vids:
                names = ", ".join(f"#{v.get('serial_num', 0)} {v['title']} ({'Live' if v.get('is_published', True) else 'Draft'})" for v in vids)
                return f"বস, আপনার অ্যাপে পাওয়া গেছে: {names}।", None
            return f"বস, '{q or serial}' নামে অ্যাপে এখনো কিছু নেই। চাইলে বলুন ডাটাবেস চ্যানেলে খুঁজব কি না!", None

        if act == "search_db_upload":
            q = str(cmd.get("query") or "").strip()
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if "smart_db_matcher" not in loaded:
                return "বস, আপনার প্রজেক্টে Smart DB Matcher প্লাগইনটি চালু নেই।", None
            dbm_mod = loaded["smart_db_matcher"]["module"]
            _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
            db_chs = dbm_mod._get_configured_channel_ids(p_cfg)
            base_filter = {"channel_id": {"$in": db_chs}} if db_chs else {}
            kws = dbm_mod._extract_keywords(q)
            matches = []
            if kws:
                and_c = [{"search_text": {"$regex": re.escape(w), "$options": "i"}} for w in kws]
                matches = await index_col.find({**base_filter, "$and": and_c}).sort([("quality_rank", 1), ("message_id", -1)]).limit(12).to_list(12)
            if not matches:
                tot_idx = await index_col.count_documents({})
                return f"বস, ডাটাবেস চ্যানেলে '{q}' নামে কোনো ফাইল পাওয়া যায়নি (মোট ইনডেক্সড ভিডিও {tot_idx} টি)।", None

            files_data = []
            for m in matches:
                lb, lt = dbm_mod._detect_language(m.get("file_name", ""), m.get("caption", ""))
                files_data.append({
                    "channel_id": m["channel_id"], "message_id": m["message_id"], "file_id": m["file_id"],
                    "file_name": m.get("file_name", ""), "caption": m.get("caption", ""),
                    "display_name": m.get("display_name", "Video"), "file_size": m.get("file_size", 0),
                    "duration": m.get("duration", 0), "quality": m.get("quality", ""),
                    "quality_rank": m.get("quality_rank", 0), "lang_badge": lb, "lang_tag": lt
                })
            fake_req_id = str(ObjectId())
            match_doc = {
                "req_id": fake_req_id, "req_user_id": 0, "req_user_name": "Boss (AI Search)",
                "req_title": q, "req_lang": dbm_mod._detect_requested_language(q),
                "files": files_data, "selected": list(range(len(files_data))), "status": "pending"
            }
            await ctx.set_data("smart_db_matcher", f"match_{fake_req_id}", match_doc)
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=f"🔍 ফাইল যাচাই ও আপলোড শুরু ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")
            ]])
            langs = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
            await ctx.bot.send_message(
                admin_uid,
                f"🤖 <b>Jarvis DB সার্চ রেজাল্ট:</b>\n\n"
                f"🎬 মুভি: <b>{html.escape(q)}</b>\n"
                f"📦 পাওয়া গেছে: <b>{len(files_data)}টি Video</b> ({html.escape(langs or '❓')})\n\n"
                f"নিচের বাটনে চাপ দিয়ে সরাসরি আপলোড প্রসেসিং শুরু করুন 👇",
                parse_mode="HTML", reply_markup=kb
            )
            return f"বস, ডাটাবেস চ্যানেলে '{q}' এর {len(files_data)}টি ফাইল পেয়েছি এবং আপনার টেলিগ্রাম বটে আপলোড প্রসেসিং কার্ড পাঠিয়ে দিয়েছি!", None

        if act == "repost_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            if not vids:
                return "বস, ওই মুভি/ভিডিওটি খুঁজে পাইনি।", None
            repost_fn = main_ns.get("repost_video_doc")
            if callable(repost_fn):
                await repost_fn(vids[0], datetime.now(timezone.utc))
                return f"জি বস, #{vids[0].get('serial_num', 0)} '{vids[0]['title']}' সব চ্যানেলে রিপোস্ট করে দিয়েছি!", None

        if act == "publish_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            if not vids:
                return "বস, ভিডিওটি খুঁজে পাইনি।", None
            v = vids[0]
            now = datetime.now(timezone.utc)
            await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"is_published": True, "created_at": now, "last_viewed_at": now}, "$unset": {"publish_at": ""}})
            ctx.clear_feed_cache()
            notif_fn = main_ns.get("send_channel_notification")
            if callable(notif_fn):
                await notif_fn(v)
            return f"জি বস, #{v.get('serial_num', 0)} '{v['title']}' এখনই পাবলিশ ও চ্যানেলে পাঠিয়ে দিয়েছি!", None

        if act == "rename_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            new_t = str(cmd.get("new_title") or "").strip()[:120]
            if not vids or len(new_t) < 2:
                return "বস, কোন ভিডিওর কী নতুন নাম দেব তা স্পষ্ট করে বলুন।", None
            await ctx.videos_col.update_one({"_id": vids[0]["_id"]}, {"$set": {"title": new_t}})
            ctx.clear_feed_cache()
            return f"জি বস, #{vids[0].get('serial_num', 0)} ভিডিওর নতুন নাম '{new_t}' সেট করে দিয়েছি!", None

        if act == "delete_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            if not vids:
                return "বস, ডিলিট করার মতো ভিডিওটি খুঁজে পাইনি।", None
            v = vids[0]
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "delete_video", "vid_id": str(v["_id"]), "title": v["title"]}
            return f"বস, আপনি কি নিশ্চিত যে #{v.get('serial_num', 0)} '{v['title']}' ডিলিট করবেন? নিচে কনফার্ম করুন।", (cid, f"🗑️ হ্যাঁ, #{v.get('serial_num', 0)} ডিলিট করুন")

        if act == "forward_lock":
            val = bool(cmd.get("value", True))
            serial = int(cmd.get("serial") or 0)
            if serial > 0:
                await ctx.videos_col.update_one({"serial_num": serial}, {"$set": {"protect_content": val}})
                return f"জি বস, #{serial} নম্বর ভিডিওতে ফরওয়ার্ড {'বন্ধ' if val else 'চালু'} করেছি।", None
            await ctx.settings_col.update_one(
                {"_id": "global"},
                {"$set": {"plugins_config.forward_guard.enabled": True, "plugins_config.forward_guard.force_lock_all": val}},
                upsert=True
            )
            if isinstance(sc, dict):
                sc["data"] = None
            res = await ctx.videos_col.update_many({}, {"$set": {"protect_content": val}})
            return f"জি বস, সব {res.modified_count}টি ভিডিওতে ফরওয়ার্ড {'বন্ধ (Lock)' if val else 'চালু (Unlock)'} করে দিয়েছি।", None

        if act == "list_requests":
            reqs = await requests_col.find().sort("created_at", -1).limit(8).to_list(8)
            if not reqs:
                return "বস, এই মুহূর্তে কোনো পেন্ডিং মুভি রিকোয়েস্ট নেই।", None
            names = ", ".join(f"{r.get('title')} (by {r.get('name', 'User')})" for r in reqs)
            return f"বস, সাম্প্রতিক {len(reqs)}টি রিকোয়েস্ট হলো: {names}।", None

        if act == "clear_requests":
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "clear_requests"}
            return "বস, সব পেন্ডিং রিকোয়েস্ট মুছে ফেলতে নিশ্চিত করুন।", (cid, "🧹 হ্যাঁ, সব রিকোয়েস্ট ক্লিয়ার করুন")

        if act == "list_withdraws":
            ws = await withdraw_col.find({"status": "pending"}).sort("created_at", -1).limit(6).to_list(6)
            if not ws:
                return "বস, কোনো পেন্ডিং Withdraw রিকোয়েস্ট নেই।", None
            txt = ", ".join(f"{w.get('name')} ({w.get('amount_bdt')}৳ {w.get('method')})" for w in ws)
            return f"বস, {len(ws)}টি পেন্ডিং Withdraw আছে: {txt}।", None

        if act == "scan_status":
            job = await ctx.get_data("smart_db_matcher", "scan_job", {}) or {}
            tot_idx = await index_col.count_documents({})
            if not job:
                return f"বস, ডাটাবেস চ্যানেলে মোট {tot_idx}টি ভিডিও ইনডেক্স করা আছে। কোনো স্ক্যান চলছে না।", None
            st_txt = "চলছে" if job.get("active") else "শেষ/থামানো"
            return f"বস, স্ক্যান এখন {st_txt} অবস্থায় আছে (#{job.get('cur_id')} / #{job.get('end_id')})। মোট ইনডেক্সড ভিডিও {tot_idx}টি।", None

        if act == "user_info":
            t_uid = cmd.get("user_id")
            q_name = str(cmd.get("query") or "").strip()
            u = await ctx.users_col.find_one({"user_id": int(t_uid)}) if t_uid else (await ctx.users_col.find_one({"name": {"$regex": re.escape(q_name), "$options": "i"}}) if q_name else None)
            if not u:
                return "বস, ওই ইউজারকে ডাটাবেসে খুঁজে পাইনি।", None
            now = datetime.now(timezone.utc)
            is_vip = bool(u.get("vip_until") and u["vip_until"].replace(tzinfo=timezone.utc) > now)
            return (
                f"বস, ইউজার {u.get('name')} (ID: {u['user_id']}): কয়েন {u.get('coins', 0)}টি, "
                f"VIP: {'সক্রিয়' if is_vip else 'নেই'}, মোট রেফার {u.get('total_refs', 0)} জন, "
                f"চ্যাট মিউট: {'হ্যাঁ' if u.get('chat_muted') else 'না'}।"
            ), None

        if act == "give_coins":
            t_uid = cmd.get("user_id")
            amt = cmd.get("amount")
            if isinstance(t_uid, int) and isinstance(amt, int) and -20000 <= amt <= 20000 and amt != 0:
                r = await ctx.users_col.update_one({"user_id": t_uid}, {"$inc": {"coins": amt}})
                if r.modified_count:
                    return f"জি বস, {t_uid} আইডিতে {amt} কয়েন {'যোগ' if amt > 0 else 'বিয়োগ'} করে দিয়েছি।", None
                return f"বস, {t_uid} আইডির ইউজার পাওয়া যায়নি।", None
            return "বস, ইউজারের আইডি এবং কয়েনের সংখ্যাটা স্পষ্ট বলুন।", None

        if act == "give_vip":
            t_uid = cmd.get("user_id")
            days = int(cmd.get("days") or 1)
            if not isinstance(t_uid, int):
                return "বস, ইউজার আইডিটা স্পষ্ট করে বলুন।", None
            u = await ctx.users_col.find_one({"user_id": t_uid})
            if not u:
                return f"বস, {t_uid} আইডির ইউজার পাওয়া যায়নি।", None
            if days <= 0:
                await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"vip_until": None}})
                return f"জি বস, {t_uid} ইউজারের VIP বন্ধ করে দিয়েছি।", None
            now = datetime.now(timezone.utc)
            base = u["vip_until"].replace(tzinfo=timezone.utc) if (u.get("vip_until") and u["vip_until"].replace(tzinfo=timezone.utc) > now) else now
            await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"vip_until": base + timedelta(days=days)}})
            return f"জি বস, {t_uid} ইউজারকে {days} দিনের VIP দিয়ে দিয়েছি!", None

        if act == "mute_user":
            t_uid = cmd.get("user_id")
            val = bool(cmd.get("value", True))
            if not isinstance(t_uid, int):
                return "বস, কোন ইউজার আইডিকে মিউট করব বলুন।", None
            await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"chat_muted": val}})
            if val:
                await ctx.chat_col.delete_many({"user_id": t_uid})
                ctx.clear_chat_cache()
            return f"জি বস, {t_uid} আইডিকে লাইভ চ্যাটে {'মিউট' if val else 'আনমিউট'} করে দিয়েছি।", None

        if act == "send_chat":
            msg_t = str(cmd.get("text") or "").strip()[:400]
            if not msg_t:
                return "বস, চ্যাটে কী লিখব সেটা বলুন।", None
            await ctx.chat_col.insert_one({
                "user_id": 0, "name": "Admin", "role": "admin",
                "text": msg_t, "created_at": datetime.now(timezone.utc)
            })
            ctx.clear_chat_cache()
            return f"জি বস, অ্যাডমিন হিসেবে লাইভ চ্যাটে মেসেজটি পাঠিয়ে দিয়েছি।", None

        if act == "clear_chat":
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "clear_chat"}
            return "বস, লাইভ চ্যাটের সব মেসেজ ডিলিট করতে নিশ্চিত করুন।", (cid, "🧹 হ্যাঁ, চ্যাট ক্লিয়ার করুন")

        if act == "set_setting":
            k = str(cmd.get("key") or "")
            v = cmd.get("value")
            allowed_bools = {"maintenance_mode", "chat_enabled", "mystery_box_enabled", "free_hour_enabled", "ai_chat_enabled"}
            allowed_ints = {"vip_coin_price", "unlock_all_coin_price", "ad_timer", "daily_coin_reward"}
            if k == "viral_mode_active":
                await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"plugins_config.viral_auto_post.viral_mode_active": bool(v)}}, upsert=True)
            elif k in allowed_bools:
                await ctx.settings_col.update_one({"_id": "global"}, {"$set": {k: bool(v)}}, upsert=True)
            elif k in allowed_ints and isinstance(v, (int, float)):
                await ctx.settings_col.update_one({"_id": "global"}, {"$set": {k: max(1, int(v))}}, upsert=True)
            elif k == "welcome_notice" and isinstance(v, str):
                await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"welcome_notice": v.strip()[:250]}}, upsert=True)
            else:
                return "বস, এই সেটিংসটা বুঝতে পারিনি, আরেকটু স্পষ্ট করে বলুন।", None
            if isinstance(sc, dict):
                sc["data"] = None
            return f"জি বস, {k} সেটিংস আপডেট করে দিয়েছি!", None

        if act == "toggle_plugin":
            pid = str(cmd.get("plugin_id") or "").strip()
            val = bool(cmd.get("value", True))
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if pid not in loaded:
                return f"বস, '{pid}' নামে কোনো প্লাগইন খুঁজে পাইনি।", None
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {f"plugins_config.{pid}.enabled": val}}, upsert=True)
            if isinstance(sc, dict):
                sc["data"] = None
            return f"জি বস, {pid} প্লাগইনটি {'চালু (ON)' if val else 'বন্ধ (OFF)'} করে দিয়েছি।", None

        if act == "fix_thumbs":
            proc_fn = main_ns.get("process_and_upload_thumb")
            if not callable(proc_fn):
                return "বস, থাম্বনেইল রিপেয়ার পাওয়া যায়নি।", None
            broken = await ctx.videos_col.find({
                "$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}],
                "thumb_file_id": {"$exists": True, "$ne": ""}
            }).limit(15).to_list(15)
            if not broken:
                return "বস, সব ভিডিওর থাম্বনেইল ইতিমধ্যেই ঠিক আছে!", None
            async def _bg_heal():
                for v in broken:
                    try:
                        u = await proc_fn(v["thumb_file_id"])
                        if u:
                            await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"thumbnail": u}})
                    except Exception:
                        pass
                ctx.clear_feed_cache()
            asyncio.create_task(_bg_heal())
            return f"জি বস, {len(broken)}টি নষ্ট থাম্বনেইল ঠিক করার কাজ শুরু করে দিয়েছি।", None

        if act == "broadcast":
            text = str(cmd.get("text") or "").strip()
            if len(text) < 3:
                return "বস, ব্রডকাস্টের মেসেজটি কী হবে তা বলুন।", None
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": text}
            return f"বস, সব ইউজারকে এই মেসেজটা পাঠাতে চান?\n\"{text[:120]}\"\nনিচে কনফার্ম করুন।", (cid, "🚀 হ্যাঁ, ব্রডকাস্ট পাঠান")

        return "", None

    async def _run_jarvis_turn(admin_uid: int, spoken_or_typed: str, cfg: dict) -> tuple:
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai):
            return "বস, এখনো কোনো Gemini বা Groq API Key সেট করা নেই!", None

        bot_name = (cfg.get("ai_bot_name") or "সুমি").strip()
        loaded_pids = ", ".join((main_ns.get("LOADED_PLUGINS") or {}).keys())
        hist = _LIVE_MEMORY.setdefault(admin_uid, [])

        sys_p = (
            f"You are '{bot_name}', Boss's loyal, super-smart Bangladeshi female AI assistant (Iron Man's Jarvis style, calling Admin 'বস').\n"
            f"You have FULL A-to-Z control over the system. Loaded plugins: [{loaded_pids}].\n"
            f"Understand Boss's Bengali/English request and return ONLY 1 valid JSON object:\n"
            '{"action": "ACTION_NAME", ...params, "reply": "Short natural spoken Bangladeshi Bengali reply (NO markdown/emojis)"}\n'
            f"Available actions:\n"
            f"- stats (live users, total users, videos, requests, withdraws)\n"
            f"- list_videos (latest videos)\n"
            f"- search_movie (query, serial) -> check in Mini App\n"
            f"- search_db_upload (query) -> search huge -100 database channels & send 1-click upload card to Bot DM\n"
            f"- repost_video (query, serial) -> repost to all channels\n"
            f"- publish_video (query, serial) -> publish scheduled/draft\n"
            f"- rename_video (query, serial, new_title)\n"
            f"- delete_video (query, serial)\n"
            f"- forward_lock (value: bool, optional serial: int)\n"
            f"- list_requests | clear_requests | list_withdraws | scan_status\n"
            f"- user_info (user_id, query) | give_coins (user_id, amount) | give_vip (user_id, days) | mute_user (user_id, value: bool)\n"
            f"- send_chat (text) | clear_chat | fix_thumbs | broadcast (text)\n"
            f"- set_setting (key: maintenance_mode|chat_enabled|mystery_box_enabled|free_hour_enabled|ai_chat_enabled|viral_mode_active|vip_coin_price|unlock_all_coin_price|ad_timer|welcome_notice, value)\n"
            f"- toggle_plugin (plugin_id, value: bool)\n"
            f"- chat (for normal conversation/advice)\n"
            f"ALWAYS reply in natural Bangladeshi Bengali."
        )
        msgs = [*hist[-6:], {"role": "user", "content": spoken_or_typed}]
        raw, _, _ = await call_ai(keys, sys_p, msgs, max_tokens=550, temperature=0.55)
        if not raw:
            return "দুঃখিত বস, এই মুহূর্তে AI সার্ভারে সংযোগ পাচ্ছি না।", None

        reply_txt = ""
        confirm_info = None
        m_json = re.search(r"\{[\s\S]*\}", raw)
        if m_json:
            try:
                cmd = json.loads(m_json.group(0))
                act = cmd.get("action", "chat")
                if act != "chat":
                    exec_res, confirm_info = await _execute_admin_command(cmd, admin_uid)
                    reply_txt = exec_res or cmd.get("reply", "")
                else:
                    reply_txt = cmd.get("reply", "")
            except Exception:
                pass
        if not reply_txt:
            reply_txt = re.sub(r"[`{}\"]+", "", raw).strip()[:280]

        hist.append({"role": "user", "content": spoken_or_typed})
        hist.append({"role": "assistant", "content": reply_txt})
        if len(hist) > 10:
            _LIVE_MEMORY[admin_uid] = hist[-10:]
        return reply_txt, confirm_info

    # ---------------- 3) MINI APP LIVE VOICE API ----------------
    @ctx.api_router.post("/ai_bot_master/live-voice")
    async def api_admin_live_voice(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_live_voice", True):
            raise HTTPException(400, "Live Voice বন্ধ আছে।")

        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        if uid not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধুমাত্র অ্যাডমিন এটি ব্যবহার করতে পারবেন!")

        cfg = await ctx.get_settings()
        text_inp = str(body.get("text") or "").strip()
        audio_b64 = str(body.get("audio_base64") or "")
        mime_type = str(body.get("mime_type") or "audio/webm").split(";")[0].strip()

        if not text_inp and audio_b64:
            if "," in audio_b64:
                audio_b64 = audio_b64.split(",", 1)[1]
            try:
                audio_bytes = base64.b64decode(audio_b64)
            except Exception:
                raise HTTPException(400, "অডিও ডেটা সঠিক নয়!")
            if len(audio_bytes) < 2500:
                return {"ok": True, "empty": True}
            text_inp = await _transcribe_audio_with_ai(audio_bytes, mime_type, cfg, main_ns)
            if not text_inp:
                return {"ok": True, "empty": True, "hint": "ভালোভাবে শুনতে পাইনি, একটু কাছে থেকে স্পষ্ট বলুন!"}

        if not text_inp:
            raise HTTPException(400, "কথা শোনা যায়নি!")

        reply_txt, confirm_info = await _run_jarvis_turn(uid, text_inp, cfg)
        voice_name = str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural")
        mp3_bytes = await _text_to_female_voice_mp3(reply_txt, voice_name)
        mp3_b64 = base64.b64encode(mp3_bytes).decode("ascii") if mp3_bytes else ""
        return {
            "ok": True,
            "empty": False,
            "transcript": text_inp,
            "reply": reply_txt,
            "confirm": {"cid": confirm_info[0], "label": confirm_info[1]} if confirm_info else None,
            "audio_base64": mp3_b64
        }

    # ---------------- 4) BOT DM ADMIN TEXT & VOICE + CONFIRM CALLBACKS ----------------
    @ctx.bot_router.callback_query(F.data.startswith("abm_conf:"))
    async def cb_abm_confirm(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, ans, cid = call.data.split(":", 2)
        p = _PENDING_CONFIRMS.pop(cid, None)
        if not p:
            await call.answer("⚠️ মেয়াদ শেষ হয়ে গেছে!", show_alert=True)
            return
        res_txt = await _run_confirmed_action(p) if ans == "yes" else "❌ কাজটি বাতিল করা হয়েছে।"
        await call.message.edit_text(res_txt, parse_mode="HTML")
        await call.answer()

    @ctx.bot_router.message(StateFilter(None), F.voice | F.audio)
    async def handle_admin_bot_voice(message: types.Message):
        uid = message.from_user.id if message.from_user else 0
        if uid not in ctx.ADMIN_IDS:
            return
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_dm_ai", True):
            return

        media = message.voice or message.audio
        if not media or (media.file_size or 0) > 6 * 1024 * 1024:
            await message.reply("⚠️ অডিওটি ৬ MB-র বেশি!")
            return

        wait_m = await message.reply("🎧 শুনছি বস...")
        try:
            f = await ctx.bot.get_file(media.file_id)
            bio = io.BytesIO()
            await ctx.bot.download_file(f.file_path, bio)
            cfg = await ctx.get_settings()
            spoken = await _transcribe_audio_with_ai(bio.getvalue(), "audio/ogg", cfg, main_ns)
            if not spoken:
                await wait_m.edit_text("⚠️ কথা স্পষ্ট বুঝতে পারিনি, আবার বলুন বস!")
                return
            reply_txt, confirm_info = await _run_jarvis_turn(uid, spoken, cfg)
            voice_name = str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural")
            mp3_bytes = await _text_to_female_voice_mp3(reply_txt, voice_name)
            try:
                await wait_m.delete()
            except Exception:
                pass
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=confirm_info[1], callback_data=f"abm_conf:yes:{confirm_info[0]}"),
                InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{confirm_info[0]}")
            ]]) if confirm_info else None

            cap = f"🗣️ <i>{html.escape(spoken[:120])}</i>\n\n👩 <b>উত্তর:</b> {html.escape(reply_txt)}"
            if mp3_bytes:
                await message.reply_voice(voice=BufferedInputFile(mp3_bytes, filename="reply.mp3"), caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else:
                await message.reply(cap, parse_mode="HTML", reply_markup=kb)
        except Exception as ex:
            await wait_m.edit_text(f"❌ এরর: {html.escape(str(ex)[:120])}")

    @ctx.bot_router.message(StateFilter(None), F.text & ~F.text.startswith("/"))
    async def handle_admin_bot_text(message: types.Message):
        uid = message.from_user.id if message.from_user else 0
        if uid not in ctx.ADMIN_IDS:
            return
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_dm_ai", True):
            return

        txt_in = (message.text or "").strip()
        if not txt_in:
            return
        cfg = await ctx.get_settings()
        reply_txt, confirm_info = await _run_jarvis_turn(uid, txt_in, cfg)
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=confirm_info[1], callback_data=f"abm_conf:yes:{confirm_info[0]}"),
            InlineKeyboardButton(text="❌ বাতিল", callback_data=f"abm_conf:no:{confirm_info[0]}")
        ]]) if confirm_info else None
        await message.reply(f"👩 <b>Jarvis:</b> {html.escape(reply_txt)}", parse_mode="HTML", reply_markup=kb)

    # Smart User Bot DM Search (upgrade fallback_router cleanup_spam)
    async def smart_cleanup_spam(message: types.Message):
        if message.from_user.id in ctx.ADMIN_IDS:
            return
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_dm_ai", True):
            return await orig_cleanup_spam(message)

        try:
            await message.delete()
        except Exception:
            pass
        if message.chat.type != "private" or not ctx.mini_app_url:
            return

        uid = message.from_user.id
        cd_map = main_ns.get("BOT_NOTICE_COOLDOWN", {})
        now_ts = time.time()
        if (now_ts - cd_map.get(uid, 0)) < 6:
            return
        cd_map[uid] = now_ts

        raw_q = re.sub(r"\s+", " ", (message.text or "")).strip()
        cfg = await main_ns["get_cached_settings"]()
        cards = await _find_movies_for_chat(raw_q, cfg) if len(raw_q) >= 2 else []
        del_fn = main_ns.get("_delete_after_delay")

        if cards:
            btns = [[InlineKeyboardButton(text=f"🎬 দেখুন: {c['title'][:26]}", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={c['id']}"))] for c in cards[:3]]
            kb = InlineKeyboardMarkup(inline_keyboard=btns)
            sent = await ctx.bot.send_message(
                message.chat.id,
                f"🎬 <b>'{html.escape(raw_q[:40])}'</b> অ্যাপে পাওয়া গেছে! নিচের বাটনে চাপুন 👇\n\n⏳ <i>(৩০ সেকেন্ড পর মুছে যাবে)</i>",
                parse_mode="HTML", reply_markup=kb
            )
            if callable(del_fn):
                asyncio.create_task(del_fn(message.chat.id, sent.message_id, 30))
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔍 অ্যাপে খুঁজুন / Request করুন", web_app=WebAppInfo(url=ctx.mini_app_url))]])
            sent = await ctx.bot.send_message(
                message.chat.id,
                f"⚠️ <b>বটে মেসেজ লিখবেন না!</b>\nঅ্যাপের ভেতর সার্চ বা Request করতে নিচের বাটনে চাপুন 👇\n\n⏳ <i>(১০ সেকেন্ড পর মুছে যাবে)</i>",
                parse_mode="HTML", reply_markup=kb
            )
            if callable(del_fn):
                asyncio.create_task(del_fn(message.chat.id, sent.message_id, 10))

    fb_router = main_ns.get("fallback_router")
    if fb_router and hasattr(fb_router, "message") and fb_router.message.handlers:
        fb_router.message.handlers[0].callback = smart_cleanup_spam

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    is_adm = user_doc.get("user_id") in getattr(get_client_widget, "_admin_ids", [])
    en_voice = bool(p_cfg.get("enable_live_voice", True)) and is_adm
    en_cards = bool(p_cfg.get("enable_chat_cards", True))
    ai_name = html.escape(str(cfg.get("ai_bot_name") or "সুমি"))

    header_html = """
    <button id="abmLiveVoiceHeaderBtn" class="px-2.5 py-1 rounded-full bg-gradient-to-r from-pink-500/25 to-purple-500/25 border border-pink-400/50 text-[11px] font-extrabold text-pink-200 active:scale-95 transition">🎙️ Live</button>
    """ if en_voice else ""

    script = f"""
    (function(){{
      const EN_CARDS = {str(en_cards).lower()};
      const EN_VOICE = {str(en_voice).lower()};
      const AI_NAME = "{ai_name}";

      // ---------------- 1) LIVE CHAT CLICKABLE MOVIE CARDS ----------------
      if (EN_CARDS && typeof window.fetchChatMessages === "function") {{
        function decorateChatCards() {{
          const box = document.getElementById("chatMessagesBox");
          if (!box || typeof LAST_CHAT_MSGS === "undefined" || !Array.isArray(LAST_CHAT_MSGS)) return;
          if (box.children.length !== LAST_CHAT_MSGS.length) return;

          for (let i = 0; i < LAST_CHAT_MSGS.length; i++) {{
            const m = LAST_CHAT_MSGS[i];
            const el = box.children[i];
            if (!m || !el || !Array.isArray(m.cards) || !m.cards.length) continue;
            if (el.querySelector(".abm-chat-cards")) continue;
            const holder = el.querySelector(".flex-1") || el;
            const wrap = document.createElement("div");
            wrap.className = "abm-chat-cards space-y-1.5 pt-1.5";

            m.cards.forEach(c => {{
              if (c.kind === "movie") {{
                const row = document.createElement("button");
                row.className = "w-full p-2 rounded-xl bg-black/50 border border-cyan-400/40 flex items-center gap-2.5 text-left active:scale-[0.98] transition";
                row.innerHTML = `
                  <img src="${{VVPlugin.esc(c.thumbnail || '')}}" class="w-12 h-8 rounded-lg object-cover bg-white/10 shrink-0" />
                  <div class="min-w-0 flex-1">
                    <div class="text-[11px] font-extrabold text-white truncate">${{c.serial ? '#' + String(c.serial).padStart(2,'0') + ' ' : ''}}${{VVPlugin.esc(c.title)}}</div>
                    <div class="text-[9px] text-cyan-300">📦 ${{c.parts_count}} ফাইল • ট্যাপ করে দেখুন</div>
                  </div>
                  <span class="px-2.5 py-1 rounded-lg bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[10px] font-extrabold shrink-0">▶ দেখুন</span>
                `;
                row.onclick = () => {{
                  if (typeof closeAllModals === "function") closeAllModals();
                  VVPlugin.openVideo(c.id);
                }};
                wrap.appendChild(row);
              }} else if (c.kind === "request") {{
                const rBtn = document.createElement("button");
                rBtn.className = "w-full py-2 px-3 rounded-xl bg-gradient-to-r from-purple-500/30 to-pink-500/30 border border-purple-400/45 text-[11px] font-bold text-purple-100 active:scale-[0.98] transition";
                rBtn.innerText = `📩 "${{c.query}}" এখনি রিকোয়েস্ট পাঠান`;
                rBtn.onclick = async () => {{
                  rBtn.disabled = true;
                  try {{
                    await VVPlugin.api("/api/p/ai_bot_master/quick-request", "POST", {{
                      initData: window.Telegram.WebApp.initData, title: c.query
                    }});
                    rBtn.innerText = "✅ রিকোয়েস্ট পাঠানো হয়েছে!";
                    VVPlugin.showToast("রিকোয়েস্ট এডমিনের কাছে পাঠানো হয়েছে!", "success");
                  }} catch (e) {{
                    VVPlugin.showToast(e.message, "error");
                    rBtn.disabled = false;
                  }}
                }};
                wrap.appendChild(rBtn);
              }}
            }});
            holder.appendChild(wrap);
          }}
        }}

        const _origFetchChat = window.fetchChatMessages;
        window.fetchChatMessages = async function(forceScroll) {{
          await _origFetchChat.apply(this, arguments);
          decorateChatCards();
        }};
      }}

      // ---------------- 2) ADMIN LIVE VOICE + HOLD-TO-TALK ----------------
      if (EN_VOICE) {{
        const hBtn = document.getElementById("abmLiveVoiceHeaderBtn");
        let callActive = false;
        let holdMode = false;
        let mediaStream = null;
        let audioCtx = null;
        let recorder = null;
        let chunks = [];
        let currentAudio = null;
        let hasSpoken = false;
        let rafId = null;

        function stopVoiceCall(closeUi) {{
          callActive = false;
          holdMode = false;
          cancelAnimationFrame(rafId);
          try {{ if (recorder && recorder.state !== "inactive") recorder.stop(); }} catch {{}}
          try {{ if (mediaStream) mediaStream.getTracks().forEach(t => t.stop()); }} catch {{}}
          try {{ if (audioCtx) audioCtx.close(); }} catch {{}}
          try {{ if (currentAudio) {{ currentAudio.pause(); currentAudio = null; }} }} catch {{}}
          recorder = null; mediaStream = null; audioCtx = null;
          if (closeUi) VVPlugin.closeModal();
        }}

        function setCallUI(stateTxt, subTxt, ringCls) {{
          const st = document.getElementById("abmVoiceState");
          const sb = document.getElementById("abmVoiceSub");
          const orb = document.getElementById("abmVoiceOrb");
          if (st) st.innerText = stateTxt;
          if (sb) sb.innerText = subTxt || "";
          if (orb) orb.className = "w-24 h-24 rounded-full flex items-center justify-center text-4xl shadow-2xl transition-all duration-300 " + ringCls;
        }}

        async function playAudioB64(b64, resumeCall) {{
          if (!b64) {{
            if (resumeCall && callActive) startListeningCycle();
            else setCallUI("🎙️ প্রস্তুত", "কথা বলতে নিচের বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
            return;
          }}
          setCallUI(`🔊 ${{AI_NAME}} কথা বলছে...`, "", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
          const aud = new Audio("data:audio/mp3;base64," + b64);
          currentAudio = aud;
          aud.onended = () => {{
            currentAudio = null;
            if (resumeCall && callActive) startListeningCycle();
            else setCallUI("🎙️ প্রস্তুত", "কথা বলতে বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
          }};
          aud.onerror = () => {{
            currentAudio = null;
            if (resumeCall && callActive) startListeningCycle();
          }};
          await aud.play().catch(() => {{
            if (resumeCall && callActive) startListeningCycle();
          }});
        }}

        async function sendVoiceOrText(payload) {{
          setCallUI("🟡 ভাবছি ও কাজ করছি...", "অপেক্ষা করুন...", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {{
            const res = await VVPlugin.api("/api/p/ai_bot_master/live-voice", "POST", {{
              initData: window.Telegram.WebApp.initData, ...payload
            }});
            if (res.empty) {{
              if (res.hint) VVPlugin.showToast(res.hint, "info");
              if (callActive) startListeningCycle();
              else setCallUI("🎙️ প্রস্তুত", "ভয়েস বুঝতে পারিনি, আবার বলুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
              return;
            }}
            const logEl = document.getElementById("abmVoiceLog");
            const confBox = document.getElementById("abmConfirmBox");
            if (logEl) {{
              logEl.innerHTML = `<div class="text-cyan-300"><b>আপনি:</b> ${{VVPlugin.esc(res.transcript)}}</div><div class="text-pink-200 mt-1"><b>${{AI_NAME}}:</b> ${{VVPlugin.esc(res.reply)}}</div>`;
              logEl.classList.remove("hidden");
            }}
            if (confBox) {{
              if (res.confirm && res.confirm.cid) {{
                confBox.innerHTML = `
                  <div class="grid grid-cols-2 gap-2">
                    <button id="abmConfYes" class="py-2 rounded-xl bg-emerald-400 text-black font-extrabold text-xs">${{VVPlugin.esc(res.confirm.label || '✅ কনফার্ম')}}</button>
                    <button id="abmConfNo" class="py-2 rounded-xl bg-rose-500/30 border border-rose-400/50 text-rose-200 font-bold text-xs">❌ বাতিল</button>
                  </div>`;
                confBox.classList.remove("hidden");
                const runConf = async (yes) => {{
                  confBox.classList.add("hidden");
                  const cr = await VVPlugin.api("/api/p/ai_bot_master/confirm", "POST", {{
                    initData: window.Telegram.WebApp.initData, cid: res.confirm.cid, yes
                  }});
                  if (logEl) logEl.innerHTML += `<div class="text-emerald-300 mt-1"><b>${{AI_NAME}}:</b> ${{VVPlugin.esc(cr.reply)}}</div>`;
                  await playAudioB64(cr.audio_base64, callActive);
                }};
                document.getElementById("abmConfYes").onclick = () => runConf(true);
                document.getElementById("abmConfNo").onclick = () => runConf(false);
              }} else {{
                confBox.classList.add("hidden");
              }}
            }}
            await playAudioB64(res.audio_base64, callActive);
          }} catch (e) {{
            VVPlugin.showToast(e.message, "error");
            if (callActive) setTimeout(startListeningCycle, 1200);
            else setCallUI("🎙️ প্রস্তুত", "আবার চেষ্টা করুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
          }}
        }}

        function startListeningCycle() {{
          if (!callActive || !mediaStream || !audioCtx) return;
          chunks = [];
          hasSpoken = false;
          const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
            ? "audio/webm;codecs=opus"
            : (MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : (MediaRecorder.isTypeSupported("audio/mp4") ? "audio/mp4" : ""));
          recorder = mime ? new MediaRecorder(mediaStream, {{ mimeType: mime }}) : new MediaRecorder(mediaStream);

          recorder.ondataavailable = (ev) => {{
            if (ev.data && ev.data.size > 0) chunks.push(ev.data);
          }};
          recorder.onstop = () => {{
            cancelAnimationFrame(rafId);
            if ((!callActive && !holdMode) || !hasSpoken || !chunks.length) {{
              if (callActive) startListeningCycle();
              return;
            }}
            const blob = new Blob(chunks, {{ type: recorder.mimeType || "audio/webm" }});
            const reader = new FileReader();
            reader.onloadend = () => {{
              if (!callActive && !holdMode) return;
              holdMode = false;
              sendVoiceOrText({{ audio_base64: reader.result, mime_type: blob.type || "audio/webm" }});
            }};
            reader.readAsDataURL(blob);
          }};

          recorder.start(200);
          setCallUI("🟢 শুনছি... কথা বলুন", "কথা শেষ করে ~২ সেকেন্ড থামলেই পাঠাবে", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");

          if (holdMode) return; // Hold-to-talk stops on pointerup

          const src = audioCtx.createMediaStreamSource(mediaStream);
          const analyser = audioCtx.createAnalyser();
          analyser.fftSize = 512;
          src.connect(analyser);
          const buf = new Uint8Array(analyser.frequencyBinCount);
          const startTs = Date.now();
          let lastLoudTs = Date.now();

          function monitor() {{
            if (!callActive || !recorder || recorder.state !== "recording") return;
            analyser.getByteFrequencyData(buf);
            // Measure ONLY human voice frequencies (~100Hz - 3.8kHz, bins 2..50)
            let sum = 0;
            for (let i = 2; i < 50; i++) sum += buf[i];
            const voiceAvg = sum / 48;

            if (voiceAvg > 12) {{
              hasSpoken = true;
              lastLoudTs = Date.now();
            }}
            const now = Date.now();
            if (hasSpoken && (now - lastLoudTs) > 1800) {{
              try {{ recorder.stop(); }} catch {{}}
              return;
            }}
            if ((now - startTs) > 14000) {{
              try {{ recorder.stop(); }} catch {{}}
              return;
            }}
            rafId = requestAnimationFrame(monitor);
          }}
          rafId = requestAnimationFrame(monitor);
        }}

        async function initMic() {{
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {{
            VVPlugin.showToast("এই ফোনে মাইক সাপোর্ট নেই—নিচে লিখে বলুন!", "error");
            return false;
          }}
          if (!mediaStream) {{
            mediaStream = await navigator.mediaDevices.getUserMedia({{
              audio: {{ echoCancellation: true, noiseSuppression: true, autoGainControl: true }}
            }});
          }}
          if (!audioCtx) {{
            const AC = window.AudioContext || window.webkitAudioContext;
            audioCtx = new AC();
          }}
          return true;
        }}

        async function startLiveCall() {{
          try {{
            if (!(await initMic())) return;
            callActive = true;
            holdMode = false;
            document.getElementById("abmStartCallBtn").classList.add("hidden");
            document.getElementById("abmStopCallBtn").classList.remove("hidden");
            document.getElementById("abmForceSendBtn").classList.remove("hidden");
            startListeningCycle();
          }} catch {{
            VVPlugin.showToast("মাইক্রোফোন পারমিশন দিন অথবা লিখে কথা বলুন!", "error");
          }}
        }}

        if (hBtn) {{
          hBtn.onclick = () => {{
            VVPlugin.openModal(`🎙️ ${{AI_NAME}} Live (Full Jarvis)`, `
              <div class="flex flex-col items-center space-y-2.5 py-1 text-center">
                <div id="abmVoiceOrb" class="w-24 h-24 rounded-full bg-gradient-to-tr from-cyan-500 to-purple-600 flex items-center justify-center text-4xl shadow-2xl transition-all">👩</div>
                <div>
                  <div id="abmVoiceState" class="text-sm font-extrabold text-white">🎙️ Jarvis প্রস্তুত</div>
                  <div id="abmVoiceSub" class="text-[11px] text-gray-300 mt-0.5">একটানা লাইভ কল করুন অথবা ধরে রেখে বলুন!</div>
                </div>
                <div id="abmVoiceLog" class="hidden w-full p-2.5 rounded-2xl bg-black/50 border border-white/10 text-left text-[11px] max-h-28 overflow-y-auto"></div>
                <div id="abmConfirmBox" class="hidden w-full"></div>
                <div class="w-full grid grid-cols-2 gap-2">
                  <button id="abmStartCallBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black font-extrabold text-xs shadow-lg">📞 লাইভ কল</button>
                  <button id="abmHoldTalkBtn" class="py-2.5 rounded-2xl bg-gradient-to-r from-purple-500 to-pink-500 text-white font-extrabold text-xs shadow-lg select-none">🎙️ ধরে কথা বলুন</button>
                  <button id="abmForceSendBtn" class="hidden py-2.5 rounded-xl bg-amber-400 text-black font-extrabold text-xs">📤 এখনই পাঠান</button>
                  <button id="abmStopCallBtn" class="hidden py-2.5 rounded-xl bg-rose-500 text-white font-extrabold text-xs">🔴 কল কাটুন</button>
                </div>
                <div class="w-full flex gap-1.5 pt-1 border-t border-white/10">
                  <input id="abmTextCmdInp" type="text" placeholder="লিখে অর্ডার দিন (ভয়েসে উত্তর দিবে)..." class="flex-1 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-pink-400" />
                  <button id="abmTextCmdBtn" class="px-3 py-2 rounded-xl bg-pink-500 text-white text-xs font-bold">পাঠান</button>
                </div>
              </div>
            `);

            document.getElementById("abmStartCallBtn").onclick = startLiveCall;
            document.getElementById("abmStopCallBtn").onclick = () => stopVoiceCall(true);
            document.getElementById("abmForceSendBtn").onclick = () => {{
              if (recorder && recorder.state === "recording") {{
                hasSpoken = true;
                try {{ recorder.stop(); }} catch {{}}
              }}
            }};

            // Hold-to-Talk button (100% clear unclipped audio even in noisy places)
            const holdBtn = document.getElementById("abmHoldTalkBtn");
            const beginHold = async (ev) => {{
              ev.preventDefault();
              if (callActive) return;
              try {{
                if (!(await initMic())) return;
                holdMode = true;
                hasSpoken = true;
                holdBtn.innerText = "🔴 শুনছি... ছেড়ে দিন";
                startListeningCycle();
              }} catch {{}}
            }};
            const endHold = (ev) => {{
              ev.preventDefault();
              holdBtn.innerText = "🎙️ ধরে কথা বলুন";
              if (holdMode && recorder && recorder.state === "recording") {{
                try {{ recorder.stop(); }} catch {{}}
              }}
            }};
            holdBtn.addEventListener("touchstart", beginHold, {{ passive: false }});
            holdBtn.addEventListener("touchend", endHold, {{ passive: false }});
            holdBtn.addEventListener("mousedown", beginHold);
            holdBtn.addEventListener("mouseup", endHold);

            const sendTxtCmd = () => {{
              const inp = document.getElementById("abmTextCmdInp");
              const t = inp.value.trim();
              if (!t) return;
              inp.value = "";
              sendVoiceOrText({{ text: t }});
            }};
            document.getElementById("abmTextCmdBtn").onclick = sendTxtCmd;
            document.getElementById("abmTextCmdInp").onkeydown = (e) => {{ if (e.key === "Enter") sendTxtCmd(); }};

            const origClose = window.closeAllModals;
            if (typeof origClose === "function" && !origClose._abmHooked) {{
              window.closeAllModals = function() {{
                stopVoiceCall(false);
                return origClose.apply(this, arguments);
              }};
              window.closeAllModals._abmHooked = true;
            }}
          }};
        }}
      }}
    }})();
    """
    return {"slot": "header", "html": header_html, "script": script}

async def on_startup(ctx):
    get_client_widget._admin_ids = list(ctx.ADMIN_IDS)
