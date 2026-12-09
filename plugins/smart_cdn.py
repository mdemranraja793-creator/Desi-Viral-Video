import os, io, time, asyncio
import httpx
from bson import ObjectId
from fastapi import Request, HTTPException
from aiogram import types
from aiogram.filters import Command

PLUGIN_META = {
    "id": "smart_cdn",
    "name": "🖼️ Smart Multi-CDN & Auto-Healer",
    "version": "1.2",
    "description": "ImgBB Primary + Freeimage/Catbox ব্যাকআপ, ফোনে ছবি না এলেই রিয়েল-টাইম অটো-হিলিং এবং iili.io অটো-মাইগ্রেটর।",
    "default_enabled": True,
    "ui_slot": "home_top",
    "config_schema": [
        {"key": "primary_cdn", "label": "প্রাইমারি CDN (imgbb বা freeimage)", "type": "text", "default": "imgbb"},
        {"key": "freeimage_key", "label": "Freeimage.host Key", "type": "text", "default": "6d207e02198a847aa98d0a2a901485a5"},
        {"key": "auto_heal_on_client_err", "label": "📱 ফোনে ছবি লোড না হলেই অটো-হিল করবে?", "type": "boolean", "default": True}
    ]
}

_HEAL_COOLDOWN = {}
_HEAL_SEM = None

def _get_heal_sem():
    global _HEAL_SEM
    if _HEAL_SEM is None:
        _HEAL_SEM = asyncio.Semaphore(2)
    return _HEAL_SEM

