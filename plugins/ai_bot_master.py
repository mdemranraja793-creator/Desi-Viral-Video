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
    "version": "3.0",
    "description": "বট DM-এ সরাসরি ক্লিকেবল লিংক, চ্যাটে পোস্টার লিংক কার্ড + আনরিড অ্যালার্ট, Admin Live Voice এবং ১২টি সুপার-অ্যাডমিন AI ক্ষমতা।",
    "default_enabled": True,
    "ui_slot": "header",
    "config_schema": [
        {"key": "enable_live_voice", "label": "🎙️ Admin Live Voice Call চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "enable_chat_cards", "label": "💬 চ্যাটে ক্লিকেবল মুভি কার্ড ও লিংক দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_dm_ai", "label": "🤖 বট DM-এ ইউজার মুভি লিংক ও Admin কমান্ড চালু?", "type": "boolean", "default": True},
        {"key": "daily_morning_report", "label": "☀️ প্রতিদিন সকাল ৯:৩০-এ Admin-কে AI রিপোর্ট পাঠাবে?", "type": "boolean", "default": False},
        {"key": "voice_name", "label": "মেয়ে কণ্ঠ (bn-BD-NabanitaNeural বা bn-IN-TanishaaNeural)", "type": "text", "default": "bn-BD-NabanitaNeural"}
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_CHAT_CARDS_MAP = {}
_LIVE_MEMORY = {}
_PENDING_CONFIRMS = {}

STOP_WORDS = {
    "movie", "movies", "film", "full", "hd", "hindi", "bangla", "bengali", "dubbed", "english",
    "download", "video", "series", "web", "season", "episode", "please", "plz", "vai", "bhai",
    "bro", "sir", "ache", "ase", "naki", "dao", "den", "chai", "kothay", "dekhbo", "lagbe", "pabo",
    "link", "ta", "ti", "ekta", "kono", "ki", "kore", "hobe", "din", "amar", "amake",
    "মুভি", "মুভিটা", "ভিডিও", "ভিডিওটা", "সিরিজ", "সিরিজটা", "আছে", "নাকি", "দাও", "দেন", "চাই",
    "ভাই", "কোথায়", "দেখব", "দেখবো", "প্লিজ", "একটা", "ভালো", "নতুন", "ফুল", "লিংক", "লাগবে",
    "পাবো", "হবে", "দিন", "আমার", "আমাকে", "কোনো", "কি"
}

def _clean_search_words(text: str) -> list:
    s = re.sub(r"[?!.,।@#$%^&*()_\-+=\[\]{}:;\"'<>~`/\\|]+", " ", (text or "").lower())
    words = [w for w in s.split() if len(w) >= 2 and w not in STOP_WORDS]
    if not words:
        words = [w for w in s.split() if len(w) >= 2]
    return words[:5]

def _is_whisper_hallucination(txt: str) -> bool:
    if not txt or len(txt.strip()) < 2:
        return True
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
        parts, words, cur = [], clean.split(), ""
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
                                    {"text": "The speaker is speaking Bangladeshi Bengali (with occasional English movie/tech words). Transcribe ONLY the exact spoken words accurately in Bengali/English script. If silent or unclear, return EMPTY."},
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

    groq_keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip() and k != "__gemini_fallback__"]
    if groq_keys:
        ext = "ogg" if "ogg" in mime_type else ("mp4" if "mp4" in mime_type else "webm")
        bn_prompt = "বাংলাদেশে কথা হচ্ছে। মুভি, ভিডিও, আজকে, কতজন, ইউজার, লাইভ, ফরওয়ার্ড, লক, আনলক, থাম্বনেইল, রিকোয়েস্ট, রিপোস্ট, পাবলিশ, ডিলিট, কয়েন, ভিআইপি, মেইনটেন্যান্স, ব্রডকাস্ট, ডাটাবেস, অডিট, স্ক্যাম, রিপোর্ট, সুমি।"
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
    analytics_col = db["ad_analytics"]
    silent_search_col = db["silent_searches"]

    def _get_bot_uname() -> str:
        return (main_ns.get("BOT_USERNAME") or ctx.bot_username or "").strip()

    def _serialize_card(d: dict) -> dict:
        vid_id = str(d["_id"])
        bot_u = _get_bot_uname()
        return {
            "kind": "movie",
            "id": vid_id,
            "serial": d.get("serial_num", 0),
            "title": d.get("title", ""),
            "thumbnail": d.get("thumbnail", ""),
            "parts_count": len(d.get("parts") or []),
            "tg_url": f"https://t.me/{bot_u}?start=vid_{vid_id}" if bot_u else ""
        }

    # ---------------- SMART MOVIE FINDER (BENGALI + SERIAL + FUZZY + AI) ----------------
    async def _find_movies_anywhere(query: str, cfg: dict, allow_18: bool = False, limit: int = 3) -> list:
        q = (query or "").strip()
        if len(q) < 2:
            return []
        base_f = {"is_published": {"$ne": False}}
        if not allow_18:
            base_f["is_18"] = {"$ne": True}

        # 1) Direct serial match (#193)
        m_ser = re.search(r"#(\d{1,5})\b", q)
        if m_ser:
            doc = await ctx.videos_col.find_one({**base_f, "serial_num": int(m_ser.group(1))})
            if doc:
                return [_serialize_card(doc)]
        if q.isdigit():
            doc = await ctx.videos_col.find_one({**base_f, "serial_num": int(q)})
            if doc:
                return [_serialize_card(doc)]

        words = _clean_search_words(q)
        docs = []
        if words:
            # 2) Strict AND match on up to 3 keywords
            and_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:3]]
            docs = await ctx.videos_col.find({**base_f, "$and": and_c}).sort("created_at", -1).limit(limit).to_list(limit)

            # 3) Scored OR match if strict AND missed because of extra words
            if not docs and len(words) >= 2:
                or_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:4]]
                cands = await ctx.videos_col.find({**base_f, "$or": or_c}).sort("created_at", -1).limit(20).to_list(20)
                scored = []
                for c in cands:
                    low_t = (c.get("title") or "").lower()
                    hits = sum(1 for w in words if w in low_t)
                    if hits > 0:
                        scored.append((hits, c.get("views", 0), c))
                scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
                docs = [x[2] for x in scored[:limit]]

        # 4) AI Smart Search fallback (handles Bengali -> English like "তুফান" -> "Toofan")
        if not docs and cfg.get("groq_api_keys"):
            ai_search = main_ns.get("ai_smart_movie_search")
            if callable(ai_search):
                try:
                    docs = (await ai_search(q, allow_18=allow_18, cfg=cfg))[:limit]
                except Exception:
                    pass

        return [_serialize_card(d) for d in docs]

    # ---------------- 1) PERSISTENT CHAT CARDS + SUPER CHAT AI ----------------
    async def smart_get_cached_chat_messages():
        chat_cache = main_ns.get("CHAT_CACHE")
        if isinstance(chat_cache, dict) and chat_cache.get("data") is not None and time.time() < chat_cache.get("expires", 0):
            return chat_cache["data"]

        docs = await ctx.chat_col.find().sort("created_at", -1).limit(50).to_list(50)
        docs.reverse()
        msgs = []
        for d in docs:
            cards = d.get("cards") or _CHAT_CARDS_MAP.get(d.get("text", "")) or []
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
        if isinstance(chat_cache, dict):
            chat_cache["data"] = msgs
            chat_cache["expires"] = time.time() + 4
        return msgs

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
                movie_hints = ("movie", "series", "part", "season", "episode", "link", "chai", "ase", "ache", "dekh", "lagbe", "মুভি", "সিরিজ", "আছে", "দাও", "চাই", "লিংক", "পার্ট", "এপিসোড", "খুঁজ", "লাগবে")
                looks_like_movie_q = any(h in low_t for h in movie_hints) or len(_clean_search_words(user_text)) >= 1
                if looks_like_movie_q and len(user_text.strip()) >= 3:
                    found_cards = await _find_movies_anywhere(user_text, cfg, allow_18=False, limit=2)

                catalog = await main_ns["get_catalog_for_ai"](include_18=False)
                catalog_lines = ", ".join(f"#{c['serial']} {c['title']}" for c in catalog[:35])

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
                    f"You are '{bot_name}', a warm, charming Bangladeshi girl inside a Telegram movie app group chat. Style: {bot_style}.\n"
                    f"App info: VIP={cfg.get('vip_coin_price', 50)} coins, Unlock All={cfg.get('unlock_all_coin_price', 30)} coins. No sound -> download & play in VLC or MX Player.\n"
                    f"Matched movies for this query: [{found_info}]. Other movies in app: [{catalog_lines}].\n"
                    f"STRICT RULES:\n"
                    f"1) Talk casually using 'তুমি' in spoken Bangladeshi Bengali (1-2 short sentences, max 35 words).\n"
                    f"2) Begin immediately with @{user_name}.\n"
                    f"3) If Matched != None (OR you see the exact movie in Other movies, write its #serial like #192): tell them it's already uploaded and to tap the clickable link/card right below your message!\n"
                    f"4) If user explicitly asked for a movie/series and it's NOT in Matched or Other movies: tell them it's not uploaded yet and to tap the Request button below!"
                )
                ai_reply, _, _ = await main_ns["call_groq_chat"](keys, sys_prompt, history_msgs, max_tokens=350, temperature=0.85)
                if not ai_reply:
                    return

                ai_reply = re.sub(r"^\[.*?\]:\s*", "", ai_reply).strip()
                if not ai_reply.startswith(f"@{user_name}"):
                    ai_reply = f"@{user_name} {ai_reply}".strip()
                ai_reply = ai_reply[:360]

                # Auto-attach card if AI mentioned any #serial in its reply!
                if not found_cards:
                    mentioned_serials = [int(s) for s in re.findall(r"#(\d{1,5})\b", ai_reply)][:2]
                    if mentioned_serials:
                        s_docs = await ctx.videos_col.find({
                            "serial_num": {"$in": mentioned_serials},
                            "is_published": {"$ne": False},
                            "is_18": {"$ne": True}
                        }).to_list(2)
                        found_cards = [_serialize_card(sd) for sd in s_docs]

                cards_payload = []
                if found_cards:
                    cards_payload = found_cards[:2]
                elif any(h in low_t for h in ("মুভি", "সিরিজ", "movie", "series", "চাই", "দাও", "আছে", "নাকি", "link", "chai", "লাগবে")):
                    req_q = " ".join(_clean_search_words(user_text)) or user_text[:40]
                    cards_payload = [{"kind": "request", "query": req_q}]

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

    # ---------------- 2) SUPER-ADMIN HELPER ANALYZERS (12 CAPABILITIES) ----------------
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

    async def _build_morning_business_report() -> str:
        now = datetime.now(timezone.utc)
        now_bd = datetime.now(BD_TZ)
        today_bd = now_bd.strftime("%Y-%m-%d")
        tot_u = await ctx.users_col.count_documents({})
        act_24 = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
        live_u = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})

        recent_ads = await analytics_col.find().sort("date", -1).limit(3).to_list(3)
        today_doc = next((d for d in recent_ads if d.get("date") == today_bd), {})
        hr_totals, hr_cpm = {}, {}
        for d in recent_ads:
            for h, c in (d.get("hours") or {}).items():
                hr_totals[h] = hr_totals.get(h, 0) + c
            for h, c in (d.get("high_cpm_hours") or {}).items():
                hr_cpm[h] = hr_cpm.get(h, 0) + c

        best_h = max(hr_totals.items(), key=lambda x: x[1])[0] if hr_totals else "21"
        best_cpm_h = max(hr_cpm.items(), key=lambda x: x[1])[0] if hr_cpm else best_h
        lbl = main_ns["hour_ampm_label"]
        top_sil = await silent_search_col.find().sort("count", -1).limit(3).to_list(3)
        sil_txt = ", ".join(f"'{s['query']}' ({s.get('count', 1)} বার)" for s in top_sil) if top_sil else "নেই"
        w_pend = await withdraw_col.count_documents({"status": "pending"})

        return (
            f"বস, বিজনেস রিপোর্ট: এখন {live_u} জন লাইভ, ২৪ ঘণ্টায় {act_24} জন অ্যাক্টিভ (মোট {tot_u})। "
            f"আজ আনলক: Monetag {today_doc.get('monetag', 0)}, Direct {today_doc.get('direct', 0)}, Coin {today_doc.get('coin', 0)}। "
            f"গত ৩ দিনে সেরা পিক সময় ছিল {lbl(int(best_h))} এবং High-CPM সময় {lbl(int(best_cpm_h))}। "
            f"সার্চ করে না পাওয়া টপ মুভি: {sil_txt}। পেন্ডিং Withdraw {w_pend}টি।"
        )

    async def _run_library_audit() -> str:
        docs = await ctx.videos_col.find({}, {"serial_num": 1, "title": 1, "content_type": 1, "parts": 1, "thumbnail": 1}).limit(500).to_list(500)
        norm_map = {}
        missing_eps = []
        empty_parts = []
        broken_thumbs = 0
        for d in docs:
            sn = d.get("serial_num", 0)
            parts = d.get("parts") or []
            if not parts:
                empty_parts.append(f"#{sn}")
            if not d.get("thumbnail"):
                broken_thumbs += 1
            key = re.sub(r"[^a-z0-9]+", "", (d.get("title") or "").lower())
            if len(key) >= 4:
                norm_map.setdefault(key, []).append(f"#{sn}")
            if d.get("content_type") == "series" and len(parts) >= 2:
                by_s = {}
                for p in parts:
                    if p.get("is_season_complete"):
                        continue
                    s = int(p.get("season") or 1)
                    ep = int(p.get("ep_num") or p.get("part_num") or 0)
                    if ep > 0:
                        by_s.setdefault(s, set()).add(ep)
                for s, eps in by_s.items():
                    if len(eps) >= 2:
                        miss = [str(x) for x in range(1, max(eps)) if x not in eps]
                        if miss:
                            missing_eps.append(f"#{sn} S{s:02d} (Ep {','.join(miss[:3])})")

        dups = [" & ".join(v) for v in norm_map.values() if len(v) > 1][:4]
        return (
            f"বস, {len(docs)}টি ভিডিও অডিট করে পেলাম: ডুপ্লিকেট সম্ভাব্য {', '.join(dups) or 'নেই'} | "
            f"মিসিং এপিসোড {', '.join(missing_eps[:4]) or 'নেই'} | "
            f"ফাইল ছাড়া ফাঁকা পোস্ট {', '.join(empty_parts[:4]) or 'নেই'} | নষ্ট থাম্বনেইল {broken_thumbs}টি।"
        )

    async def _run_health_watchdog() -> str:
        cfg = await ctx.get_settings()
        broken_t = await ctx.videos_col.count_documents({
            "$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}],
            "thumb_file_id": {"$exists": True, "$ne": ""}
        })
        ai_err = (main_ns.get("AI_STATE") or {}).get("last_error", "")
        bad_chs = []
        try:
            me = await ctx.bot.get_me()
            for raw_ch in (cfg.get("force_channels") or []):
                cid = raw_ch["id"] if isinstance(raw_ch, dict) else str(raw_ch).strip()
                if not cid:
                    continue
                target = int(cid) if (cid.startswith("-100") or cid.lstrip("-").isdigit()) else cid
                try:
                    m = await ctx.bot.get_chat_member(target, me.id)
                    if m.status not in ("administrator", "creator"):
                        bad_chs.append(cid)
                except Exception:
                    bad_chs.append(cid)
        except Exception:
            pass
        return (
            f"বস, সিস্টেম হেলথ রিপোর্ট: নষ্ট থাম্বনেইল {broken_t}টি, "
            f"সমস্যাযুক্ত Force-Join চ্যানেল: {', '.join(bad_chs) or 'সব ঠিক আছে'}, "
            f"সর্বশেষ AI এরর: {ai_err[:60] or 'কোনো এরর নেই'}।"
        )

    async def _run_abuse_radar(check_uid: int = 0) -> str:
        if check_uid:
            u = await ctx.users_col.find_one({"user_id": check_uid})
            if not u:
                return f"বস, {check_uid} আইডি পাওয়া যায়নি।"
            refs = await ctx.users_col.find({"referred_by": check_uid}).to_list(100)
            blocked_r = sum(1 for r in refs if r.get("is_blocked"))
            same_ip_r = sum(1 for r in refs if u.get("last_ip") and r.get("last_ip") == u.get("last_ip"))
            risk = "হাই রিস্ক (সন্দেহজনক)" if (blocked_r > len(refs) * 0.5 and len(refs) >= 3) or same_ip_r >= 2 else "নিরাপদ (আসল)"
            return f"বস, {u.get('name')} ({check_uid})-এর মোট {len(refs)}টি রেফারের মধ্যে {blocked_r}টি বট ব্লক করেছে এবং {same_ip_r}টি একই IP থেকে। স্ট্যাটাস: {risk}।"

        pipe = [
            {"$match": {"last_ip": {"$exists": True, "$ne": ""}}},
            {"$group": {"_id": "$last_ip", "cnt": {"$sum": 1}, "uids": {"$push": "$user_id"}}},
            {"$match": {"cnt": {"$gte": 3}}},
            {"$sort": {"cnt": -1}},
            {"$limit": 3}
        ]
        groups = await ctx.users_col.aggregate(pipe).to_list(3)
        if not groups:
            return "বস, একই IP থেকে সন্দেহজনক মাল্টিপল অ্যাকাউন্ট পাওয়া যায়নি—সব নিরাপদ আছে!"
        txt = ", ".join(f"IP {g['_id']} ({g['cnt']} অ্যাকাউন্ট: {g['uids'][:3]})" for g in groups)
        return f"🚨 বস, একই IP থেকে মাল্টিপল অ্যাকাউন্ট পাওয়া গেছে: {txt}।"

    # ---------------- CONFIRMABLE ACTIONS ----------------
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
        elif act == "targeted_nudge":
            uids = payload.get("uids") or []
            text = payload.get("text", "")
            async def _send_nudge():
                for u_id in uids:
                    try:
                        kb = InlineKeyboardMarkup(inline_keyboard=[[
                            InlineKeyboardButton(text="🔥 অ্যাপে যান", web_app=WebAppInfo(url=ctx.mini_app_url))
                        ]]) if ctx.mini_app_url else None
                        await ctx.bot.send_message(int(u_id), text, parse_mode="HTML", reply_markup=kb)
                        await asyncio.sleep(0.06)
                    except Exception:
                        pass
            asyncio.create_task(_send_nudge())
            return f"🎯 {len(uids)} জন টার্গেটেড ইউজারের কাছে মেসেজ পাঠানো শুরু করেছি বস!"
        elif act == "auto_schedule":
            items = payload.get("items") or []
            for it in items:
                if ObjectId.is_valid(it["id"]):
                    pub_dt = datetime.fromisoformat(it["pub_iso"])
                    await ctx.videos_col.update_one({"_id": ObjectId(it["id"])}, {"$set": {"is_published": False, "publish_at": pub_dt}})
            ctx.clear_feed_cache()
            return f"📅 {len(items)}টি ভিডিও পিক সময়ে অটো-শিডিউল করে দিয়েছি বস!"
        elif act == "bulk_organize":
            updates = payload.get("updates") or []
            for u in updates:
                if ObjectId.is_valid(u["id"]):
                    await ctx.videos_col.update_one({"_id": ObjectId(u["id"])}, {"$set": u["set"]})
            ctx.clear_feed_cache()
            return f"🏷️ {len(updates)}টি ভিডিওর টাইটেল ও ক্যাটাগরি সাজিয়ে দিয়েছি বস!"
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

    async def _execute_admin_command(cmd: dict, admin_uid: int, cfg: dict) -> tuple:
        act = str(cmd.get("action") or "chat")
        sc = main_ns.get("SETTINGS_CACHE")
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")

        if act == "stats":
            now = datetime.now(timezone.utc)
            tot_u = await ctx.users_col.count_documents({})
            live_u = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(minutes=5)}})
            act_24 = await ctx.users_col.count_documents({"last_active": {"$gte": now - timedelta(hours=24)}})
            tot_v = await ctx.videos_col.count_documents({"is_published": {"$ne": False}})
            sched_v = await ctx.videos_col.count_documents({"is_published": False})
            reqs = await requests_col.count_documents({})
            w_pend = await withdraw_col.count_documents({"status": "pending"})
            return (f"বস, এখন {live_u} জন লাইভ, ২৪ ঘণ্টায় {act_24} জন অ্যাক্টিভ (মোট {tot_u} ইউজার)। ভিডিও {tot_v}টি (শিডিউল {sched_v}টি), রিকোয়েস্ট {reqs}টি, পেন্ডিং Withdraw {w_pend}টি।", None)

        if act == "business_advisor":
            return await _build_morning_business_report(), None

        if act == "silent_searches":
            docs = await silent_search_col.find().sort("count", -1).limit(8).to_list(8)
            if not docs:
                return "বস, এখনো কোনো ব্যর্থ সার্চ জমা হয়নি।", None
            parts = []
            for d in docs:
                q_s = d["query"]
                in_db = await index_col.find_one({"search_text": {"$regex": re.escape(q_s[:25]), "$options": "i"}})
                parts.append(f"'{q_s}' ({d.get('count', 1)} বার{' — 📦 DB-তে আছে!' if in_db else ''})")
            return "বস, ইউজাররা সার্চ করে পায়নি এমন টপ মুভি: " + " | ".join(parts), None

        if act == "request_clusters":
            reqs = await requests_col.find().sort("created_at", -1).limit(40).to_list(40)
            if not reqs:
                return "বস, কোনো পেন্ডিং রিকোয়েস্ট নেই।", None
            clusters = {}
            for r in reqs:
                k = " ".join(_clean_search_words(r.get("title", ""))) or (r.get("title", "").lower()[:20])
                clusters.setdefault(k, []).append(r.get("title", ""))
            sorted_c = sorted(clusters.values(), key=len, reverse=True)[:5]
            summary = " | ".join(f"{arr[0]} ({len(arr)} বার)" for arr in sorted_c)
            return f"বস, সবচেয়ে বেশি চাহিদার রিকোয়েস্টগুলো: {summary}।", None

        if act == "library_audit":
            return await _run_library_audit(), None

        if act == "health_watchdog":
            return await _run_health_watchdog(), None

        if act == "abuse_radar":
            return await _run_abuse_radar(int(cmd.get("user_id") or 0)), None

        if act == "chat_xray":
            c_docs = await ctx.chat_col.find({"user_id": {"$gt": 0}}).sort("created_at", -1).limit(60).to_list(60)
            if not c_docs:
                return "বস, চ্যাটে বিশ্লেষণ করার মতো সাম্প্রতিক ইউজার মেসেজ নেই।", None
            sample = "\n".join(f"[{d.get('user_id')}] {d.get('name')}: {d.get('text')}" for d in c_docs[:40])
            if keys and callable(call_ai):
                ans, _, _ = await call_ai(
                    keys,
                    "Summarize these Telegram chat messages for the Admin in 2 short Bengali sentences: main complaints/requests, overall mood, and any spammer IDs if seen.",
                    [{"role": "user", "content": sample}],
                    max_tokens=300, temperature=0.4
                )
                if ans:
                    return f"বস, চ্যাট X-Ray রিপোর্ট: {ans.strip()}", None
            return f"বস, সাম্প্রতিক {len(c_docs)}টি ইউজার মেসেজ পাওয়া গেছে।", None

        if act == "vip_sniper":
            vip_p = int(cfg.get("vip_coin_price") or 50)
            near_vip = await ctx.users_col.find({"coins": {"$gte": max(10, vip_p - 10), "$lt": vip_p}, "is_blocked": {"$ne": True}}, {"user_id": 1}).limit(150).to_list(150)
            cutoff = datetime.now(timezone.utc) - timedelta(days=3)
            churn = await ctx.users_col.find({"last_active": {"$lte": cutoff}, "total_refs": {"$gte": 1}, "is_blocked": {"$ne": True}}, {"user_id": 1}).limit(150).to_list(150)
            uids = list({u["user_id"] for u in near_vip + churn})
            if not uids:
                return "বস, এই মুহূর্তে VIP-র কাছাকাছি বা অফলাইন টপ ইউজার কম আছে।", None
            msg = f"👑 আপনার অ্যাকাউন্টে প্রায় VIP-র সমান কয়েন জমে আছে! অ্যাপে ঢুকে ২-১টি কাজ করলেই ফ্রি VIP আনলক করতে পারবেন!"
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "targeted_nudge", "uids": uids, "text": msg}
            return f"বস, {len(near_vip)} জন VIP-র কাছাকাছি ({vip_p-10}+ কয়েন) ও {len(churn)} জন অফলাইন অ্যাক্টিভ ইউজার পেয়েছি। মোট {len(uids)} জনকে টার্গেটেড মেসেজ পাঠাবো?", (cid, f"🎯 হ্যাঁ, {len(uids)} জনকে পাঠান")

        if act == "ai_broadcast_draft":
            top_v = await ctx.videos_col.find({"is_published": {"$ne": False}, "is_18": {"$ne": True}}).sort("views", -1).limit(5).to_list(5)
            titles = ", ".join(f"#{v.get('serial_num', 0)} {v['title']}" for v in top_v)
            draft = f"🔥 আজকের হট কালেকশন: {titles[:100]}! এখনি অ্যাপ ওপেন করে দেখে নিন!"
            if keys and callable(call_ai):
                ans, _, _ = await call_ai(
                    keys,
                    "Write a short, exciting 2-line Bengali Telegram broadcast promoting these trending movies in our Mini App. Use 2-3 emojis.",
                    [{"role": "user", "content": titles or "New HD Movies"}],
                    max_tokens=220, temperature=0.8
                )
                if ans:
                    draft = ans.strip()[:350]
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": draft}
            return f"বস, ব্রডকাস্টের ড্রাফট রেডি করেছি:\n\"{draft}\"\nপাঠিয়ে দেবো?", (cid, "🚀 হ্যাঁ, ব্রডকাস্ট পাঠান")

        if act == "auto_schedule":
            drafts = await ctx.videos_col.find({"is_published": False, "$or": [{"publish_at": {"$exists": False}}, {"publish_at": None}]}).sort("created_at", 1).limit(10).to_list(10)
            if not drafts:
                return "বস, শিডিউল করার মতো কোনো আনপাবলিশড/ড্রাফট ভিডিও নেই।", None
            now_bd = datetime.now(BD_TZ)
            items = []
            for idx, d in enumerate(drafts):
                slot_dt = (now_bd + timedelta(days=idx + 1)).replace(hour=21, minute=0, second=0, microsecond=0)
                items.append({"id": str(d["_id"]), "title": d["title"], "pub_iso": slot_dt.astimezone(timezone.utc).isoformat(), "lbl": slot_dt.strftime("%d %b 9:00 PM")})
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "auto_schedule", "items": items}
            preview = ", ".join(f"#{i+1} ({it['lbl']})" for i, it in enumerate(items[:4]))
            return f"বস, {len(items)}টি ড্রাফট ভিডিও আগামী দিনগুলোর পিক টাইমে (রাত ৯টা) শিডিউল করতে প্রস্তুত ({preview})। কনফার্ম করবেন?", (cid, f"📅 হ্যাঁ, {len(items)}টি শিডিউল করুন")

        if act == "bulk_organize":
            messy = await ctx.videos_col.find({"$or": [{"category": ""}, {"category": {"$exists": False}}]}).sort("created_at", -1).limit(15).to_list(15)
            if not messy:
                return "বস, সব ভিডিওতেই ইতিমধ্যেই ক্যাটাগরি সেট করা আছে!", None
            cats = main_ns["get_cfg_categories"](cfg)
            cat_map = {c["id"]: c["name"] for c in cats}
            if not keys or not callable(call_ai):
                return "বস, অটো-অর্গানাইজ করতে AI Key প্রয়োজন।", None
            raw_list = "\n".join(f"{str(m['_id'])} | {m['title']}" for m in messy)
            sys_o = (
                f"Categorize these movies into one of [{', '.join(cat_map.keys())}] and clean any messy lowercase titles. "
                'Return ONLY JSON array: [{"id": "...", "cat": "cat_id", "title": "Clean Title"}].'
            )
            ans, _, _ = await call_ai(keys, sys_o, [{"role": "user", "content": raw_list}], max_tokens=700, temperature=0.2)
            m_arr = re.search(r"\[[\s\S]*\]", ans or "")
            updates = []
            if m_arr:
                try:
                    for item in json.loads(m_arr.group(0)):
                        cid_v = item.get("cat")
                        if cid_v in cat_map and item.get("id"):
                            upd_set = {"category": cid_v, "category_name": cat_map[cid_v]}
                            if item.get("title"):
                                upd_set["title"] = str(item["title"])[:100]
                            updates.append({"id": item["id"], "set": upd_set})
                except Exception:
                    pass
            if not updates:
                return "বস, ক্যাটাগরি সাজানোর মতো স্পষ্ট ম্যাচ পাইনি।", None
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "bulk_organize", "updates": updates}
            return f"বস, {len(updates)}টি ক্যাটাগরি-ছাড়া ভিডিওর ক্যাটাগরি ও টাইটেল AI দিয়ে সাজিয়ে ফেলেছি। সেভ করব?", (cid, f"🏷️ হ্যাঁ, {len(updates)}টি সেভ করুন")

        if act == "list_videos":
            vids = await _find_videos_in_app(limit=6)
            if not vids:
                return "বস, এখনো কোনো ভিডিও আপলোড করা হয়নি।", None
            return "বস, শেষ ৬টি ভিডিও: " + " | ".join(f"#{v.get('serial_num', 0)} {v['title'][:30]} (👁 {v.get('views', 0)})" for v in vids), None

        if act == "search_movie":
            q = str(cmd.get("query") or "").strip()
            serial = int(cmd.get("serial") or 0)
            vids = await _find_videos_in_app(q, serial, include_drafts=True, limit=4)
            if vids:
                return "বস, আপনার অ্যাপে পাওয়া গেছে: " + ", ".join(f"#{v.get('serial_num', 0)} {v['title']} ({'Live' if v.get('is_published', True) else 'Draft'})" for v in vids), None
            return f"বস, '{q or serial}' নামে অ্যাপে এখনো কিছু নেই।", None

        if act == "search_db_upload":
            q = str(cmd.get("query") or "").strip()
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            if "smart_db_matcher" not in loaded:
                return "বস, Smart DB Matcher প্লাগইনটি চালু নেই।", None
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
                return f"বস, ডাটাবেস চ্যানেলে '{q}' নামে কোনো ফাইল পাওয়া যায়নি।", None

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
            await ctx.set_data("smart_db_matcher", f"match_{fake_req_id}", {
                "req_id": fake_req_id, "req_user_id": 0, "req_user_name": "Boss (AI Search)",
                "req_title": q, "req_lang": dbm_mod._detect_requested_language(q),
                "files": files_data, "selected": list(range(len(files_data))), "status": "pending"
            })
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=f"🔍 ফাইল যাচাই ও আপলোড ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")
            ]])
            langs = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
            await ctx.bot.send_message(
                admin_uid,
                f"🤖 <b>Jarvis DB সার্চ:</b> 🎬 <b>{html.escape(q)}</b>\n📦 পাওয়া গেছে: <b>{len(files_data)}টি Video</b> ({html.escape(langs or '❓')})\nনিচে চাপ দিয়ে আপলোড শুরু করুন 👇",
                parse_mode="HTML", reply_markup=kb
            )
            return f"বস, ডাটাবেস চ্যানেলে '{q}' এর {len(files_data)}টি ফাইল পেয়েছি এবং আপনার বট ইনবক্সে আপলোড প্রসেসিং কার্ড পাঠিয়ে দিয়েছি!", None

        if act == "repost_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            if not vids:
                return "বস, ওই ভিডিওটি খুঁজে পাইনি।", None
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
            return f"জি বস, #{v.get('serial_num', 0)} '{v['title']}' পাবলিশ করে দিয়েছি!", None

        if act == "rename_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            new_t = str(cmd.get("new_title") or "").strip()[:120]
            if not vids or len(new_t) < 2:
                return "বস, কোন ভিডিওর কী নতুন নাম দেব তা স্পষ্ট বলুন।", None
            await ctx.videos_col.update_one({"_id": vids[0]["_id"]}, {"$set": {"title": new_t}})
            ctx.clear_feed_cache()
            return f"জি বস, #{vids[0].get('serial_num', 0)} ভিডিওর নতুন নাম '{new_t}' সেট করেছি!", None

        if act == "delete_video":
            vids = await _find_videos_in_app(str(cmd.get("query") or ""), int(cmd.get("serial") or 0), include_drafts=True, limit=1)
            if not vids:
                return "বস, ভিডিওটি খুঁজে পাইনি।", None
            v = vids[0]
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "delete_video", "vid_id": str(v["_id"]), "title": v["title"]}
            return f"বস, #{v.get('serial_num', 0)} '{v['title']}' ডিলিট করতে কনফার্ম করুন।", (cid, f"🗑️ হ্যাঁ, #{v.get('serial_num', 0)} ডিলিট করুন")

        if act == "forward_lock":
            val = bool(cmd.get("value", True))
            serial = int(cmd.get("serial") or 0)
            if serial > 0:
                await ctx.videos_col.update_one({"serial_num": serial}, {"$set": {"protect_content": val}})
                return f"জি বস, #{serial} ভিডিওতে ফরওয়ার্ড {'বন্ধ' if val else 'চালু'} করেছি।", None
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {"plugins_config.forward_guard.enabled": True, "plugins_config.forward_guard.force_lock_all": val}}, upsert=True)
            if isinstance(sc, dict):
                sc["data"] = None
            res = await ctx.videos_col.update_many({}, {"$set": {"protect_content": val}})
            return f"জি বস, সব {res.modified_count}টি ভিডিওতে ফরওয়ার্ড {'বন্ধ (Lock)' if val else 'চালু (Unlock)'} করেছি।", None

        if act == "list_requests":
            reqs = await requests_col.find().sort("created_at", -1).limit(8).to_list(8)
            if not reqs:
                return "বস, কোনো পেন্ডিং রিকোয়েস্ট নেই।", None
            return f"বস, {len(reqs)}টি রিকোয়েস্ট: " + ", ".join(f"{r.get('title')} ({r.get('name', 'User')})" for r in reqs), None

        if act == "clear_requests":
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "clear_requests"}
            return "বস, সব রিকোয়েস্ট ক্লিয়ার করতে কনফার্ম করুন।", (cid, "🧹 হ্যাঁ, সব রিকোয়েস্ট ক্লিয়ার করুন")

        if act == "list_withdraws":
            ws = await withdraw_col.find({"status": "pending"}).sort("created_at", -1).limit(6).to_list(6)
            if not ws:
                return "বস, কোনো পেন্ডিং Withdraw নেই।", None
            return f"বস, {len(ws)}টি পেন্ডিং Withdraw: " + ", ".join(f"{w.get('name')} ({w.get('amount_bdt')}৳ {w.get('method')})" for w in ws), None

        if act == "scan_status":
            job = await ctx.get_data("smart_db_matcher", "scan_job", {}) or {}
            tot_idx = await index_col.count_documents({})
            if not job:
                return f"বস, মোট ইনডেক্সড ভিডিও {tot_idx}টি। কোনো স্ক্যান চলছে না।", None
            return f"বস, স্ক্যান {'চলছে' if job.get('active') else 'শেষ/থামানো'} (#{job.get('cur_id')}/#{job.get('end_id')}), মোট ইনডেক্স {tot_idx}টি।", None

        if act == "user_info":
            t_uid = cmd.get("user_id")
            q_name = str(cmd.get("query") or "").strip()
            u = await ctx.users_col.find_one({"user_id": int(t_uid)}) if t_uid else (await ctx.users_col.find_one({"name": {"$regex": re.escape(q_name), "$options": "i"}}) if q_name else None)
            if not u:
                return "বস, ইউজারটি খুঁজে পাইনি।", None
            now = datetime.now(timezone.utc)
            is_vip = bool(u.get("vip_until") and u["vip_until"].replace(tzinfo=timezone.utc) > now)
            return f"বস, {u.get('name')} ({u['user_id']}): কয়েন {u.get('coins', 0)}, VIP {'সক্রিয়' if is_vip else 'নেই'}, রেফার {u.get('total_refs', 0)} জন, মিউট {'হ্যাঁ' if u.get('chat_muted') else 'না'}।", None

        if act == "give_coins":
            t_uid, amt = cmd.get("user_id"), cmd.get("amount")
            if isinstance(t_uid, int) and isinstance(amt, int) and -20000 <= amt <= 20000 and amt != 0:
                r = await ctx.users_col.update_one({"user_id": t_uid}, {"$inc": {"coins": amt}})
                return (f"জি বস, {t_uid}-এ {amt} কয়েন আপডেট করেছি।" if r.modified_count else f"বস, {t_uid} পাওয়া যায়নি।"), None
            return "বস, ইউজার আইডি ও কয়েনের সংখ্যা বলুন।", None

        if act == "give_vip":
            t_uid, days = cmd.get("user_id"), int(cmd.get("days") or 1)
            if not isinstance(t_uid, int):
                return "বস, ইউজার আইডি বলুন।", None
            u = await ctx.users_col.find_one({"user_id": t_uid})
            if not u:
                return f"বস, {t_uid} পাওয়া যায়নি।", None
            if days <= 0:
                await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"vip_until": None}})
                return f"জি বস, {t_uid}-এর VIP বন্ধ করেছি।", None
            now = datetime.now(timezone.utc)
            base = u["vip_until"].replace(tzinfo=timezone.utc) if (u.get("vip_until") and u["vip_until"].replace(tzinfo=timezone.utc) > now) else now
            await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"vip_until": base + timedelta(days=days)}})
            return f"জি বস, {t_uid}-কে {days} দিনের VIP দিয়েছি!", None

        if act == "mute_user":
            t_uid, val = cmd.get("user_id"), bool(cmd.get("value", True))
            if not isinstance(t_uid, int):
                return "বস, ইউজার আইডি বলুন।", None
            await ctx.users_col.update_one({"user_id": t_uid}, {"$set": {"chat_muted": val}})
            if val:
                await ctx.chat_col.delete_many({"user_id": t_uid})
                ctx.clear_chat_cache()
            return f"জি বস, {t_uid}-কে চ্যাটে {'মিউট' if val else 'আনমিউট'} করেছি।", None

        if act == "send_chat":
            msg_t = str(cmd.get("text") or "").strip()[:400]
            if not msg_t:
                return "বস, চ্যাটে কী লিখব বলুন।", None
            await ctx.chat_col.insert_one({"user_id": 0, "name": "Admin", "role": "admin", "text": msg_t, "created_at": datetime.now(timezone.utc)})
            ctx.clear_chat_cache()
            return "জি বস, অ্যাডমিন হিসেবে লাইভ চ্যাটে মেসেজ পাঠিয়েছি।", None

        if act == "clear_chat":
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "clear_chat"}
            return "বস, লাইভ চ্যাট ক্লিয়ার করতে কনফার্ম করুন।", (cid, "🧹 হ্যাঁ, চ্যাট ক্লিয়ার করুন")

        if act == "set_setting":
            k, v = str(cmd.get("key") or ""), cmd.get("value")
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
                return "বস, এই সেটিংসটা বুঝতে পারিনি।", None
            if isinstance(sc, dict):
                sc["data"] = None
            return f"জি বস, {k} সেটিংস আপডেট করেছি!", None

        if act == "toggle_plugin":
            pid, val = str(cmd.get("plugin_id") or "").strip(), bool(cmd.get("value", True))
            if pid not in (main_ns.get("LOADED_PLUGINS") or {}):
                return f"বস, '{pid}' প্লাগইন খুঁজে পাইনি।", None
            await ctx.settings_col.update_one({"_id": "global"}, {"$set": {f"plugins_config.{pid}.enabled": val}}, upsert=True)
            if isinstance(sc, dict):
                sc["data"] = None
            return f"জি বস, {pid} প্লাগইন {'ON' if val else 'OFF'} করেছি।", None

        if act == "fix_thumbs":
            proc_fn = main_ns.get("process_and_upload_thumb")
            broken = await ctx.videos_col.find({"$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}], "thumb_file_id": {"$exists": True, "$ne": ""}}).limit(15).to_list(15)
            if not broken or not callable(proc_fn):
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
            return f"জি বস, {len(broken)}টি নষ্ট থাম্বনেইল ঠিক করা শুরু করেছি।", None

        if act == "broadcast":
            text = str(cmd.get("text") or "").strip()
            if len(text) < 3:
                return "বস, ব্রডকাস্টের মেসেজ কী হবে বলুন।", None
            cid = secrets.token_hex(4)
            _PENDING_CONFIRMS[cid] = {"action": "broadcast", "text": text}
            return f"বস, সব ইউজারকে মেসেজটা পাঠাতে চান?\n\"{text[:120]}\"", (cid, "🚀 হ্যাঁ, ব্রডকাস্ট পাঠান")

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
            f"You are '{bot_name}', Boss's loyal, super-smart Bangladeshi female AI assistant (Iron Man Jarvis style, calling Admin 'বস').\n"
            f"Loaded plugins: [{loaded_pids}]. Return ONLY 1 valid JSON object:\n"
            '{"action": "ACTION", ...params, "reply": "Short natural spoken Bangladeshi Bengali reply (NO markdown/emojis)"}\n'
            f"Actions:\n"
            f"- stats | business_advisor (business/CPM/peak time analysis) | silent_searches (failed searches) | request_clusters (grouped requests)\n"
            f"- library_audit (duplicates & missing episodes) | health_watchdog (system/channel/thumb health) | abuse_radar (user_id optional, same-IP/fake-refer scam check)\n"
            f"- chat_xray (analyze chat complaints/mood) | vip_sniper (find near-VIP & churning users) | ai_broadcast_draft (draft smart promo broadcast)\n"
            f"- auto_schedule (schedule drafts at peak hours) | bulk_organize (auto-tag uncategorized videos)\n"
            f"- list_videos | search_movie (query, serial) | search_db_upload (query) | repost_video (query, serial) | publish_video (query, serial)\n"
            f"- rename_video (query, serial, new_title) | delete_video (query, serial) | forward_lock (value: bool, serial optional)\n"
            f"- list_requests | clear_requests | list_withdraws | scan_status | fix_thumbs | broadcast (text)\n"
            f"- user_info (user_id, query) | give_coins (user_id, amount) | give_vip (user_id, days) | mute_user (user_id, value: bool)\n"
            f"- send_chat (text) | clear_chat | toggle_plugin (plugin_id, value: bool)\n"
            f"- set_setting (key: maintenance_mode|chat_enabled|mystery_box_enabled|free_hour_enabled|ai_chat_enabled|viral_mode_active|vip_coin_price|unlock_all_coin_price|ad_timer|welcome_notice, value)\n"
            f"- chat (general talk)\n"
            f"ALWAYS reply in natural Bangladeshi Bengali."
        )
        msgs = [*hist[-6:], {"role": "user", "content": spoken_or_typed}]
        raw, _, _ = await call_ai(keys, sys_p, msgs, max_tokens=550, temperature=0.5)
        if not raw:
            return "দুঃখিত বস, এই মুহূর্তে AI সার্ভারে সংযোগ পাচ্ছি না।", None

        reply_txt, confirm_info = "", None
        m_json = re.search(r"\{[\s\S]*\}", raw)
        if m_json:
            try:
                cmd = json.loads(m_json.group(0))
                act = cmd.get("action", "chat")
                if act != "chat":
                    exec_res, confirm_info = await _execute_admin_command(cmd, admin_uid, cfg)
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
                return {"ok": True, "empty": True, "hint": "ভালোভাবে শুনতে পাইনি, আরেকটু স্পষ্ট করে বলুন!"}

        if not text_inp:
            raise HTTPException(400, "কথা শোনা যায়নি!")

        reply_txt, confirm_info = await _run_jarvis_turn(uid, text_inp, cfg)
        voice_name = str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural")
        mp3_bytes = await _text_to_female_voice_mp3(reply_txt, voice_name)
        mp3_b64 = base64.b64encode(mp3_bytes).decode("ascii") if mp3_bytes else ""
        return {
            "ok": True, "empty": False, "transcript": text_inp, "reply": reply_txt,
            "confirm": {"cid": confirm_info[0], "label": confirm_info[1]} if confirm_info else None,
            "audio_base64": mp3_b64
        }

    # ---------------- 4) BOT DM HANDLERS (ADMIN FILTERED SO REGULAR USERS REACH FALLBACK!) ----------------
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

    @ctx.bot_router.message(StateFilter(None), F.from_user & F.from_user.id.in_(ctx.ADMIN_IDS), F.voice | F.audio)
    async def handle_admin_bot_voice(message: types.Message):
        uid = message.from_user.id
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
            mp3_bytes = await _text_to_female_voice_mp3(reply_txt, str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural"))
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

    @ctx.bot_router.message(StateFilter(None), F.from_user & F.from_user.id.in_(ctx.ADMIN_IDS), F.text & ~F.text.startswith("/"))
    async def handle_admin_bot_text(message: types.Message):
        uid = message.from_user.id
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

    # Regular users' Bot DM movie search -> Direct Clickable Link + Mini App Post Button!
    async def smart_cleanup_spam(message: types.Message):
        if message.from_user and message.from_user.id in ctx.ADMIN_IDS:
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
        if (now_ts - cd_map.get(uid, 0)) < 4:
            return
        cd_map[uid] = now_ts

        raw_q = re.sub(r"\s+", " ", (message.text or "")).strip()
        cfg = await main_ns["get_cached_settings"]()
        cards = await _find_movies_anywhere(raw_q, cfg, allow_18=False, limit=3) if len(raw_q) >= 2 else []
        del_fn = main_ns.get("_delete_after_delay")
        log_fn = main_ns.get("log_bot_msg")

        if cards:
            lines = [
                f"💡 <b>এই মুভিটি অলরেডি আপলোড করা আছে!</b>\n"
                f"👇 <i>নিচের লিংকে ক্লিক করে সরাসরি মুভিটি দেখে নিন:</i>\n"
            ]
            btns = []
            for c in cards:
                s_tag = f"#{c['serial']:02d} " if c.get("serial") else ""
                link_line = f"🔗 {c['tg_url']}\n" if c.get("tg_url") else ""
                lines.append(f"🎬 <b>{s_tag}{html.escape(c['title'])}</b>\n{link_line}")
                btns.append([InlineKeyboardButton(
                    text=f"🎬 দেখুন: {s_tag}{c['title'][:24]}",
                    web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={c['id']}")
                )])

            kb = InlineKeyboardMarkup(inline_keyboard=btns)
            sent = await ctx.bot.send_message(
                message.chat.id,
                "\n".join(lines),
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=kb
            )
            if callable(log_fn):
                await log_fn(message.chat.id, sent.message_id)
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔍 অ্যাপে খুঁজুন / 📩 Request করুন", web_app=WebAppInfo(url=ctx.mini_app_url))
            ]])
            sent = await ctx.bot.send_message(
                message.chat.id,
                f"⚠️ <b>'{html.escape(raw_q[:40])}'</b> এখনো বটে পাওয়া যায়নি বা এখানে মেসেজ লিখবেন না!\n\n"
                f"🔍 অ্যাপের ভেতর সার্চ করতে বা <b>📩 Request</b> পাঠাতে নিচের বাটনে চাপুন 👇\n\n"
                f"⏳ <i>(১৫ সেকেন্ড পর মুছে যাবে)</i>",
                parse_mode="HTML", reply_markup=kb
            )
            if callable(del_fn):
                asyncio.create_task(del_fn(message.chat.id, sent.message_id, 15))

    fb_router = main_ns.get("fallback_router")
    if fb_router and hasattr(fb_router, "message") and fb_router.message.handlers:
        fb_router.message.handlers[0].callback = smart_cleanup_spam

    setup._build_morning_report = _build_morning_report
    setup._silent_col = silent_search_col

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    is_adm = user_doc.get("user_id") in getattr(get_client_widget, "_admin_ids", [])
    en_voice = bool(p_cfg.get("enable_live_voice", True)) and is_adm
    en_cards = bool(p_cfg.get("enable_chat_cards", True))
    ai_name = str(cfg.get("ai_bot_name") or "সুমি")

    header_html = """
    <button id="abmLiveVoiceHeaderBtn" class="px-2.5 py-1 rounded-full bg-gradient-to-r from-pink-500/25 to-purple-500/25 border border-pink-400/50 text-[11px] font-extrabold text-pink-200 active:scale-95 transition">🎙️ Live</button>
    """ if en_voice else ""

    js_tpl = """
    (function(){
      const EN_CARDS = __EN_CARDS__;
      const EN_VOICE = __EN_VOICE__;
      const AI_NAME = __AI_NAME__;

      // ---------------- 1) LIVE CHAT CLICKABLE LINKS & CARDS + UNREAD TOAST ----------------
      if (EN_CARDS && typeof window.fetchChatMessages === "function") {
        let lastSentChatAt = 0;
        let seenAiMsgIds = new Set();

        function openMovieFromChat(vidId) {
          if (typeof closeAllModals === "function") closeAllModals();
          VVPlugin.openVideo(vidId);
        }

        function decorateChatCards() {
          const box = document.getElementById("chatMessagesBox");
          if (!box || typeof LAST_CHAT_MSGS === "undefined" || !Array.isArray(LAST_CHAT_MSGS)) return;
          if (box.children.length !== LAST_CHAT_MSGS.length) return;

          for (let i = 0; i < LAST_CHAT_MSGS.length; i++) {
            const m = LAST_CHAT_MSGS[i];
            if (m && m.role === "ai" && m.id) seenAiMsgIds.add(m.id);
            const el = box.children[i];
            if (!m || !el || !Array.isArray(m.cards) || !m.cards.length) continue;
            if (el.querySelector(".abm-chat-cards")) continue;
            const holder = el.querySelector(".flex-1") || el;
            const wrap = document.createElement("div");
            wrap.className = "abm-chat-cards space-y-1.5 pt-2";

            m.cards.forEach(c => {
              if (c.kind === "movie") {
                const sTag = c.serial ? '#' + String(c.serial).padStart(2,'0') + ' ' : '';
                const boxDiv = document.createElement("div");
                boxDiv.className = "rounded-xl bg-black/55 border border-cyan-400/45 overflow-hidden";

                const cardBtn = document.createElement("button");
                cardBtn.className = "w-full p-2 flex items-center gap-2.5 text-left active:scale-[0.98] transition";
                cardBtn.innerHTML = `
                  <img src="${VVPlugin.esc(c.thumbnail || '')}" class="w-14 h-9 rounded-lg object-cover bg-white/10 shrink-0" />
                  <div class="min-w-0 flex-1">
                    <div class="text-[11px] font-extrabold text-white truncate">${sTag}${VVPlugin.esc(c.title)}</div>
                    <div class="text-[10px] text-cyan-300 underline font-bold mt-0.5">🔗 এখানে ক্লিক করে পোস্টে যান (${c.parts_count} ফাইল) →</div>
                  </div>
                  <span class="px-2.5 py-1.5 rounded-lg bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[10px] font-extrabold shrink-0">▶ দেখুন</span>
                `;
                cardBtn.onclick = () => openMovieFromChat(c.id);
                boxDiv.appendChild(cardBtn);

                if (c.tg_url) {
                  const linkRow = document.createElement("div");
                  linkRow.className = "px-2.5 py-1 bg-white/5 border-t border-white/10 flex items-center justify-between gap-2 text-[10px]";
                  linkRow.innerHTML = `<span class="text-cyan-300 truncate underline cursor-pointer">${VVPlugin.esc(c.tg_url)}</span><button type="button" class="text-gray-300 font-bold shrink-0">📋 Copy</button>`;
                  linkRow.querySelector("span").onclick = () => openMovieFromChat(c.id);
                  linkRow.querySelector("button").onclick = (ev) => {
                    ev.stopPropagation();
                    navigator.clipboard.writeText(c.tg_url);
                    VVPlugin.showToast("মুভির লিংক কপি হয়েছে!", "success");
                  };
                  boxDiv.appendChild(linkRow);
                }
                wrap.appendChild(boxDiv);
              } else if (c.kind === "request") {
                const rBtn = document.createElement("button");
                rBtn.className = "w-full py-2 px-3 rounded-xl bg-gradient-to-r from-purple-500/30 to-pink-500/30 border border-purple-400/45 text-[11px] font-bold text-purple-100 active:scale-[0.98] transition";
                rBtn.innerText = `📩 "${c.query}" এখনি রিকোয়েস্ট পাঠান`;
                rBtn.onclick = async () => {
                  rBtn.disabled = true;
                  try {
                    await VVPlugin.api("/api/p/ai_bot_master/quick-request", "POST", {
                      initData: window.Telegram.WebApp.initData, title: c.query
                    });
                    rBtn.innerText = "✅ রিকোয়েস্ট পাঠানো হয়েছে!";
                    VVPlugin.showToast("রিকোয়েস্ট এডমিনের কাছে পাঠানো হয়েছে!", "success");
                  } catch (e) {
                    VVPlugin.showToast(e.message, "error");
                    rBtn.disabled = false;
                  }
                };
                wrap.appendChild(rBtn);
              }
            });
            holder.appendChild(wrap);
          }
        }

        const _origFetchChat = window.fetchChatMessages;
        window.fetchChatMessages = async function(forceScroll) {
          await _origFetchChat.apply(this, arguments);
          decorateChatCards();
        };

        if (typeof window.sendChatMessage === "function") {
          const _origSendChat = window.sendChatMessage;
          window.sendChatMessage = async function() {
            lastSentChatAt = Date.now();
            return await _origSendChat.apply(this, arguments);
          };
        }

        // Notify user with a Toast if they closed chat before AI replied!
        setInterval(async () => {
          if (!lastSentChatAt || (Date.now() - lastSentChatAt) > 90000) return;
          const modal = document.getElementById("chatModal");
          if (modal && !modal.classList.contains("hidden")) return;
          try {
            const uName = (VVPlugin.getUser() || {}).name || "";
            const data = await VVPlugin.api("/api/chat/messages");
            const msgs = data.messages || [];
            const freshAi = msgs.find(m => m.role === "ai" && m.id && !seenAiMsgIds.has(m.id) && (!uName || (m.text || "").includes(uName)));
            if (freshAi) {
              seenAiMsgIds.add(freshAi.id);
              lastSentChatAt = 0;
              VVPlugin.showToast(`💬 ${AI_NAME} চ্যাটে আপনার মেসেজের উত্তর দিয়েছে!`, "success");
              const hb = document.getElementById("headerChatBtn");
              if (hb) hb.innerHTML = '💬 Chat <span class="inline-block w-2 h-2 rounded-full bg-rose-500 animate-ping ml-0.5"></span>';
            }
          } catch {}
        }, 6000);

        if (typeof window.openChatModal === "function") {
          const _origOpenChat = window.openChatModal;
          window.openChatModal = async function() {
            const hb = document.getElementById("headerChatBtn");
            if (hb) hb.innerText = "💬 Chat";
            return await _origOpenChat.apply(this, arguments);
          };
        }
      }

      // ---------------- 2) ADMIN LIVE VOICE + HOLD-TO-TALK ----------------
      if (EN_VOICE) {
        const hBtn = document.getElementById("abmLiveVoiceHeaderBtn");
        let callActive = false, holdMode = false, mediaStream = null, audioCtx = null, recorder = null, chunks = [], currentAudio = null, hasSpoken = false, rafId = null;

        function stopVoiceCall(closeUi) {
          callActive = false; holdMode = false;
          cancelAnimationFrame(rafId);
          try { if (recorder && recorder.state !== "inactive") recorder.stop(); } catch {}
          try { if (mediaStream) mediaStream.getTracks().forEach(t => t.stop()); } catch {}
          try { if (audioCtx) audioCtx.close(); } catch {}
          try { if (currentAudio) { currentAudio.pause(); currentAudio = null; } } catch {}
          recorder = null; mediaStream = null; audioCtx = null;
          if (closeUi) VVPlugin.closeModal();
        }

        function setCallUI(stateTxt, subTxt, ringCls) {
          const st = document.getElementById("abmVoiceState");
          const sb = document.getElementById("abmVoiceSub");
          const orb = document.getElementById("abmVoiceOrb");
          if (st) st.innerText = stateTxt;
          if (sb) sb.innerText = subTxt || "";
          if (orb) orb.className = "w-24 h-24 rounded-full flex items-center justify-center text-4xl shadow-2xl transition-all duration-300 " + ringCls;
        }

        async function playAudioB64(b64, resumeCall) {
          if (!b64) {
            if (resumeCall && callActive) startListeningCycle();
            else setCallUI("🎙️ প্রস্তুত", "কথা বলতে বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
            return;
          }
          setCallUI(`🔊 ${AI_NAME} কথা বলছে...`, "", "bg-gradient-to-tr from-pink-500 to-purple-600 scale-105 ring-4 ring-pink-400/50");
          const aud = new Audio("data:audio/mp3;base64," + b64);
          currentAudio = aud;
          aud.onended = () => {
            currentAudio = null;
            if (resumeCall && callActive) startListeningCycle();
            else setCallUI("🎙️ প্রস্তুত", "কথা বলতে বাটনে চাপুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
          };
          aud.onerror = () => { currentAudio = null; if (resumeCall && callActive) startListeningCycle(); };
          await aud.play().catch(() => { if (resumeCall && callActive) startListeningCycle(); });
        }

        async function sendVoiceOrText(payload) {
          setCallUI("🟡 ভাবছি ও কাজ করছি...", "অপেক্ষা করুন...", "bg-gradient-to-tr from-amber-400 to-orange-500 animate-pulse scale-95");
          try {
            const res = await VVPlugin.api("/api/p/ai_bot_master/live-voice", "POST", {
              initData: window.Telegram.WebApp.initData, ...payload
            });
            if (res.empty) {
              if (res.hint) VVPlugin.showToast(res.hint, "info");
              if (callActive) startListeningCycle();
              else setCallUI("🎙️ প্রস্তুত", "স্পষ্ট শুনতে পাইনি, আবার বলুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
              return;
            }
            const logEl = document.getElementById("abmVoiceLog");
            const confBox = document.getElementById("abmConfirmBox");
            if (logEl) {
              logEl.innerHTML = `<div class="text-cyan-300"><b>আপনি:</b> ${VVPlugin.esc(res.transcript)}</div><div class="text-pink-200 mt-1"><b>${AI_NAME}:</b> ${VVPlugin.esc(res.reply)}</div>`;
              logEl.classList.remove("hidden");
            }
            if (confBox) {
              if (res.confirm && res.confirm.cid) {
                confBox.innerHTML = `
                  <div class="grid grid-cols-2 gap-2">
                    <button id="abmConfYes" class="py-2 rounded-xl bg-emerald-400 text-black font-extrabold text-xs">${VVPlugin.esc(res.confirm.label || '✅ কনফার্ম')}</button>
                    <button id="abmConfNo" class="py-2 rounded-xl bg-rose-500/30 border border-rose-400/50 text-rose-200 font-bold text-xs">❌ বাতিল</button>
                  </div>`;
                confBox.classList.remove("hidden");
                const runConf = async (yes) => {
                  confBox.classList.add("hidden");
                  const cr = await VVPlugin.api("/api/p/ai_bot_master/confirm", "POST", {
                    initData: window.Telegram.WebApp.initData, cid: res.confirm.cid, yes
                  });
                  if (logEl) logEl.innerHTML += `<div class="text-emerald-300 mt-1"><b>${AI_NAME}:</b> ${VVPlugin.esc(cr.reply)}</div>`;
                  await playAudioB64(cr.audio_base64, callActive);
                };
                document.getElementById("abmConfYes").onclick = () => runConf(true);
                document.getElementById("abmConfNo").onclick = () => runConf(false);
              } else {
                confBox.classList.add("hidden");
              }
            }
            await playAudioB64(res.audio_base64, callActive);
          } catch (e) {
            VVPlugin.showToast(e.message, "error");
            if (callActive) setTimeout(startListeningCycle, 1200);
            else setCallUI("🎙️ প্রস্তুত", "আবার চেষ্টা করুন", "bg-gradient-to-tr from-cyan-500 to-purple-600");
          }
        }

        function startListeningCycle() {
          if (!callActive && !holdMode) return;
          if (!mediaStream || !audioCtx) return;
          chunks = []; hasSpoken = holdMode;
          const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
            ? "audio/webm;codecs=opus"
            : (MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : (MediaRecorder.isTypeSupported("audio/mp4") ? "audio/mp4" : ""));
          recorder = mime ? new MediaRecorder(mediaStream, { mimeType: mime }) : new MediaRecorder(mediaStream);

          recorder.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
          recorder.onstop = () => {
            cancelAnimationFrame(rafId);
            if ((!callActive && !holdMode) || !hasSpoken || !chunks.length) {
              if (callActive) startListeningCycle();
              return;
            }
            const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
            const reader = new FileReader();
            reader.onloadend = () => {
              if (!callActive && !holdMode) return;
              holdMode = false;
              sendVoiceOrText({ audio_base64: reader.result, mime_type: blob.type || "audio/webm" });
            };
            reader.readAsDataURL(blob);
          };

          recorder.start(200);
          setCallUI("🟢 শুনছি... কথা বলুন", holdMode ? "কথা শেষে বাটন ছেড়ে দিন" : "কথা শেষ করে ~২ সেকেন্ড থামলেই পাঠাবে", "bg-gradient-to-tr from-emerald-400 to-cyan-500 ring-4 ring-emerald-400/50 scale-105");
          if (holdMode) return;

          const src = audioCtx.createMediaStreamSource(mediaStream);
          const analyser = audioCtx.createAnalyser();
          analyser.fftSize = 512;
          src.connect(analyser);
          const buf = new Uint8Array(analyser.frequencyBinCount);
          const startTs = Date.now();
          let lastLoudTs = Date.now();

          function monitor() {
            if (!callActive || !recorder || recorder.state !== "recording") return;
            analyser.getByteFrequencyData(buf);
            let sum = 0;
            for (let i = 2; i < 50; i++) sum += buf[i];
            if ((sum / 48) > 12) { hasSpoken = true; lastLoudTs = Date.now(); }
            const now = Date.now();
            if ((hasSpoken && (now - lastLoudTs) > 1800) || (now - startTs) > 14000) {
              try { recorder.stop(); } catch {}
              return;
            }
            rafId = requestAnimationFrame(monitor);
          }
          rafId = requestAnimationFrame(monitor);
        }

        async function initMic() {
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            VVPlugin.showToast("এই ফোনে মাইক সাপোর্ট নেই—নিচে লিখে বলুন!", "error");
            return false;
          }
          if (!mediaStream) {
            mediaStream = await navigator.mediaDevices.getUserMedia({
              audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
            });
          }
          if (!audioCtx) {
            const AC = window.AudioContext || window.webkitAudioContext;
            audioCtx = new AC();
          }
          return true;
        }

        async function startLiveCall() {
          try {
            if (!(await initMic())) return;
            callActive = true; holdMode = false;
            document.getElementById("abmStartCallBtn").classList.add("hidden");
            document.getElementById("abmHoldTalkBtn").classList.add("hidden");
            document.getElementById("abmStopCallBtn").classList.remove("hidden");
            document.getElementById("abmForceSendBtn").classList.remove("hidden");
            startListeningCycle();
          } catch {
            VVPlugin.showToast("মাইক্রোফোন পারমিশন দিন অথবা লিখে কথা বলুন!", "error");
          }
        }

        if (hBtn) {
          hBtn.onclick = () => {
            VVPlugin.openModal(`🎙️ ${AI_NAME} Live (Super Jarvis)`, `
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
                  <input id="abmTextCmdInp" type="text" placeholder="লিখে অর্ডার দিন (যেমন: লাইব্রেরি অডিট করো)..." class="flex-1 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-pink-400" />
                  <button id="abmTextCmdBtn" class="px-3 py-2 rounded-xl bg-pink-500 text-white text-xs font-bold">পাঠান</button>
                </div>
              </div>
            `);

            document.getElementById("abmStartCallBtn").onclick = startLiveCall;
            document.getElementById("abmStopCallBtn").onclick = () => stopVoiceCall(true);
            document.getElementById("abmForceSendBtn").onclick = () => {
              if (recorder && recorder.state === "recording") {
                hasSpoken = true;
                try { recorder.stop(); } catch {}
              }
            };

            const holdBtn = document.getElementById("abmHoldTalkBtn");
            const beginHold = async (ev) => {
              ev.preventDefault();
              if (callActive) return;
              try {
                if (!(await initMic())) return;
                holdMode = true; hasSpoken = true;
                holdBtn.innerText = "🔴 শুনছি... ছেড়ে দিন";
                startListeningCycle();
              } catch {}
            };
            const endHold = (ev) => {
              ev.preventDefault();
              holdBtn.innerText = "🎙️ ধরে কথা বলুন";
              if (holdMode && recorder && recorder.state === "recording") {
                try { recorder.stop(); } catch {}
              }
            };
            holdBtn.addEventListener("touchstart", beginHold, { passive: false });
            holdBtn.addEventListener("touchend", endHold, { passive: false });
            holdBtn.addEventListener("mousedown", beginHold);
            holdBtn.addEventListener("mouseup", endHold);

            const sendTxtCmd = () => {
              const inp = document.getElementById("abmTextCmdInp");
              const t = inp.value.trim();
              if (!t) return;
              inp.value = "";
              sendVoiceOrText({ text: t });
            };
            document.getElementById("abmTextCmdBtn").onclick = sendTxtCmd;
            document.getElementById("abmTextCmdInp").onkeydown = (e) => { if (e.key === "Enter") sendTxtCmd(); };

            const origClose = window.closeAllModals;
            if (typeof origClose === "function" && !origClose._abmHooked) {
              window.closeAllModals = function() {
                stopVoiceCall(false);
                return origClose.apply(this, arguments);
              };
              window.closeAllModals._abmHooked = true;
            }
          };
        }
      }
    })();
    """
    script = (
        js_tpl
        .replace("__EN_CARDS__", "true" if en_cards else "false")
        .replace("__EN_VOICE__", "true" if en_voice else "false")
        .replace("__AI_NAME__", json.dumps(ai_name))
    )
    return {"slot": "header", "html": header_html, "script": script}

