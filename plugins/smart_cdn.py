import os, io, html, asyncio
import httpx
from aiogram import types
from aiogram.filters import Command

PLUGIN_META = {
    "id": "smart_cdn",
    "name": "🖼️ Smart Multi-CDN",
    "version": "1.0",
    "description": "main.py না ছুঁয়েই Reload (🔄), Upload ও Auto-Healer-এ Freeimage.host + ImgBB + Catbox যুক্ত করে।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {"key": "primary_cdn", "label": "প্রাইমারি CDN (freeimage বা imgbb)", "type": "text", "default": "freeimage"},
        {"key": "freeimage_key", "label": "Freeimage.host Key", "type": "text", "default": "6d207e02198a847aa98d0a2a901485a5"}
    ]
}

async def _upload_to_freeimage(img_bytes: bytes, api_key: str) -> str:
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        resp = await client.post(
            "https://freeimage.host/api/1/upload",
            data={"key": api_key.strip(), "format": "json"},
            files={"source": ("thumb.jpg", io.BytesIO(img_bytes), "image/jpeg")}
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Freeimage HTTP {resp.status_code}")
        data = resp.json()
        url = ((data.get("image") or {}).get("url")) or ""
        if not url:
            raise RuntimeError("Freeimage returned empty URL")
        return url

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_upload = main_ns.get("upload_to_any_cdn")
    orig_imgbb = main_ns.get("upload_webp_to_imgbb")
    orig_catbox = main_ns.get("upload_to_catbox")

    async def smart_upload_to_any_cdn(img_bytes: bytes) -> str:
        enabled, p_cfg = await ctx.get_plugin_config("smart_cdn")
        if not enabled and orig_upload:
            return await orig_upload(img_bytes)

        primary = str(p_cfg.get("primary_cdn") or "freeimage").strip().lower()
        fi_key = str(p_cfg.get("freeimage_key") or "6d207e02198a847aa98d0a2a901485a5").strip()
        has_imgbb = bool(os.getenv("IMGBB_API_KEY", "").strip())

        steps = []
        if primary == "imgbb" and has_imgbb and orig_imgbb:
            steps.append(("ImgBB", lambda: orig_imgbb(img_bytes)))
            if fi_key:
                steps.append(("Freeimage", lambda: _upload_to_freeimage(img_bytes, fi_key)))
        else:
            if fi_key:
                steps.append(("Freeimage", lambda: _upload_to_freeimage(img_bytes, fi_key)))
            if has_imgbb and orig_imgbb:
                steps.append(("ImgBB", lambda: orig_imgbb(img_bytes)))

        if orig_catbox:
            steps.append(("Catbox", lambda: orig_catbox(img_bytes)))

        errors = []
        for name, fn in steps:
            try:
                url = await fn()
                if url:
                    return url
            except Exception as ex:
                errors.append(f"{name}: {ex}")
                print(f"[SmartCDN] {name} failed: {ex}")

        raise RuntimeError(" | ".join(errors) or "All CDNs failed")

    # Upgrade main.py's upload_to_any_cdn in-memory without touching main.py
    main_ns["upload_to_any_cdn"] = smart_upload_to_any_cdn

    @ctx.bot_router.message(Command("fixthumbs"))
    async def cmd_fix_thumbs(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        proc_fn = main_ns.get("process_and_upload_thumb")
        if not proc_fn:
            await message.reply("❌ Uploader পাওয়া যায়নি!")
            return

        query = {
            "$or": [
                {"thumbnail": ""},
                {"thumbnail": None},
                {"thumbnail": {"$exists": False}},
                {"thumbnail": {"$regex": "placeholder", "$options": "i"}}
            ],
            "thumb_file_id": {"$exists": True, "$ne": ""}
        }
        broken = await ctx.videos_col.find(query).sort("created_at", -1).limit(25).to_list(25)
        if not broken:
            await message.reply("✅ কোনো ফাঁকা/নষ্ট থাম্বনেইল বাকি নেই!")
            return

        status_msg = await message.reply(f"🔧 মোট <b>{len(broken)} টি</b> নষ্ট থাম্বনেইল ঠিক করা হচ্ছে...", parse_mode="HTML")
        fixed, failed = 0, 0
        for v in broken:
            try:
                url = await proc_fn(v["thumb_file_id"])
                if url:
                    await ctx.videos_col.update_one({"_id": v["_id"]}, {"$set": {"thumbnail": url}})
                    fixed += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.5)

        if fixed > 0:
            ctx.clear_feed_cache()
        await status_msg.edit_text(
            f"✅ <b>থাম্বনেইল রিপেয়ার সম্পন্ন!</b>\n\n"
            f"• ঠিক হয়েছে: <b>{fixed} টি</b>\n"
            f"• ব্যর্থ: <b>{failed} টি</b>",
            parse_mode="HTML"
        )
