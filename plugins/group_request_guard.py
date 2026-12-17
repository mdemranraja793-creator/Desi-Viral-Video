import re, html, asyncio, time, uuid
from datetime import datetime, timedelta, timezone
from aiogram import types, F, Dispatcher
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ChatPermissions

PLUGIN_META = {
    "id": "group_request_guard",
    "name": "🛡️ Request Group Auto-Manager",
    "version": "1.1",
    "description": "গ্রুপে অটো মুভি সার্চ, রিকোয়েস্ট সিস্টেম, ১৫ মিনিট অটো-ডিলিট (পেন্ডিং রিকোয়েস্ট বাদে), জয়েন মেসেজ ক্লিনার ও অ্যান্টি-লিংক ১৫-২০ মিনিট মিউট।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {
            "key": "allowed_group_ids",
            "label": "রিকোয়েস্ট গ্রুপ ID সমূহ (প্রতি লাইনে ১টি, যেমন: -1001234567890)",
            "type": "textarea",
            "default": ""
        },
        {
            "key": "delete_join_left",
            "label": "নতুন মেম্বার Join / Left সিস্টেম মেসেজ অটো হাইড (ডিলিট) করবে?",
            "type": "boolean",
            "default": True
        },
        {
            "key": "welcome_enabled",
            "label": "নতুন মেম্বার জয়েন করলে সুন্দর ওয়েলকাম ও গাইড মেসেজ পাঠাবে?",
            "type": "boolean",
            "default": True
        },
        {
            "key": "welcome_delete_sec",
            "label": "ওয়েলকাম ও ওয়ার্নিং মেসেজ কত সেকেন্ড পর ডিলিট হবে? (0 = ডিলিট হবে না)",
            "type": "number",
            "default": 120
        },
        {
            "key": "auto_delete_found_min",
            "label": "মুভি পাওয়া গেলে কত মিনিট পর মেসেজ অটো ডিলিট হবে? (রিকোয়েস্ট মেসেজ থাকবে)",
            "type": "number",
            "default": 15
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
        }
    ]
}

_CHAT_IGNORE_WORDS = {
    "hi", "hii", "hello", "hlw", "hy", "hey", "ok", "okay", "hmm", "hm", "yes", "no",
    "vai", "bhai", "bro", "sis", "apu", "thanks", "thank you", "tnx", "thnx", "ty",
    "welcome", "salam", "assalamu alaikum", "walaikum", "kemon achen", "kemon aso",
    "valo", "bhalo", "nice", "good", "wow", "lol", "haha", "admin", "help", "pls", "please",
    "হাই", "হ্যালো", "ভাই", "কেমন আছেন", "কেমন আছো", "ভালো", "ধন্যবাদ", "ওকে", "হুম",
    "আচ্ছা", "হ্যাঁ", "না", "সালাম", "আসসালামু আলাইকুম", "প্লিজ", "এডমিন", "অ্যাডমিন"
}

_FILLER_NOISE = re.compile(
    r"\b(full\s*movie|movie|movies|web\s*series|series|bangla|hindi|dubbed|link|please|pls|daw|den|chai|lagbe|upload|send|korben|koren)\b",
    re.IGNORECASE
)
_DOMAIN_RE = re.compile(
    r"(?:https?://\S+|www\.\S+|t\.me/\S+|telegram\.me/\S+|telegram\.dog/\S+|\b[a-z0-9-]{2,}\.(?:com|net|org|xyz|top|site|online|info|in|io|me|bd|tv|cc|club|vip|link|click|store|shop|app)\b(?:/\S*)?)",
    re.IGNORECASE
)
_MENTION_RE = re.compile(r"@[a-zA-Z0-9_]{4,}")


def _parse_group_ids(raw: str) -> set:
    ids = set()
    for part in re.split(r"[\s,;]+", str(raw or "").strip()):
        part = part.strip()
        if re.fullmatch(r"-?\d+", part):
            ids.add(int(part))
    return ids


