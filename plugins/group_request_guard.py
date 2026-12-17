import re, html, asyncio, time, uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from aiogram import types, F, Dispatcher
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ChatPermissions

PLUGIN_META = {
    "id": "group_request_guard",
    "name": "🛡️ Request Group Auto-Manager (Full Server + AI)",
    "version": "3.0",
    "description": "gemini_ai, ai_bot_master, smart_db_matcher ও vip_earn_hub-এর সাথে সরাসরি কানেক্টেড স্মার্ট গ্রুপ ম্যানেজার, AI চ্যাট, অটো-রিকোয়েস্ট ও অ্যান্টি-লিংক।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {
            "key": "allowed_group_ids",
            "label": "রিকোয়েস্ট গ্রুপ ID সমূহ (প্রতি লাইনে ১টি, যেমন: -1001886917277)",
            "type": "textarea",
            "default": ""
        },
        {
            "key": "enable_group_ai",
            "label": "🤖 গ্রুপে AI (Gemini/Groq + তানহা) ফুল স্মার্ট চ্যাট চালু রাখবে?",
            "type": "boolean",
            "default": True
        },
        {
            "key": "ai_cooldown_sec",
            "label": "AI রিপ্লাইয়ের মাঝে বিরতি (সেকেন্ড)",
            "type": "number",
            "default": 4
        },
        {
            "key": "delete_join_left",
            "label": "নতুন মেম্বার Join / Left মেসেজ অটো হাইড (ডিলিট) করবে?",
            "type": "boolean",
            "default": True
        },
        {
            "key": "welcome_enabled",
            "label": "নতুন মেম্বার জয়েন করলে সুন্দর ওয়েলকাম মেসেজ পাঠাবে?",
            "type": "boolean",
            "default": True
        },
        {
            "key": "welcome_text",
            "label": "কাস্টম ওয়েলকাম মেসেজ (খালি রাখলে ডিফল্ট যাবে; {name} ব্যবহার করুন)",
            "type": "textarea",
            "default": ""
        },
        {
            "key": "welcome_delete_sec",
            "label": "ওয়েলকাম ও ওয়ার্নিং মেসেজ কত সেকেন্ড পর ডিলিট হবে? (0 = ডিলিট হবে না)",
            "type": "number",
            "default": 120
        },
        {
            "key": "chat_auto_delete_min",
            "label": "💬 সাধারণ কথাবার্তা ও AI চ্যাট কত মিনিট পর ডিলিট হবে? (৫-৬ মি.)",
            "type": "number",
            "default": 5
        },
        {
            "key": "auto_delete_found_min",
            "label": "🎬 মুভি পাওয়া গেলে কত মিনিট পর ডিলিট হবে? (পেন্ডিং রিকোয়েস্ট থাকবে)",
            "type": "number",
            "default": 15
        },
        {
            "key": "block_18_in_group",
            "label": "🔞 ১৮+ কন্টেন্ট গ্রুপে না দেখিয়ে বট ইনবক্স বাটন দেবে?",
            "type": "boolean",
            "default": False
        },
        {
            "key": "warn_limit",
            "label": "সর্বোচ্চ কয়টি ওয়ার্নিংয়ের পর মিউট করবে?",
            "type": "number",
            "default": 3
        },
        {
            "key": "mute_minutes",
            "label": "লিংক স্প্যাম করলে কত মিনিটের জন্য Restrict (Mute) করবে? (১৫-২০)",
            "type": "number",
            "default": 20
        },
        {
            "key": "multi_link_instant_mute",
            "label": "একসাথে ২-৩টি লিংক পাঠালে সরাসরি মিউট করে দেবে?",
            "type": "boolean",
            "default": True
        },
        {
            "key": "bad_words",
            "label": "🤬 নিষিদ্ধ শব্দ/গালিগালাজ (কমা দিয়ে লিখুন, চাইলে খালি রাখুন)",
            "type": "textarea",
            "default": ""
        },
        {
            "key": "extra_group_ai_rules",
            "label": "✨ গ্রুপ AI-এর জন্য অতিরিক্ত নির্দেশনা (যদি কোনো বিশেষ টোন/নিয়ম চান)",
            "type": "textarea",
            "default": ""
        }
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_BN_ALIASES = {
    "বাংলা": "bangla", "কলকাতা": "bangla", "হইচই": "hoichoi", "চরকি": "chorki",
    "হিন্দি": "hindi", "বলিউড": "hindi", "সাউথ": "south", "তামিল": "tamil",
    "তেলেগু": "telugu", "হলিউড": "hollywood", "ইংলিশ": "english", "কোরিয়ান": "korean",
    "পুষ্পা": "pushpa", "জওয়ান": "jawan", "পাঠান": "pathaan", "স্ত্রী": "stree",
    "তান্ডব": "taandob", "বরবাদ": "borbaad", "তুফান": "toofan", "প্রিয়তমা": "priyotoma",
    "সুড়ঙ্গ": "surongo", "হাওয়া": "hawa", "কারাগার": "karagar", "পরাণ": "poran"
}

_GREETING_WORDS = {
    "hi", "hii", "hiii", "hello", "hlw", "hy", "hey", "salam", "assalamu alaikum",
    "assalamualaikum", "walaikum", "good morning", "good night", "gm", "gn",
    "হাই", "হ্যালো", "হেলো", "সালাম", "আসসালামু আলাইকুম", "নমস্কার"
}

_THANKS_WORDS = {
    "thanks", "thank you", "tnx", "thnx", "ty", "tq", "ধন্যবাদ", "থ্যাংকস", "অনেক ধন্যবাদ"
}

_CHAT_FILLER_WORDS = _GREETING_WORDS | _THANKS_WORDS | {
    "ok", "okay", "hmm", "hm", "yes", "no", "vai", "bhai", "bro", "sis", "apu",
    "welcome", "kemon", "achen", "aso", "achis", "valo", "bhalo", "nice", "good",
    "wow", "lol", "haha", "hehe", "admin", "bot", "pls", "please", "ji", "haa",
    "ভাই", "ভাইয়া", "ব্রো", "কেমন", "আছেন", "আছো", "ভালো", "ওকে", "হুম",
    "আচ্ছা", "হ্যাঁ", "না", "প্লিজ", "এডমিন", "অ্যাডমিন", "বট", "জি"
}

_CHAT_OR_HELP_RE = re.compile(
    r"(কেমন\s*আছ|কি\s*খবর|কী\s*খবর|কোথায়|কি\s*কর|কেন\s*হ|হচ্ছে\s*না|পারছি\s*না|কাজ\s*করছে\s*না|"
    r"কিভাবে|কীভাবে|আমার\s*(?:কয়েন|ব্যালেন্স|ভিআইপি|vip)|কয়েন\s*কত|নতুন\s*(?:কি|কী)\s*(?:মুভি|আসছে|আপলোড)|"
    r"কয়টা\s*(?:মুভি|সিরিজ)|গল্প\s*বল|মজার\s*কথা|ভালোবাসি|"
    r"kemon\s*ach|kemon\s*aso|ki\s*khobor|ki\s*kor|hocche\s*na|korte\s*par|amar\s*(?:coin|vip)|"
    r"how\s*to\s*(?:watch|download|use|get|request)|open\s*hocche|link\s*kaj|latest\s*movies)",
    re.IGNORECASE
)

