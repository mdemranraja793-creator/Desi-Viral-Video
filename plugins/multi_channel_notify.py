import re, html, asyncio
from aiogram import types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

PLUGIN_META = {
    "id": "multi_channel_notify",
    "name": "📢 Multi-Channel Notification",
    "version": "1.0",
    "description": "পাবলিশ বা রিপোস্ট করলে একসাথে সবগুলো নির্ধারিত টেলিগ্রাম চ্যানেলে পোস্টার ও Watch Now বাটন পাঠায়।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {"key": "extra_channels", "label": "সব চ্যানেলের ID / @username (প্রতি লাইনে ১টি, যেমন -100...)", "type": "textarea", "default": ""}
    ]
}

def _parse_channels(raw_main: str, raw_extra: str) -> list:
    tokens = []
    for src in (raw_main or "", raw_extra or ""):
        for part in re.split(r"[\n,\s]+", str(src).strip()):
            p = part.strip()
            if p and p not in tokens:
                tokens.append(p)
    return tokens

def _to_chat_target(ch_str: str):
    if ch_str.startswith("-100") or ch_str.lstrip("-").isdigit():
        return int(ch_str)
    return ch_str

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_send_notif = main_ns.get("send_channel_notification")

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

        buttons = [[
            InlineKeyboardButton(
                text=cfg.get("watch_btn_text", "🟢 Watch Now"),
                url=f"https://t.me/{bot_uname}?start=vid_{vid_id}"
            )
        ]]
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
        kb = InlineKeyboardMarkup(inline_keyboard=buttons)

        photo_candidates = []
        if video_doc.get("thumb_file_id"):
            photo_candidates.append(video_doc["thumb_file_id"])
        if video_doc.get("thumbnail"):
            photo_candidates.append(video_doc["thumbnail"])

        return caption_html, caption_plain, kb, photo_candidates

    async def _send_one_channel(target_ch, caption_html: str, caption_plain: str, kb, photo_candidates: list):
        for photo_src in photo_candidates:
            try:
                await ctx.bot.send_photo(
                    chat_id=target_ch, photo=photo_src, caption=caption_html, parse_mode="HTML", reply_markup=kb
                )
                return
            except Exception as e_p:
                print(f"[MultiCh Photo Warn] {target_ch}: {e_p}")

        try:
            await ctx.bot.send_message(chat_id=target_ch, text=caption_html, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                await ctx.bot.send_message(chat_id=target_ch, text=caption_plain, parse_mode=None, reply_markup=kb)
            except Exception as e_crit:
                print(f"[MultiCh Error] Failed for {target_ch}: {e_crit}")

    async def multi_send_channel_notification(video_doc: dict):
        enabled, p_cfg = await ctx.get_plugin_config("multi_channel_notify")
        if not enabled:
            if callable(orig_send_notif):
                return await orig_send_notif(video_doc)
            return

        cfg = await ctx.get_settings()
        channels = _parse_channels(
            str(cfg.get("notification_channel_id", "")),
            str(p_cfg.get("extra_channels", ""))
        )
        if not channels:
            return

        caption_html, caption_plain, kb, photo_candidates = await _build_notif_payload(video_doc, cfg)
        for idx, ch_str in enumerate(channels):
            target = _to_chat_target(ch_str)
            await _send_one_channel(target, caption_html, caption_plain, kb, photo_candidates)
            if idx + 1 < len(channels):
                await asyncio.sleep(0.25)

    main_ns["send_channel_notification"] = multi_send_channel_notification

    @ctx.bot_router.message(Command("testchannels"))
    async def cmd_test_channels(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        cfg = await ctx.get_settings()
        _, p_cfg = await ctx.get_plugin_config("multi_channel_notify")
        channels = _parse_channels(
            str(cfg.get("notification_channel_id", "")),
            str(p_cfg.get("extra_channels", ""))
        )
        if not channels:
            await message.reply("⚠️ কোনো নোটিফিকেশন চ্যানেল সেট করা নেই!")
            return

        me = await ctx.bot.get_me()
        lines = ["📢 <b>নোটিফিকেশন চ্যানেল চেক:</b>\n"]
        for ch_str in channels:
            target = _to_chat_target(ch_str)
            try:
                chat = await ctx.bot.get_chat(target)
                member = await ctx.bot.get_chat_member(target, me.id)
                st = getattr(member, "status", "")
                ok = st in ("administrator", "creator")
                lines.append(f"• <b>{html.escape(chat.title or ch_str)}</b> (<code>{html.escape(ch_str)}</code>): {'✅ Admin OK' if ok else f'⚠️ Admin নয় ({st})'}")
            except Exception as ex:
                lines.append(f"• <code>{html.escape(ch_str)}</code>: ❌ অ্যাক্সেস নেই ({html.escape(str(ex)[:60])})")
        await message.reply("\n".join(lines), parse_mode="HTML")
