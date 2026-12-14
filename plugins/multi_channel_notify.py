import re, html, asyncio, json, os, uuid
from aiogram import types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

PLUGIN_META = {
    "id": "multi_channel_notify",
    "name": "📢 Multi-Channel Notification",
    "version": "2.0",
    "description": "পাবলিশ বা রিপোস্ট করলে অটো সব চ্যানেলে অথবা ম্যানুয়ালি সিলেক্ট করা চ্যানেলে পোস্টার ও Watch Now বাটন পাঠায়।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {
            "key": "extra_channels",
            "label": "সব চ্যানেলের ID / @username (প্রতি লাইনে ১টি, চাইলে নামসহ: -100... | চ্যানেলের নাম)",
            "type": "textarea",
            "default": ""
        }
    ]
}

_BASE_DIR = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
_STATE_FILE = os.path.join(_BASE_DIR, "multi_channel_state.json")


def _load_state() -> dict:
    try:
        if os.path.exists(_STATE_FILE):
            with open(_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data.get("mode") in ("auto_all", "manual"):
                    return data
    except Exception as e:
        print(f"[MultiCh State Load Warn] {e}")
    return {"mode": "auto_all"}


def _save_state(state: dict):
    try:
        with open(_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[MultiCh State Save Warn] {e}")


def _parse_channels(raw_main: str, raw_extra: str) -> list:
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

    for src in (raw_main or "", raw_extra or ""):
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
    if ch_str.startswith("-100") or ch_str.lstrip("-").isdigit():
        return int(ch_str)
    return ch_str


def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_send_notif = main_ns.get("send_channel_notification")

    state = _load_state()
    channel_titles = {}
    pending_jobs = {}

    async def _get_channel_label(ch_str: str, custom_label=None) -> str:
        if custom_label:
            label = custom_label
        elif ch_str in channel_titles:
            label = channel_titles[ch_str]
        else:
            try:
                chat = await ctx.bot.get_chat(_to_chat_target(ch_str))
                label = chat.title or ch_str
                channel_titles[ch_str] = label
            except Exception:
                label = ch_str
        return (label[:28] + "…") if len(label) > 29 else label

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

    async def _send_one_channel(target_ch, caption_html: str, caption_plain: str, kb, photo_candidates: list) -> bool:
        for photo_src in photo_candidates:
            try:
                await ctx.bot.send_photo(
                    chat_id=target_ch, photo=photo_src, caption=caption_html, parse_mode="HTML", reply_markup=kb
                )
                return True
            except Exception as e_p:
                print(f"[MultiCh Photo Warn] {target_ch}: {e_p}")

        try:
            await ctx.bot.send_message(chat_id=target_ch, text=caption_html, parse_mode="HTML", reply_markup=kb)
            return True
        except Exception:
            try:
                await ctx.bot.send_message(chat_id=target_ch, text=caption_plain, parse_mode=None, reply_markup=kb)
                return True
            except Exception as e_crit:
                print(f"[MultiCh Error] Failed for {target_ch}: {e_crit}")
                return False

    def _build_mode_kb(cur_mode: str) -> InlineKeyboardMarkup:
        m1 = "✅ " if cur_mode == "auto_all" else ""
        m2 = "✅ " if cur_mode == "manual" else ""
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"{m1}📢 Auto All Channels (সব চ্যানেলে অটো)", callback_data="mcn:mode:auto_all")],
            [InlineKeyboardButton(text=f"{m2}🎛️ Manual Select (সিলেক্ট করে পাঠাও)", callback_data="mcn:mode:manual")],
        ])

    def _mode_text(cur_mode: str) -> str:
        mode_name = "📢 <b>Auto All Channels</b> (পোস্ট করলেই সব চ্যানেলে যাবে)" if cur_mode == "auto_all" else "🎛️ <b>Manual Select</b> (পোস্টের আগে চ্যানেল সিলেক্ট করতে বলবে)"
        return f"⚙️ <b>Multi-Channel Notification Mode</b>\n\nবর্তমান মোড: {mode_name}\n\nনিচ থেকে মোড পরিবর্তন করুন:"

    def _build_picker_kb(job_id: str, job: dict) -> InlineKeyboardMarkup:
        rows = []
        for idx, (_, label) in enumerate(job["channels"]):
            mark = "☑️" if idx in job["selected"] else "⬜"
            rows.append([
                InlineKeyboardButton(text=f"{mark} {label}", callback_data=f"mcn:tog:{job_id}:{idx}")
            ])
        rows.append([
            InlineKeyboardButton(text="☑️ Select All", callback_data=f"mcn:all:{job_id}"),
            InlineKeyboardButton(text="❌ Clear", callback_data=f"mcn:clr:{job_id}"),
        ])
        cnt = len(job["selected"])
        rows.append([
            InlineKeyboardButton(text=f"🚀 Send ({cnt})", callback_data=f"mcn:go:{job_id}"),
            InlineKeyboardButton(text="🗑️ Cancel", callback_data=f"mcn:no:{job_id}"),
        ])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def multi_send_channel_notification(video_doc: dict):
        enabled, p_cfg = await ctx.get_plugin_config("multi_channel_notify")
        if not enabled:
            if callable(orig_send_notif):
                return await orig_send_notif(video_doc)
            return

        cfg = await ctx.get_settings()
        raw_channels = _parse_channels(
            str(cfg.get("notification_channel_id", "")),
            str(p_cfg.get("extra_channels", ""))
        )
        if not raw_channels:
            return

        caption_html, caption_plain, kb, photo_candidates = await _build_notif_payload(video_doc, cfg)

        # মোড ১: Auto All Channels (আগের সিস্টেম)
        if state.get("mode", "auto_all") == "auto_all" or not ctx.ADMIN_IDS:
            for idx, (ch_str, _) in enumerate(raw_channels):
                target = _to_chat_target(ch_str)
                await _send_one_channel(target, caption_html, caption_plain, kb, photo_candidates)
                if idx + 1 < len(raw_channels):
                    await asyncio.sleep(0.25)
            return

        # মোড ৩: Manual Picker (অ্যাডমিনের কাছে চ্যানেল সিলেকশন পাঠানো)
        resolved_channels = []
        for ch_str, custom_lbl in raw_channels:
            lbl = await _get_channel_label(ch_str, custom_lbl)
            resolved_channels.append((ch_str, lbl))

        while len(pending_jobs) >= 100:
            oldest_key = next(iter(pending_jobs))
            pending_jobs.pop(oldest_key, None)

        job_id = uuid.uuid4().hex[:8]
        job = {
            "title": str(video_doc.get("title", "Untitled Movie")),
            "caption_html": caption_html,
            "caption_plain": caption_plain,
            "kb": kb,
            "photo_candidates": photo_candidates,
            "channels": resolved_channels,
            "selected": set(),
            "sent": False,
            "admin_msgs": [],
        }
        pending_jobs[job_id] = job

        picker_text = (
            f"🎛️ <b>কোন চ্যানেলগুলোতে পাঠাবেন সিলেক্ট করুন:</b>\n\n"
            f"{caption_html}\n\n"
            f"👇 <i>নিচের বাটনে টিক দিয়ে Send চাপুন</i>"
        )
        picker_kb = _build_picker_kb(job_id, job)

        for admin_id in ctx.ADMIN_IDS:
            try:
                sent_msg = await ctx.bot.send_message(
                    chat_id=admin_id,
                    text=picker_text,
                    parse_mode="HTML",
                    reply_markup=picker_kb
                )
                job["admin_msgs"].append((admin_id, sent_msg.message_id))
            except Exception as e:
                print(f"[MultiCh Picker DM Warn] {admin_id}: {e}")

    main_ns["send_channel_notification"] = multi_send_channel_notification

    @ctx.bot_router.message(Command("chmode"))
    async def cmd_chmode(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        cur = state.get("mode", "auto_all")
        await message.reply(_mode_text(cur), parse_mode="HTML", reply_markup=_build_mode_kb(cur))

    @ctx.bot_router.callback_query(F.data.startswith("mcn:"))
    async def on_mcn_callback(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            await call.answer("❌ শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return

        parts = call.data.split(":")
        action = parts[1] if len(parts) > 1 else ""

        if action == "mode" and len(parts) >= 3:
            new_mode = parts[2]
            if new_mode not in ("auto_all", "manual"):
                await call.answer("Invalid mode")
                return
            state["mode"] = new_mode
            _save_state(state)
            try:
                await call.message.edit_text(_mode_text(new_mode), parse_mode="HTML", reply_markup=_build_mode_kb(new_mode))
            except Exception:
                pass
            label = "📢 Auto All Channels চালু হয়েছে" if new_mode == "auto_all" else "🎛️ Manual Select মোড চালু হয়েছে"
            await call.answer(label)
            return

        job_id = parts[2] if len(parts) > 2 else ""
        job = pending_jobs.get(job_id)
        if not job or job.get("sent"):
            await call.answer("⚠️ এই পোস্টটি আগেই পাঠানো হয়েছে বা বাতিল করা হয়েছে।", show_alert=True)
            try:
                await call.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            return

        if action == "tog" and len(parts) >= 4:
            try:
                idx = int(parts[3])
            except ValueError:
                await call.answer()
                return
            if 0 <= idx < len(job["channels"]):
                if idx in job["selected"]:
                    job["selected"].remove(idx)
                else:
                    job["selected"].add(idx)
                new_kb = _build_picker_kb(job_id, job)
                for cid, mid in job["admin_msgs"]:
                    try:
                        await ctx.bot.edit_message_reply_markup(chat_id=cid, message_id=mid, reply_markup=new_kb)
                    except Exception:
                        pass
            await call.answer()

        elif action == "all":
            job["selected"] = set(range(len(job["channels"])))
            new_kb = _build_picker_kb(job_id, job)
            for cid, mid in job["admin_msgs"]:
                try:
                    await ctx.bot.edit_message_reply_markup(chat_id=cid, message_id=mid, reply_markup=new_kb)
                except Exception:
                    pass
            await call.answer("☑️ সব চ্যানেল সিলেক্ট করা হয়েছে")

        elif action == "clr":
            job["selected"].clear()
            new_kb = _build_picker_kb(job_id, job)
            for cid, mid in job["admin_msgs"]:
                try:
                    await ctx.bot.edit_message_reply_markup(chat_id=cid, message_id=mid, reply_markup=new_kb)
                except Exception:
                    pass
            await call.answer("❌ সব আনসিলেক্ট করা হয়েছে")

        elif action == "go":
            if not job["selected"]:
                await call.answer("⚠️ অন্তত ১টি চ্যানেল সিলেক্ট করুন!", show_alert=True)
                return

            job["sent"] = True
            await call.answer("🚀 সিলেক্ট করা চ্যানেলগুলোতে পাঠানো হচ্ছে...")

            chosen_indices = sorted(job["selected"])
            ok_names = []
            fail_names = []

            for pos, idx in enumerate(chosen_indices):
                ch_str, lbl = job["channels"][idx]
                target = _to_chat_target(ch_str)
                ok = await _send_one_channel(
                    target, job["caption_html"], job["caption_plain"], job["kb"], job["photo_candidates"]
                )
                if ok:
                    ok_names.append(html.escape(lbl))
                else:
                    fail_names.append(html.escape(lbl))
                if pos + 1 < len(chosen_indices):
                    await asyncio.sleep(0.25)

            safe_title = html.escape(job["title"])
            done_lines = [f"✅ <b>পোস্ট পাঠানো সম্পন্ন:</b> {safe_title}\n"]
            if ok_names:
                done_lines.append("📢 <b>সফল:</b> " + ", ".join(ok_names))
            if fail_names:
                done_lines.append("❌ <b>ব্যর্থ:</b> " + ", ".join(fail_names))
            done_text = "\n".join(done_lines)

            for cid, mid in job["admin_msgs"]:
                try:
                    await ctx.bot.edit_message_text(
                        chat_id=cid, message_id=mid, text=done_text, parse_mode="HTML", reply_markup=None
                    )
                except Exception:
                    pass
            pending_jobs.pop(job_id, None)

        elif action == "no":
            job["sent"] = True
            safe_title = html.escape(job["title"])
            cancel_text = f"🗑️ <b>বাতিল করা হয়েছে:</b> {safe_title}\n(কোনো চ্যানেলে পাঠানো হয়নি)"
            for cid, mid in job["admin_msgs"]:
                try:
                    await ctx.bot.edit_message_text(
                        chat_id=cid, message_id=mid, text=cancel_text, parse_mode="HTML", reply_markup=None
                    )
                except Exception:
                    pass
            pending_jobs.pop(job_id, None)
            await call.answer("বাতিল করা হয়েছে")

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

        cur_mode = "📢 Auto All" if state.get("mode", "auto_all") == "auto_all" else "🎛️ Manual Select"
        me = await ctx.bot.get_me()
        lines = [f"📢 <b>নোটিফিকেশন চ্যানেল চেক</b> (মোড: {cur_mode}):\n"]
        for ch_str, custom_lbl in channels:
            target = _to_chat_target(ch_str)
            try:
                chat = await ctx.bot.get_chat(target)
                member = await ctx.bot.get_chat_member(target, me.id)
                st = getattr(member, "status", "")
                ok = st in ("administrator", "creator")
                title = custom_lbl or chat.title or ch_str
                channel_titles[ch_str] = chat.title or ch_str
                lines.append(
                    f"• <b>{html.escape(title)}</b> (<code>{html.escape(ch_str)}</code>): "
                    f"{'✅ Admin OK' if ok else f'⚠️ Admin নয় ({st})'}"
                )
            except Exception as ex:
                lines.append(f"• <code>{html.escape(ch_str)}</code>: ❌ অ্যাক্সেস নেই ({html.escape(str(ex)[:60])})")
        await message.reply("\n".join(lines), parse_mode="HTML")
