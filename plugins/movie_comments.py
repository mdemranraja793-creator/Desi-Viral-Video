import re, html, time
from datetime import datetime, timedelta, timezone
from bson import ObjectId
from fastapi import Request, HTTPException
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

PLUGIN_META = {
    "id": "movie_comments",
    "name": "💬 Movie Comments & Admin Reply",
    "version": "1.0",
    "description": "প্রতিটি মুভির নিচে হালকা ইউজার কমেন্ট (পোলিং ছাড়া + ২০ সেকেন্ড ক্যাশ) এবং পোস্ট থেকেই Admin Reply ও Delete।",
    "default_enabled": True,
    "ui_slot": "detail_below",
    "config_schema": [
        {"key": "slow_seconds", "label": "কমেন্ট করার বিরতি (সেকেন্ড)", "type": "number", "default": 15},
        {"key": "notify_user_on_reply", "label": "Admin রিপ্লাই দিলে ইউজারকে বটে জানাবে?", "type": "boolean", "default": True}
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_CMT_CACHE = {}
_CMT_COOLDOWN = {}

def _fmt_time_bn(dt: datetime) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    mins = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 60))
    if mins < 1:
        return "এইমাত্র"
    if mins < 60:
        return f"{mins} মি. আগে"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs} ঘ. আগে"
    return dt.astimezone(BD_TZ).strftime("%d %b")

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    comments_col = ctx.users_col.database["movie_comments"]

    def _clear_vid_cache(vid_id: str):
        _CMT_CACHE.pop(vid_id, None)

    @ctx.api_router.get("/movie_comments/list")
    async def api_comments_list(request: Request, vid_id: str = ""):
        enabled, _ = await ctx.get_plugin_config("movie_comments")
        if not enabled:
            return {"enabled": False, "items": []}
        tg_user = ctx.verify_telegram_init_data(request.headers.get("x-init-data", ""))
        uid = tg_user["id"]
        if not ObjectId.is_valid(vid_id):
            raise HTTPException(400, "Invalid video ID")

        cached = _CMT_CACHE.get(vid_id)
        if cached and time.time() < cached["exp"]:
            return {"enabled": True, "is_admin": uid in ctx.ADMIN_IDS, "items": cached["items"]}

        docs = await comments_col.find({"video_id": vid_id}).sort("created_at", -1).limit(20).to_list(20)
        items = [
            {
                "id": str(d["_id"]),
                "user_id": d.get("user_id", 0),
                "name": d.get("name", "User"),
                "role": d.get("role", "user"),
                "text": d.get("text", ""),
                "admin_reply": d.get("admin_reply", ""),
                "age": _fmt_time_bn(d.get("created_at"))
            }
            for d in docs
        ]
        if len(_CMT_CACHE) > 100:
            _CMT_CACHE.clear()
        _CMT_CACHE[vid_id] = {"items": items, "exp": time.time() + 20}
        return {"enabled": True, "is_admin": uid in ctx.ADMIN_IDS, "items": items}

    @ctx.api_router.post("/movie_comments/add")
    async def api_comments_add(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_comments")
        if not enabled:
            raise HTTPException(400, "কমেন্ট সিস্টেম বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        is_adm = uid in ctx.ADMIN_IDS
        vid_id = str(body.get("video_id") or "").strip()
        if not ObjectId.is_valid(vid_id):
            raise HTTPException(400, "ভিডিও পাওয়া যায়নি!")

        user = await ctx.users_col.find_one({"user_id": uid}) or {}
        if user.get("chat_muted") and not is_adm:
            raise HTTPException(403, "🚫 আপনি কমেন্ট ও চ্যাটে মিউট আছেন!")

        text = re.sub(r"\s+", " ", str(body.get("text") or "")).strip()
        if len(text) < 2 or len(text) > 220:
            raise HTTPException(400, "কমেন্ট ২ থেকে ২২০ অক্ষরের মধ্যে লিখুন!")

        if not is_adm:
            check_link = main_ns.get("contains_forbidden_link")
            if callable(check_link) and check_link(text):
                raise HTTPException(400, "⚠️ কমেন্টে কোনো লিংক বা ফোন নম্বর দেওয়া নিষিদ্ধ!")
            slow_sec = max(5, int(p_cfg.get("slow_seconds") or 15))
            elapsed = time.time() - _CMT_COOLDOWN.get(uid, 0)
            if elapsed < slow_sec:
                raise HTTPException(429, f"⏳ {max(1, int(slow_sec - elapsed))} সেকেন্ড পর আবার কমেন্ট করুন!")

        now = datetime.now(timezone.utc)
        is_vip = bool(user.get("vip_until") and user["vip_until"].replace(tzinfo=timezone.utc) > now)
        role = "admin" if is_adm else ("vip" if is_vip else "user")
        name = "Admin" if is_adm else str(user.get("name") or tg_user.get("first_name", "User"))[:28]

        await comments_col.insert_one({
            "video_id": vid_id,
            "user_id": uid,
            "name": name,
            "role": role,
            "text": text,
            "admin_reply": "",
            "created_at": now
        })
        _CMT_COOLDOWN[uid] = time.time()
        _clear_vid_cache(vid_id)
        return {"ok": True}

    @ctx.api_router.post("/movie_comments/reply")
    async def api_comments_reply(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_comments")
        if not enabled:
            raise HTTPException(400, "বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        if tg_user["id"] not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধু অ্যাডমিন রিপ্লাই দিতে পারবেন!")

        cmt_id = str(body.get("comment_id") or "").strip()
        reply_txt = re.sub(r"\s+", " ", str(body.get("reply") or "")).strip()[:250]
        if not ObjectId.is_valid(cmt_id) or len(reply_txt) < 1:
            raise HTTPException(400, "উত্তর লিখুন!")

        doc = await comments_col.find_one({"_id": ObjectId(cmt_id)})
        if not doc:
            raise HTTPException(404, "কমেন্ট পাওয়া যায়নি!")

        await comments_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {"admin_reply": reply_txt, "admin_reply_at": datetime.now(timezone.utc)}}
        )
        _clear_vid_cache(doc["video_id"])

        if p_cfg.get("notify_user_on_reply", True) and doc.get("user_id") and int(doc["user_id"]) not in ctx.ADMIN_IDS:
            try:
                vid = await ctx.videos_col.find_one({"_id": ObjectId(doc["video_id"])}, {"title": 1})
                v_title = (vid or {}).get("title", "মুভি")
                kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🎬 পোস্টে দেখুন", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={doc['video_id']}"))
                ]]) if ctx.mini_app_url else None
                await ctx.bot.send_message(
                    int(doc["user_id"]),
                    f"💬 <b>আপনার কমেন্টে এডমিন উত্তর দিয়েছেন!</b>\n\n"
                    f"🎬 <b>{html.escape(v_title)}</b>\n"
                    f"📝 আপনার কমেন্ট: <i>{html.escape(doc.get('text', ''))}</i>\n"
                    f"👑 <b>Admin:</b> {html.escape(reply_txt)}",
                    parse_mode="HTML", reply_markup=kb
                )
            except Exception:
                pass
        return {"ok": True}

    @ctx.api_router.post("/movie_comments/delete")
    async def api_comments_delete(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        if tg_user["id"] not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধু অ্যাডমিন ডিলিট করতে পারবেন!")
        cmt_id = str(body.get("comment_id") or "").strip()
        if not ObjectId.is_valid(cmt_id):
            raise HTTPException(400, "Invalid ID")
        doc = await comments_col.find_one_and_delete({"_id": ObjectId(cmt_id)})
        if doc:
            _clear_vid_cache(doc["video_id"])
        return {"ok": True}

    setup._comments_col = comments_col

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    widget_html = """
    <div id="mcBox" class="glass rounded-2xl p-3.5 border border-white/10 space-y-3">
      <div class="flex items-center justify-between">
        <span class="text-xs font-extrabold text-cyan-300">💬 ইউজার কমেন্টস (<span id="mcCount">0</span>)</span>
        <button id="mcRefreshBtn" class="text-[11px] text-gray-400 font-bold active:scale-95">🔄 রিফ্রেশ</button>
      </div>
      <div class="flex gap-2">
        <input id="mcInput" type="text" maxlength="220" placeholder="মুভি সম্পর্কে আপনার মতামত লিখুন..." class="flex-1 min-w-0 px-3 py-2 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-cyan-400" />
        <button id="mcSendBtn" class="px-3.5 py-2 rounded-xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-xs font-extrabold shrink-0">পাঠান</button>
      </div>
      <div id="mcList" class="space-y-2 max-h-72 overflow-y-auto pr-0.5">
        <p class="text-[11px] text-gray-400 text-center py-2">লোড হচ্ছে...</p>
      </div>
    </div>
    """

    widget_script = """
    (function(){
      let mcCurVid = "";

      async function loadMovieComments(vidId) {
        if (!vidId) return;
        const listEl = document.getElementById("mcList");
        const cntEl = document.getElementById("mcCount");
        if (!listEl) return;
        try {
          const res = await VVPlugin.api("/api/p/movie_comments/list?vid_id=" + encodeURIComponent(vidId));
          const items = res.items || [];
          const isAdm = Boolean(res.is_admin);
          if (cntEl) cntEl.innerText = items.length;
          if (!items.length) {
            listEl.innerHTML = '<p class="text-[11px] text-gray-400 text-center py-2">এখনো কোনো কমেন্ট নেই। প্রথম কমেন্টটি আপনিই করুন!</p>';
            return;
          }
          listEl.innerHTML = items.map(c => {
            const badge = c.role === "admin"
              ? '<span class="px-1.5 py-0.5 rounded bg-cyan-400 text-black text-[9px] font-bold">👑 ADMIN</span>'
              : (c.role === "vip" ? '<span class="px-1.5 py-0.5 rounded bg-amber-400 text-black text-[9px] font-bold">VIP</span>' : '');
            const admReplyHtml = c.admin_reply
              ? `<div class="mt-1.5 p-2 rounded-xl bg-cyan-500/15 border-l-2 border-cyan-400 text-[11px] text-cyan-100"><b class="text-cyan-300">👑 Admin:</b> ${VVPlugin.esc(c.admin_reply)}</div>`
              : '';
            const admTools = isAdm
              ? `<div class="flex items-center gap-1.5 shrink-0">
                   <button data-mc-rep="${VVPlugin.esc(c.id)}" class="px-2 py-0.5 rounded bg-cyan-500/20 text-cyan-300 text-[10px] font-bold">↩️ Reply</button>
                   <button data-mc-del="${VVPlugin.esc(c.id)}" class="px-2 py-0.5 rounded bg-rose-500/20 text-rose-300 text-[10px] font-bold">🗑️</button>
                 </div>`
              : '';
            return `
              <div class="p-2.5 rounded-xl bg-black/40 border border-white/10 space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-1.5 text-[11px] font-bold ${c.role==='admin' ? 'text-cyan-300' : 'text-white'} truncate">
                    <span class="truncate">${VVPlugin.esc(c.name)}</span>${badge}
                    <span class="text-[9px] text-gray-400 font-normal">${VVPlugin.esc(c.age)}</span>
                  </div>
                  ${admTools}
                </div>
                <p class="text-xs text-gray-200 leading-snug break-words">${VVPlugin.esc(c.text)}</p>
                ${admReplyHtml}
                <div id="mcRepBox-${VVPlugin.esc(c.id)}" class="hidden pt-1.5 flex gap-1.5">
                  <input id="mcRepInp-${VVPlugin.esc(c.id)}" type="text" placeholder="👑 Admin উত্তর লিখুন..." class="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg bg-black/60 border border-cyan-400/40 text-[11px] text-white focus:outline-none" />
                  <button data-mc-sendrep="${VVPlugin.esc(c.id)}" class="px-2.5 py-1.5 rounded-lg bg-cyan-400 text-black text-[11px] font-extrabold shrink-0">Send</button>
                </div>
              </div>`;
          }).join("");

          if (isAdm) {
            listEl.querySelectorAll("[data-mc-rep]").forEach(btn => {
              btn.onclick = () => {
                const cid = btn.getAttribute("data-mc-rep");
                const rb = document.getElementById("mcRepBox-" + cid);
                if (rb) {
                  rb.classList.toggle("hidden");
                  const ri = document.getElementById("mcRepInp-" + cid);
                  if (ri && !rb.classList.contains("hidden")) ri.focus();
                }
              };
            });
            listEl.querySelectorAll("[data-mc-sendrep]").forEach(btn => {
              btn.onclick = async () => {
                const cid = btn.getAttribute("data-mc-sendrep");
                const ri = document.getElementById("mcRepInp-" + cid);
                const rtxt = ri ? ri.value.trim() : "";
                if (!rtxt) return;
                btn.disabled = true;
                try {
                  await VVPlugin.api("/api/p/movie_comments/reply", "POST", {
                    initData: window.Telegram.WebApp.initData, comment_id: cid, reply: rtxt
                  });
                  VVPlugin.showToast("✅ রিপ্লাই সেভ ও ইউজারকে পাঠানো হয়েছে!", "success");
                  loadMovieComments(mcCurVid);
                } catch (e) { VVPlugin.showToast(e.message, "error"); btn.disabled = false; }
              };
            });
            listEl.querySelectorAll("[data-mc-del]").forEach(btn => {
              btn.onclick = async () => {
                const cid = btn.getAttribute("data-mc-del");
                btn.disabled = true;
                try {
                  await VVPlugin.api("/api/p/movie_comments/delete", "POST", {
                    initData: window.Telegram.WebApp.initData, comment_id: cid
                  });
                  VVPlugin.showToast("🗑️ কমেন্ট ডিলিট হয়েছে!", "info");
                  loadMovieComments(mcCurVid);
                } catch (e) { VVPlugin.showToast(e.message, "error"); btn.disabled = false; }
              };
            });
          }
        } catch (e) {
          listEl.innerHTML = `<p class="text-[11px] text-rose-300 text-center py-2">${VVPlugin.esc(e.message)}</p>`;
        }
      }

      if (typeof window.openVideo === "function") {
        const _prevOpenVid = window.openVideo;
        window.openVideo = async function(id) {
          mcCurVid = String(id || "");
          const res = await _prevOpenVid.apply(this, arguments);
          loadMovieComments(mcCurVid);
          return res;
        };
      }

      const sendCmt = async () => {
        const inp = document.getElementById("mcInput");
        const btn = document.getElementById("mcSendBtn");
        const txt = inp ? inp.value.trim() : "";
        if (!txt || !mcCurVid) return;
        btn.disabled = true;
        try {
          await VVPlugin.api("/api/p/movie_comments/add", "POST", {
            initData: window.Telegram.WebApp.initData, video_id: mcCurVid, text: txt
          });
          inp.value = "";
          VVPlugin.showToast("✅ আপনার কমেন্ট যুক্ত হয়েছে!", "success");
          loadMovieComments(mcCurVid);
        } catch (e) {
          VVPlugin.showToast(e.message, "error");
        }
        btn.disabled = false;
      };

      const sb = document.getElementById("mcSendBtn");
      const si = document.getElementById("mcInput");
      const rb = document.getElementById("mcRefreshBtn");
      if (sb) sb.onclick = sendCmt;
      if (si) si.onkeydown = (e) => { if (e.key === "Enter") sendCmt(); };
      if (rb) rb.onclick = () => loadMovieComments(mcCurVid);
    })();
    """
    return {"slot": "detail_below", "html": widget_html, "script": widget_script}

async def on_startup(ctx):
    try:
        await setup._comments_col.create_index([("video_id", 1), ("created_at", -1)])
    except Exception:
        pass