def _looks_like_greeting(text: str) -> bool:
    clean = re.sub(r"[^\w\s\u0980-\u09FF]", " ", text.lower()).strip()
    clean = re.sub(r"\s+", " ", clean)
    if not clean or len(clean) < 2:
        return True
    if clean in _CHAT_IGNORE_WORDS:
        return True
    words = clean.split()
    if len(words) > 8 or len(clean) > 65:
        return True
    if all(w in _CHAT_IGNORE_WORDS for w in words):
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
    bg_tasks = set()
    recent_welcomes = {}
    cached_vcol = [None]

    async def _get_videos_col():
        if cached_vcol[0] is not None:
            return cached_vcol[0]

        for attr in ("videos_col", "movies_col", "video_col", "content_col"):
            col = getattr(ctx, attr, None) or main_ns.get(attr)
            if col is not None:
                cached_vcol[0] = col
                return col

        db = ctx.users_col.database
        try:
            names = await db.list_collection_names()
            for candidate in ("videos", "movies", "contents", "video", "movie"):
                if candidate in names:
                    cached_vcol[0] = db[candidate]
                    return cached_vcol[0]
        except Exception:
            pass

        cached_vcol[0] = db["videos"]
        return cached_vcol[0]

    async def _get_bot_uname() -> str:
        uname = main_ns.get("BOT_USERNAME") or ctx.bot_username
        if not uname:
            try:
                me = await ctx.bot.get_me()
                uname = me.username or ""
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

    async def _search_videos(query_text: str) -> list:
        vcol = await _get_videos_col()
        q1 = re.sub(r"\s+", " ", query_text).strip()
        if not q1:
            return []

        results = []
        try:
            cur = vcol.find({"title": {"$regex": re.escape(q1), "$options": "i"}}).limit(5)
            results = await cur.to_list(length=5)
        except Exception as e:
            print(f"[GRG Search Warn 1] {e}")

        if results:
            return results

        cleaned = _FILLER_NOISE.sub(" ", q1)
        cleaned = re.sub(r"[^\w\s\u0980-\u09FF]", " ", cleaned)
        words = [w for w in cleaned.split() if len(w) >= 2]
        if not words:
            return []

        try:
            and_conds = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words[:5]]
            cur2 = vcol.find({"$and": and_conds}).limit(5)
            results = await cur2.to_list(length=5)
        except Exception as e:
            print(f"[GRG Search Warn 2] {e}")

        return results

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

    def _msg_jump_url(chat_id: int, message_id: int) -> str:
        s = str(chat_id)
        if s.startswith("-100"):
            return f"https://t.me/c/{s[4:]}/{message_id}"
        return ""

    # ফিল্টার: শুধুমাত্র প্লাগিন চালু থাকলে এবং টার্গেট গ্রুপ হলে ম্যাচ করবে (নইলে মেইন বটে চলে যাবে)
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
        enabled, p_cfg = await ctx.get_plugin_config("group_request_guard")
        g_ids = _parse_group_ids(p_cfg.get("allowed_group_ids", ""))
        if not g_ids and message.chat.type in ("group", "supergroup"):
            g_ids = {message.chat.id}

        vcol = await _get_videos_col()
        try:
            v_count = await vcol.count_documents({})
            db_info = f"<code>{html.escape(vcol.name)}</code> ({v_count} টি কন্টেন্ট)"
        except Exception:
            db_info = f"<code>{html.escape(vcol.name)}</code>"

        hook_txt = "Priority Hook ✅" if hooked_dp else "Router Mode"

        if not g_ids:
            await message.reply(
                f"🛡️ <b>Group Guard স্ট্যাটাস:</b> {'✅ Active' if enabled else '❌ Disabled'} ({hook_txt})\n"
                f"🎬 <b>মুভি ডাটাবেস:</b> {db_info}\n"
                "কোনো Group ID সেট করা নেই।",
                parse_mode="HTML"
            )
            return

        me = await ctx.bot.get_me()
        lines = [
            f"🛡️ <b>Group Auto-Manager স্ট্যাটাস:</b> {'✅ Active' if enabled else '❌ Disabled'} ({hook_txt})",
            f"🎬 <b>মুভি ডাটাবেস:</b> {db_info}\n"
        ]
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
            await message.reply("✅ বর্তমানে কোনো পেন্ডিং মুভি রিকোয়েস্ট নেই!")
            return
        lines = ["📩 <b>পেন্ডিং মুভি রিকোয়েস্ট তালিকা:</b>\n"]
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
                wel_text = (
                    f"👋 স্বাগতম {mention_str}!\n\n"
                    f"🎬 <b>মুভি বা সিরিজ পেতে:</b> গ্রুপে শুধু সঠিক ইংরেজি নাম লিখুন (যেমন: <code>Pushpa 2</code> বা <code>Mirzapur</code>)।\n"
                    f"• আমাদের সার্ভারে থাকলে সাথে সাথেই <b>Watch Now</b> লিংক পেয়ে যাবেন।\n"
                    f"• না থাকলে নিচের <b>Request</b> বাটনে চাপ দেবেন, অ্যাডমিন আপলোড করে দেবেন।\n\n"
                    f"⚠️ <i>দয়া করে গ্রুপে কোনো ধরনের লিংক বা প্রমোশন শেয়ার করবেন না।</i>"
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

    # ================= ৩. অ্যান্টি-লিংক + অটো সার্চ + রিকোয়েস্ট =================
    async def on_group_message(message: types.Message):
        if not message.from_user or message.from_user.is_bot:
            return
        if message.sender_chat or getattr(message, "is_automatic_forward", False):
            return

        _, p_cfg = await ctx.get_plugin_config("group_request_guard")
        uid = message.from_user.id
        chat_id = message.chat.id
        is_admin = await _is_group_admin(chat_id, uid)
        bot_uname = await _get_bot_uname()

        # --- ধাপ ক: অ্যাডমিন না হলে লিংক চেক ---
        if not is_admin:
            link_cnt = _extract_link_count(message, bot_uname)
            if link_cnt > 0:
                try:
                    await message.delete()
                except Exception as e_del:
                    print(f"[GRG Delete Link Warn] {e_del}")

                warn_limit = max(1, int(p_cfg.get("warn_limit") or 3))
                mute_mins = max(1, int(p_cfg.get("mute_minutes") or 20))
                instant_multi = bool(p_cfg.get("multi_link_instant_mute", True))
                del_sec = max(15, int(p_cfg.get("welcome_delete_sec") or 60))

                w_key = f"warn_{chat_id}_{uid}"
                w_data = await ctx.get_data("group_request_guard", w_key, {}) or {}
                if time.time() - float(w_data.get("ts") or 0) > 86400:
                    warns = 0
                else:
                    warns = int(w_data.get("count") or 0)

                warns += 1
                user_mention = f'<a href="tg://user?id={uid}">{html.escape(message.from_user.first_name or "ইউজার")}</a>'

                should_mute = (instant_multi and link_cnt >= 2) or (warns >= warn_limit)
                if should_mute:
                    await ctx.set_data("group_request_guard", w_key, {"count": 0, "ts": time.time()})
                    reason = "একসাথে একাধিক লিংক শেয়ার" if (instant_multi and link_cnt >= 2) else f"{warn_limit} বার লিংক শেয়ার"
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
                        _schedule_delete(chat_id, [mute_msg.message_id], min(del_sec, 120))
                    except Exception as e_mute:
                        print(f"[GRG Mute Warn] {e_mute}")
                else:
                    await ctx.set_data("group_request_guard", w_key, {"count": warns, "ts": time.time()})
                    warn_msg = await ctx.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"⚠️ প্রিয় {user_mention}, এই গ্রুপে যেকোনো ধরনের লিংক শেয়ার করা সম্পূর্ণ নিষেধ!\n"
                            f"অনুগ্রহ করে শুধু মুভি/সিরিজের নাম লিখুন। (সতর্কতা: <b>{warns}/{warn_limit}</b>)"
                        ),
                        parse_mode="HTML"
                    )
                    _schedule_delete(chat_id, [warn_msg.message_id], min(del_sec, 60))
                return

        # --- ধাপ খ: অটো মুভি/সিরিজ সার্চ ---
        raw_text = (message.text or "").strip()
        if not raw_text or raw_text.startswith("/"):
            return
        if _looks_like_greeting(raw_text):
            return

        matches = await _search_videos(raw_text)
        del_found_sec = max(0, int(p_cfg.get("auto_delete_found_min") or 15)) * 60

        if matches:
            if len(matches) == 1:
                v = matches[0]
                vid_id = str(v["_id"])
                title = html.escape(str(v.get("title", "Untitled")))
                meta = _format_video_meta(v)
                reply_txt = (
                    f"🎬 <b>{title}</b>\n"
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
                lines = [f"🔎 <b>'{html.escape(raw_text)}'</b>-এর জন্য {len(matches)}টি রেজাল্ট পাওয়া গেছে:\n"]
                btns = []
                for idx, v in enumerate(matches, 1):
                    vid_id = str(v["_id"])
                    t_raw = str(v.get("title", "Untitled"))
                    t_short = (t_raw[:32] + "…") if len(t_raw) > 33 else t_raw
                    lines.append(f"{idx}. <b>{html.escape(t_raw)}</b>\n   <i>{_format_video_meta(v)}</i>")
                    if bot_uname:
                        btns.append([InlineKeyboardButton(
                            text=f"🟢 {idx}. {t_short}",
                            url=f"https://t.me/{bot_uname}?start=vid_{vid_id}"
                        )])
                reply_txt = "\n".join(lines)
                kb = InlineKeyboardMarkup(inline_keyboard=btns) if btns else None

            try:
                sent = await message.reply(reply_txt, parse_mode="HTML", reply_markup=kb)
                _schedule_delete(chat_id, [sent.message_id, message.message_id], del_found_sec)
            except Exception as e_rep:
                print(f"[GRG Reply Warn] {e_rep}")
            return

        # --- ধাপ গ: মুভি না পেলে রিকোয়েস্ট মেসেজ (ডিলিট হবে না, অ্যাডমিনের জন্য থাকবে) ---
        req_id = uuid.uuid4().hex[:8]
        u_name = str(message.from_user.first_name or "User")
        u_mention = f'<a href="tg://user?id={uid}">{html.escape(u_name)}</a>'

        nf_text = (
            f"😔 দুঃখিত {u_mention}, <b>'{html.escape(raw_text)}'</b> এখনো আমাদের সার্ভারে পাওয়া যায়নি।\n\n"
            f"📌 <b>রিকোয়েস্ট করার নিয়ম:</b> মুভি বা সিরিজের সঠিক ইংরেজি নাম ও সাল লিখুন (যেমন: <code>Pushpa 2 2024</code>)।\n"
            f"👇 নিচের বাটনে চাপ দিলে অ্যাডমিনের কাছে রিকোয়েস্ট চলে যাবে এবং আপলোড হলেই পেয়ে যাবেন:"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📩 অ্যাডমিনের কাছে রিকোয়েস্ট করুন", callback_data=f"grg:req:{req_id}")
        ]])
        try:
            sent = await message.reply(nf_text, parse_mode="HTML", reply_markup=kb)
            req_record = {
                "req_id": req_id,
                "query": raw_text,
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

    # ================= ৪. রিকোয়েস্ট ও অ্যাডমিন বাটন হ্যান্ডলার =================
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
                await call.answer("✅ এই রিকোয়েস্টটি আগেই অ্যাডমিনের কাছে পাঠানো হয়েছে!", show_alert=True)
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
                    f"⏳ <i>অ্যাডমিন মুভিটি আপলোড করলে এখানে জানিয়ে দেওয়া হবে।</i>",
                    parse_mode="HTML",
                    reply_markup=None
                )
            except Exception:
                pass

            await call.answer("✅ আপনার রিকোয়েস্ট অ্যাডমিনের কাছে পাঠানো হয়েছে!", show_alert=True)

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

    # ================= হ্যান্ডলার রেজিস্ট্রেশন (Priority Hook) =================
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
            print("[GRG] Priority handlers hooked onto root Dispatcher.")
        except Exception as e_hook:
            print(f"[GRG Hook Warn] {e_hook}")

    if not hooked_dp:
        ctx.bot_router.message.register(cmd_grg_status, Command("grgstatus"))
        ctx.bot_router.message.register(cmd_req_list, Command("reqlist"))
        ctx.bot_router.message.register(on_group_service_msg, _is_target_service_msg)
        ctx.bot_router.message.register(on_group_message, _is_target_group_msg)
        ctx.bot_router.callback_query.register(on_grg_callback, F.data.startswith("grg:"))