_MOVIE_ASK_HINTS = re.compile(
    r"(?i)(?:মুভি|সিরিজ|নাটক|ছবি|movie|movies|series|webseries|part\s*\d+|season\s*\d+|#\d+)"
)

_FILLER_NOISE = re.compile(
    r"\b(full\s*movie|movie|movies|web\s*series|series|link|please|pls|daw|den|chai|lagbe|upload|send|korben|koren|ache|naki|মুভি|সিরিজ|লিংক|দাও|দিন|চাই|লাগবে|আছে|নাকি|হবে)\b",
    re.IGNORECASE
)

_DOMAIN_RE = re.compile(
    r"(?:https?://\S+|www\.\S+|t\.me/\S+|telegram\.me/\S+|telegram\.dog/\S+|\b[a-z0-9-]{2,}\.(?:com|net|org|xyz|top|site|online|info|in|io|me|bd|tv|cc|club|vip|link|click|store|shop|app)\b(?:/\S*)?)",
    re.IGNORECASE
)
_MENTION_RE = re.compile(r"@[a-zA-Z0-9_]{4,}")
_ADULT_RE = re.compile(r"(?<![a-z0-9])(?:18\+|18\s*plus|১৮\+|adult|xxx|nsfw|erotic)(?![a-z0-9])", re.IGNORECASE)


def _parse_group_ids(raw: str) -> set:
    ids = set()
    for part in re.split(r"[\s,;]+", str(raw or "").strip()):
        part = part.strip()
        if re.fullmatch(r"-?\d+", part):
            ids.add(int(part))
    return ids


def _parse_bad_words(raw: str) -> list:
    out = []
    for part in re.split(r"[,;\n]+", str(raw or "")):
        w = part.strip().lower()
        if len(w) >= 2:
            out.append(w)
    return out


def _clean_words_text(text: str) -> str:
    clean = re.sub(r"[^\w\s\u0980-\u09FF]", " ", (text or "").translate(_BN_DIGITS).lower()).strip()
    return re.sub(r"\s+", " ", clean)


def _map_aliases(text: str) -> str:
    words = _clean_words_text(text).split()
    return " ".join(_BN_ALIASES.get(w, w) for w in words)


def _is_pure_chat_or_question(text: str, bot_name: str, bot_uname: str, is_reply_to_bot: bool) -> bool:
    if is_reply_to_bot:
        return True
    low = (text or "").lower().strip()
    if bot_uname and f"@{bot_uname.lower()}" in low:
        return True
    if bot_name and len(bot_name) >= 2 and bot_name.lower() in low:
        return True
    clean = _clean_words_text(text)
    if not clean or len(clean) < 2:
        return True
    if clean in _CHAT_FILLER_WORDS:
        return True
    words = clean.split()
    if all(w in _CHAT_FILLER_WORDS for w in words):
        return True
    if _CHAT_OR_HELP_RE.search(text):
        return True
    if "?" in text and not _MOVIE_ASK_HINTS.search(text):
        return True
    if len(words) > 9 or len(clean) > 75:
        return True
    return False


def _extract_link_count(message: types.Message, bot_uname: str) -> int:
    count = 0
    own = f"@{bot_uname.lower()}" if bot_uname else ""

    for ents in (message.entities or [], message.caption_entities or []):
        for ent in ents:
            if ent.type in ("url", "text_link"):
                count += 1
            elif ent.type == "mention":
                src = message.text or message.caption or ""
                val = src[ent.offset: ent.offset + ent.length].lower()
                if val and val != own:
                    count += 1

    txt = (message.text or message.caption or "").strip()
    if txt:
        count = max(count, len(_DOMAIN_RE.findall(txt)))
        mentions = [m for m in _MENTION_RE.findall(txt) if m.lower() != own]
        if mentions and count == 0:
            count += len(mentions)

    fwd_origin = getattr(message, "forward_origin", None)
    fwd_chat = getattr(message, "forward_from_chat", None)
    if fwd_chat is not None or (fwd_origin is not None and getattr(fwd_origin, "type", "") == "channel"):
        count = max(count, 1)

    return count