async def _upload_to_freeimage(img_bytes: bytes, api_key: str) -> str:
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        resp = await client.post(
            "https://freeimage.host/api/1/upload",
            data={"key": api_key.strip(), "format": "json"},
            files={"source": ("thumb.jpg", io.BytesIO(img_bytes), "image/jpeg")}
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Freeimage HTTP {resp.status_code}")
        url = ((resp.json().get("image") or {}).get("url")) or ""
        if not url:
            raise RuntimeError("Freeimage returned empty URL")
        return url

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_upload = main_ns.get("upload_to_any_cdn")
    orig_imgbb = main_ns.get("upload_webp_to_imgbb")
    orig_catbox = main_ns.get("upload_to_catbox")

    async def _upload_ordered(img_bytes: bytes, avoid_host: str = "") -> str:
        _, p_cfg = await ctx.get_plugin_config("smart_cdn")
        primary = str(p_cfg.get("primary_cdn") or "imgbb").strip().lower()
        fi_key = str(p_cfg.get("freeimage_key") or "6d207e02198a847aa98d0a2a901485a5").strip()
        has_imgbb = bool(os.getenv("IMGBB_API_KEY", "").strip()) and callable(orig_imgbb)

        steps = []
        if "iili.io" in avoid_host or "freeimage" in avoid_host:
            if has_imgbb: steps.append(("ImgBB", lambda: orig_imgbb(img_bytes)))
            if orig_catbox: steps.append(("Catbox", lambda: orig_catbox(img_bytes)))
            if fi_key: steps.append(("Freeimage", lambda: _upload_to_freeimage(img_bytes, fi_key)))
        elif "ibb.co" in avoid_host or "imgbb" in avoid_host:
            if fi_key: steps.append(("Freeimage", lambda: _upload_to_freeimage(img_bytes, fi_key)))
            if orig_catbox: steps.append(("Catbox", lambda: orig_catbox(img_bytes)))
            if has_imgbb: steps.append(("ImgBB", lambda: orig_imgbb(img_bytes)))
        elif primary == "freeimage":
            if fi_key: steps.append(("Freeimage", lambda: _upload_to_freeimage(img_bytes, fi_key)))
            if has_imgbb: steps.append(("ImgBB", lambda: orig_imgbb(img_bytes)))
            if orig_catbox: steps.append(("Catbox", lambda: orig_catbox(img_bytes)))
        else:
            if has_imgbb: steps.append(("ImgBB", lambda: orig_imgbb(img_bytes)))
            if fi_key: steps.append(("Freeimage", lambda: _upload_to_freeimage(img_bytes, fi_key)))
            if orig_catbox: steps.append(("Catbox", lambda: orig_catbox(img_bytes)))

        errors = []
        for name, fn in steps:
            try:
                url = await fn()
                if url: return url
            except Exception as ex:
                errors.append(f"{name}: {ex}")
                print(f"[SmartCDN] {name} failed: {ex}")
        raise RuntimeError(" | ".join(errors) or "All CDNs failed")

    async def smart_upload_to_any_cdn(img_bytes: bytes) -> str:
        enabled, _ = await ctx.get_plugin_config("smart_cdn")
        if not enabled and orig_upload:
            return await orig_upload(img_bytes)
        return await _upload_ordered(img_bytes)

    main_ns["upload_to_any_cdn"] = smart_upload_to_any_cdn

    async def _heal_single_video(vid_doc: dict, avoid_host: str = "") -> str:
        fid = vid_doc.get("thumb_file_id")
        if not fid:
            return ""
        async with _get_heal_sem():
            f = await ctx.bot.get_file(fid)
            bio = io.BytesIO()
            await ctx.bot.download_file(f.file_path, bio)
            proc_bytes = await asyncio.to_thread(main_ns["process_image_bytes_to_webp"], bio.getvalue())
            new_url = await _upload_ordered(proc_bytes, avoid_host=avoid_host)
            if new_url:
                await ctx.videos_col.update_one({"_id": vid_doc["_id"]}, {"$set": {"thumbnail": new_url}})
                ctx.clear_feed_cache()
            return new_url

    @ctx.api_router.post("/smart_cdn/report-broken")
    async def api_report_broken_thumb(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("smart_cdn")
        if not enabled or not p_cfg.get("auto_heal_on_client_err", True):
            return {"ok": False}

        body = await request.json()
        ctx.verify_telegram_init_data(body.get("initData", ""))
        vid_id = str(body.get("video_id") or "").strip()
        broken_url = str(body.get("broken_url") or "").strip().lower()
        if not ObjectId.is_valid(vid_id):
            raise HTTPException(400, "Invalid ID")

        now_ts = time.time()
        if (now_ts - _HEAL_COOLDOWN.get(vid_id, 0)) < 1800:
            v = await ctx.videos_col.find_one({"_id": ObjectId(vid_id)}, {"thumbnail": 1})
            cur_u = (v or {}).get("thumbnail", "")
            return {"ok": bool(cur_u and cur_u.lower() != broken_url), "thumbnail": cur_u}

        _HEAL_COOLDOWN[vid_id] = now_ts
        if len(_HEAL_COOLDOWN) > 500:
            _HEAL_COOLDOWN.clear()

        vid = await ctx.videos_col.find_one({"_id": ObjectId(vid_id)})
        if not vid or not vid.get("thumb_file_id"):
            return {"ok": False}

        # If DB was already updated by someone else to a different URL, return it immediately
        db_url = (vid.get("thumbnail") or "").strip()
        if db_url and broken_url and not broken_url.startswith("data:") and db_url.lower() != broken_url:
            return {"ok": True, "thumbnail": db_url}

        try:
            new_url = await _heal_single_video(vid, avoid_host=broken_url or db_url.lower())
            if new_url:
                print(f"[Auto-Healer Client Trigger] Healed #{vid.get('serial_num', 0)} -> {new_url}")
                return {"ok": True, "thumbnail": new_url}
        except Exception as ex:
            print(f"[Auto-Healer Client Trigger Fail] #{vid.get('serial_num', 0)}: {ex}")
        return {"ok": False}

    async def _repair_batch(message: types.Message, query: dict, label: str, avoid_host: str = ""):
        broken = await ctx.videos_col.find(query).sort("created_at", -1).limit(30).to_list(30)
        if not broken:
            return await message.reply(f"✅ কোনো {label} বাকি নেই!")
        st = await message.reply(f"🔧 মোট <b>{len(broken)} টি</b> {label} ImgBB-তে ঠিক করা হচ্ছে...", parse_mode="HTML")
        fixed, failed = 0, 0
        for v in broken:
            try:
                u = await _heal_single_video(v, avoid_host=avoid_host)
                if u: fixed += 1
                else: failed += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.4)
        await st.edit_text(f"✅ <b>সম্পন্ন!</b>\n• ঠিক হয়েছে: <b>{fixed} টি</b>\n• ব্যর্থ: <b>{failed} টি</b>", parse_mode="HTML")

    @ctx.bot_router.message(Command("fixthumbs"))
    async def cmd_fix_thumbs(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        await _repair_batch(message, {
            "$or": [{"thumbnail": ""}, {"thumbnail": None}, {"thumbnail": {"$exists": False}}, {"thumbnail": {"$regex": "placeholder", "$options": "i"}}],
            "thumb_file_id": {"$exists": True, "$ne": ""}
        }, "ফাঁকা/নষ্ট থাম্বনেইল")

    @ctx.bot_router.message(Command("fixiili"))
    async def cmd_fix_iili(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        await _repair_batch(message, {
            "thumbnail": {"$regex": "iili\\.io|catbox\\.moe", "$options": "i"},
            "thumb_file_id": {"$exists": True, "$ne": ""}
        }, "iili.io / Catbox থাম্বনেইল", avoid_host="iili.io")

    setup._heal_single = _heal_single_video

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    if not p_cfg.get("auto_heal_on_client_err", True):
        return None
    script = """
    (function(){
      const reported = new Set();
      async function reportAndSwap(vidId, brokenUrl) {
        if (!vidId || reported.has(vidId)) return;
        reported.add(vidId);
        try {
          const res = await VVPlugin.api("/api/p/smart_cdn/report-broken", "POST", {
            initData: window.Telegram.WebApp.initData,
            video_id: vidId,
            broken_url: brokenUrl || ""
          });
          if (res && res.ok && res.thumbnail) {
            document.querySelectorAll('[data-thumb-id="' + vidId + '"]').forEach(im => { im.src = res.thumbnail; });
            const det = document.getElementById("detThumb");
            if (det && typeof CUR_VID !== "undefined" && CUR_VID && CUR_VID.id === vidId) det.src = res.thumbnail;
            if (typeof ALL_VIDEOS_MAP !== "undefined" && ALL_VIDEOS_MAP[vidId]) ALL_VIDEOS_MAP[vidId].thumbnail = res.thumbnail;
          }
        } catch {}
      }

      // 1) Catch broken external image URLs immediately (e.g. iili.io blocked on mobile SIM)
      document.addEventListener("error", (ev) => {
        const img = ev.target;
        if (!img || img.tagName !== "IMG") return;
        const vidId = img.getAttribute("data-thumb-id") || (img.id === "detThumb" && typeof CUR_VID !== "undefined" && CUR_VID ? CUR_VID.id : "");
        const src = img.getAttribute("src") || "";
        if (vidId && src && !src.startsWith("data:")) {
          reportAndSwap(vidId, src);
        }
      }, true);

      // 2) Also catch empty DB thumbnails that rendered FALLBACK_THUMB SVG
      function scanSvgFallbacks() {
        document.querySelectorAll("img[data-thumb-id]").forEach(img => {
          const src = img.getAttribute("src") || "";
          if (src.startsWith("data:image/svg+xml") || (img.complete && img.naturalWidth === 0)) {
            reportAndSwap(img.getAttribute("data-thumb-id"), src);
          }
        });
      }
      if (typeof window.loadVideos === "function") {
        const _olv = window.loadVideos;
        window.loadVideos = async function() {
          await _olv.apply(this, arguments);
          setTimeout(scanSvgFallbacks, 350);
        };
      }
      setTimeout(scanSvgFallbacks, 1500);
    })();
    """
    return {"slot": "home_top", "html": "", "script": script}

async def on_startup(ctx):
    async def _bg_migrate_iili():
        await asyncio.sleep(45)
        while True:
            try:
                enabled, p_cfg = await ctx.get_plugin_config("smart_cdn")
                has_imgbb = bool(os.getenv("IMGBB_API_KEY", "").strip())
                if enabled and has_imgbb and str(p_cfg.get("primary_cdn") or "imgbb").strip().lower() == "imgbb":
                    docs = await ctx.videos_col.find({
                        "thumbnail": {"$regex": "iili\\.io|catbox\\.moe", "$options": "i"},
                        "thumb_file_id": {"$exists": True, "$ne": ""}
                    }).sort("created_at", -1).limit(3).to_list(3)
                    for d in docs:
                        try:
                            u = await setup._heal_single(d, avoid_host="iili.io")
                            if u:
                                print(f"[SmartCDN Migrator] Migrated #{d.get('serial_num', 0)} -> ImgBB")
                        except Exception as ex:
                            print(f"[SmartCDN Migrator Skip] {ex}")
                        await asyncio.sleep(2)
            except Exception as e:
                print(f"[SmartCDN Worker Error] {e}")
            await asyncio.sleep(300)

    asyncio.create_task(_bg_migrate_iili())
