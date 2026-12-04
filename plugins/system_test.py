import os, io, gc, time, html, asyncio
import httpx
from PIL import Image, ImageFilter, ImageEnhance
from fastapi import Request, HTTPException
from aiogram import types
from aiogram.filters import Command, CommandObject

PLUGIN_META = {
    "id": "system_test",
    "name": "🧪 System Test",
    "version": "1.2",
    "description": "Plugin, DB, Mini App UI, Bot Router এবং Multi-CDN Diagnostic টেস্ট প্লাগইন।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "btn_text", "label": "টেস্ট বাটনের লেখা", "type": "text", "default": "🧪 System Health Check"},
        {"key": "test_note", "label": "কাস্টম টেস্ট মেসেজ", "type": "text", "default": "সব ৪টি ফাইল ও প্লাগইন সিস্টেম ১০০% চালু আছে!"},
        {"key": "admin_only", "label": "শুধু Admin দেখবে?", "type": "boolean", "default": True}
    ]
}

_CTX = None

def _diag_process_image(raw_bytes: bytes) -> bytes:
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    target_w, target_h = 1280, 720
    bg = img.copy()
    bg_ratio = max(target_w / bg.width, target_h / bg.height)
    bg = bg.resize((max(1, int(bg.width * bg_ratio)), max(1, int(bg.height * bg_ratio))), Image.Resampling.LANCZOS)
    left = max(0, (bg.width - target_w) // 2)
    top = max(0, (bg.height - target_h) // 2)
    bg = bg.crop((left, top, left + target_w, top + target_h)).filter(ImageFilter.GaussianBlur(22))

    fg_ratio = min(target_w / img.width, target_h / img.height)
    fg = img.resize((max(1, int(img.width * fg_ratio)), max(1, int(img.height * fg_ratio))), Image.Resampling.LANCZOS)
    fg = fg.filter(ImageFilter.UnsharpMask(radius=1.1, percent=110, threshold=2))
    fg = ImageEnhance.Brightness(fg).enhance(1.03)
    fg = ImageEnhance.Contrast(fg).enhance(1.05)
    fg = ImageEnhance.Color(fg).enhance(1.06)
    bg.paste(fg, ((target_w - fg.width) // 2, (target_h - fg.height) // 2))

    out = io.BytesIO()
    bg.save(out, format="JPEG", quality=85, optimize=True)
    res = out.getvalue()
    del img, bg, fg
    gc.collect()
    return res

def setup(ctx):
    global _CTX
    _CTX = ctx

    @ctx.api_router.post("/system_test/ping")
    async def api_system_test_ping(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("system_test")
        if not enabled:
            raise HTTPException(400, "System Test প্লাগইনটি Admin থেকে বন্ধ করা আছে!")

        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]

        if p_cfg.get("admin_only", True) and uid not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধুমাত্র অ্যাডমিন এটি টেস্ট করতে পারবেন।")

        count = int((await ctx.get_data("system_test", "ping_count", 0)) or 0) + 1
        await ctx.set_data("system_test", "ping_count", count)
        return {
            "ok": True,
            "count": count,
            "note": str(p_cfg.get("test_note") or "OK"),
            "uid": uid
        }

    @ctx.bot_router.message(Command("testplugin"))
    async def cmd_test_plugin(message: types.Message):
        enabled, p_cfg = await ctx.get_plugin_config("system_test")
        if p_cfg.get("admin_only", True) and message.from_user.id not in ctx.ADMIN_IDS:
            return
        count = int((await ctx.get_data("system_test", "ping_count", 0)) or 0)
        status = "🟢 ON" if enabled else "🔴 OFF"
        await message.reply(
            f"🧪 <b>Plugin Bot Router Test OK!</b>\n\n"
            f"• Status: <b>{status}</b>\n"
            f"• Mini App Ping Count: <b>{count}</b>\n"
            f"• Note: {html.escape(str(p_cfg.get('test_note') or ''))}\n\n"
            f"💡 থাম্বনেইল ডায়াগনস্টিক করতে লিখুন: <code>/testthumb 193</code>",
            parse_mode="HTML"
        )

    @ctx.bot_router.message(Command("testthumb"))
    async def cmd_test_thumb(message: types.Message, command: CommandObject):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return

        arg = (command.args or "").strip().lstrip("#")
        if arg.isdigit():
            vid = await ctx.videos_col.find_one({"serial_num": int(arg)})
        else:
            vid = await ctx.videos_col.find_one(
                {"$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}]},
                sort=[("created_at", -1)]
            ) or await ctx.videos_col.find_one(sort=[("created_at", -1)])

        if not vid:
            await message.reply("❌ কোনো ভিডিও পাওয়া যায়নি!")
            return

        wait_m = await message.reply(f"🔍 <b>#{vid.get('serial_num', 0)} {html.escape(vid.get('title', '')[:35])}</b> পরীক্ষা করা হচ্ছে...", parse_mode="HTML")
        fid = vid.get("thumb_file_id", "")
        cur_url = vid.get("thumbnail", "")
        report = [
            f"🎬 <b>#{vid.get('serial_num', 0)} {html.escape(vid.get('title', '')[:40])}</b>",
            f"• DB thumb_file_id: <b>{'✅ আছে' if fid else '❌ নেই'}</b>",
            f"• DB thumbnail: <code>{html.escape(str(cur_url)[:50] or 'EMPTY')}</code>"
        ]

        if not fid:
            await wait_m.edit_text("\n".join(report) + "\n\n❌ টেলিগ্রাম ব্যাকআপ `thumb_file_id` নেই।", parse_mode="HTML")
            return

        t0 = time.time()
        try:
            f_info = await asyncio.wait_for(ctx.bot.get_file(fid), timeout=12.0)
            bio = io.BytesIO()
            await asyncio.wait_for(ctx.bot.download_file(f_info.file_path, bio), timeout=15.0)
            raw_bytes = bio.getvalue()
            report.append(f"• ১) TG Download: ✅ <b>{round(len(raw_bytes)/1024, 1)} KB</b> ({round(time.time()-t0, 2)}s)")
        except Exception as ex:
            report.append(f"• ১) TG Download: ❌ <code>{html.escape(str(ex)[:120])}</code>")
            await wait_m.edit_text("\n".join(report), parse_mode="HTML")
            return

        t1 = time.time()
        try:
            proc_bytes = await asyncio.to_thread(_diag_process_image, raw_bytes)
            report.append(f"• ২) Pillow Process: ✅ <b>{round(len(proc_bytes)/1024, 1)} KB</b> ({round(time.time()-t1, 2)}s)")
        except Exception as ex:
            report.append(f"• ২) Pillow Process: ❌ <code>{html.escape(str(ex)[:120])}</code>")
            await wait_m.edit_text("\n".join(report), parse_mode="HTML")
            return

        healed_url = ""

        # 3) ImgBB test
        imgbb_keys = [k.strip() for k in (os.getenv("IMGBB_API_KEY", "")).split(",") if k.strip()]
        t2 = time.time()
        if not imgbb_keys:
            report.append("• ৩) ImgBB: ⚠️ Key দেওয়া নেই")
        else:
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                    r = await client.post(
                        "https://api.imgbb.com/1/upload",
                        data={"key": imgbb_keys[0]},
                        files={"image": ("thumb.jpg", io.BytesIO(proc_bytes), "image/jpeg")}
                    )
                    if r.status_code == 200:
                        d = r.json()
                        if d.get("success") and "data" in d:
                            healed_url = d["data"]["url"]
                            report.append(f"• ৩) ImgBB: ✅ <b>OK</b> ({round(time.time()-t2, 2)}s)")
                        else:
                            report.append(f"• ৩) ImgBB: ❌ <code>{html.escape(r.text[:90])}</code>")
                    else:
                        report.append(f"• ৩) ImgBB (HTTP {r.status_code}, {round(time.time()-t2, 2)}s): ❌")
            except Exception as ex:
                report.append(f"• ৩) ImgBB Error: <code>{html.escape(repr(ex)[:90])}</code>")

        # 4) Catbox clean request test (NO Origin/Referer)
        t3 = time.time()
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                r = await client.post(
                    "https://catbox.moe/user/api.php",
                    data={"reqtype": "fileupload"},
                    files={"fileToUpload": ("thumb.jpg", io.BytesIO(proc_bytes), "image/jpeg")}
                )
                txt = r.text.strip()
                if r.status_code == 200 and txt.startswith("http"):
                    if not healed_url:
                        healed_url = txt
                    report.append(f"• ৪) Catbox (Clean): ✅ <b>OK</b> ({round(time.time()-t3, 2)}s)")
                else:
                    report.append(f"• ৪) Catbox (HTTP {r.status_code}, {round(time.time()-t3, 2)}s): <code>{html.escape(txt[:90])}</code>")
        except Exception as ex:
            report.append(f"• ৪) Catbox Error: <code>{html.escape(repr(ex)[:90])}</code>")

        # 5) Freeimage.host public API test (iili.io CDN)
        t4 = time.time()
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                r = await client.post(
                    "https://freeimage.host/api/1/upload",
                    data={"key": "6d207e02198a847aa98d0a2a901485a5", "format": "json"},
                    files={"source": ("thumb.jpg", io.BytesIO(proc_bytes), "image/jpeg")}
                )
                if r.status_code == 200:
                    d = r.json()
                    img_url = ((d.get("image") or {}).get("url")) or ""
                    if img_url:
                        if not healed_url:
                            healed_url = img_url
                        report.append(f"• ৫) Freeimage.host: ✅ <b>OK</b> ({round(time.time()-t4, 2)}s)")
                    else:
                        report.append(f"• ৫) Freeimage.host: ❌ <code>{html.escape(r.text[:90])}</code>")
                else:
                    report.append(f"• ৫) Freeimage.host (HTTP {r.status_code}, {round(time.time()-t4, 2)}s): <code>{html.escape(r.text[:90])}</code>")
        except Exception as ex:
            report.append(f"• ৫) Freeimage.host Error: <code>{html.escape(repr(ex)[:90])}</code>")

        if healed_url and not cur_url:
            await ctx.videos_col.update_one({"_id": vid["_id"]}, {"$set": {"thumbnail": healed_url}})
            ctx.clear_feed_cache()
            report.append(f"\n🎉 <b>#193-এর থাম্বনেইল সাথে সাথেই ফিক্স করে সেভ করা হয়েছে!</b>")

        await wait_m.edit_text("\n".join(report), parse_mode="HTML")

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    if p_cfg.get("admin_only", True) and _CTX and user_doc.get("user_id") not in _CTX.ADMIN_IDS:
        return None

    btn_text = html.escape(str(p_cfg.get("btn_text") or "🧪 System Health Check"))
    widget_html = f"""
    <button id="plgSysTestBtn" class="w-full py-3 rounded-2xl glass border border-emerald-400/40 text-xs font-bold text-emerald-300 active:scale-[0.98] transition">
      {btn_text}
    </button>
    """
    widget_script = """
    const btn = document.getElementById('plgSysTestBtn');
    if (btn) {
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const res = await VVPlugin.api('/api/p/system_test/ping', 'POST', {
            initData: window.Telegram.WebApp.initData
          });
          VVPlugin.showToast('✅ প্লাগইন টেস্ট সফল!', 'success');
          VVPlugin.openModal('🧪 সিস্টেম টেস্ট রিপোর্ট', `
            <div class="space-y-2 text-xs text-gray-200">
              <div class="p-3 rounded-xl bg-emerald-500/15 border border-emerald-400/30 text-emerald-200 font-bold">
                ✅ Mini App + API + DB + Plugin Bridge সব কাজ করছে!
              </div>
              <p><b>মোট টেস্ট ক্লিক (DB):</b> ${res.count} বার</p>
              <p><b>Admin Note:</b> ${VVPlugin.esc(res.note)}</p>
              <p class="text-[11px] text-gray-400">এবার টেলিগ্রাম বটে গিয়ে <code>/testplugin</code> লিখে বট রাউটারও চেক করতে পারেন।</p>
            </div>
          `);
        } catch (e) {
          VVPlugin.showToast(e.message, 'error');
        }
        btn.disabled = false;
      };
    }
    """
    return {"slot": "profile_tools", "html": widget_html, "script": widget_script}
