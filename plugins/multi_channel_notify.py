import re, html, asyncio
from aiogram import types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

PLUGIN_META = {
    "id": "multi_channel_notify",
    "name": "📢 Multi-Channel Smart Router",
    "version": "3.0",
    "description": "ক্যাটাগরি অনুযায়ী অটোমেটিক Movie/Web Series ও 18+ চ্যানেলে আলাদাভাবে পোস্ট ও অটো-রিপোস্ট পাঠায়।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {
            "key": "regular_channels",
            "label": "🎬 Movie / Web Series চ্যানেলসমূহ (প্রতি লাইনে ১টি: -100... | চ্যানেলের নাম)",
            "type": "textarea",
            "default": ""
        },
        {
            "key": "adult_channels",
            "label": "🔞 18+ কন্টেন্টের চ্যানেলসমূহ (প্রতি লাইনে ১টি: -100... | চ্যানেলের নাম)",
            "type": "textarea",
            "default": ""
        },
        {
            "key": "adult_keywords",
            "label": "🏷️ 18+ ক্যাটাগরি নাম / কীওয়ার্ড (কমা দিয়ে লিখুন, যেমন: 18+, adult, hot)",
            "type": "textarea",
            "default": "18+, 18 plus, ১৮+, adult, xxx, nsfw, erotic, hot, ullu, deshi"
        }
    ]
}


def _parse_channels(*sources: str) -> list:
    items = []
    idx_map = {}

    def _add(ch: str, lbl=None):
        if not ch:
            return
        if ch in idx_map:
            if lbl and not items[idx_map[ch]][1]:
                items[idx_map[ch]] = (ch, lbl)
        else:
            idx_map[ch] = len(items)
            items.append((ch, lbl))

    for src in sources:
        if not src:
            continue
        for line in str(src).splitlines():
            line = line.strip()
            if not line:
                continue
            if "|" in line:
                left, label = line.split("|", 1)
                _add(left.strip(), label.strip() or None)
            else:
                for part in re.split(r"[,\s]+", line):
                    _add(part.strip(), None)
    return items


def _to_chat_target(ch_str: str):
    if re.fullmatch(r"-?\d+", ch_str):
        return int(ch_str)
    return ch_str


def _parse_keywords(raw: str) -> list:
    if not raw:
        return []
    kws = []
    seen = set()
    for part in re.split(r"[,;\n]+", str(raw)):
        kw = part.strip().lower()
        if kw and kw not in seen:
            seen.add(kw)
            kws.append(kw)
    return kws


def _match_keywords(text: str, keywords: list) -> bool:
    if not text or not keywords:
        return False
    low = text.lower()
    for kw in keywords:
        prefix = r"(?<![a-z0-9])" if re.match(r"^[a-z0-9]", kw) else ""
        suffix = r"(?![a-z0-9])" if re.search(r"[a-z0-9]$", kw) else ""
        pattern = f"{prefix}{re.escape(kw)}{suffix}"
        if re.search(pattern, low):
            return True
    return False


def _is_adult_content(video_doc: dict, adult_keywords: list) -> bool:
    if video_doc.get("is_adult") or video_doc.get("is_18_plus"):
        return True

    fields = []
    for key in ("category_name", "category", "content_category"):
        val = video_doc.get(key)
        if val:
            fields.append(str(val))

    for list_key in ("categories", "tags"):
        val = video_doc.get(list_key)
        if isinstance(val, (list, tuple, set)):
            fields.extend(str(x) for x in val if x)
        elif val:
            fields.append(str(val))

    combined = " | ".join(fields)
    return _match_keywords(combined, adult_keywords)


