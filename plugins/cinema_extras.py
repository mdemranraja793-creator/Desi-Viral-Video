import re, html, time, secrets, asyncio
from datetime import datetime, timedelta, timezone
from bson import ObjectId
import httpx
from fastapi import Request, HTTPException
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

PLUGIN_META = {
    "id": "cinema_extras",
    "name": "🎬 Cinema Extras & AI Tools",
    "version": "1.1",
    "description": "১) 🗓️ বাংলা/হিন্দি/সাউথ/হলিউড Upcoming বড় পোস্টার ক্যালেন্ডার + 🔔 Release Alert, ২) 📤 শেয়ার কার্ড, ৩) 🤖 AI টুলস।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "enable_upcoming", "label": "🗓️ Upcoming ক্যালেন্ডার ও Release Alert চালু?", "type": "boolean", "default": True},
        {"key": "upcoming_on_home", "label": "হোম পেজেও Upcoming বাটন দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_invite_card", "label": "📤 ফরওয়ার্ডেবল সিনেমা ইনভাইট কার্ড চালু?", "type": "boolean", "default": True},
        {"key": "enable_ai_tools", "label": "🤖 দৈনন্দিন কাজের স্মার্ট AI টুলস চালু?", "type": "boolean", "default": True},
        {"key": "ai_free_daily", "label": "AI টুলস দিনে কয়বার ফ্রি ব্যবহার করা যাবে?", "type": "number", "default": 3},
        {"key": "tmdb_api_key", "label": "TMDB Key (ফাঁকা রাখলে TMDB Request প্লাগইন থেকে অটো নেবে)", "type": "text", "default": ""}
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_UPCOMING_CACHE = {"items": [], "exp": 0.0}
_CARD_COOLDOWN = {}

LANG_LABELS = {
    "bn": "🇧🇩 বাংলা",
    "hi": "🇮🇳 Hindi",
    "ta": "Tamil",
    "te": "Telugu",
    "ml": "Malayalam",
    "kn": "Kannada",
    "en": "🇺🇸 English",
    "ko": "🇰🇷 Korean",
    "ja": "🇯🇵 Japanese"
}

def _bd_today_str() -> str:
    return datetime.now(BD_TZ).strftime("%Y-%m-%d")

async def _fetch_upcoming_tmdb(api_key: str) -> list:
    now = time.time()
    if _UPCOMING_CACHE["items"] and now < _UPCOMING_CACHE["exp"]:
        return _UPCOMING_CACHE["items"]

    key = (api_key or "").strip()
    if not key:
        return []

    headers = {"Accept": "application/json"}
    auth_params = {}
    if len(key) > 45 and "." in key:
        headers["Authorization"] = f"Bearer {key}"
    else:
        auth_params["api_key"] = key

    today_dt = datetime.now(BD_TZ)
    today_iso = today_dt.strftime("%Y-%m-%d")
    next_6m_iso = (today_dt + timedelta(days=200)).strftime("%Y-%m-%d")
    next_12m_iso = (today_dt + timedelta(days=365)).strftime("%Y-%m-%d")

    items = []
    seen_ids = set()

    def _collect(results: list, max_take: int, group_hint: str = ""):
        taken = 0
        for r in results:
            tid = r.get("id")
            if not tid or tid in seen_ids:
                continue
            title = (r.get("title") or "").strip()
            p_path = r.get("poster_path") or ""
            rel = r.get("release_date") or ""
            if not title or not p_path or (rel and rel < today_iso):
                continue
            orig_lang = (r.get("original_language") or "en").lower()
            if orig_lang == "bn":
                grp = "bn"
            elif orig_lang in ("hi", "ta", "te", "ml", "kn", "pa", "mr"):
                grp = "in"
            else:
                grp = group_hint or "other"

            seen_ids.add(tid)
            items.append({
                "tmdb_id": tid,
                "title": title[:100],
                "release_date": rel or "Coming Soon",
                "lang_code": orig_lang,
                "lang_label": LANG_LABELS.get(orig_lang, orig_lang.upper()),
                "group": grp,
                "poster_url": f"https://image.tmdb.org/t/p/w500{p_path}"
            })
            taken += 1
            if taken >= max_take:
                break

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # 1) Bengali upcoming (Dhallywood + Tollywood, next 12 months)
            p_bn = {
                **auth_params,
                "with_original_language": "bn",
                "primary_release_date.gte": today_iso,
                "primary_release_date.lte": next_12m_iso,
                "sort_by": "popularity.desc",
                "include_adult": "false",
                "page": 1
            }
            # 2) Hindi + South Indian upcoming (next 6 months)
            p_in = {
                **auth_params,
                "with_original_language": "hi|ta|te|ml|kn",
                "primary_release_date.gte": today_iso,
                "primary_release_date.lte": next_6m_iso,
                "sort_by": "popularity.desc",
                "include_adult": "false",
                "page": 1
            }
            # 3) Global / Hollywood upcoming (next 6 months)
            p_gl = {
                **auth_params,
                "primary_release_date.gte": today_iso,
                "primary_release_date.lte": next_6m_iso,
                "sort_by": "popularity.desc",
                "include_adult": "false",
                "page": 1
            }
            # 4) Official TMDB upcoming (India region)
            p_up = {**auth_params, "language": "en-US", "region": "IN", "page": 1}

            resps = await asyncio.gather(
                client.get("https://api.themoviedb.org/3/discover/movie", headers=headers, params=p_bn),
                client.get("https://api.themoviedb.org/3/discover/movie", headers=headers, params=p_in),
                client.get("https://api.themoviedb.org/3/discover/movie", headers=headers, params=p_gl),
                client.get("https://api.themoviedb.org/3/movie/upcoming", headers=headers, params=p_up),
                return_exceptions=True
            )

            if not isinstance(resps[0], Exception) and resps[0].status_code == 200:
                _collect((resps[0].json() or {}).get("results") or [], 12, "bn")
            if not isinstance(resps[1], Exception) and resps[1].status_code == 200:
                _collect((resps[1].json() or {}).get("results") or [], 14, "in")
            if not isinstance(resps[3], Exception) and resps[3].status_code == 200:
                _collect((resps[3].json() or {}).get("results") or [], 10, "other")
            if not isinstance(resps[2], Exception) and resps[2].status_code == 200:
                _collect((resps[2].json() or {}).get("results") or [], 12, "other")
    except Exception as ex:
        print(f"[Upcoming TMDB Error] {ex}")
        return _UPCOMING_CACHE["items"]

    items.sort(key=lambda x: x["release_date"])
    if items:
        _UPCOMING_CACHE["items"] = items[:36]
        _UPCOMING_CACHE["exp"] = now + 21600
    return _UPCOMING_CACHE["items"]

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    alerts_col = ctx.users_col.database["release_alerts"]

    async def _get_tmdb_key(p_cfg: dict) -> str:
        k = str(p_cfg.get("tmdb_api_key") or "").strip()
        if k:
            return k
        loaded = main_ns.get("LOADED_PLUGINS") or {}
        if "tmdb_request" in loaded:
            _, t_cfg = await ctx.get_plugin_config("tmdb_request")
            return str(t_cfg.get("tmdb_api_key") or "").strip()
        return ""

    # ---------------- 1) UPCOMING MOVIES + RELEASE ALERT ----------------
    @ctx.api_router.get("/cinema_extras/upcoming")
    async def api_upcoming_movies(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cinema_extras")
        if not enabled or not p_cfg.get("enable_upcoming", True):
            raise HTTPException(400, "Upcoming ক্যালেন্ডার বন্ধ আছে।")
        tg_user = ctx.verify_telegram_init_data(request.headers.get("x-init-data", ""))
        uid = tg_user["id"]

        key = await _get_tmdb_key(p_cfg)
        if not key:
            raise HTTPException(400, "Admin-এ TMDB API Key সেট করা নেই!")

        movies = await _fetch_upcoming_tmdb(key)
        subs = await alerts_col.find({"user_id": uid, "notified": {"$ne": True}}, {"tmdb_id": 1}).to_list(100)
        sub_ids = {s.get("tmdb_id") for s in subs}
        return {"items": [{**m, "subscribed": m["tmdb_id"] in sub_ids} for m in movies]}

    @ctx.api_router.post("/cinema_extras/upcoming/alert")
    async def api_toggle_release_alert(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cinema_extras")
        if not enabled or not p_cfg.get("enable_upcoming", True):
            raise HTTPException(400, "বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        tmdb_id = int(body.get("tmdb_id") or 0)
        title = str(body.get("title") or "").strip()[:100]
        rel = str(body.get("release_date") or "")[:20]
        poster = str(body.get("poster_url") or "")[:200]
        if not tmdb_id or not title:
            raise HTTPException(400, "অবৈধ মুভি তথ্য!")

        existing = await alerts_col.find_one({"user_id": uid, "tmdb_id": tmdb_id})
        if existing:
            await alerts_col.delete_one({"_id": existing["_id"]})
            return {"ok": True, "subscribed": False}

        await alerts_col.insert_one({
            "user_id": uid,
            "tmdb_id": tmdb_id,
            "title": title,
            "release_date": rel,
            "poster_url": poster,
            "notified": False,
            "created_at": datetime.now(timezone.utc)
        })
        return {"ok": True, "subscribed": True}

    # ---------------- 2) FORWARDABLE CINEMA INVITE CARD ----------------
    @ctx.api_router.post("/cinema_extras/invite-card")
    async def api_send_invite_card(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cinema_extras")
        if not enabled or not p_cfg.get("enable_invite_card", True):
            raise HTTPException(400, "শেয়ার কার্ড ফিচারটি বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        vid_id = str(body.get("video_id") or "").strip()

        if not ObjectId.is_valid(vid_id):
            raise HTTPException(400, "ভিডিও পাওয়া যায়নি!")

        now_ts = time.time()
        if (now_ts - _CARD_COOLDOWN.get(uid, 0)) < 10:
            raise HTTPException(429, "⏳ অনুগ্রহ করে ১০ সেকেন্ড পর আবার কার্ড নিন!")

        vid = await ctx.videos_col.find_one({"_id": ObjectId(vid_id), "is_published": {"$ne": False}})
        if not vid:
            raise HTTPException(404, "ভিডিও পাওয়া যায়নি!")

        _CARD_COOLDOWN[uid] = now_ts
        s_num = vid.get("serial_num", 0)
        s_tag = f"#{s_num:02d} • " if s_num else ""
        title = html.escape(str(vid.get("title") or "Movie"))
        parts = vid.get("parts") or []
        quals = [html.escape(str(q)) for q in dict.fromkeys(p.get("quality") for p in parts if p.get("quality"))]
        info = f"🎞️ <b>Quality:</b> {' • '.join(quals)}" if quals else f"📦 <b>মোট ফাইল:</b> {len(parts):02d} টি"
        cat = html.escape(str(vid.get("category_name") or ""))
        cat_line = f"📂 <b>Category:</b> {cat}\n" if cat else ""

        bot_uname = ctx.bot_username
        ref_url = f"https://t.me/{bot_uname}?start=vid_{vid_id}_ref_{uid}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🟢 এখনই ফ্রি দেখুন (Watch Now)", url=ref_url)
        ]])
        cap = (
            f"🎬 <b>{s_tag}{title}</b>\n\n"
            f"{cat_line}{info}\n"
            f"🔥 <i>আপনার বন্ধুর পক্ষ থেকে স্পেশাল সাজেশন! নিচের বাটনে চাপ দিয়ে ফ্রি দেখুন 👇</i>"
        )

        photo_src = vid.get("thumb_file_id") or vid.get("thumbnail")
        try:
            if photo_src:
                await ctx.bot.send_photo(uid, photo=photo_src, caption=cap, parse_mode="HTML", reply_markup=kb)
            else:
                await ctx.bot.send_message(uid, text=cap, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                if vid.get("thumbnail") and photo_src != vid.get("thumbnail"):
                    await ctx.bot.send_photo(uid, photo=vid["thumbnail"], caption=cap, parse_mode="HTML", reply_markup=kb)
                else:
                    await ctx.bot.send_message(uid, text=cap, parse_mode="HTML", reply_markup=kb)
            except Exception:
                raise HTTPException(400, "কার্ড পাঠাতে প্রথমে বটে গিয়ে একবার /start দিন!")

        return {"ok": True}

    # ---------------- 3) EVERYDAY SMART AI TOOLS ----------------
    async def _get_u_ai(uid: int) -> dict:
        today = _bd_today_str()
        st = await ctx.get_data("cinema_extras", f"uai_{uid}", {}) or {}
        if st.get("date") != today:
            st = {"date": today, "used": 0, "ad_unlocks": 0, "ad_token": None}
        return st

    @ctx.api_router.get("/cinema_extras/aitools/status")
    async def api_ai_tools_status(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cinema_extras")
        if not enabled or not p_cfg.get("enable_ai_tools", True):
            raise HTTPException(400, "স্মার্ট AI টুলস বন্ধ আছে।")
        tg_user = ctx.verify_telegram_init_data(request.headers.get("x-init-data", ""))
        st = await _get_u_ai(tg_user["id"])
        free_lim = max(0, int(p_cfg.get("ai_free_daily") or 3))
        total_avail = free_lim + int(st.get("ad_unlocks") or 0)
        cfg = await ctx.get_settings()
        return {
            "used": int(st.get("used") or 0),
            "free_limit": free_lim,
            "left": max(0, total_avail - int(st.get("used") or 0)),
            "has_monetag": bool(str(cfg.get("monetag_zone_id") or "").strip())
        }

    @ctx.api_router.post("/cinema_extras/aitools/ad-start")
    async def api_ai_tools_ad_start(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        st = await _get_u_ai(uid)
        tok = secrets.token_hex(8)
        st["ad_token"] = {"token": tok, "ts": time.time()}
        await ctx.set_data("cinema_extras", f"uai_{uid}", st)
        return {"ok": True, "token": tok}

    @ctx.api_router.post("/cinema_extras/aitools/ad-complete")
    async def api_ai_tools_ad_complete(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        tok = str(body.get("token") or "")
        st = await _get_u_ai(uid)
        pend = st.get("ad_token")
        if not pend or pend.get("token") != tok:
            raise HTTPException(400, "অবৈধ সেশন!")
        st["ad_token"] = None
        if (time.time() - float(pend.get("ts") or 0)) < 1.2:
            await ctx.set_data("cinema_extras", f"uai_{uid}", st)
            raise HTTPException(400, "⚠️ বিজ্ঞাপন ব্লক হয়েছে বা সম্পূর্ণ দেখা হয়নি!")
        st["ad_unlocks"] = int(st.get("ad_unlocks") or 0) + 2
        await ctx.set_data("cinema_extras", f"uai_{uid}", st)
        return {"ok": True}

    @ctx.api_router.post("/cinema_extras/aitools/run")
    async def api_ai_tools_run(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cinema_extras")
        if not enabled or not p_cfg.get("enable_ai_tools", True):
            raise HTTPException(400, "স্মার্ট AI টুলস বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        mode = str(body.get("mode") or "ask")
        text = str(body.get("text") or "").strip()
        if len(text) < 2 or len(text) > 1000:
            raise HTTPException(400, "দয়া করে ২ থেকে ১০০০ অক্ষরের মধ্যে লিখুন!")

        st = await _get_u_ai(uid)
        free_lim = max(0, int(p_cfg.get("ai_free_daily") or 3))
        total_avail = free_lim + int(st.get("ad_unlocks") or 0)
        if int(st.get("used") or 0) >= total_avail:
            raise HTTPException(402, "আজকের ফ্রি ব্যবহার শেষ! নিচের বাটন থেকে Monetag অ্যাড দেখে আরও ২ বার ফ্রি ব্যবহার করুন।")

        cfg = await ctx.get_settings()
        keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
        call_ai = main_ns.get("call_groq_chat")
        if not keys or not callable(call_ai):
            raise HTTPException(503, "AI সার্ভিস বর্তমানে প্রস্তুত নয়।")

        prompts = {
            "translate": "You are a natural, accurate Bengali <-> English translator. If input is English, translate to clean natural Bengali. If Bengali/Banglish, translate to natural English. Give only the clean translation.",
            "writer": "You are a professional Bangladeshi office/school application, formal email, and CV/bio writer. Write a clean, ready-to-use formal format in the requested language (Bengali or English).",
            "caption": "You are a creative social media copywriter. Write 3 catchy, trendy Facebook/TikTok/Instagram captions with suitable emojis in the input's language (Bangla or English).",
            "ask": "You are a helpful, clear AI assistant for Bangladeshi users. Answer accurately, concisely, and politely in Bengali (or English if asked)."
        }
        sys_p = prompts.get(mode, prompts["ask"])
        ans, err, _ = await call_ai(keys, sys_p, [{"role": "user", "content": text}], max_tokens=800, temperature=0.7)
        if not ans:
            raise HTTPException(503, "AI উত্তর দিতে পারছে না, একটু পর আবার চেষ্টা করুন।")

        st["used"] = int(st.get("used") or 0) + 1
        await ctx.set_data("cinema_extras", f"uai_{uid}", st)
        left = max(0, total_avail - st["used"])
        return {"ok": True, "answer": ans.strip(), "left": left}

    # ---------------- BACKGROUND RELEASE ALERT NOTIFIER ----------------
    async def _release_alert_worker():
        await asyncio.sleep(30)
        while True:
            try:
                enabled, p_cfg = await ctx.get_plugin_config("cinema_extras")
                if enabled and p_cfg.get("enable_upcoming", True):
                    pending = await alerts_col.find({"notified": {"$ne": True}}).limit(30).to_list(30)
                    checked_titles = {}
                    for al in pending:
                        t = al.get("title", "")
                        if not t:
                            continue
                        if t not in checked_titles:
                            words = [w for w in re.sub(r"[^a-z0-9\s]", " ", t.lower()).split() if len(w) >= 3][:3]
                            vid = None
                            if words:
                                and_c = [{"title": {"$regex": re.escape(w), "$options": "i"}} for w in words]
                                vid = await ctx.videos_col.find_one({"is_published": {"$ne": False}, "$and": and_c})
                            checked_titles[t] = vid

                        vid_doc = checked_titles[t]
                        if vid_doc:
                            await alerts_col.update_one({"_id": al["_id"]}, {"$set": {"notified": True}})
                            if ctx.mini_app_url:
                                try:
                                    kb = InlineKeyboardMarkup(inline_keyboard=[[
                                        InlineKeyboardButton(text="🟢 এখনই দেখুন (Watch Now)", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={str(vid_doc['_id'])}"))
                                    ]])
                                    await ctx.bot.send_message(
                                        int(al["user_id"]),
                                        f"🔔 <b>রিলিজ অ্যালার্ট! আপনার অপেক্ষিত মুভিটি চলে এসেছে!</b>\n\n"
                                        f"🎬 <b>{html.escape(vid_doc.get('title', t))}</b>\n"
                                        f"👇 নিচের বাটনে চাপ দিয়ে এখনই দেখুন:",
                                        parse_mode="HTML", reply_markup=kb
                                    )
                                except Exception:
                                    pass
            except Exception as e:
                print(f"[ReleaseAlert Error] {e}")
            await asyncio.sleep(120)

    setup._alerts_col = alerts_col
    setup._alert_worker = _release_alert_worker

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    en_up = bool(p_cfg.get("enable_upcoming", True))
    up_home = bool(p_cfg.get("upcoming_on_home", True))
    en_card = bool(p_cfg.get("enable_invite_card", True))
    en_ai = bool(p_cfg.get("enable_ai_tools", True))

    btns_html = ""
    if en_up:
        btns_html += """
        <button id="ceOpenUpcomingBtn" class="w-full p-3.5 rounded-2xl bg-gradient-to-r from-cyan-500/20 to-blue-500/15 border border-cyan-400/35 flex items-center justify-between gap-2 text-left active:scale-[0.98] transition">
          <div class="flex items-center gap-3">
            <span class="text-2xl">🗓️</span>
            <div>
              <div class="text-xs font-extrabold text-cyan-300">আসন্ন মুভি ক্যালেন্ডার (Upcoming)</div>
              <div class="text-[10px] text-gray-300">বাংলা, হিন্দি ও হলিউডের রিলিজ ডেট + 🔔 Alert</div>
            </div>
          </div>
          <span class="px-3 py-1 rounded-xl bg-cyan-400 text-black text-[11px] font-extrabold shrink-0">দেখুন</span>
        </button>
        """
    if en_ai:
        btns_html += """
        <button id="ceOpenAiToolsBtn" class="w-full p-3.5 rounded-2xl bg-gradient-to-r from-fuchsia-500/20 to-purple-500/15 border border-fuchsia-400/35 flex items-center justify-between gap-2 text-left active:scale-[0.98] transition">
          <div class="flex items-center gap-3">
            <span class="text-2xl">🤖</span>
            <div>
              <div class="text-xs font-extrabold text-fuchsia-300">দৈনন্দিন স্মার্ট AI টুলস (ফ্রি!)</div>
              <div class="text-[10px] text-gray-300">অনুবাদ, দরখাস্ত/ইমেইল, ক্যাপশন ও যেকোনো প্রশ্ন</div>
            </div>
          </div>
          <span class="px-3 py-1 rounded-xl bg-fuchsia-400 text-black text-[11px] font-extrabold shrink-0">ব্যবহার</span>
        </button>
        """

    widget_html = f'<div class="space-y-2.5">{btns_html}</div>' if btns_html else ""

    script = f"""
    (function(){{
      const EN_UP = {str(en_up).lower()};
      const UP_HOME = {str(up_home).lower()};
      const EN_CARD = {str(en_card).lower()};
      const EN_AI = {str(en_ai).lower()};

      let curVidId = "";
      if (typeof window.openVideo === "function") {{
        const _prevOpen = window.openVideo;
        window.openVideo = async function(id) {{
          curVidId = String(id || "");
          return await _prevOpen.apply(this, arguments);
        }};
      }}

      // 1) Forwardable Cinema Invite Card inside Detail View
      if (EN_CARD) {{
        const detSlot = document.getElementById("plugin-slot-detail_below");
        if (detSlot) {{
          const cBtn = document.createElement("button");
          cBtn.id = "ceInviteCardBtn";
          cBtn.className = "w-full p-3 rounded-2xl bg-gradient-to-r from-emerald-500/20 to-cyan-500/20 border border-emerald-400/40 text-xs font-extrabold text-emerald-200 flex items-center justify-center gap-2 active:scale-[0.98] transition";
          cBtn.innerText = "📤 শেয়ার পোস্টার কার্ড নিন (বন্ধুদের ফরওয়ার্ড করতে)";
          cBtn.onclick = async () => {{
            if (!curVidId) return;
            cBtn.disabled = true;
            cBtn.innerText = "⏳ বটে পাঠানো হচ্ছে...";
            try {{
              await VVPlugin.api("/api/p/cinema_extras/invite-card", "POST", {{
                initData: window.Telegram.WebApp.initData,
                video_id: curVidId
              }});
              VVPlugin.showToast("✅ আপনার বট ইনবক্সে পোস্টার কার্ড পাঠানো হয়েছে! ওখান থেকে ফরওয়ার্ড করুন।", "success");
            }} catch (e) {{
              VVPlugin.showToast(e.message, "error");
            }}
            cBtn.disabled = false;
            cBtn.innerText = "📤 শেয়ার পোস্টার কার্ড নিন (বন্ধুদের ফরওয়ার্ড করতে)";
          }};
          detSlot.appendChild(cBtn);
          detSlot.classList.remove("hidden");
        }}
      }}

      // 2) Upcoming Movies Calendar (Big 2-Col Posters + Language Filter)
      async function openUpcomingModal() {{
        VVPlugin.openModal("🗓️ আসন্ন মুভি ক্যালেন্ডার", '<p class="text-xs text-gray-400 text-center py-8">TMDB থেকে লোড হচ্ছে...</p>');
        try {{
          const res = await VVPlugin.api("/api/p/cinema_extras/upcoming");
          const allItems = res.items || [];
          const body = document.getElementById("pluginModalBody");
          if (!body) return;
          if (!allItems.length) {{
            body.innerHTML = '<p class="text-xs text-gray-400 text-center py-6">কোনো আসন্ন মুভি পাওয়া যায়নি।</p>';
            return;
          }}

          let curGrp = "all";
          function renderGrid() {{
            const filtered = curGrp === "all" ? allItems : allItems.filter(x => x.group === curGrp);
            const tabs = [
              {{ id: "all", lbl: `সব (${{allItems.length}})` }},
              {{ id: "bn", lbl: "🇧🇩 বাংলা" }},
              {{ id: "in", lbl: "🇮🇳 হিন্দি/সাউথ" }},
              {{ id: "other", lbl: "🌐 ইংরেজি/অন্য" }}
            ].map(t => `<button data-ce-tab="${{t.id}}" class="px-3 py-1.5 rounded-xl text-[11px] font-extrabold whitespace-nowrap transition ${{curGrp === t.id ? 'bg-gradient-to-r from-cyan-400 to-blue-500 text-black' : 'bg-white/10 text-gray-200'}}">${{t.lbl}}</button>`).join("");

            const cardsHtml = filtered.length ? filtered.map(m => {{
              const origIdx = allItems.indexOf(m);
              return `
                <div class="rounded-2xl overflow-hidden bg-black/50 border border-white/15 flex flex-col justify-between">
                  <div class="relative">
                    <img src="${{VVPlugin.esc(m.poster_url)}}" class="w-full aspect-[2/3] object-cover bg-white/5" />
                    <span class="absolute top-1.5 left-1.5 px-2 py-0.5 rounded-lg bg-black/85 border border-white/15 text-[10px] font-bold text-white">${{VVPlugin.esc(m.lang_label || m.lang_code)}}</span>
                    <span class="absolute bottom-1.5 left-1.5 px-2 py-0.5 rounded-lg bg-black/85 text-[10px] font-extrabold text-amber-300">📅 ${{VVPlugin.esc(m.release_date)}}</span>
                  </div>
                  <div class="p-2 space-y-2">
                    <div class="text-xs font-extrabold text-white line-clamp-2 leading-snug min-h-[32px]">${{VVPlugin.esc(m.title)}}</div>
                    <button data-ce-al="${{origIdx}}" class="w-full py-1.5 rounded-xl text-[11px] font-extrabold transition active:scale-95 ${{m.subscribed ? 'bg-emerald-500/25 border border-emerald-400/50 text-emerald-300' : 'bg-cyan-400 text-black'}}">
                      ${{m.subscribed ? '🔔 অ্যালার্ট অন' : '🔔 Alert দিন'}}
                    </button>
                  </div>
                </div>
              `;
            }}).join('') : '<p class="col-span-2 text-xs text-gray-400 text-center py-6">এই ক্যাটাগরিতে এখনো কোনো আসন্ন মুভি নেই।</p>';

            body.innerHTML = `
              <div class="text-[11px] text-cyan-200 bg-cyan-500/10 border border-cyan-400/20 p-2 rounded-xl">
                🔔 পছন্দের মুভিতে <b>Alert</b> অন রাখলে, অ্যাপে আসা মাত্রই বট আপনাকে জানিয়ে দেবে!
              </div>
              <div class="flex gap-1.5 overflow-x-auto no-scrollbar pb-1">${{tabs}}</div>
              <div class="grid grid-cols-2 gap-3 max-h-[58vh] overflow-y-auto pr-0.5">${{cardsHtml}}</div>
            `;

            body.querySelectorAll("[data-ce-tab]").forEach(tb => {{
              tb.onclick = () => {{ curGrp = tb.getAttribute("data-ce-tab"); renderGrid(); }};
            }});

            body.querySelectorAll("[data-ce-al]").forEach(btn => {{
              btn.onclick = async () => {{
                const m = allItems[Number(btn.getAttribute("data-ce-al"))];
                btn.disabled = true;
                try {{
                  const r = await VVPlugin.api("/api/p/cinema_extras/upcoming/alert", "POST", {{
                    initData: window.Telegram.WebApp.initData,
                    tmdb_id: m.tmdb_id, title: m.title, release_date: m.release_date, poster_url: m.poster_url
                  }});
                  m.subscribed = r.subscribed;
                  btn.className = "w-full py-1.5 rounded-xl text-[11px] font-extrabold transition active:scale-95 " +
                    (r.subscribed ? "bg-emerald-500/25 border border-emerald-400/50 text-emerald-300" : "bg-cyan-400 text-black");
                  btn.innerText = r.subscribed ? "🔔 অ্যালার্ট অন" : "🔔 Alert দিন";
                  VVPlugin.showToast(r.subscribed ? "🔔 অ্যালার্ট সেট হয়েছে! আপলোড হলেই বট জানাবে।" : "অ্যালার্ট বন্ধ করা হয়েছে।", "info");
                }} catch (e) {{
                  VVPlugin.showToast(e.message, "error");
                }}
                btn.disabled = false;
              }};
            }});
          }}
          renderGrid();
        }} catch (e) {{
          VVPlugin.showToast(e.message, "error");
        }}
      }}

      if (EN_UP) {{
        const upBtn = document.getElementById("ceOpenUpcomingBtn");
        if (upBtn) upBtn.onclick = openUpcomingModal;

        if (UP_HOME) {{
          const homeSlot = document.getElementById("plugin-slot-home_top");
          if (homeSlot) {{
            const hBtn = document.createElement("button");
            hBtn.className = "w-full p-2.5 rounded-2xl bg-gradient-to-r from-cyan-500/15 to-blue-500/15 border border-cyan-400/30 flex items-center justify-between text-xs font-bold text-cyan-200 active:scale-[0.98] transition";
            hBtn.innerHTML = '<span>🗓️ আসন্ন নতুন মুভি ক্যালেন্ডার (বাংলা/হিন্দি/সব)</span><span class="px-2.5 py-0.5 rounded-lg bg-cyan-400 text-black text-[10px] font-extrabold">🔔 Alert</span>';
            hBtn.onclick = openUpcomingModal;
            homeSlot.appendChild(hBtn);
            homeSlot.classList.remove("hidden");
          }}
        }}
      }}

      // 3) Everyday Smart AI Tools Modal
      async function openAiToolsModal() {{
        VVPlugin.openModal("🤖 দৈনন্দিন স্মার্ট AI টুলস", '<p class="text-xs text-gray-400 text-center py-6">লোড হচ্ছে...</p>');
        try {{
          const st = await VVPlugin.api("/api/p/cinema_extras/aitools/status");
          const body = document.getElementById("pluginModalBody");
          if (!body) return;
          body.innerHTML = `
            <div class="space-y-3 text-xs">
              <div class="flex items-center justify-between px-3 py-2 rounded-xl bg-white/5 border border-white/10">
                <span class="text-gray-300">আজকের অবশিষ্ট ব্যবহার:</span>
                <b id="ceAiLeftTxt" class="text-fuchsia-300">${{st.left}} বার</b>
              </div>
              <select id="ceAiMode" class="w-full px-3 py-2.5 rounded-xl bg-black/50 border border-white/15 text-xs text-white">
                <option value="ask">📚 যেকোনো প্রশ্ন / পড়াশোনার হেল্প</option>
                <option value="translate">🌐 বাংলা ↔ ইংলিশ অনুবাদ</option>
                <option value="writer">📄 দরখাস্ত / ইমেইল / CV লেখা</option>
                <option value="caption">✍️ ফেসবুক / টিকটক ক্যাপশন মেকার</option>
              </select>
              <textarea id="ceAiInp" rows="3" placeholder="এখানে বাংলা বা ইংরেজিতে লিখুন..." class="w-full px-3 py-2.5 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-fuchsia-400"></textarea>
              <button id="ceAiRunBtn" class="w-full py-2.5 rounded-xl bg-gradient-to-r from-fuchsia-500 to-purple-600 text-white font-extrabold text-xs">✨ উত্তর তৈরি করুন</button>
              ${{st.has_monetag ? '<button id="ceAiAdBtn" class="hidden w-full py-2.5 rounded-xl bg-gradient-to-r from-amber-400 to-orange-500 text-black font-extrabold text-xs">📺 Monetag অ্যাড দেখে +২ বার ফ্রি নিন</button>' : ''}}
              <div id="ceAiOutWrap" class="hidden space-y-2">
                <div id="ceAiOut" class="p-3 rounded-2xl bg-black/50 border border-fuchsia-400/30 text-xs text-gray-100 whitespace-pre-line leading-relaxed max-h-48 overflow-y-auto"></div>
                <button id="ceAiCopyBtn" class="w-full py-2 rounded-xl bg-white/10 text-cyan-300 font-bold text-[11px]">📋 উত্তর কপি করুন</button>
              </div>
            </div>
          `;

          const runBtn = document.getElementById("ceAiRunBtn");
          const adBtn = document.getElementById("ceAiAdBtn");
          if (st.left <= 0 && adBtn) adBtn.classList.remove("hidden");

          runBtn.onclick = async () => {{
            const text = document.getElementById("ceAiInp").value.trim();
            const mode = document.getElementById("ceAiMode").value;
            if (!text) return;
            runBtn.disabled = true;
            runBtn.innerText = "⏳ লিখছে...";
            try {{
              const res = await VVPlugin.api("/api/p/cinema_extras/aitools/run", "POST", {{
                initData: window.Telegram.WebApp.initData, mode, text
              }});
              document.getElementById("ceAiLeftTxt").innerText = res.left + " বার";
              document.getElementById("ceAiOut").innerText = res.answer;
              document.getElementById("ceAiOutWrap").classList.remove("hidden");
              if (res.left <= 0 && adBtn) adBtn.classList.remove("hidden");
            }} catch (e) {{
              VVPlugin.showToast(e.message, "error");
              if (adBtn) adBtn.classList.remove("hidden");
            }}
            runBtn.disabled = false;
            runBtn.innerText = "✨ উত্তর তৈরি করুন";
          }};

          if (adBtn) {{
            adBtn.onclick = async () => {{
              const zone = VVPlugin.getConfig().monetag_zone_id;
              const fn = window["show_" + zone];
              if (typeof fn !== "function") {{
                VVPlugin.showToast("🚫 AdBlocker বন্ধ করুন বা রিলোড দিন!", "error");
                return;
              }}
              adBtn.disabled = true;
              try {{
                const s = await VVPlugin.api("/api/p/cinema_extras/aitools/ad-start", "POST", {{
                  initData: window.Telegram.WebApp.initData
                }});
                const t0 = Date.now();
                await fn();
                if (Date.now() - t0 < 1200) throw new Error("⚠️ বিজ্ঞাপন ব্লক হয়েছে!");
                await VVPlugin.api("/api/p/cinema_extras/aitools/ad-complete", "POST", {{
                  initData: window.Telegram.WebApp.initData, token: s.token
                }});
                VVPlugin.showToast("✅ +২ বার ফ্রি ব্যবহার আনলক হয়েছে!", "success");
                openAiToolsModal();
              }} catch (e) {{
                VVPlugin.showToast(e.message || "অ্যাড সম্পন্ন হয়নি!", "error");
                adBtn.disabled = false;
              }}
            }};
          }}

          document.getElementById("ceAiCopyBtn").onclick = () => {{
            navigator.clipboard.writeText(document.getElementById("ceAiOut").innerText);
            VVPlugin.showToast("উত্তর কপি হয়েছে!", "success");
          }};
        }} catch (e) {{
          VVPlugin.showToast(e.message, "error");
        }}
      }}

      if (EN_AI) {{
        const aiBtn = document.getElementById("ceOpenAiToolsBtn");
        if (aiBtn) aiBtn.onclick = openAiToolsModal;
      }}
    }})();
    """
    return {"slot": "profile_tools", "html": widget_html, "script": script}

async def on_startup(ctx):
    alerts_col = setup._alerts_col
    try:
        await alerts_col.create_index([("user_id", 1), ("tmdb_id", 1)], unique=True)
        await alerts_col.create_index("notified")
    except Exception:
        pass
    asyncio.create_task(setup._alert_worker())
