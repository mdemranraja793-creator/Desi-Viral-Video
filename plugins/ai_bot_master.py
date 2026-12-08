import re, json, html, time, base64, asyncio, urllib.parse
from datetime import datetime, timedelta, timezone
import httpx
from bson import ObjectId
from fastapi import Request, HTTPException
from aiogram import F, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, BufferedInputFile

try:
    import edge_tts
    HAS_EDGE_TTS = True
except ImportError:
    HAS_EDGE_TTS = False

PLUGIN_META = {
    "id": "ai_bot_master",
    "name": "🎙️ AI Live Voice & Bot Master",
    "version": "1.0",
    "description": "মিনি অ্যাপে Admin Live Voice Call (মেয়ে কণ্ঠ), চ্যাটে ক্লিকেবল মুভি কার্ড + ১-ক্লিক রিকোয়েস্ট ও ফুল বট কন্ট্রোল।",
    "default_enabled": True,
    "ui_slot": "header",
    "config_schema": [
        {"key": "enable_live_voice", "label": "🎙️ Admin Live Voice Call চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "enable_chat_cards", "label": "💬 চ্যাটে ক্লিকেবল মুভি কার্ড দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_dm_ai", "label": "🤖 বট DM-এ ইউজার মুভি সার্চ ও Admin ভয়েস চালু?", "type": "boolean", "default": True},
        {"key": "voice_name", "label": "মেয়ে কণ্ঠ (bn-BD-NabanitaNeural বা bn-IN-TanishaaNeural)", "type": "text", "default": "bn-BD-NabanitaNeural"}
    ]
}

_CHAT_CARDS_MAP = {}
_LIVE_MEMORY = {}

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

async def _text_to_female_voice_mp3(text: str, voice_name: str = "bn-BD-NabanitaNeural") -> bytes:
    clean = re.sub(r"https?://\S+", "", text or "")
    clean = re.sub(r"[*_`#\[\]<>]+", " ", clean)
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

    # Fallback lightweight Google TTS (works with zero extra pip installs)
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
    # 1) Try Gemini Audio Transcription if gemini_ai plugin has keys
    loaded = main_ns.get("LOADED_PLUGINS") or {}
    if "gemini_ai" in loaded:
        gem_mod = loaded["gemini_ai"]["module"]
        p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
        gem_keys = gem_mod._parse_keys(p_saved.get("gemini_keys", ""))
        if gem_keys:
            b64_audio = base64.b64encode(audio_bytes).decode("ascii")
            pref_mdl = str(p_saved.get("preferred_model") or "gemini-2.5-flash").strip()
            models = [pref_mdl, "gemini-2.5-flash", "gemini-flash-latest"]
            seen = []
            for m in models:
                if m and m not in seen:
                    seen.append(m)
            async with httpx.AsyncClient(timeout=18.0) as client:
                for key in gem_keys[:2]:
                    for mdl in seen:
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                        payload = {
                            "contents": [{
                                "role": "user",
                                "parts": [
                                    {"text": "Listen to this Bangladeshi Bengali/English voice audio and transcribe ONLY the exact spoken words in Bengali/English script. No extra commentary."},
                                    {"inline_data": {"mime_type": mime_type, "data": b64_audio}}
                                ]
                            }],
                            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 250}
                        }
                        try:
                            r = await client.post(url, headers={"Content-Type": "application/json", "X-goog-api-key": key}, json=payload)
                            if r.status_code == 200:
                                cands = (r.json() or {}).get("candidates") or []
                                if cands:
                                    parts = ((cands[0].get("content") or {}).get("parts")) or []
                                    txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                                    if txt:
                                        return txt
                        except Exception:
                            pass

    # 2) Fallback: Groq Whisper (whisper-large-v3-turbo)
    groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip() and k != "__gemini_fallback__"]
    if groq_keys:
        ext = "ogg" if "ogg" in mime_type else ("mp4" if "mp4" in mime_type else "webm")
        async with httpx.AsyncClient(timeout=18.0) as client:
            for key in groq_keys[:2]:
                try:
                    r = await client.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {key}"},
                        data={"model": "whisper-large-v3-turbo", "language": "bn"},
                        files={"file": (f"voice.{ext}", audio_bytes, mime_type)}
                    )
                    if r.status_code == 200:
                        txt = (r.json() or {}).get("text", "").strip()
                        if txt:
                            return txt
                except Exception:
                    pass
    return ""

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_get_chat_msgs = main_ns.get("get_cached_chat_messages")
    orig_trigger_ai = main_ns.get("maybe_trigger_ai_reply")
    orig_cleanup_spam = main_ns.get("cleanup_spam")

    # ---------------- SHARED MOVIE FINDER ACROSS FULL DB ----------------
    async def _find_movies_anywhere(query: str, cfg: dict, allow_18: bool = False) -> list:
        q = (query or "").strip()
        if len(q) < 2:
            return []
        base_f = {"is_published": {"$ne": False}}
        if not allow_18:
            base_f["is_18"] = {"$ne": True}

        words = _clean_search_words(q)
        docs = []
        if words:
            and_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:3]]
            docs = await ctx.videos_col.find({**base_f, "$and": and_c}).sort("created_at", -1).limit(3).to_list(3)

        if not docs and cfg.get("groq_api_keys"):
            ai_search = main_ns.get("ai_smart_movie_search")
            if callable(ai_search):
                try:
                    docs = (await ai_search(q, allow_18=allow_18, cfg=cfg))[:3]
                except Exception:
                    pass
        return [
            {
                "id": str(d["_id"]),
                "serial": d.get("serial_num", 0),
                "title": d.get("title", ""),
                "thumbnail": d.get("thumbnail", ""),
                "parts_count": len(d.get("parts") or []),
                "type": d.get("content_type", "video")
            }
            for d in docs
        ]

    # ---------------- 1) SMART CHAT BUBBLE CARDS + SUPER CHAT AI ----------------
    async def smart_get_cached_chat_messages():
        msgs = await orig_get_chat_msgs()
        if not _CHAT_CARDS_MAP:
            return msgs
        out = []
        for m in msgs:
            k = f"{m.get('user_id')}|{m.get('ts')}|{m.get('text', '')[:30]}"
            extra = _CHAT_CARDS_MAP.get(k)
            if not extra:
                # Fallback lookup by exact text match for AI messages
                extra = _CHAT_CARDS_MAP.get(m.get("text", ""))
            if extra:
                out.append({**m, "cards": extra})
            else:
                out.append(m)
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

                bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
                bot_style = (cfg.get("ai_bot_style") or "মিষ্টি, মজার ও হালকা রোমান্টিক").strip()
                bot_avatar = (cfg.get("ai_bot_avatar") or "").strip()

                # Detect if user is asking for a movie or help
                intent_movie_q = ""
                found_cards = []
                low_t = user_text.lower()
                movie_hints = ("movie", "series", "part", "season", "episode", "link", "chai", "ase", "ache", "dekh", "মুভি", "সিরিজ", "আছে", "দাও", "চাই", "লিংক", "পার্ট", "এপিসোড", "খুঁজ")
                looks_like_search = any(h in low_t for h in movie_hints) or len(_clean_search_words(user_text)) >= 1
                if looks_like_search and len(user_text.strip()) >= 3:
                    found_cards = await _find_movies_anywhere(user_text, cfg, allow_18=False)

                catalog = await main_ns["get_catalog_for_ai"](include_18=False)
                catalog_lines = ", ".join(f"#{c['serial']} {c['title']}" for c in catalog[:30])

                recent_docs = await ctx.chat_col.find().sort("created_at", -1).limit(6).to_list(6)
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

                found_info = ", ".join(f"#{c['serial']} {c['title']}" for c in found_cards) if found_cards else "None"
                sys_prompt = (
                    f"You are '{bot_name}', a playful, charming Bangladeshi girl inside a Telegram movie app group chat. Style: {bot_style}.\n"
                    f"App rules you know: VIP costs {cfg.get('vip_coin_price', 50)} coins, Unlock All costs {cfg.get('unlock_all_coin_price', 30)} coins. If no sound in Telegram, user should download and play in VLC or MX Player.\n"
                    f"Movies matched right now for user's query: [{found_info}]. Other recent movies: [{catalog_lines}].\n"
                    f"STRICT RULES:\n"
                    f"1) Talk casually using 'তুমি' in spoken Bangladeshi Bengali (1-2 short sentences, max 35 words). Never act robotic.\n"
                    f"2) Begin immediately with @{user_name}.\n"
                    f"3) If Matched right now != None: say you found it and tell them to tap the card right below your message!\n"
                    f"4) If user explicitly asked for a movie/series and Matched == None: tell them it's not uploaded yet and to tap the Request button right below your message!"
                )

                ai_reply, _, _ = await main_ns["call_groq_chat"](keys, sys_prompt, history_msgs, max_tokens=300, temperature=0.85)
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

                now_dt = datetime.now(timezone.utc)
                await ctx.chat_col.insert_one({
                    "user_id": -1,
                    "name": bot_name[:28],
                    "role": "ai",
                    "avatar": bot_avatar,
                    "reply_to_name": user_name[:28],
                    "reply_to_text": user_text[:80],
                    "text": ai_reply,
                    "created_at": now_dt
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
        await ctx.users_col.database["video_requests"].insert_one({
            "user_id": tg_user["id"],
            "name": tg_user.get("first_name", "User"),
            "title": title,
            "created_at": datetime.now(timezone.utc)
        })
        return {"ok": True}

    # ---------------- 2) ADMIN AI COMMANDER CORE (TEXT & VOICE) ----------------
    async def _execute_admin_command(cmd_obj: dict, admin_uid: int) -> str:
        act = str(cmd_obj.get("action") or "chat")
        if act == "stats":
            now = datetime.now(timezone.utc)
            tot_u = await ctx.users_col.count_documents({})
            live_u = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
            act_24 = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
            tot_v = await ctx.videos_col.count_documents({"is_published": {"$ne": False}})
            reqs = await ctx.users_col.database["video_requests"].count_documents({})
            return f"বস, এই মুহূর্তে {live_u} জন ইউজার লাইভ আছে। মোট ইউজার {tot_u} জন, ২৪ ঘণ্টায় অ্যাক্টিভ {act_24} জন, মোট ভিডিও {tot_v} টি, আর পেন্ডিং রিকোয়েস্ট {reqs} টি।"

        if act == "maintenance":
            val = bool(cmd_obj.get("value", True))
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"maintenance_mode": val}}, upsert=True)
            sc = main_ns.get("SETTINGS_CACHE")
            if isinstance(sc, dict):
                sc["data"] = None
            return f"জি বস, সার্ভার মেইনটেন্যান্স {'চালু (ON)' if val else 'বন্ধ (OFF)'} করে দিয়েছি।"

        if act == "chat_toggle":
            val = bool(cmd_obj.get("value", True))
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"chat_enabled": val}}, upsert=True)
            sc = main_ns.get("SETTINGS_CACHE")
            if isinstance(sc, dict):
                sc["data"] = None
            return f"জি বস, লাইভ চ্যাট {'চালু' if val else 'বন্ধ'} করে দিয়েছি।"

        if act == "forward_lock":
            val = bool(cmd_obj.get("value", True))
            await ctx.settings_col.update_one(
                {"_id": "global"},
                {"$set": {"plugins_config.forward_guard.enabled": True, "plugins_config.forward_guard.force_lock_all": val}},
                upsert=True
            )
            sc = main_ns.get("SETTINGS_CACHE")
            if isinstance(sc, dict):
                sc["data"] = None
            res = await ctx.videos_col.update_many({}, {"$set": {"protect_content": val}})
            return f"জি বস, {res.modified_count}টি ভিডিওতে ফরওয়ার্ড {'বন্ধ (Lock)' if val else 'চালু (Unlock)'} করে দিয়েছি।"

        if act == "fix_thumbs":
            proc_fn = main_ns.get("process_and_upload_thumb")
            if not callable(proc_fn):
                return "বস, থাম্বনেইল রিপেয়ার ফাংশন পাওয়া যায়নি।"
            broken = await ctx.videos_col.find({
                "$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}],
                "thumb_file_id": {"$exists": True, "$ne": ""}
            }).limit(10).to_list(10)
            if not broken:
                return "বস, সব ভিডিওর থাম্বনেইল ইতিমধ্যেই ঠিক আছে!"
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
            return f"জি বস, {len(broken)}টি নষ্ট থাম্বনেইল ব্যাকগ্রাউন্ডে ঠিক করা শুরু করে দিয়েছি।"

        if act == "give_coins":
            target_uid = cmd_obj.get("user_id")
            amt = cmd_obj.get("amount")
            if isinstance(target_uid, int) and isinstance(amt, int) and -10000 <= amt <= 10000 and amt != 0:
                r = await ctx.users_col.update_one({"user_id": target_uid}, {"$inc": {"coins": amt}})
                if r.modified_count:
                    return f"জি বস, {target_uid} আইডিতে {amt} কয়েন যোগ করে দিয়েছি।"
                return f"বস, {target_uid} আইডির ইউজারকে ডাটাবেসে খুঁজে পাইনি।"
            return "বস, কয়েন দেওয়ার জন্য ইউজারের সঠিক আইডি আর পরিমাণ স্পষ্ট করে বলুন।"

        if act == "search_movie":
            q = str(cmd_obj.get("query") or "").strip()
            cfg = await ctx.get_settings()
            cards = await _find_movies_anywhere(q, cfg, allow_18=True)
            if cards:
                names = ", ".join(f"#{c['serial']} {c['title']}" for c in cards)
                return f"বস, আপনার অ্যাপে এই মুভিগুলো আছে: {names}।"
            return f"বস, '{q}' নামে অ্যাপে এখনো কোনো মুভি আপলোড করা নেই।"

        return ""

    async def _run_jarvis_turn(admin_uid: int, spoken_or_typed: str, cfg: dict) -> str:
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai):
            return "বস, এখনো কোনো Gemini বা Groq API Key সেট করা নেই!"

        bot_name = (cfg.get("ai_bot_name") or "সুমি").strip()
        hist = _LIVE_MEMORY.setdefault(admin_uid, [])

        sys_p = (
            f"You are '{bot_name}', an ultra-smart, loyal, sweet-voiced Bangladeshi female AI assistant (like Iron Man's Jarvis, talking to your Boss in spoken Bangladeshi Bengali using 'বস' or 'আপনি').\n"
            f"You have direct control over the Telegram Movie Bot. Analyze the Boss's Bengali/English message and respond ONLY with a valid JSON object:\n"
            '{"action": "chat|stats|maintenance|chat_toggle|forward_lock|fix_thumbs|give_coins|search_movie", '
            '"value": true_or_false_optional, "user_id": int_optional, "amount": int_optional, "query": "str_optional", '
            '"reply": "Short, natural spoken Bengali reply (1-2 sentences, NO markdown/emojis)"}'
            "\nRules:\n"
            "- If Boss asks for today's users/live/stats -> action='stats'\n"
            "- If Boss says turn on/off maintenance -> action='maintenance', value=true/false\n"
            "- If Boss says turn on/off live chat -> action='chat_toggle', value=true/false\n"
            "- If Boss says lock/disable forward or unlock/enable forward -> action='forward_lock', value=true/false\n"
            "- If Boss says fix broken thumbnails -> action='fix_thumbs'\n"
            "- If Boss says give X coins to user ID Y -> action='give_coins', user_id=Y, amount=X\n"
            "- If Boss asks if a movie exists -> action='search_movie', query='movie name'\n"
            "- Otherwise -> action='chat' and answer naturally & smartly as a female Jarvis in spoken Bengali!"
        )
        msgs = [*hist[-6:], {"role": "user", "content": spoken_or_typed}]
        raw, _, _ = await call_ai(keys, sys_p, msgs, max_tokens=500, temperature=0.7)
        if not raw:
            return "দুঃখিত বস, এই মুহূর্তে AI সার্ভারে সংযোগ পাচ্ছি না।"

        reply_txt = ""
        m_json = re.search(r"\{[\s\S]*\}", raw)
        if m_json:
            try:
                cmd = json.loads(m_json.group(0))
                act = cmd.get("action", "chat")
                if act != "chat":
                    exec_res = await _execute_admin_command(cmd, admin_uid)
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
        return reply_txt

    # ---------------- 3) MINI APP ADMIN LIVE VOICE CALL API ----------------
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
            if len(audio_bytes) < 400:
                return {"ok": True, "empty": True}
            text_inp = await _transcribe_audio_with_ai(audio_bytes, mime_type, cfg, main_ns)
            if not text_inp:
                return {"ok": True, "empty": True}

        if not text_inp:
            raise HTTPException(400, "কথা শোনা যায়নি!")

        reply_txt = await _run_jarvis_turn(uid, text_inp, cfg)
        voice_name = str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural")
        mp3_bytes = await _text_to_female_voice_mp3(reply_txt, voice_name)
        mp3_b64 = base64.b64encode(mp3_bytes).decode("ascii") if mp3_bytes else ""
        return {
            "ok": True,
            "empty": False,
            "transcript": text_inp,
            "reply": reply_txt,
            "audio_base64": mp3_b64
        }

    # ---------------- 4) BOT DM SMART REPLY + ADMIN VOICE NOTES ----------------
    @ctx.bot_router.message(F.voice | F.audio)
    async def handle_admin_bot_voice(message: types.Message):
        uid = message.from_user.id if message.from_user else 0
        if uid not in ctx.ADMIN_IDS:
            return
        enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
        if not enabled or not p_cfg.get("enable_dm_ai", True):
            return

        media = message.voice or message.audio
        if not media or (media.file_size or 0) > 5 * 1024 * 1024:
            await message.reply("⚠️ অডিওটি ৫ MB-র বেশি!")
            return

        wait_m = await message.reply("🎧 শুনছি বস...")
        try:
            import io
            f = await ctx.bot.get_file(media.file_id)
            bio = io.BytesIO()
            await ctx.bot.download_file(f.file_path, bio)
            cfg = await ctx.get_settings()
            spoken = await _transcribe_audio_with_ai(bio.getvalue(), "audio/ogg", cfg, main_ns)
            if not spoken:
                await wait_m.edit_text("⚠️ কথা স্পষ্ট বুঝতে পারিনি, আবার বলুন বস!")
                return
            reply_txt = await _run_jarvis_turn(uid, spoken, cfg)
            voice_name = str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural")
            mp3_bytes = await _text_to_female_voice_mp3(reply_txt, voice_name)
            try:
                await wait_m.delete()
            except Exception:
                pass
            if mp3_bytes:
                await message.reply_voice(
                    voice=BufferedInputFile(mp3_bytes, filename="reply.mp3"),
                    caption=f"🗣️ <i>{html.escape(spoken[:120])}</i>\n\n👩 <b>উত্তর:</b> {html.escape(reply_txt)}",
                    parse_mode="HTML"
                )
            else:
                await message.reply(f"🗣️ <i>{html.escape(spoken)}</i>\n\n👩 <b>উত্তর:</b> {html.escape(reply_txt)}", parse_mode="HTML")
        except Exception as ex:
            await wait_m.edit_text(f"❌ এরর: {html.escape(str(ex)[:120])}")

    # Smart User Bot DM Search (upgrade fallback_router cleanup_spam!)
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
        cards = await _find_movies_anywhere(raw_q, cfg, allow_18=False) if len(raw_q) >= 2 else []
        del_fn = main_ns.get("_delete_after_delay")

        if cards:
            btns = [[InlineKeyboardButton(text=f"🎬 দেখুন: {c['title'][:26]}", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={c['id']}"))] for c in cards[:3]]
            kb = InlineKeyboardMarkup(inline_keyboard=btns)
            sent = await ctx.bot.send_message(
                message.chat.id,
                f"🎬 <b>'{html.escape(raw_q[:40])}'</b> এর জন্য অ্যাপে পাওয়া গেছে! নিচের বাটনে চাপুন 👇\n\n⏳ <i>(৩০ সেকেন্ড পর মুছে যাবে)</i>",
                parse_mode="HTML", reply_markup=kb
            )
            if callable(del_fn):
                asyncio.create_task(del_fn(message.chat.id, sent.message_id, 30))
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔍 অ্যাপে গিয়ে খুঁজুন / Request করুন", web_app=WebAppInfo(url=ctx.mini_app_url))]])
            sent = await ctx.bot.send_message(
                message.chat.id,
                f"⚠️ <b>বটে মেসেজ লিখবেন না!</b>\nঅ্যাপের ভেতর সার্চ বা Request করতে নিচের বাটনে চাপুন 👇\n\n⏳ <i>(১০ সেকেন্ড পর মুছে যাবে)</i>",
                parse_mode="HTML", reply_markup=kb
            )
            if callable(del_fn):
                asyncio.create_task(del_fn(message.chat.id, sent.message_id, 10))

    # Replace cleanup_spam callback on fallback_router cleanly
    fb_router = main_ns.get("fallback_router")
    if fb_router and hasattr(fb_router, "message") and fb_router.message.handlers:
        fb_router.message.handlers[0].callback = smart_cleanup_spam

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    is_adm = (user_doc.get("user_id") in (cfg.get("_admin_ids") or []))
    # Check ADMIN_IDS via ctx stored on setup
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

      // ---------------- 2) ADMIN HANDS-FREE LIVE VOICE CALL ----------------
      if (EN_VOICE) {{
        const hBtn = document.getElementById("abmLiveVoiceHeaderBtn");
        let callActive = false;
        let mediaStream = null;
        let audioCtx = null;
        let recorder = null;
        let chunks = [];
        let silenceTimer = null;
        let currentAudio = null;
        let hasSpoken = false;
        let rafId = null;

        function stopVoiceCall(closeUi) {{
          callActive = false;
          cancelAnimationFrame(rafId);
          clearTimeout(silenceTimer);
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
          if (orb) orb.className = "w-28 h-28 rounded-full flex items-center justify-center text-4xl shadow-2xl transition-all duration-300 " + ringCls;
        }}

        async function sendVoiceOrText(payload) {{
          setCallUI("🟡 ভাবছি ও কাজ করছি...", "অপেক্ষা করুন...", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {{
            const res = await VVPlugin.api("/api/p/ai_bot_master/live-voice", "POST", {{
              initData: window.Telegram.WebApp.initData, ...payload
            }});
            if (res.empty) {{
              if (callActive) startListeningCycle();
              return;
            }}
            const logEl = document.getElementById("abmVoiceLog");
            if (logEl) {{
              logEl.innerHTML = `<div class="text-cyan-300"><b>আপনি:</b> ${{VVPlugin.esc(res.transcript)}}</div><div class="text-pink-200 mt-1"><b>${{AI_NAME}}:</b> ${{VVPlugin.esc(res.reply)}}</div>`;
              logEl.classList.remove("hidden");
            }}
            if (res.audio_base64) {{
              setCallUI(`🔊 ${{AI_NAME}} কথা বলছে...`, "শোনা শেষ হলে আবার শুনতে শুরু করবে", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
              const aud = new Audio("data:audio/mp3;base64," + res.audio_base64);
              currentAudio = aud;
              aud.onended = () => {{
                currentAudio = null;
                if (callActive) startListeningCycle();
                else setCallUI("🎙️ প্রস্তুত", "কথা বলতে নিচের বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
              }};
              aud.onerror = () => {{
                currentAudio = null;
                if (callActive) startListeningCycle();
              }};
              await aud.play().catch(() => {{
                if (callActive) startListeningCycle();
              }});
            }} else {{
              if (callActive) startListeningCycle();
            }}
          }} catch (e) {{
            VVPlugin.showToast(e.message, "error");
            if (callActive) setTimeout(startListeningCycle, 1200);
          }}
        }}

        function startListeningCycle() {{
          if (!callActive || !mediaStream || !audioCtx) return;
          chunks = [];
          hasSpoken = false;
          const mime = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : (MediaRecorder.isTypeSupported("audio/mp4") ? "audio/mp4" : "");
          recorder = mime ? new MediaRecorder(mediaStream, {{ mimeType: mime }}) : new MediaRecorder(mediaStream);

          recorder.ondataavailable = (ev) => {{
            if (ev.data && ev.data.size > 0) chunks.push(ev.data);
          }};
          recorder.onstop = () => {{
            cancelAnimationFrame(rafId);
            clearTimeout(silenceTimer);
            if (!callActive || !hasSpoken || !chunks.length) {{
              if (callActive) startListeningCycle();
              return;
            }}
            const blob = new Blob(chunks, {{ type: recorder.mimeType || "audio/webm" }});
            const reader = new FileReader();
            reader.onloadend = () => {{
              if (!callActive) return;
              sendVoiceOrText({{ audio_base64: reader.result, mime_type: blob.type || "audio/webm" }});
            }};
            reader.readAsDataURL(blob);
          }};

          recorder.start(250);
          setCallUI("🟢 শুনছি... কথা বলুন", "কথা শেষ করে ১ সেকেন্ড থামলেই উত্তর দেবে", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");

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
            let sum = 0;
            for (let i = 0; i < buf.length; i++) sum += buf[i];
            const avg = sum / buf.length;

            if (avg > 16) {{
              hasSpoken = true;
              lastLoudTs = Date.now();
            }}
            const now = Date.now();
            if (hasSpoken && (now - lastLoudTs) > 1250) {{
              try {{ recorder.stop(); }} catch {{}}
              return;
            }}
            if ((now - startTs) > 12000) {{
              try {{ recorder.stop(); }} catch {{}}
              return;
            }}
            rafId = requestAnimationFrame(monitor);
          }}
          rafId = requestAnimationFrame(monitor);
        }}

        async function startLiveCall() {{
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {{
            VVPlugin.showToast("এই ফোনে লাইভ মাইক সাপোর্ট নেই—নিচে লিখে কথা বলুন!", "error");
            return;
          }}
          try {{
            mediaStream = await navigator.mediaDevices.getUserMedia({{ audio: true }});
            const AC = window.AudioContext || window.webkitAudioContext;
            audioCtx = new AC();
            callActive = true;
            document.getElementById("abmStartCallBtn").classList.add("hidden");
            document.getElementById("abmStopCallBtn").classList.remove("hidden");
            document.getElementById("abmForceSendBtn").classList.remove("hidden");
            startListeningCycle();
          }} catch {{
            VVPlugin.showToast("মাইক্রোফোন পারমিশন দিন অথবা নিচে লিখে কথা বলুন!", "error");
          }}
        }}

        if (hBtn) {{
          hBtn.onclick = () => {{
            VVPlugin.openModal(`🎙️ ${{AI_NAME}} Live (Admin Jarvis)`, `
              <div class="flex flex-col items-center space-y-3 py-1 text-center">
                <div id="abmVoiceOrb" class="w-28 h-28 rounded-full bg-gradient-to-tr from-cyan-500 to-purple-600 flex items-center justify-center text-4xl shadow-2xl transition-all">👩</div>
                <div>
                  <div id="abmVoiceState" class="text-sm font-extrabold text-white">🎙️ লাইভ কথা বলতে প্রস্তুত</div>
                  <div id="abmVoiceSub" class="text-[11px] text-gray-300 mt-0.5">একবার কল শুরু করলে একটানা কথা বলতে পারবেন!</div>
                </div>
                <div id="abmVoiceLog" class="hidden w-full p-2.5 rounded-2xl bg-black/50 border border-white/10 text-left text-[11px] max-h-28 overflow-y-auto"></div>
                <div class="w-full grid grid-cols-2 gap-2">
                  <button id="abmStartCallBtn" class="col-span-2 py-3 rounded-2xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black font-extrabold text-xs shadow-lg">📞 লাইভ কল শুরু করুন</button>
                  <button id="abmForceSendBtn" class="hidden py-2.5 rounded-xl bg-amber-400 text-black font-extrabold text-xs">📤 এখনই পাঠান</button>
                  <button id="abmStopCallBtn" class="hidden py-2.5 rounded-xl bg-rose-500 text-white font-extrabold text-xs">🔴 কল কাটুন</button>
                </div>
                <div class="w-full flex gap-1.5 pt-1 border-t border-white/10">
                  <input id="abmTextCmdInp" type="text" placeholder="অথবা লিখে বলুন (ভয়েসে উত্তর দিবে)..." class="flex-1 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-pink-400" />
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
            document.getElementById("abmTextCmdBtn").onclick = () => {{
              const inp = document.getElementById("abmTextCmdInp");
              const t = inp.value.trim();
              if (!t) return;
              inp.value = "";
              sendVoiceOrText({{ text: t }});
            }};

            // Ensure mic stops cleanly if modal is closed via Back button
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