async def on_startup(ctx):
    get_client_widget._admin_ids = list(ctx.ADMIN_IDS)
    silent_col = setup._silent_col
    try:
        await silent_col.create_index("query", unique=True)
        await silent_col.create_index([("count", -1)])
    except Exception:
        pass

    # Hook /api/videos to silently log failed user searches without editing main.py
    for route in ctx.app.router.routes:
        if getattr(route, "path", "") == "/api/videos" and hasattr(route, "dependant") and route.dependant.call:
            orig_ep = route.dependant.call
            if getattr(orig_ep, "_abm_wrapped", False):
                continue

            @functools.wraps(orig_ep)
            async def wrapped_api_videos(**values):
                res = await orig_ep(**values)
                try:
                    q = str(values.get("q") or "").strip()
                    page = int(values.get("page") or 1)
                    if q and page == 1 and len(q) >= 2 and isinstance(res, dict) and len(res.get("latest") or []) == 0:
                        await silent_col.update_one(
                            {"query": q.lower()[:60]},
                            {"$inc": {"count": 1}, "$set": {"last_at": datetime.now(timezone.utc)}},
                            upsert=True
                        )
                except Exception:
                    pass
                return res

            wrapped_api_videos._abm_wrapped = True
            route.dependant.call = wrapped_api_videos

    # Optional Daily 9:30 AM BD Morning AI Report
    async def _morning_report_loop():
        await asyncio.sleep(45)
        while True:
            try:
                enabled, p_cfg = await ctx.get_plugin_config("ai_bot_master")
                if enabled and p_cfg.get("daily_morning_report", False):
                    now_bd = datetime.now(BD_TZ)
                    today_s = now_bd.strftime("%Y-%m-%d")
                    if now_bd.hour == 9 and now_bd.minute >= 30:
                        last_sent = await ctx.get_data("ai_bot_master", "last_morning_date", "")
                        if last_sent != today_s:
                            await ctx.set_data("ai_bot_master", "last_morning_date", today_s)
                            rep = await setup._build_morning_report()
                            mp3 = await _text_to_female_voice_mp3(rep, str(p_cfg.get("voice_name") or "bn-BD-NabanitaNeural"))
                            for aid in ctx.ADMIN_IDS:
                                try:
                                    if mp3:
                                        await ctx.bot.send_voice(aid, BufferedInputFile(mp3, filename="morning.mp3"), caption=f"☀️ <b>সকালের বিজনেস রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                                    else:
                                        await ctx.bot.send_message(aid, f"☀️ <b>সকালের বিজনেস রিপোর্ট:</b>\n\n{html.escape(rep)}", parse_mode="HTML")
                                except Exception:
                                    pass
            except Exception as ex:
                print(f"[MorningReport Error] {ex}")
            await asyncio.sleep(60)

    asyncio.create_task(_morning_report_loop())