def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    db = ctx.users_col.database
    requests_col = db["video_requests"]
    index_col = db["channel_index"]

    bg_tasks = set()
    recent_welcomes = {}
    group_ai_history = {}
    last_ai_ts_map = {}

    def _get_videos_col():
        col = getattr(ctx, "videos_col", None)
        if col is None:
            col = main_ns.get("videos_col")
        if col is not None:
            return col
        return db["videos"]

    async def _get_cfg() -> dict:
        fn = main_ns.get("get_cached_settings")
        if callable(fn):
            try:
                return await fn()
            except Exception:
                pass
        return await ctx.get_settings()

    async def _get_bot_uname() -> str:
        uname = (main_ns.get("BOT_USERNAME") or getattr(ctx, "bot_username", "") or "").strip()
        if not uname:
            try:
                me = await ctx.bot.get_me()
                uname = (me.username or "").strip()
                main_ns["BOT_USERNAME"] = uname
            except Exception:
                uname = ""
        return uname

    def _schedule_delete(chat_id: int, msg_ids: list, delay_sec: int):
        if delay_sec <= 0 or not msg_ids:
            return

        async def _worker():
            try:
                await asyncio.sleep(delay_sec)
                for mid in msg_ids:
                    try:
                        await ctx.bot.delete_message(chat_id=chat_id, message_id=mid)
                    except Exception:
                        pass
            except asyncio.CancelledError:
                pass

        task = asyncio.create_task(_worker())
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)

    async def _is_group_admin(chat_id: int, user_id: int) -> bool:
        if user_id in ctx.ADMIN_IDS:
            return True
        try:
            member = await ctx.bot.get_chat_member(chat_id, user_id)
            return getattr(member, "status", "") in ("administrator", "creator")
        except Exception:
            return False

    def _is_adult_doc(v: dict) -> bool:
        if v.get("is_18") or v.get("is_adult") or v.get("is_18_plus"):
            return True
        cat = str(v.get("category_name") or "")
        return bool(_ADULT_RE.search(cat))

    def _format_video_meta(v: dict) -> str:
        parts = v.get("parts", [])
        parts_count = len(parts)
        ctype = v.get("content_type", "video")
        cat = str(v.get("category_name") or "").strip()
        cat_txt = f"📂 {html.escape(cat)}" if cat else ""

        if ctype == "movie":
            quals = [html.escape(str(q)) for q in dict.fromkeys(p.get("quality") for p in parts if p.get("quality"))]
            info = f"🎞️ {' • '.join(quals) if quals else f'{parts_count} Files'}"
        elif ctype == "series":
            seasons = sorted({p.get("season", 0) for p in parts if p.get("season", 0) > 0})
            if seasons:
                s_str = f"S{seasons[0]:02d}" if len(seasons) == 1 else f"S{seasons[0]:02d}-S{seasons[-1]:02d}"
                info = f"📺 {s_str} ({parts_count} Episodes)"
            else:
                info = f"📺 {parts_count} Episodes"
        else:
            info = f"🎞️ {parts_count} Parts"

        return f"{cat_txt} • {info}" if cat_txt else info

    def _short_btn_label(idx: int, v: dict) -> str:
        sn = f"#{v['serial_num']:02d} " if v.get("serial_num") else ""
        t_raw = str(v.get("title", "Untitled")).strip()
        cat = str(v.get("category_name") or "").strip()
        combined = f"{sn}{t_raw} [{cat}]" if (cat and cat.lower() not in t_raw.lower()) else f"{sn}{t_raw}"
        if len(combined) > 36:
            combined = combined[:35] + "…"
        return f"🟢 {idx}. {combined}"

    def _msg_jump_url(chat_id: int, message_id: int) -> str:
        s = str(chat_id)
        if s.startswith("-100"):
            return f"https://t.me/c/{s[4:]}/{message_id}"
        return ""

    async def _extract_movie_name_if_sentence(raw_text: str, cfg: dict) -> str:
        """বাক্যের ভেতর মুভির নাম লুকানো থাকলে (যেমন 'ভাই পুস্পা ২ হবে?') শুধু সেই নাম বের করে; কোনো নতুন সাজেশন বানায় না।"""
        txt = raw_text.strip()
        words = txt.split()
        if len(words) <= 3 and not _MOVIE_ASK_HINTS.search(txt):
            return ""
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai):
            return ""
        p = (
            "Does this message ask for a specific movie, drama, or web-series title? "
            "If YES, reply ONLY with that clean title in English (1 to 5 words, no extra words). "
            "If NO (casual chat or general question), reply exactly: NONE"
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

    async def _search_videos(query_text: str) -> list:
        """সার্ভারের প্রকাশিত মুভি ডাটাবেস থেকে ওই মুভিরই সব ভার্সন (English/Hindi/Bangla) আনবে।"""
        vcol = _get_videos_col()
        q_raw = re.sub(r"\s+", " ", query_text).translate(_BN_DIGITS).strip()
        if not q_raw:
            return []

        base_f = {"is_published": {"$ne": False}}

        # সিরিয়াল নম্বর (#12 বা 12) দিয়ে খুঁজলে
        m_ser = re.match(r"^#?(\d{1,5})$", q_raw)
        if m_ser:
            doc = await vcol.find_one({**base_f, "serial_num": int(m_ser.group(1))})
            return [doc] if doc else []

        q_mapped = _map_aliases(q_raw)
        found_map = {}

        def _collect(docs: list):
            for d in docs:
                k = str(d.get("_id"))
                if k not in found_map:
                    found_map[k] = d

        for q_cand in dict.fromkeys([q_raw, q_mapped]):
            if not q_cand:
                continue
            tokens_raw = [t for t in re.split(r"[\s\-_.:()]+", q_cand) if t]
            if tokens_raw:
                flex_pattern = r"[\s\-_.:()]*".join(re.escape(t) for t in tokens_raw)
                try:
                    cur = vcol.find({**base_f, "title": {"$regex": flex_pattern, "$options": "i"}}).limit(10)
                    _collect(await cur.to_list(length=10))
                except Exception as e:
                    print(f"[GRG Search Warn 1] {e}")

            cleaned = _FILLER_NOISE.sub(" ", q_cand)
            cleaned = re.sub(r"[^\w\s\u0980-\u09FF]", " ", cleaned)
            words = [w for w in cleaned.split() if len(w) >= 2 or w.isdigit()]
            if words:
                try:
                    and_title = [{
                        "title": {"$regex": rf"\b{re.escape(w)}\b" if w.isascii() else re.escape(w), "$options": "i"}
                    } for w in words[:6]]
                    cur2 = vcol.find({**base_f, "$and": and_title}).limit(10)
                    _collect(await cur2.to_list(length=10))
                except Exception as e:
                    print(f"[GRG Search Warn 2] {e}")

                if len(words) >= 2 and len(found_map) < 8:
                    try:
                        and_both = [{
                            "$or": [
                                {"title": {"$regex": re.escape(w), "$options": "i"}},
                                {"category_name": {"$regex": re.escape(w), "$options": "i"}}
                            ]
                        } for w in words[:6]]
                        cur3 = vcol.find({**base_f, "$and": and_both}).limit(10)
                        _collect(await cur3.to_list(length=10))
                    except Exception as e:
                        print(f"[GRG Search Warn 3] {e}")

        results = list(found_map.values())
        if not results:
            return []

        q_low = q_mapped.lower()

        def _score(doc: dict):
            t = str(doc.get("title", "")).lower().strip()
            if t == q_low:
                rank = 0
            elif t.startswith(q_low):
                rank = 1
            elif q_low in t:
                rank = 2
            else:
                rank = 3
            return (rank, len(t), -int(doc.get("serial_num") or 0))

        results.sort(key=_score)
        return results[:8]

    async def _build_server_ai_context(uid: int, cfg: dict, p_cfg: dict) -> tuple:
        """পুরো সার্ভার (videos, vip_earn_hub, users_col) থেকে AI-এর জন্য লাইভ কনটেক্সট তৈরি করে।"""
        vcol = _get_videos_col()
        base_f = {"is_published": {"$ne": False}}
        if p_cfg.get("block_18_in_group", False):
            base_f["is_18"] = {"$ne": True}

        tot_v = 0
        latest_cards = []
        try:
            tot_v = await vcol.count_documents(base_f)
            latest_cards = await vcol.find(base_f, {"serial_num": 1, "title": 1, "category_name": 1}).sort("created_at", -1).limit(5).to_list(5)
        except Exception:
            pass

        latest_str = ", ".join(f"#{d.get('serial_num', 0):02d} {d.get('title', '')}" for d in latest_cards) or "Available in bot"

        p_confs = cfg.get("plugins_config") or {}
        veh_cfg = p_confs.get("vip_earn_hub") or {}
        vip_plans = str(veh_cfg.get("vip_plans") or "1:80:Starter, 3:200:Popular, 7:420:Weekly, 30:1500:Monthly").strip()
        star_packs = str(veh_cfg.get("star_packs") or "15:60, 35:160, 75:400, 150:900").strip()

        u_doc = await ctx.users_col.find_one({"user_id": uid}, {"coins": 1, "vip_until": 1}) or {}
        u_coins = int(u_doc.get("coins") or 0)
        vip_until = u_doc.get("vip_until")
        is_vip = False
        if vip_until:
            vu = vip_until.replace(tzinfo=timezone.utc) if vip_until.tzinfo is None else vip_until
            is_vip = vu > datetime.now(timezone.utc)

        user_stat = f"Coins={u_coins}, VIP={'Active' if is_vip else 'Free'}"
        return tot_v, latest_str, vip_plans, star_packs, user_stat, latest_cards

    async def _run_group_ai_reply(message: types.Message, raw_text: str, cfg: dict, p_cfg: dict, bot_uname: str, is_admin: bool):
        chat_id = message.chat.id
        uid = message.from_user.id
        u_name = (message.from_user.first_name or "বন্ধু").strip()[:24]

        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        bot_style = (cfg.get("ai_bot_style") or "মিষ্টি, মজার ও রোমান্টিক").strip()

        p_confs = cfg.get("plugins_config") or {}
        abm_cfg = p_confs.get("ai_bot_master") or {}
        extra_abm = str(abm_cfg.get("extra_ai_rules") or "").strip()
        extra_grp = str(p_cfg.get("extra_group_ai_rules") or "").strip()

        if not keys or not callable(call_ai):
            return None, []

        tot_v, latest_str, vip_plans, star_packs, user_stat, latest_docs = await _build_server_ai_context(uid, cfg, p_cfg)
        now_bd = datetime.now(BD_TZ).strftime("%I:%M %p")

        hist = group_ai_history.setdefault(chat_id, deque(maxlen=12))
        hist.append({"role": "user", "content": f"[{u_name}]: {raw_text}"})

        sys_p = (
            f"You are '{bot_name}', a warm, witty, charming Bangladeshi girl & smart assistant managing the Telegram Movie Request Group.\n"
            f"Style: {bot_style}. {extra_abm} {extra_grp}\n"
            f"LIVE SERVER INFO (REAL DATA ONLY):\n"
            f"- BD Time: {now_bd}\n"
            f"- Total Published Movies/Series on Server: {tot_v}\n"
            f"- Latest 5 Uploads: [{latest_str}]\n"
            f"- VIP Plans (days:coins:label): [{vip_plans}]\n"
            f"- Telegram Stars Coin Packs (stars:coins): [{star_packs}]\n"
            f"- Current User ({u_name}) Status: [{user_stat}]\n"
            "STRICT RULES:\n"
            "1) Reply in natural spoken Bangladeshi Bengali (1-3 short, fun/friendly lines). Never use markdown code blocks or external URLs!\n"
            "2) If user wants a specific movie, tell them to just type the clean English movie name in the group—NEVER invent fake movie links.\n"
            "3) If user asks about their coins/VIP, latest movies, or how to watch/request/buy VIP with Telegram Stars, give the exact live info from above.\n"
            "4) In casual chat/jokes/greetings, be entertaining, playful & warm so users enjoy hanging out in the group!"
        )

        try:
            ai_txt, _, _ = await asyncio.wait_for(
                call_ai(keys, sys_p, list(hist), max_tokens=280, temperature=0.85),
                timeout=14.0
            )
        except Exception as e:
            print(f"[GRG AI Error] {e}")
            return None, []

        if not ai_txt:
            return None, []

        ai_txt = re.sub(r"https?://\S+", "", ai_txt).strip()
        ai_txt = re.sub(r"^\[.*?\]:\s*", "", ai_txt).strip()[:450]
        if ai_txt:
            hist.append({"role": "assistant", "content": ai_txt})

        show_latest_btns = bool(re.search(r"(?i)(নতুন\s*(?:কি|কী)|সর্বশেষ|latest|new\s*upload|কী\s*কী\s*মুভি)", raw_text))
        return ai_txt, (latest_docs[:3] if show_latest_btns else [])

    # ================= অটো-ফুলফিল: সার্ভারে মুভি আপলোড হলেই গ্রুপ রিকোয়েস্ট সম্পন্ন হবে =================
    async def _auto_fulfill_on_upload(video_doc: dict):
        title = str(video_doc.get("title") or "").strip()
        vid_id = str(video_doc.get("_id") or "").strip()
        if not title or not vid_id:
            return

        pending = await ctx.get_data("group_request_guard", "pending_req_ids", []) or []
        if not pending:
            return

        t_norm = _clean_words_text(_map_aliases(title))
        t_words = set(t_norm.split())
        if not t_words:
            return

        bot_uname = await _get_bot_uname()
        _, p_cfg = await ctx.get_plugin_config("group_request_guard")
        del_sec = max(60, int(p_cfg.get("auto_delete_found_min") or 15) * 60)

        for rid in list(pending):
            rdata = await ctx.get_data("group_request_guard", f"req_{rid}")
            if not rdata or rdata.get("status") != "pending":
                continue

            q_norm = _clean_words_text(_map_aliases(rdata.get("query", "")))
            q_cleaned = _FILLER_NOISE.sub(" ", q_norm).strip()
            q_words = {w for w in q_cleaned.split() if len(w) >= 2 or w.isdigit()}
            if not q_words:
                continue

            if q_words.issubset(t_words) or q_cleaned in t_norm:
                rdata["status"] = "done"
                await ctx.set_data("group_request_guard", f"req_{rid}", rdata)

                u_mention = f'<a href="tg://user?id={rdata["user_id"]}">{html.escape(rdata.get("user_name", "User"))}</a>'
                sn = f"#{video_doc['serial_num']:02d} " if video_doc.get("serial_num") else ""
                watch_url = f"https://t.me/{bot_uname}?start=vid_{vid_id}" if bot_uname else ""
                grp_kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🟢 Watch Now", url=watch_url)
                ]]) if watch_url else None

                try:
                    await ctx.bot.edit_message_text(
                        chat_id=rdata["chat_id"],
                        message_id=rdata["bot_msg_id"],
                        text=(
                            f"✅ <b>সুখবর! রিকোয়েস্ট করা মুভিটি আপলোড হয়েছে 🎉</b>\n\n"
                            f"🎬 <b>{sn}{html.escape(title)}</b>\n"
                            f"👤 {u_mention}, নিচের বাটনে চাপ দিয়ে এখনই দেখুন:"
                        ),
                        parse_mode="HTML",
                        reply_markup=grp_kb
                    )
                    _schedule_delete(rdata["chat_id"], [rdata["bot_msg_id"], rdata["user_msg_id"]], del_sec)
                except Exception as e_ed:
                    print(f"[GRG AutoFulfill Group Edit Warn] {e_ed}")

                try:
                    await ctx.bot.send_message(
                        chat_id=rdata["user_id"],
                        text=f"🎉 আপনার গ্রুপে রিকোয়েস্ট করা <b>{sn}{html.escape(title)}</b> সার্ভারে আপলোড হয়েছে!",
                        parse_mode="HTML",
                        reply_markup=grp_kb
                    )
                except Exception:
                    pass

    def _ensure_notify_wrapped():
        cur_fn = main_ns.get("send_channel_notification")
        if callable(cur_fn) and not getattr(cur_fn, "_grg_wrapped", False):
            async def wrapped_send_notif(video_doc: dict):
                try:
                    await _auto_fulfill_on_upload(video_doc)
                except Exception as e:
                    print(f"[GRG Notify Hook Warn] {e}")
                return await cur_fn(video_doc)
            wrapped_send_notif._grg_wrapped = True
            main_ns["send_channel_notification"] = wrapped_send_notif

    async def _is_target_group_msg(message: types.Message) -> bool:
        if message.chat.type not in ("group", "supergroup"):
            return False
        enabled, p_cfg = await ctx.get_plugin_config("group_request_guard")
        if not enabled:
            return False
        allowed = _parse_group_ids(p_cfg.get("allowed_group_ids", ""))
        if allowed and message.chat.id not in allowed:
            return False
        return True

    async def _is_target_service_msg(message: types.Message) -> bool:
        if not (message.new_chat_members or message.left_chat_member):
            return False
        return await _is_target_group_msg(message)

    # ================= ১. অ্যাডমিন কমান্ড =================
    async def cmd_grg_status(message: types.Message):
        if not message.from_user or message.from_user.id not in ctx.ADMIN_IDS:
            return
        _ensure_notify_wrapped()
        enabled, p_cfg = await ctx.get_plugin_config("group_request_guard")
        g_ids = _parse_group_ids(p_cfg.get("allowed_group_ids", ""))
        if not g_ids and message.chat.type in ("group", "supergroup"):
            g_ids = {message.chat.id}

        vcol = _get_videos_col()
        try:
            v_count = await vcol.count_documents({"is_published": {"$ne": False}})
            db_info = f"<code>{html.escape(vcol.name)}</code> ({v_count} টি প্রকাশিত)"
        except Exception:
            db_info = f"<code>{html.escape(vcol.name)}</code>"

        cfg = await _get_cfg()
        loaded = main_ns.get("LOADED_PLUGINS") or {}
        has_ai_keys = bool(cfg.get("groq_api_keys"))
        ai_name = str(cfg.get("ai_bot_name") or "তানহা")
        ai_st = f"✅ {html.escape(ai_name)} Ready" if (p_cfg.get("enable_group_ai", True) and has_ai_keys) else "⚠️ API Key/Off"
        dbm_st = "✅ Connected" if "smart_db_matcher" in loaded else "⚪ Not Loaded"
        mcn_st = "✅ Connected" if "multi_channel_notify" in loaded else "⚪ Not Loaded"
        hook_txt = "Priority Hook ✅" if hooked_dp else "Router Mode"

        chat_del = max(1, int(p_cfg.get("chat_auto_delete_min") or 5))
        found_del = max(1, int(p_cfg.get("auto_delete_found_min") or 15))

        header = (
            f"🛡️ <b>Group Auto-Manager v3.0</b> ({hook_txt})\n"
            f"• স্ট্যাটাস: {'✅ Active' if enabled else '❌ Disabled'} | AI: {ai_st}\n"
            f"• মুভি DB: {db_info}\n"
            f"• Smart DB Matcher: {dbm_st} | Multi-Channel: {mcn_st}\n"
            f"• অটো-ডিলিট: আড্ডা {chat_del} মি. | মুভি {found_del} মি. | রিকোয়েস্ট থাকবে\n"
        )

        if not g_ids:
            await message.reply(header + "\nকোনো Group ID সেট করা নেই।", parse_mode="HTML")
            return

        me = await ctx.bot.get_me()
        lines = [header]
        for gid in g_ids:
            try:
                chat = await ctx.bot.get_chat(gid)
                member = await ctx.bot.get_chat_member(gid, me.id)
                st = getattr(member, "status", "")
                can_del = getattr(member, "can_delete_messages", False) or st == "creator"
                can_res = getattr(member, "can_restrict_members", False) or st == "creator"
                lines.append(
                    f"• <b>{html.escape(chat.title or str(gid))}</b> (<code>{gid}</code>)\n"
                    f"  └ Admin: {'✅' if st in ('administrator', 'creator') else '❌'} | "
                    f"Delete: {'✅' if can_del else '❌'} | Restrict: {'✅' if can_res else '❌'}"
                )
            except Exception as ex:
                lines.append(f"• <code>{gid}</code>: ❌ অ্যাক্সেস নেই ({html.escape(str(ex)[:50])})")

        await message.reply("\n".join(lines), parse_mode="HTML")

    async def cmd_req_list(message: types.Message):
        if not message.from_user or message.from_user.id not in ctx.ADMIN_IDS:
            return
        pending = await ctx.get_data("group_request_guard", "pending_req_ids", []) or []
        if not pending:
            await message.reply("✅ বর্তমানে কোনো পেন্ডিং গ্রুপ রিকোয়েস্ট নেই!")
            return
        lines = ["📩 <b>পেন্ডিং গ্রুপ মুভি রিকোয়েস্ট তালিকা:</b>\n"]
        shown = 0
        for rid in pending[-20:]:
            rdata = await ctx.get_data("group_request_guard", f"req_{rid}")
            if rdata and rdata.get("status") == "pending":
                shown += 1
                jump = rdata.get("jump_url", "")
                lnk = f' — <a href="{html.escape(jump)}">গ্রুপে দেখুন</a>' if jump else ""
                lines.append(
                    f"{shown}. <b>{html.escape(rdata['query'])}</b> "
                    f"(চাইছে: {html.escape(rdata.get('user_name', 'User'))}){lnk}"
                )
        if shown == 0:
            await message.reply("✅ সব রিকোয়েস্ট ইতিমধ্যেই সম্পন্ন হয়েছে!")
            return
        await message.reply("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)

    # ================= ২. জয়েন / লেফট ক্লিনার ও ওয়েলকাম =================
    async def on_group_service_msg(message: types.Message):
        _, p_cfg = await ctx.get_plugin_config("group_request_guard")

        if p_cfg.get("delete_join_left", True):
            try:
                await message.delete()
            except Exception:
                pass

        if message.new_chat_members and p_cfg.get("welcome_enabled", True):
            now = time.time()
            names = []
            for m in message.new_chat_members:
                if m.is_bot:
                    continue
                key = (message.chat.id, m.id)
                if now - recent_welcomes.get(key, 0) < 30:
                    continue
                recent_welcomes[key] = now
                names.append(f'<a href="tg://user?id={m.id}">{html.escape(m.first_name or "বন্ধু")}</a>')

            if len(recent_welcomes) > 1000:
                recent_welcomes.clear()

            if names:
                mention_str = ", ".join(names)
                custom_wel = str(p_cfg.get("welcome_text") or "").strip()
                if custom_wel:
                    wel_text = custom_wel.replace("{name}", mention_str)
                else:
                    cfg = await _get_cfg()
                    bot_name = str(cfg.get("ai_bot_name") or "তানহা").strip()
                    wel_text = (
                        f"👋 স্বাগতম {mention_str}!\n\n"
                        f"🎬 <b>মুভি বা সিরিজ পেতে:</b> গ্রুপে শুধু সঠিক ইংরেজি নাম লিখুন (যেমন: <code>Pushpa 2</code> বা <code>Mirzapur</code>)।\n"
                        f"• সার্ভারে থাকলে সব ভার্সনসহ <b>Watch Now</b> লিংক পাবেন, না থাকলে <b>Request</b> বাটনে চাপ দেবেন।\n"
                        f"🤖 <b>আড্ডা ও সাহায্য:</b> যেকোনো কথা বা প্রশ্ন করতে <b>{html.escape(bot_name)}</b>-কে ডাকুন!\n\n"
                        f"💬 <i>আড্ডার মেসেজ ৫ মিনিট পর অটো ডিলিট হবে। দয়া করে কোনো লিংক শেয়ার করবেন না।</i>"
                    )
                try:
                    sent = await ctx.bot.send_message(
                        chat_id=message.chat.id,
                        text=wel_text,
                        parse_mode="HTML"
                    )
                    del_sec = max(0, int(p_cfg.get("welcome_delete_sec") or 120))
                    _schedule_delete(message.chat.id, [sent.message_id], del_sec)
                except Exception as e:
                    print(f"[GRG Welcome Warn] {e}")

    # ================= ৩. অ্যান্টি-লিংক + AI চ্যাট + মুভি সার্চ =================
    async def on_group_message(message: types.Message):
        if not message.from_user or message.from_user.is_bot:
            return
        if message.sender_chat or getattr(message, "is_automatic_forward", False):
            return

        _ensure_notify_wrapped()
        _, p_cfg = await ctx.get_plugin_config("group_request_guard")
        cfg = await _get_cfg()

        uid = message.from_user.id
        chat_id = message.chat.id
        is_admin = await _is_group_admin(chat_id, uid)
        bot_uname = await _get_bot_uname()
        bot_name = str(cfg.get("ai_bot_name") or "তানহা").strip()

        warn_limit = max(1, int(p_cfg.get("warn_limit") or 3))
        mute_mins = max(1, int(p_cfg.get("mute_minutes") or 20))
        del_warn_sec = max(15, min(90, int(p_cfg.get("welcome_delete_sec") or 60)))
        chat_del_sec = max(60, int(p_cfg.get("chat_auto_delete_min") or 5) * 60)
        found_del_sec = max(60, int(p_cfg.get("auto_delete_found_min") or 15) * 60)

        # --- ধাপ ক: অ্যাডমিন না হলে লিংক ও খারাপ শব্দ চেক ---
        if not is_admin:
            link_cnt = _extract_link_count(message, bot_uname)
            raw_for_bad = (message.text or message.caption or "").lower()
            bad_words = _parse_bad_words(p_cfg.get("bad_words", ""))
            has_bad_word = any(
                re.search(rf"(?<![a-z0-9]){re.escape(bw)}(?![a-z0-9])", raw_for_bad)
                for bw in bad_words
            ) if (bad_words and raw_for_bad) else False

            if link_cnt > 0 or has_bad_word:
                try:
                    await message.delete()
                except Exception as e_del:
                    print(f"[GRG Delete Warn] {e_del}")

                instant_multi = bool(p_cfg.get("multi_link_instant_mute", True))
                w_key = f"warn_{chat_id}_{uid}"
                w_data = await ctx.get_data("group_request_guard", w_key, {}) or {}
                if time.time() - float(w_data.get("ts") or 0) > 86400:
                    warns = 0
                else:
                    warns = int(w_data.get("count") or 0)

                warns += 1
                user_mention = f'<a href="tg://user?id={uid}">{html.escape(message.from_user.first_name or "ইউজার")}</a>'

                should_mute = (link_cnt > 0 and instant_multi and link_cnt >= 2) or (warns >= warn_limit)
                if should_mute:
                    await ctx.set_data("group_request_guard", w_key, {"count": 0, "ts": time.time()})
                    if link_cnt >= 2 and instant_multi:
                        reason = "একসাথে একাধিক লিংক শেয়ার"
                    elif has_bad_word and link_cnt == 0:
                        reason = f"{warn_limit} বার নিষিদ্ধ শব্দ ব্যবহার"
                    else:
                        reason = f"{warn_limit} বার লিংক শেয়ার"
                    try:
                        await ctx.bot.restrict_chat_member(
                            chat_id=chat_id,
                            user_id=uid,
                            permissions=ChatPermissions(can_send_messages=False),
                            until_date=datetime.now(timezone.utc) + timedelta(minutes=mute_mins)
                        )
                        mute_msg = await ctx.bot.send_message(
                            chat_id=chat_id,
                            text=(
                                f"🔇 {user_mention}-কে <b>{reason}</b> করার কারণে "
                                f"<b>{mute_mins} মিনিটের</b> জন্য মিউট (Restrict) করা হয়েছে।\n"
                                f"⏳ {mute_mins} মিনিট পর অটোমেটিক আবার মেসেজ করতে পারবেন।"
                            ),
                            parse_mode="HTML"
                        )
                        _schedule_delete(chat_id, [mute_msg.message_id], min(del_warn_sec, 120))
                    except Exception as e_mute:
                        print(f"[GRG Mute Warn] {e_mute}")
                else:
                    await ctx.set_data("group_request_guard", w_key, {"count": warns, "ts": time.time()})
                    rule_txt = "নিষিদ্ধ শব্দ ব্যবহার করা সম্পূর্ণ নিষেধ!" if (has_bad_word and link_cnt == 0) else "যেকোনো ধরনের লিংক শেয়ার করা সম্পূর্ণ নিষেধ!"
                    warn_msg = await ctx.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"⚠️ প্রিয় {user_mention}, এই গ্রুপে {rule_txt}\n"
                            f"অনুগ্রহ করে শুধু মুভি/সিরিজের নাম লিখুন। (সতর্কতা: <b>{warns}/{warn_limit}</b>)"
                        ),
                        parse_mode="HTML"
                    )
                    _schedule_delete(chat_id, [warn_msg.message_id], del_warn_sec)
                return

        raw_text = (message.text or "").strip()
        if not raw_text:
            if not is_admin:
                _schedule_delete(chat_id, [message.message_id], chat_del_sec)
            return

        if raw_text.startswith("/"):
            return

        # --- ধাপ খ: AI কথাবার্তা vs মুভি সার্চ শনাক্ত করা ---
        is_reply_to_bot = bool(
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
            and (not bot_uname or (message.reply_to_message.from_user.username or "").lower() == bot_uname.lower())
        )

        is_chat_mode = _is_pure_chat_or_question(raw_text, bot_name, bot_uname, is_reply_to_bot)
        matches = []
        used_query = raw_text

        # যদি স্পষ্ট আড্ডা/বটের সাথে কথা না হয়, আগে আসল মুভি ডাটাবেসে খুঁজবে
        if not is_chat_mode:
            matches = await _search_videos(raw_text)
            if not matches and len(raw_text.split()) >= 3:
                extracted = await _extract_movie_name_if_sentence(raw_text, cfg)
                if extracted:
                    matches = await _search_videos(extracted)
                    used_query = extracted

        # --- ধাপ গ: আসল মুভি পাওয়া গেলে সব ভার্সন দেখাবে (১৫ মি. অটো-ডিলিট) ---
        if matches:
            block_18 = bool(p_cfg.get("block_18_in_group", False))
            if block_18:
                safe_matches = [m for m in matches if not _is_adult_doc(m)]
                if not safe_matches:
                    kb = InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(text="🔞 বট ইনবক্সে দেখুন", url=f"https://t.me/{bot_uname}")
                    ]]) if bot_uname else None
                    try:
                        sent = await message.reply(
                            "🔞 এই কন্টেন্টটি নিরাপত্তার জন্য গ্রুপে দেখানো যাবে না।\n"
                            "অনুগ্রহ করে নিচের বাটন থেকে বটের ইনবক্স / মিনি অ্যাপে সার্চ করে দেখুন:",
                            reply_markup=kb
                        )
                        _schedule_delete(chat_id, [sent.message_id, message.message_id], chat_del_sec)
                    except Exception:
                        pass
                    return
                matches = safe_matches

            if len(matches) == 1:
                v = matches[0]
                vid_id = str(v["_id"])
                sn = f"#{v['serial_num']:02d} • " if v.get("serial_num") else ""
                title = html.escape(str(v.get("title", "Untitled")))
                meta = _format_video_meta(v)
                reply_txt = (
                    f"🎬 <b>{sn}{title}</b>\n"
                    f"{meta}\n\n"
                    f"✅ মুভিটি আমাদের সার্ভারে পাওয়া গেছে! নিচের বাটনে চাপ দিয়ে দেখুন:"
                )
                btns = []
                if bot_uname:
                    btns.append([InlineKeyboardButton(
                        text="🟢 Watch Now",
                        url=f"https://t.me/{bot_uname}?start=vid_{vid_id}"
                    )])
                kb = InlineKeyboardMarkup(inline_keyboard=btns) if btns else None
            else:
                lines = [f"🔎 <b>'{html.escape(used_query)}'</b>-এর জন্য {len(matches)}টি ভার্সন/রেজাল্ট পাওয়া গেছে:\n"]
                btns = []
                for idx, v in enumerate(matches, 1):
                    vid_id = str(v["_id"])
                    t_raw = str(v.get("title", "Untitled"))
                    lines.append(f"{idx}. <b>{html.escape(t_raw)}</b>\n   <i>{_format_video_meta(v)}</i>")
                    if bot_uname:
                        btns.append([InlineKeyboardButton(
                            text=_short_btn_label(idx, v),
                            url=f"https://t.me/{bot_uname}?start=vid_{vid_id}"
                        )])
                reply_txt = "\n".join(lines)
                kb = InlineKeyboardMarkup(inline_keyboard=btns) if btns else None

            try:
                sent = await message.reply(reply_txt, parse_mode="HTML", reply_markup=kb)
                _schedule_delete(chat_id, [sent.message_id, message.message_id], found_del_sec)
            except Exception as e_rep:
                print(f"[GRG Reply Warn] {e_rep}")
            return

        # --- ধাপ ঘ: আড্ডা / প্রশ্ন হলে Gemini/Groq AI দিয়ে স্মার্ট ও মজার উত্তর (৫ মি. অটো-ডিলিট) ---
        if is_chat_mode:
            if p_cfg.get("enable_group_ai", True):
                now = time.time()
                cd = max(2, int(p_cfg.get("ai_cooldown_sec") or 4))
                # সরাসরি বটকে ট্যাগ/রিপ্লাই করলে বা প্রশ্ন করলে উত্তর দেবে
                should_respond = (
                    is_reply_to_bot
                    or (bot_uname and f"@{bot_uname.lower()}" in raw_text.lower())
                    or (bot_name and bot_name.lower() in raw_text.lower())
                    or _clean_words_text(raw_text) in (_GREETING_WORDS | _THANKS_WORDS)
                    or bool(_CHAT_OR_HELP_RE.search(raw_text))
                    or ("?" in raw_text)
                )
                if should_respond and (now - last_ai_ts_map.get(chat_id, 0) >= cd):
                    last_ai_ts_map[chat_id] = now
                    ai_txt, latest_docs = await _run_group_ai_reply(message, raw_text, cfg, p_cfg, bot_uname, is_admin)
                    if ai_txt:
                        btns = []
                        for ld in latest_docs:
                            if bot_uname:
                                btns.append([InlineKeyboardButton(
                                    text=f"🟢 #{ld.get('serial_num', 0):02d} {str(ld.get('title', ''))[:26]}",
                                    url=f"https://t.me/{bot_uname}?start=vid_{str(ld['_id'])}"
                                )])
                        if not btns and bot_uname and any(w in raw_text.lower() for w in ("vip", "ভিআইপি", "কয়েন", "coin", "স্টার", "star", "দেখ", "অ্যাপ")):
                            btns.append([InlineKeyboardButton(text="🤖 বট ওপেন করুন", url=f"https://t.me/{bot_uname}")])
                        kb = InlineKeyboardMarkup(inline_keyboard=btns) if btns else None
                        try:
                            sent = await message.reply(html.escape(ai_txt), parse_mode="HTML", reply_markup=kb)
                            del_ids = [sent.message_id] if is_admin else [sent.message_id, message.message_id]
                            _schedule_delete(chat_id, del_ids, chat_del_sec)
                            return
                        except Exception as e_ai_send:
                            print(f"[GRG AI Send Warn] {e_ai_send}")

            if not is_admin:
                _schedule_delete(chat_id, [message.message_id], chat_del_sec)
            return

        # --- ধাপ ঙ: মুভি সার্ভারে না থাকলে রিকোয়েস্ট মেসেজ (ডিলিট হবে না, অ্যাডমিনের জন্য থাকবে) ---
        req_id = uuid.uuid4().hex[:8]
        u_name = str(message.from_user.first_name or "User")
        u_mention = f'<a href="tg://user?id={uid}">{html.escape(u_name)}</a>'

        nf_text = (
            f"😔 দুঃখিত {u_mention}, <b>'{html.escape(used_query)}'</b> এখনো আমাদের সার্ভারে পাওয়া যায়নি।\n\n"
            f"📌 <b>রিকোয়েস্ট করার নিয়ম:</b> মুভি বা সিরিজের সঠিক ইংরেজি নাম ও সাল লিখুন (যেমন: <code>Pushpa 2 2024</code>)।\n"
            f"👇 নিচের বাটনে চাপ দিলে সরাসরি অ্যাডমিন ও ডাটাবেস সিস্টেমে রিকোয়েস্ট চলে যাবে:"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📩 অ্যাডমিনের কাছে রিকোয়েস্ট করুন", callback_data=f"grg:req:{req_id}")
        ]])
        try:
            sent = await message.reply(nf_text, parse_mode="HTML", reply_markup=kb)
            req_record = {
                "req_id": req_id,
                "query": used_query,
                "user_id": uid,
                "user_name": u_name,
                "username": message.from_user.username or "",
                "chat_id": chat_id,
                "chat_title": message.chat.title or "Request Group",
                "user_msg_id": message.message_id,
                "bot_msg_id": sent.message_id,
                "jump_url": _msg_jump_url(chat_id, sent.message_id),
                "status": "draft",
                "ts": time.time()
            }
            await ctx.set_data("group_request_guard", f"req_{req_id}", req_record)
        except Exception as e_nf:
            print(f"[GRG NotFound Warn] {e_nf}")

    # ================= ৪. রিকোয়েস্ট বাটন (Smart DB Matcher + Admin Sync) =================
    async def on_grg_callback(call: types.CallbackQuery):
        parts = call.data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        req_id = parts[2] if len(parts) > 2 else ""

        rdata = await ctx.get_data("group_request_guard", f"req_{req_id}")
        if not rdata:
            await call.answer("⚠️ এই রিকোয়েস্টটি আর পাওয়া যায়নি।", show_alert=True)
            return

        if action == "req":
            if call.from_user.id != rdata["user_id"] and call.from_user.id not in ctx.ADMIN_IDS:
                await call.answer("❌ যিনি খুঁজেছেন তিনি অথবা অ্যাডমিন রিকোয়েস্ট করতে পারবেন।", show_alert=True)
                return

            if rdata.get("status") != "draft":
                await call.answer("✅ এই রিকোয়েস্টটি আগেই পাঠানো হয়েছে!", show_alert=True)
                return

            rdata["status"] = "pending"
            await ctx.set_data("group_request_guard", f"req_{req_id}", rdata)

            pending_ids = await ctx.get_data("group_request_guard", "pending_req_ids", []) or []
            if req_id not in pending_ids:
                pending_ids.append(req_id)
                pending_ids = pending_ids[-100:]
                await ctx.set_data("group_request_guard", "pending_req_ids", pending_ids)

            u_mention = f'<a href="tg://user?id={rdata["user_id"]}">{html.escape(rdata["user_name"])}</a>'
            try:
                await call.message.edit_text(
                    f"📩 <b>রিকোয়েস্ট গ্রহণ করা হয়েছে!</b>\n\n"
                    f"🎬 <b>মুভি/সিরিজ:</b> {html.escape(rdata['query'])}\n"
                    f"👤 <b>অনুরোধকারী:</b> {u_mention}\n"
                    f"⏳ <i>আপলোড হওয়া মাত্রই অটোমেটিক এখানে লিংক চলে আসবে।</i>",
                    parse_mode="HTML",
                    reply_markup=None
                )
            except Exception:
                pass

            await call.answer("✅ রিকোয়েস্ট পাঠানো হয়েছে!", show_alert=True)

            # Smart DB Matcher চালু থাকলে মেইন video_requests-এ সেভ করবে যাতে DB Matcher নিজে থেকেই অ্যাডমিনকে কার্ড পাঠায়!
            loaded = main_ns.get("LOADED_PLUGINS") or {}
            dbm_active = False
            if "smart_db_matcher" in loaded:
                try:
                    en_dbm, _ = await ctx.get_plugin_config("smart_db_matcher")
                    dbm_active = bool(en_dbm)
                except Exception:
                    pass

            if dbm_active:
                try:
                    await requests_col.insert_one({
                        "user_id": int(rdata["user_id"]),
                        "name": f"{rdata['user_name']} (Group)",
                        "title": str(rdata["query"])[:120],
                        "source": "group",
                        "grg_req_id": req_id,
                        "created_at": datetime.now(timezone.utc)
                    })
                    return
                except Exception as e_ins:
                    print(f"[GRG DBM Insert Warn] {e_ins}")

            # Smart DB Matcher বন্ধ থাকলে প্লাগিন নিজেই অ্যাডমিনকে অ্যালার্ট দেবে
            uname_str = f"@{rdata['username']}" if rdata.get("username") else "নেই"
            jump = rdata.get("jump_url", "")
            admin_txt = (
                f"📩 <b>নতুন গ্রুপ মুভি রিকোয়েস্ট!</b>\n\n"
                f"🎬 <b>নাম:</b> <code>{html.escape(rdata['query'])}</code>\n"
                f"👤 <b>ইউজার:</b> {u_mention} ({html.escape(uname_str)})\n"
                f"💬 <b>গ্রুপ:</b> {html.escape(rdata.get('chat_title', 'Group'))}"
            )
            admin_btns = [
                [InlineKeyboardButton(text="✅ আপলোড সম্পন্ন (গ্রুপে জানাও)", callback_data=f"grg:done:{req_id}")],
                [InlineKeyboardButton(text="❌ বাতিল / পাওয়া যায়নি", callback_data=f"grg:rej:{req_id}")]
            ]
            if jump:
                admin_btns.append([InlineKeyboardButton(text="🔗 গ্রুপ মেসেজ দেখুন", url=jump)])
            admin_kb = InlineKeyboardMarkup(inline_keyboard=admin_btns)

            for aid in ctx.ADMIN_IDS:
                try:
                    await ctx.bot.send_message(chat_id=aid, text=admin_txt, parse_mode="HTML", reply_markup=admin_kb)
                except Exception:
                    pass

        elif action in ("done", "rej"):
            if call.from_user.id not in ctx.ADMIN_IDS:
                await call.answer("❌ শুধুমাত্র অ্যাডমিন এটি ব্যবহার করতে পারবেন।", show_alert=True)
                return

            if rdata.get("status") in ("done", "rejected"):
                await call.answer("এই রিকোয়েস্টটি আগেই সম্পন্ন করা হয়েছে।")
                return

            is_done = (action == "done")
            rdata["status"] = "done" if is_done else "rejected"
            await ctx.set_data("group_request_guard", f"req_{req_id}", rdata)

            _, p_cfg = await ctx.get_plugin_config("group_request_guard")
            del_sec = max(60, int(p_cfg.get("auto_delete_found_min") or 15) * 60)

            bot_uname = await _get_bot_uname()
            u_mention = f'<a href="tg://user?id={rdata["user_id"]}">{html.escape(rdata["user_name"])}</a>'

            if is_done:
                grp_txt = (
                    f"✅ <b>রিকোয়েস্ট সম্পন্ন হয়েছে!</b>\n\n"
                    f"🎬 <b>{html.escape(rdata['query'])}</b> আপলোড করা হয়েছে 🎉\n"
                    f"👤 {u_mention}, এখন গ্রুপে বা বটে সার্চ করে দেখে নিন!"
                )
                grp_kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🤖 বটে গিয়ে দেখুন", url=f"https://t.me/{bot_uname}")
                ]]) if bot_uname else None
            else:
                grp_txt = (
                    f"❌ <b>দুঃখিত {u_mention}!</b>\n"
                    f"<b>'{html.escape(rdata['query'])}'</b> মুভি/সিরিজটি এই মুহূর্তে আপলোড করা সম্ভব হয়নি।"
                )
                grp_kb = None

            try:
                await ctx.bot.edit_message_text(
                    chat_id=rdata["chat_id"],
                    message_id=rdata["bot_msg_id"],
                    text=grp_txt,
                    parse_mode="HTML",
                    reply_markup=grp_kb
                )
                _schedule_delete(rdata["chat_id"], [rdata["bot_msg_id"], rdata["user_msg_id"]], del_sec)
            except Exception as e_ed:
                print(f"[GRG Admin Edit Warn] {e_ed}")

            if is_done:
                try:
                    await ctx.bot.send_message(
                        chat_id=rdata["user_id"],
                        text=f"🎉 আপনার রিকোয়েস্ট করা <b>{html.escape(rdata['query'])}</b> আপলোড করা হয়েছে! এখন বটে সার্চ করে দেখতে পারেন।",
                        parse_mode="HTML",
                        reply_markup=grp_kb
                    )
                except Exception:
                    pass

            try:
                st_label = "✅ আপলোড সম্পন্ন বলে গ্রুপে জানানো হয়েছে!" if is_done else "❌ বাতিল করা হয়েছে।"
                await call.message.edit_text(
                    f"{st_label}\n🎬 <b>{html.escape(rdata['query'])}</b>",
                    parse_mode="HTML",
                    reply_markup=None
                )
            except Exception:
                pass
            await call.answer("সফল হয়েছে!")

    # ================= হ্যান্ডলার ও সার্ভার হুক রেজিস্ট্রেশন =================
    root_dp = main_ns.get("dp")
    if not isinstance(root_dp, Dispatcher):
        root_dp = next((v for v in main_ns.values() if isinstance(v, Dispatcher)), None)

    hooked_dp = False
    if root_dp is not None:
        try:
            def _reg_front(observer, items):
                added = []
                for cb, flts in items:
                    before = len(observer.handlers)
                    observer.register(cb, *flts)
                    added.extend(observer.handlers[before:])
                    del observer.handlers[before:]
                observer.handlers[:0] = added

            _reg_front(root_dp.message, [
                (cmd_grg_status, (Command("grgstatus"),)),
                (cmd_req_list, (Command("reqlist"),)),
                (on_group_service_msg, (_is_target_service_msg,)),
                (on_group_message, (_is_target_group_msg,))
            ])
            _reg_front(root_dp.callback_query, [
                (on_grg_callback, (F.data.startswith("grg:"),))
            ])
            hooked_dp = True
            print("[GRG v3.0] Priority handlers hooked onto root Dispatcher.")
        except Exception as e_hook:
            print(f"[GRG Hook Warn] {e_hook}")

    if not hooked_dp:
        ctx.bot_router.message.register(cmd_grg_status, Command("grgstatus"))
        ctx.bot_router.message.register(cmd_req_list, Command("reqlist"))
        ctx.bot_router.message.register(on_group_service_msg, _is_target_service_msg)
        ctx.bot_router.message.register(on_group_message, _is_target_group_msg)
        ctx.bot_router.callback_query.register(on_grg_callback, F.data.startswith("grg:"))

    setup._ensure_notify_wrapped = _ensure_notify_wrapped


async def on_startup(ctx):
    if hasattr(setup, "_ensure_notify_wrapped"):
        async def _delayed_wrap():
            await asyncio.sleep(3)
            setup._ensure_notify_wrapped()
        asyncio.create_task(_delayed_wrap())