def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_send_notif = main_ns.get("send_channel_notification")

    def _resolve_groups(cfg: dict, p_cfg: dict):
        adult_list = _parse_channels(str(p_cfg.get("adult_channels", "")))
        adult_ids = {ch for ch, _ in adult_list}

        raw_regular = _parse_channels(
            str(cfg.get("notification_channel_id", "")),
            str(p_cfg.get("regular_channels", "")),
            str(p_cfg.get("extra_channels", ""))  # পুরোনো সেটিংস থাকলে ব্যাকওয়ার্ড সাপোর্ট
        )
        # ১৮+ চ্যানেল ভুলেও সাধারণ গ্রুপে রাখবে না
        regular_list = [(ch, lbl) for ch, lbl in raw_regular if ch not in adult_ids]

        raw_kws = p_cfg.get("adult_keywords")
        if raw_kws is None or not str(raw_kws).strip():
            raw_kws = PLUGIN_META["config_schema"][2]["default"]
        adult_keywords = _parse_keywords(str(raw_kws))

        return regular_list, adult_list, adult_keywords

    async def _build_notif_payload(video_doc: dict, cfg: dict):
        vid_id = str(video_doc["_id"])
        s_num = video_doc.get("serial_num", 0)
        s_tag = f"#{s_num:02d} • " if s_num else ""
        parts = video_doc.get("parts", [])
        parts_count = len(parts)
        ctype = video_doc.get("content_type", "video")

        safe_title = html.escape(str(video_doc.get("title", "Untitled Movie")))
        raw_title = str(video_doc.get("title", "Untitled Movie"))
        cat_name = html.escape(str(video_doc.get("category_name", "")))
        cat_line = f"📂 <b>Category:</b> {cat_name}\n" if cat_name else ""

        if ctype == "movie":
            quals = [html.escape(str(q)) for q in dict.fromkeys(p.get("quality") for p in parts if p.get("quality"))]
            info_line = f"🎞️ <b>Quality:</b> {' • '.join(quals) if quals else f'{parts_count:02d} Files'}\n"
        elif ctype == "series":
            seasons = sorted({p.get("season", 0) for p in parts if p.get("season", 0) > 0})
            all_comp = bool(parts) and all(p.get("is_season_complete") for p in parts)
            if seasons and all_comp:
                info_line = f"📺 <b>Seasons:</b> {seasons[0]:02d} - {seasons[-1]:02d} ({parts_count:02d} টি)\n"
            elif len(seasons) > 1:
                info_line = f"📺 <b>Seasons:</b> {seasons[0]:02d} - {seasons[-1]:02d} ({parts_count:02d} Episodes)\n"
            elif len(seasons) == 1:
                ep_nums = [p.get("ep_num") or p.get("part_num", 1) for p in parts]
                ep_range = f"{min(ep_nums):02d}" if min(ep_nums) == max(ep_nums) else f"{min(ep_nums):02d} - {max(ep_nums):02d}"
                info_line = f"📺 <b>Season {seasons[0]:02d}:</b> Episodes {ep_range} ({parts_count:02d} টি)\n"
            else:
                info_line = f"📺 <b>Total Episodes:</b> {parts_count:02d}\n"
        else:
            info_line = f"🎞️ <b>Total Parts:</b> {parts_count:02d}\n"

        caption_html = f"🎬 <b>{s_tag}{safe_title}</b>\n\n{cat_line}{info_line}🔥 <b>Status:</b> New Upload"
        plain_cat = str(video_doc.get("category_name", "")).strip()
        plain_cat_line = f"📂 Category: {plain_cat}\n" if plain_cat else ""
        caption_plain = f"🎬 {s_tag}{raw_title}\n\n{plain_cat_line}🔥 Status: New Upload"

        bot_uname = main_ns.get("BOT_USERNAME") or ctx.bot_username
        if not bot_uname:
            try:
                me = await ctx.bot.get_me()
                bot_uname = me.username or ""
                main_ns["BOT_USERNAME"] = bot_uname
            except Exception:
                pass

        buttons = []
        if bot_uname:
            buttons.append([
                InlineKeyboardButton(
                    text=cfg.get("watch_btn_text", "🟢 Watch Now"),
                    url=f"https://t.me/{bot_uname}?start=vid_{vid_id}"
                )
            ])
        if cfg.get("tutorial_btn_url") and str(cfg["tutorial_btn_url"]).strip().startswith("http"):
            buttons.append([InlineKeyboardButton(
                text=cfg.get("tutorial_btn_text", "🟡 কিভাবে ভিডিও দেখবেন?"),
                url=str(cfg["tutorial_btn_url"]).strip()
            )])
        if cfg.get("custom_btn_url") and str(cfg["custom_btn_url"]).strip().startswith("http"):
            buttons.append([InlineKeyboardButton(
                text=cfg.get("custom_btn_text", "🔵 আমাদের চ্যানেলে জয়েন করুন"),
                url=str(cfg["custom_btn_url"]).strip()
            )])
        kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None

        photo_candidates = []
        if video_doc.get("thumb_file_id"):
            photo_candidates.append(video_doc["thumb_file_id"])
        if video_doc.get("thumbnail"):
            photo_candidates.append(video_doc["thumbnail"])

        return caption_html, caption_plain, kb, photo_candidates

    async def _send_with_retry(coro_factory):
        try:
            return await coro_factory()
        except Exception as e:
            wait_sec = getattr(e, "retry_after", None)
            if wait_sec:
                await asyncio.sleep(float(wait_sec) + 0.5)
                return await coro_factory()
            raise

    async def _send_one_channel(target_ch, caption_html: str, caption_plain: str, kb, photo_candidates: list) -> bool:
        for photo_src in photo_candidates:
            try:
                await _send_with_retry(
                    lambda src=photo_src: ctx.bot.send_photo(
                        chat_id=target_ch, photo=src, caption=caption_html, parse_mode="HTML", reply_markup=kb
                    )
                )
                return True
            except Exception as e_p:
                print(f"[MultiCh Photo Warn] {target_ch}: {e_p}")

        try:
            await _send_with_retry(
                lambda: ctx.bot.send_message(
                    chat_id=target_ch, text=caption_html, parse_mode="HTML", reply_markup=kb
                )
            )
            return True
        except Exception:
            try:
                await _send_with_retry(
                    lambda: ctx.bot.send_message(
                        chat_id=target_ch, text=caption_plain, parse_mode=None, reply_markup=kb
                    )
                )
                return True
            except Exception as e_crit:
                print(f"[MultiCh Error] Failed for {target_ch}: {e_crit}")
                return False

    async def smart_send_channel_notification(video_doc: dict):
        enabled, p_cfg = await ctx.get_plugin_config("multi_channel_notify")
        if not enabled:
            if callable(orig_send_notif):
                return await orig_send_notif(video_doc)
            return

        cfg = await ctx.get_settings()
        regular_list, adult_list, adult_keywords = _resolve_groups(cfg, p_cfg)

        is_adult = _is_adult_content(video_doc, adult_keywords)
        target_channels = adult_list if is_adult else regular_list

        if not target_channels:
            group_name = "18+" if is_adult else "Movie/Web Series"
            print(f"[MultiCh Warn] '{video_doc.get('title', 'Unknown')}' skipped: no {group_name} channels configured.")
            return

        caption_html, caption_plain, kb, photo_candidates = await _build_notif_payload(video_doc, cfg)
        for idx, (ch_str, _) in enumerate(target_channels):
            target = _to_chat_target(ch_str)
            await _send_one_channel(target, caption_html, caption_plain, kb, photo_candidates)
            if idx + 1 < len(target_channels):
                await asyncio.sleep(0.35)

    main_ns["send_channel_notification"] = smart_send_channel_notification

    async def _check_channel_lines(channels: list, me_id: int) -> list:
        if not channels:
            return ["• <i>কোনো চ্যানেল সেট করা নেই</i>"]
        out = []
        for ch_str, custom_lbl in channels:
            target = _to_chat_target(ch_str)
            try:
                chat = await ctx.bot.get_chat(target)
                member = await ctx.bot.get_chat_member(target, me_id)
                st = getattr(member, "status", "")
                can_post = True
                if getattr(chat, "type", "") == "channel" and st == "administrator":
                    can_post = getattr(member, "can_post_messages", True) is not False

                title = custom_lbl or chat.title or ch_str
                if st in ("administrator", "creator") and can_post:
                    status_txt = "✅ Admin OK"
                elif st == "administrator" and not can_post:
                    status_txt = "⚠️ Post Messages পারমিশন নেই"
                else:
                    status_txt = f"⚠️ Admin নয় ({st})"

                out.append(
                    f"• <b>{html.escape(title)}</b> (<code>{html.escape(ch_str)}</code>): {status_txt}"
                )
            except Exception as ex:
                out.append(f"• <code>{html.escape(ch_str)}</code>: ❌ অ্যাক্সেস নেই ({html.escape(str(ex)[:60])})")
        return out

    @ctx.bot_router.message(Command("testchannels"))
    async def cmd_test_channels(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        cfg = await ctx.get_settings()
        _, p_cfg = await ctx.get_plugin_config("multi_channel_notify")
        regular_list, adult_list, adult_keywords = _resolve_groups(cfg, p_cfg)

        try:
            me = await ctx.bot.get_me()
            me_id = me.id
        except Exception as ex:
            await message.reply(f"❌ বট তথ্য আনা যায়নি: {html.escape(str(ex))}", parse_mode="HTML")
            return

        reg_lines = await _check_channel_lines(regular_list, me_id)
        adult_lines = await _check_channel_lines(adult_list, me_id)
        kw_preview = ", ".join(html.escape(k) for k in adult_keywords) if adult_keywords else "নেই"

        text = (
            "📢 <b>Smart Multi-Channel Router স্ট্যাটাস</b>\n\n"
            "🎬 <b>Movie / Web Series চ্যানেলসমূহ:</b>\n"
            + "\n".join(reg_lines)
            + "\n\n🔞 <b>18+ চ্যানেলসমূহ:</b>\n"
            + "\n".join(adult_lines)
            + f"\n\n🏷️ <b>18+ ক্যাটাগরি কীওয়ার্ড:</b> <code>{kw_preview}</code>"
            + "\n\n💡 টেস্ট করতে লিখুন: <code>/testroute 18+</code> বা <code>/testroute Action</code>"
        )
        await message.reply(text, parse_mode="HTML")

    @ctx.bot_router.message(Command("testroute"))
    async def cmd_test_route(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await message.reply(
                "ব্যবহার: <code>/testroute ক্যাটাগরির_নাম</code>\nউদাহরণ: <code>/testroute 18+</code>",
                parse_mode="HTML"
            )
            return

        sample_cat = parts[1].strip()
        cfg = await ctx.get_settings()
        _, p_cfg = await ctx.get_plugin_config("multi_channel_notify")
        regular_list, adult_list, adult_keywords = _resolve_groups(cfg, p_cfg)

        is_adult = _match_keywords(sample_cat, adult_keywords)
        chosen = adult_list if is_adult else regular_list
        group_label = "🔞 18+ Channels" if is_adult else "🎬 Movie / Web Series Channels"

        ch_lines = "\n".join(
            f"• {html.escape(lbl or ch)} (<code>{html.escape(ch)}</code>)"
            for ch, lbl in chosen
        ) if chosen else "• <i>কোনো চ্যানেল সেট করা নেই</i>"

        await message.reply(
            f"🧪 <b>রাউট টেস্ট:</b> <code>{html.escape(sample_cat)}</code>\n"
            f"➡️ যাবে: <b>{group_label}</b>\n\n{ch_lines}",
            parse_mode="HTML"
        )

    @ctx.bot_router.message(Command("chmode"))
    async def cmd_chmode_info(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        await message.reply(
            "🤖 এই প্লাগিন এখন <b>Smart Category Auto-Route</b> মোডে চলে।\n"
            "ক্যাটাগরি অনুযায়ী অটোমেটিক Movie/Series বা 18+ চ্যানেলে পোস্ট ও অটো-রিপোস্ট যাবে।\n\n"
            "চেক করতে <code>/testchannels</code> বা <code>/testroute 18+</code> ব্যবহার করুন।",
            parse_mode="HTML"
        )
