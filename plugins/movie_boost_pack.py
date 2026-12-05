import re, json, html, time, random, secrets, asyncio
from datetime import datetime, timedelta, timezone
from bson import ObjectId
from fastapi import Request, HTTPException

PLUGIN_META = {
    "id": "movie_boost_pack",
    "name": "🚀 Movie Experience & AI Quiz Pack",
    "version": "1.0",
    "description": "১) 🔇 সাউন্ড ওয়ার্নিং (VLC/MX), ২) 📖 AI শর্ট রিভিউ, ৩) ⚔️ AI ডেইলি মুভি কুইজ অ্যারেনা (Monetag 50-50 Hint সহ)।",
    "default_enabled": True,
    "ui_slot": "detail_below",
    "config_schema": [
        {"key": "enable_audio_warning", "label": "🔇 সাউন্ড না আসার ওয়ার্নিং দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_ai_review", "label": "📖 AI শর্ট রিভিউ বাটন দেখাবে?", "type": "boolean", "default": True},
        {"key": "enable_quiz", "label": "⚔️ AI মুভি কুইজ অ্যারেনা চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "quiz_show_on_home", "label": "হোম পেজেও কুইজ ব্যানার দেখাবে?", "type": "boolean", "default": True},
        {"key": "quiz_free_rounds", "label": "দিনে ফ্রি কুইজ রাউন্ড কয়টি?", "type": "number", "default": 1},
        {"key": "quiz_max_rounds", "label": "দিনে মোট সর্বোচ্চ রাউন্ড (ফ্রি + কয়েন)", "type": "number", "default": 4},
        {"key": "quiz_entry_coins", "label": "অতিরিক্ত রাউন্ডের এন্ট্রি ফি (কয়েন)", "type": "number", "default": 5},
        {"key": "quiz_coin_per_ans", "label": "প্রতি সঠিক উত্তরে কত কয়েন?", "type": "number", "default": 3},
        {"key": "quiz_perfect_bonus", "label": "৫/৫ সঠিক হলে অতিরিক্ত জ্যাকপট বোনাস", "type": "number", "default": 5}
    ]
}

BD_TZ = timezone(timedelta(hours=6))
_QUIZ_GEN_LOCK = None
_REV_LOCKS = {}

FALLBACK_QUESTIONS = [
    {"q": "‘ঝুকেগা নাহি সালা’ — এই বিখ্যাত ডায়ালগটি কোন মুভির?", "options": ["KGF 2", "Pushpa: The Rise", "RRR", "Salaar"], "ans": 1, "hint": "অল্লু অর্জুন অভিনীত চন্দন কাঠের মুভি।"},
    {"q": "‘রকি ভাই’ চরিত্রটি কোন ব্লকবাস্টার মুভির প্রধান নায়ক?", "options": ["KGF", "Baahubali", "Vikram", "Leo"], "ans": 0, "hint": "যশ (Yash) অভিনীত কন্নড় মুভি।"},
    {"q": "‘পঞ্চায়েত (Panchayat)’ ওয়েব সিরিজের সচিব জি চরিত্রে কে অভিনয় করেছেন?", "options": ["পঙ্কজ ত্রিপাঠি", "জিতেন্দ্র কুমার", "মনোজ বাজপেয়ী", "আলী ফজল"], "ans": 1, "hint": "‘কোটা ফ্যাক্টরি’ খ্যাত অভিনেতা।"},
    {"q": "‘কাটাপ্পা নে বাহুবলী কো কিউ মারা?’ — এটি কোন মুভি সিরিজের প্রশ্ন?", "options": ["RRR", "Baahubali", "Kalki 2898 AD", "Magadheera"], "ans": 1, "hint": "এস. এস. রাজামৌলির রাজকীয় মুভি।"},
    {"q": "শাহরুখ খানের ‘Jawan’ মুভিটির পরিচালক কে?", "options": ["সিদ্ধার্থ আনন্দ", "অ্যাটলি (Atlee)", "রাজকুমার হিরানি", "রোহিত শেঠি"], "ans": 1, "hint": "দক্ষিণ ভারতের তরুণ জনপ্রিয় পরিচালক।"},
    {"q": "‘মুন্না ভাইয়া’ কোন জনপ্রিয় ভারতীয় ওয়েব সিরিজের চরিত্র?", "options": ["Sacred Games", "Mirzapur", "The Family Man", "Farzi"], "ans": 1, "hint": "কালীন ভাইয়ার ছেলে!"},
    {"q": "‘Thanos’ মার্ভেলের কোন মুভিতে সবগুলো Infinity Stone সংগ্রহ করে?", "options": ["Avengers: Endgame", "Avengers: Infinity War", "Thor: Ragnarok", "Civil War"], "ans": 1, "hint": "২০১৮ সালে রিলিজ হওয়া পর্বটি।"},
    {"q": "বাংলা সুপারহিট মুভি ‘তুফান (Toofan)’-এ প্রধান চরিত্রে কে অভিনয় করেছেন?", "options": ["আরিফিন শুভ", "শাকিব খান", "আফরান নিশো", "চঞ্চল চৌধুরী"], "ans": 1, "hint": "রায়হান রাফী পরিচালিত ২০২৪ সালের মুভি।"},
    {"q": "‘Money Heist’ সিরিজে দলনেতার কোড নাম কী ছিল?", "options": ["Berlin", "Tokyo", "The Professor", "Denver"], "ans": 2, "hint": "চশমা পরা মাস্টারমাইন্ড!"},
    {"q": "‘3 Idiots’ মুভিতে ‘র‍্যাঞ্চো’ চরিত্রে কে অভিনয় করেছিলেন?", "options": ["সালমান খান", "আমির খান", "আর. মাধবন", "শরমন জোশী"], "ans": 1, "hint": "অল ইজ ওয়েল!"}
]

def _bd_today_str() -> str:
    return datetime.now(BD_TZ).strftime("%Y-%m-%d")

def _get_quiz_lock():
    global _QUIZ_GEN_LOCK
    if _QUIZ_GEN_LOCK is None:
        _QUIZ_GEN_LOCK = asyncio.Lock()
    return _QUIZ_GEN_LOCK

def _parse_quiz_json(raw_txt: str) -> list:
    m = re.search(r"\[[\s\S]*\]", raw_txt or "")
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
        valid = []
        for item in arr:
            if not isinstance(item, dict):
                continue
            q = str(item.get("q") or "").strip()
            opts = item.get("options") or []
            ans = item.get("ans")
            hint = str(item.get("hint") or "").strip()
            if q and isinstance(opts, list) and len(opts) == 4 and isinstance(ans, int) and 0 <= ans <= 3:
                valid.append({
                    "q": q[:220],
                    "options": [str(o)[:80] for o in opts],
                    "ans": ans,
                    "hint": hint[:120]
                })
        return valid
    except Exception:
        return []

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__

    # ---------------- 1) AI SPOILER-FREE MOVIE REVIEW (CACHED FOREVER) ----------------
    @ctx.api_router.post("/movie_boost/review")
    async def api_movie_review(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_boost_pack")
        if not enabled or not p_cfg.get("enable_ai_review", True):
            raise HTTPException(400, "AI রিভিউ বর্তমানে বন্ধ আছে।")

        body = await request.json()
        ctx.verify_telegram_init_data(body.get("initData", ""))
        vid_id = str(body.get("video_id") or "").strip()
        if not ObjectId.is_valid(vid_id):
            raise HTTPException(400, "Invalid video ID")

        cache_key = f"rev_{vid_id}"
        cached = await ctx.get_data("movie_boost_pack", cache_key)
        if cached:
            return {"ok": True, "review": cached, "cached": True}

        lock = _REV_LOCKS.setdefault(vid_id, asyncio.Lock())
        async with lock:
            cached2 = await ctx.get_data("movie_boost_pack", cache_key)
            if cached2:
                return {"ok": True, "review": cached2, "cached": True}

            vid = await ctx.videos_col.find_one({"_id": ObjectId(vid_id)})
            if not vid:
                raise HTTPException(404, "ভিডিও পাওয়া যায়নি!")

            if vid.get("is_18"):
                msg = "🔞 এটি ১৮+ প্রাপ্তবয়স্ক ক্যাটাগরির কনটেন্ট।"
                await ctx.set_data("movie_boost_pack", cache_key, msg)
                return {"ok": True, "review": msg, "cached": False}

            cfg = await ctx.get_settings()
            keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
            call_ai = main_ns.get("call_groq_chat")
            if not keys or not callable(call_ai):
                raise HTTPException(503, "AI সার্ভিস বর্তমানে প্রস্তুত নয়।")

            title = str(vid.get("title") or "").strip()
            ctype = str(vid.get("content_type") or "movie")
            cat_name = str(vid.get("category_name") or "")

            sys_prompt = (
                "You are a concise Bangladeshi movie critic. Write a spoiler-free mini overview in natural Bengali for a Telegram movie app. "
                "Format strictly in 3 short lines with emojis:\n"
                "🎭 ধরন ও গল্প: (1 short sentence, NO ending spoilers)\n"
                "🔥 কেন দেখবেন: (1 short catchy sentence)\n"
                "👨‍👩‍👧 সবার সাথে দেখা যাবে?: (হ্যাঁ / কিছুটা ১৮+ বা ভায়োলেন্স আছে / একা দেখাই ভালো)\n"
                "Max 65 words total."
            )
            user_prompt = f"Title: {title}\nType: {ctype}\nCategory: {cat_name}"
            txt, err, _ = await call_ai(keys, sys_prompt, [{"role": "user", "content": user_prompt}], max_tokens=450, temperature=0.6)
            if not txt:
                raise HTTPException(503, "এই মুহূর্তে রিভিউ তৈরি করা যায়নি, একটু পর চেষ্টা করুন!")

            clean_rev = txt.strip()[:600]
            await ctx.set_data("movie_boost_pack", cache_key, clean_rev)
            return {"ok": True, "review": clean_rev, "cached": False}

    # ---------------- 2) AI DAILY MOVIE QUIZ ARENA ----------------
    async def _get_daily_quiz_bank(today: str) -> list:
        bank_key = f"quiz_bank_{today}"
        bank = await ctx.get_data("movie_boost_pack", bank_key)
        if isinstance(bank, list) and len(bank) >= 5:
            return bank

        lock = _get_quiz_lock()
        async with lock:
            bank = await ctx.get_data("movie_boost_pack", bank_key)
            if isinstance(bank, list) and len(bank) >= 5:
                return bank

            cfg = await ctx.get_settings()
            keys = [str(k).strip() for k in (cfg.get("groq_api_keys") or []) if str(k).strip()]
            call_ai = main_ns.get("call_groq_chat")
            if keys and callable(call_ai):
                sys_p = (
                    "Generate 8 fun, accurate multiple-choice movie trivia questions in Bengali mixing Bollywood, South Indian, Bangla, and popular Hollywood/Web Series. "
                    "Return ONLY a valid JSON array of 8 objects with keys:\n"
                    '[{"q": "question in Bengali", "options": ["opt1", "opt2", "opt3", "opt4"], "ans": 0, "hint": "short Bengali clue"}]\n'
                    "No markdown or extra text."
                )
                raw, _, _ = await call_ai(keys, sys_p, [{"role": "user", "content": f"Date seed: {today}. Create 8 fresh questions."}], max_tokens=1200, temperature=0.85)
                parsed = _parse_quiz_json(raw)
                if len(parsed) >= 5:
                    await ctx.set_data("movie_boost_pack", bank_key, parsed)
                    return parsed

            return FALLBACK_QUESTIONS

    async def _get_u_quiz(uid: int) -> dict:
        today = _bd_today_str()
        st = await ctx.get_data("movie_boost_pack", f"uq_{uid}", {}) or {}
        if st.get("date") != today:
            st = {
                "date": today,
                "rounds_played": 0,
                "best_score": 0,
                "today_coins": 0,
                "active": None,
                "pending_hint_token": None
            }
        return st

    async def _save_u_quiz(uid: int, st: dict):
        await ctx.set_data("movie_boost_pack", f"uq_{uid}", st)

    @ctx.api_router.get("/movie_boost/quiz/status")
    async def api_quiz_status(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_boost_pack")
        if not enabled or not p_cfg.get("enable_quiz", True):
            raise HTTPException(400, "কুইজ অ্যারেনা বর্তমানে বন্ধ আছে।")
        tg_user = ctx.verify_telegram_init_data(request.headers.get("x-init-data", ""))
        uid = tg_user["id"]

        st = await _get_u_quiz(uid)
        free_r = max(0, int(p_cfg.get("quiz_free_rounds") or 1))
        max_r = max(free_r, int(p_cfg.get("quiz_max_rounds") or 4))
        played = int(st.get("rounds_played") or 0)
        entry_cost = 0 if played < free_r else max(1, int(p_cfg.get("quiz_entry_coins") or 5))
        per_ans = max(1, int(p_cfg.get("quiz_coin_per_ans") or 3))
        perf_bonus = max(0, int(p_cfg.get("quiz_perfect_bonus") or 5))

        user = await ctx.users_col.find_one({"user_id": uid}) or {}
        cfg = await ctx.get_settings()

        act = st.get("active")
        active_view = None
        if isinstance(act, dict) and act.get("idx", 0) < len(act.get("questions", [])):
            cur_q = act["questions"][act["idx"]]
            active_view = {
                "step": act["idx"] + 1,
                "total": len(act["questions"]),
                "score": act.get("score", 0),
                "earned": act.get("earned", 0),
                "hint_used": bool(act.get("hint_used")),
                "q": cur_q["q"],
                "options": cur_q["options"]
            }

        return {
            "coins": user.get("coins", 0),
            "rounds_played": played,
            "max_rounds": max_r,
            "free_left": max(0, free_r - played),
            "entry_cost": entry_cost,
            "per_ans": per_ans,
            "perfect_bonus": perf_bonus,
            "best_score": int(st.get("best_score") or 0),
            "today_coins": int(st.get("today_coins") or 0),
            "has_monetag": bool(str(cfg.get("monetag_zone_id") or "").strip()),
            "active": active_view
        }

    @ctx.api_router.post("/movie_boost/quiz/start")
    async def api_quiz_start(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_boost_pack")
        if not enabled or not p_cfg.get("enable_quiz", True):
            raise HTTPException(400, "কুইজ অ্যারেনা বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]

        st = await _get_u_quiz(uid)
        if isinstance(st.get("active"), dict) and st["active"].get("idx", 0) < len(st["active"].get("questions", [])):
            raise HTTPException(400, "আপনার একটি কুইজ ইতিমধ্যেই চলছে!")

        free_r = max(0, int(p_cfg.get("quiz_free_rounds") or 1))
        max_r = max(free_r, int(p_cfg.get("quiz_max_rounds") or 4))
        played = int(st.get("rounds_played") or 0)
        if played >= max_r:
            raise HTTPException(400, f"আজকের সর্বোচ্চ {max_r} রাউন্ড খেলা শেষ! আগামীকাল আবার আসুন।")

        entry_cost = 0 if played < free_r else max(1, int(p_cfg.get("quiz_entry_coins") or 5))
        if entry_cost > 0:
            res = await ctx.users_col.update_one({"user_id": uid, "coins": {"$gte": entry_cost}}, {"$inc": {"coins": -entry_cost}})
            if res.modified_count == 0:
                raise HTTPException(400, f"খেলতে {entry_cost} কয়েন প্রয়োজন!")

        bank = await _get_daily_quiz_bank(st["date"])
        picked = random.sample(bank, min(5, len(bank)))
        st["rounds_played"] = played + 1
        st["active"] = {
            "questions": picked,
            "idx": 0,
            "score": 0,
            "earned": 0,
            "hint_used": False
        }
        await _save_u_quiz(uid, st)
        user = await ctx.users_col.find_one({"user_id": uid}) or {}
        q0 = picked[0]
        return {
            "ok": True,
            "coins": user.get("coins", 0),
            "question": {
                "step": 1, "total": len(picked), "score": 0, "earned": 0,
                "hint_used": False, "q": q0["q"], "options": q0["options"]
            }
        }

    @ctx.api_router.post("/movie_boost/quiz/hint/start")
    async def api_quiz_hint_start(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_boost_pack")
        if not enabled or not p_cfg.get("enable_quiz", True):
            raise HTTPException(400, "বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        st = await _get_u_quiz(uid)
        act = st.get("active")
        if not isinstance(act, dict) or act.get("idx", 0) >= len(act.get("questions", [])):
            raise HTTPException(400, "কোনো চলমান কুইজ নেই!")
        if act.get("hint_used"):
            raise HTTPException(400, "এই রাউন্ডে ইতিমধ্যেই Hint নেওয়া হয়েছে!")

        tok = secrets.token_hex(8)
        st["pending_hint_token"] = {"token": tok, "ts": time.time()}
        await _save_u_quiz(uid, st)
        return {"ok": True, "token": tok}

    @ctx.api_router.post("/movie_boost/quiz/hint/complete")
    async def api_quiz_hint_complete(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        tok = str(body.get("token") or "")

        st = await _get_u_quiz(uid)
        pend = st.get("pending_hint_token")
        if not pend or pend.get("token") != tok:
            raise HTTPException(400, "অবৈধ সেশন!")
        st["pending_hint_token"] = None
        if (time.time() - float(pend.get("ts") or 0)) < 1.2:
            await _save_u_quiz(uid, st)
            raise HTTPException(400, "⚠️ বিজ্ঞাপনটি ব্লক বা সম্পূর্ণ দেখা হয়নি!")

        act = st.get("active")
        if not isinstance(act, dict) or act.get("idx", 0) >= len(act.get("questions", [])):
            raise HTTPException(400, "কোনো চলমান কুইজ নেই!")

        cur_q = act["questions"][act["idx"]]
        wrong_indices = [i for i in range(4) if i != cur_q["ans"]]
        eliminated = random.sample(wrong_indices, 2)
        act["hint_used"] = True
        await _save_u_quiz(uid, st)
        return {"ok": True, "eliminated": eliminated, "hint_text": cur_q.get("hint", "")}

    @ctx.api_router.post("/movie_boost/quiz/answer")
    async def api_quiz_answer(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("movie_boost_pack")
        if not enabled or not p_cfg.get("enable_quiz", True):
            raise HTTPException(400, "বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        chosen = int(body.get("option", -1))

        st = await _get_u_quiz(uid)
        act = st.get("active")
        if not isinstance(act, dict) or act.get("idx", 0) >= len(act.get("questions", [])):
            raise HTTPException(400, "কোনো চলমান কুইজ নেই!")

        idx = act["idx"]
        cur_q = act["questions"][idx]
        correct_ans = cur_q["ans"]
        is_correct = (chosen == correct_ans)

        per_ans = max(1, int(p_cfg.get("quiz_coin_per_ans") or 3))
        perf_bonus = max(0, int(p_cfg.get("quiz_perfect_bonus") or 5))

        gained = 0
        if is_correct:
            act["score"] = int(act.get("score") or 0) + 1
            gained += per_ans

        act["idx"] = idx + 1
        total_q = len(act["questions"])
        finished = (act["idx"] >= total_q)
        bonus_gained = 0

        if finished and act["score"] == total_q and perf_bonus > 0:
            bonus_gained = perf_bonus
            gained += perf_bonus

        if gained > 0:
            act["earned"] = int(act.get("earned") or 0) + gained
            st["today_coins"] = int(st.get("today_coins") or 0) + gained
            await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": gained}})

        next_q = None
        if finished:
            if act["score"] > int(st.get("best_score") or 0):
                st["best_score"] = act["score"]
            if act["score"] >= total_q:
                await ctx.log_live_activity(f"⚔️ {tg_user.get('first_name', 'User')[:12]} মুভি কুইজে ৫/৫ জিতে +{act['earned']} কয়েন পেয়েছে!")
            final_summary = {"score": act["score"], "total": total_q, "earned": act["earned"], "bonus": bonus_gained}
            st["active"] = None
        else:
            final_summary = None
            nq = act["questions"][act["idx"]]
            next_q = {
                "step": act["idx"] + 1, "total": total_q,
                "score": act["score"], "earned": act["earned"],
                "hint_used": bool(act.get("hint_used")),
                "q": nq["q"], "options": nq["options"]
            }

        await _save_u_quiz(uid, st)
        user = await ctx.users_col.find_one({"user_id": uid}) or {}
        return {
            "ok": True,
            "is_correct": is_correct,
            "correct_ans": correct_ans,
            "gained": gained,
            "coins": user.get("coins", 0),
            "finished": finished,
            "summary": final_summary,
            "next_question": next_q
        }

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    en_audio = bool(p_cfg.get("enable_audio_warning", True))
    en_rev = bool(p_cfg.get("enable_ai_review", True))
    en_quiz = bool(p_cfg.get("enable_quiz", True))
    quiz_home = bool(p_cfg.get("quiz_show_on_home", True))

    detail_html = ""
    if en_audio or en_rev:
        audio_btn = """
        <button id="mebAudioWarnBtn" class="w-full p-2.5 rounded-2xl bg-amber-500/10 border border-amber-400/35 flex items-center justify-between gap-2 text-left active:scale-[0.98] transition">
          <div class="flex items-center gap-2 min-w-0">
            <span class="text-base shrink-0">🔇</span>
            <div class="text-[11px] font-bold text-amber-200 truncate">মুভিতে সরাসরি সাউন্ড আসছে না? <span class="text-amber-400 underline">সমাধান দেখুন</span></div>
          </div>
          <span class="text-xs text-amber-300 font-bold shrink-0">→</span>
        </button>
        """ if en_audio else ""

        rev_box = """
        <div id="mebReviewWrap" class="glass rounded-2xl p-3 border border-cyan-400/25 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-cyan-300">📖 গল্পটা কেমন? (AI রিভিউ)</span>
            <button id="mebGenRevBtn" class="px-3 py-1 rounded-xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black text-[11px] font-extrabold active:scale-95 transition">✨ দেখুন</button>
          </div>
          <div id="mebRevText" class="hidden text-xs text-gray-200 leading-relaxed whitespace-pre-line"></div>
        </div>
        """ if en_rev else ""

        detail_html = f"""<div class="space-y-2.5">{audio_btn}{rev_box}</div>"""

    script = f"""
    (function(){{
      const EN_AUDIO = {str(en_audio).lower()};
      const EN_REV = {str(en_rev).lower()};
      const EN_QUIZ = {str(en_quiz).lower()};
      const QUIZ_HOME = {str(quiz_home).lower()};

      let curDetailVidId = "";
      if (typeof window.openVideo === "function") {{
        const _origOpen = window.openVideo;
        window.openVideo = async function(id) {{
          curDetailVidId = String(id || "");
          const rTxt = document.getElementById("mebRevText");
          const rBtn = document.getElementById("mebGenRevBtn");
          if (rTxt) {{ rTxt.innerText = ""; rTxt.classList.add("hidden"); }}
          if (rBtn) {{ rBtn.disabled = false; rBtn.innerText = "✨ দেখুন"; rBtn.classList.remove("hidden"); }}
          return await _origOpen.apply(this, arguments);
        }};
      }}

      // Move Audio Warning neatly right above #partsList so users notice before downloading
      const audioBtn = document.getElementById("mebAudioWarnBtn");
      const partsListEl = document.getElementById("partsList");
      if (audioBtn && partsListEl) {{
        partsListEl.insertAdjacentElement("beforebegin", audioBtn);
      }}

      if (EN_AUDIO && audioBtn) {{
        audioBtn.onclick = () => {{
          VVPlugin.openModal("🔇 সাউন্ড না আসার সমাধান", `
            <div class="space-y-3 text-xs text-gray-200 leading-relaxed">
              <div class="p-3 rounded-2xl bg-amber-500/15 border border-amber-400/35 text-amber-100">
                ⚠️ অনেক হাই-কোয়ালিটি (HD / Dual Audio / MKV) মুভি টেলিগ্রামের ভেতর সরাসরি চালালে সাউন্ড শোনা যায় না।
              </div>
              <div class="p-3 rounded-2xl bg-white/5 border border-white/10 space-y-1.5">
                <div class="font-extrabold text-emerald-300">✅ ১০০% সমাধান (মাত্র ২ ধাপ):</div>
                <p>১️⃣ ভিডিওটি টেলিগ্রাম থেকে সম্পূর্ণ <b>Download / Save to Downloads</b> করুন 📥</p>
                <p>২️⃣ এরপর <b>VLC Player</b> অথবা <b>MX Player</b> দিয়ে ভিডিওটি প্লে করুন—১০০% ক্লিয়ার সাউন্ড পাবেন ও ভাষাও বদলাতে পারবেন! 🎧</p>
              </div>
              <div class="grid grid-cols-2 gap-2">
                <button id="mebOpenVlc" class="py-2.5 rounded-xl bg-gradient-to-r from-orange-400 to-amber-500 text-black font-extrabold text-[11px]">🟠 VLC Player নিন</button>
                <button id="mebOpenMx" class="py-2.5 rounded-xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black font-extrabold text-[11px]">🔵 MX Player নিন</button>
              </div>
            </div>
          `);
          const tg = window.Telegram.WebApp;
          document.getElementById("mebOpenVlc").onclick = () => tg.openLink("https://play.google.com/store/apps/details?id=org.videolan.vlc");
          document.getElementById("mebOpenMx").onclick = () => tg.openLink("https://play.google.com/store/apps/details?id=com.mxtech.videoplayer.ad");
        }};
      }}

      if (EN_REV) {{
        const rBtn = document.getElementById("mebGenRevBtn");
        const rTxt = document.getElementById("mebRevText");
        if (rBtn && rTxt) {{
          rBtn.onclick = async () => {{
            if (!curDetailVidId) return;
            rBtn.disabled = true;
            rBtn.innerText = "⏳ লিখছে...";
            try {{
              const res = await VVPlugin.api("/api/p/movie_boost/review", "POST", {{
                initData: window.Telegram.WebApp.initData,
                video_id: curDetailVidId
              }});
              rTxt.innerText = res.review;
              rTxt.classList.remove("hidden");
              rBtn.classList.add("hidden");
            }} catch (e) {{
              VVPlugin.showToast(e.message, "error");
              rBtn.disabled = false;
              rBtn.innerText = "✨ দেখুন";
            }}
          }};
        }}
      }}

      // ---------------- AI QUIZ ARENA UI ----------------
      if (EN_QUIZ) {{
        function makeQuizCard(idSuffix) {{
          return `
            <button id="mebOpenQuiz_${{idSuffix}}" class="w-full p-3.5 rounded-2xl bg-gradient-to-r from-indigo-500/20 via-purple-500/20 to-pink-500/20 border border-purple-400/40 flex items-center justify-between gap-2 active:scale-[0.98] transition text-left">
              <div class="flex items-center gap-3">
                <span class="text-2xl">⚔️</span>
                <div>
                  <div class="text-xs font-extrabold text-purple-200">AI মুভি কুইজ অ্যারেনা!</div>
                  <div class="text-[10px] text-gray-300">প্রতিদিন ফ্রি কুইজ খেলে জিতে নিন বোনাস কয়েন 🪙</div>
                </div>
              </div>
              <span class="px-3 py-1.5 rounded-xl bg-gradient-to-r from-purple-500 to-pink-500 text-white text-xs font-extrabold shrink-0">খেলুন</span>
            </button>
          `;
        }}

        const profSlot = document.getElementById("plugin-slot-profile_tools");
        if (profSlot) {{
          const wrap = document.createElement("div");
          wrap.innerHTML = makeQuizCard("prof");
          profSlot.appendChild(wrap);
          profSlot.classList.remove("hidden");
          document.getElementById("mebOpenQuiz_prof").onclick = openQuizArena;
        }}

        if (QUIZ_HOME) {{
          const homeSlot = document.getElementById("plugin-slot-home_bottom");
          if (homeSlot) {{
            const wrapH = document.createElement("div");
            wrapH.innerHTML = makeQuizCard("home");
            homeSlot.appendChild(wrapH);
            homeSlot.classList.remove("hidden");
            document.getElementById("mebOpenQuiz_home").onclick = openQuizArena;
          }}
        }}

        let QUIZ_ST = null;

        async function openQuizArena() {{
          VVPlugin.openModal("⚔️ AI মুভি কুইজ অ্যারেনা", '<p class="text-xs text-gray-400 text-center py-8">লোড হচ্ছে...</p>');
          try {{
            QUIZ_ST = await VVPlugin.api("/api/p/movie_boost/quiz/status");
            VVPlugin.setCoins(QUIZ_ST.coins);
            if (QUIZ_ST.active) {{
              renderQuizQuestion(QUIZ_ST.active);
            }} else {{
              renderQuizLobby();
            }}
          }} catch (e) {{
            VVPlugin.showToast(e.message, "error");
          }}
        }}

        function renderQuizLobby() {{
          const body = document.getElementById("pluginModalBody");
          if (!body || !QUIZ_ST) return;
          const canPlay = QUIZ_ST.rounds_played < QUIZ_ST.max_rounds;
          const btnTxt = !canPlay
            ? "আজকের সব রাউন্ড শেষ! কাল আবার আসুন"
            : (QUIZ_ST.entry_cost === 0 ? "🎮 ফ্রি রাউন্ড শুরু করুন!" : `🎮 খেলুন (${{QUIZ_ST.entry_cost}} কয়েন)`);

          body.innerHTML = `
            <div class="space-y-3 text-xs">
              <div class="p-3 rounded-2xl bg-gradient-to-br from-purple-500/20 to-pink-500/15 border border-purple-400/35 space-y-1.5 text-center">
                <div class="text-2xl">🏆</div>
                <div class="font-extrabold text-sm text-white">প্রতিদিন নতুন AI মুভি কুইজ!</div>
                <p class="text-[11px] text-gray-300">প্রতি সঠিক উত্তরে <b class="text-amber-300">+${{QUIZ_ST.per_ans}} কয়েন</b> ও ৫/৫ পেলে <b class="text-emerald-300">+${{QUIZ_ST.perfect_bonus}} বোনাস!</b></p>
              </div>
              <div class="grid grid-cols-3 gap-2 text-center">
                <div class="p-2.5 rounded-xl bg-black/40 border border-white/10">
                  <div class="text-[10px] text-gray-400">আজ খেলেছেন</div>
                  <div class="font-extrabold text-cyan-300">${{QUIZ_ST.rounds_played}} / ${{QUIZ_ST.max_rounds}}</div>
                </div>
                <div class="p-2.5 rounded-xl bg-black/40 border border-white/10">
                  <div class="text-[10px] text-gray-400">সেরা স্কোর</div>
                  <div class="font-extrabold text-amber-300">${{QUIZ_ST.best_score}} / 5</div>
                </div>
                <div class="p-2.5 rounded-xl bg-black/40 border border-white/10">
                  <div class="text-[10px] text-gray-400">আজকের আয়</div>
                  <div class="font-extrabold text-emerald-300">+${{QUIZ_ST.today_coins}} 🪙</div>
                </div>
              </div>
              <button id="mebQuizStartBtn" ${{!canPlay ? "disabled" : ""}} class="w-full py-3 rounded-2xl ${{canPlay ? "bg-gradient-to-r from-purple-500 to-pink-500 text-white font-extrabold shadow-lg" : "bg-white/10 text-gray-400 font-bold"}} text-xs active:scale-[0.98] transition">
                ${{btnTxt}}
              </button>
            </div>
          `;
          const sBtn = document.getElementById("mebQuizStartBtn");
          if (sBtn && canPlay) {{
            sBtn.onclick = async () => {{
              sBtn.disabled = true;
              sBtn.innerText = "⏳ প্রশ্ন তৈরি হচ্ছে...";
              try {{
                const res = await VVPlugin.api("/api/p/movie_boost/quiz/start", "POST", {{
                  initData: window.Telegram.WebApp.initData
                }});
                VVPlugin.setCoins(res.coins);
                renderQuizQuestion(res.question);
              }} catch (e) {{
                VVPlugin.showToast(e.message, "error");
                sBtn.disabled = false;
                sBtn.innerText = btnTxt;
              }}
            }};
          }}
        }}

        function renderQuizQuestion(qObj) {{
          const body = document.getElementById("pluginModalBody");
          if (!body) return;
          const optsHtml = qObj.options.map((opt, idx) => `
            <button data-qopt="${{idx}}" class="w-full p-3 rounded-xl bg-white/5 border border-white/15 text-left text-xs font-bold text-white hover:bg-white/10 active:scale-[0.98] transition">
              ${{["A", "B", "C", "D"][idx]}}. ${{VVPlugin.esc(opt)}}
            </button>
          `).join("");

          const hintBtn = (!qObj.hint_used && QUIZ_ST && QUIZ_ST.has_monetag)
            ? `<button id="mebQuizHintBtn" class="w-full py-2 rounded-xl bg-amber-500/15 border border-amber-400/35 text-amber-200 text-[11px] font-bold">📺 Monetag অ্যাড দেখে 50-50 Hint নিন</button>`
            : "";

          body.innerHTML = `
            <div class="space-y-3">
              <div class="flex items-center justify-between text-[11px]">
                <span class="px-2.5 py-0.5 rounded-full bg-cyan-500/20 text-cyan-300 font-bold">প্রশ্ন ${{qObj.step}} / ${{qObj.total}}</span>
                <span class="font-bold text-amber-300">স্কোর: ${{qObj.score}} • আয়: +${{qObj.earned}} 🪙</span>
              </div>
              <div class="p-3.5 rounded-2xl bg-black/45 border border-white/10 text-sm font-bold text-white leading-snug">
                ${{VVPlugin.esc(qObj.q)}}
              </div>
              <div id="mebQuizHintNote" class="hidden p-2 rounded-xl bg-amber-500/15 border border-amber-400/30 text-[11px] text-amber-200"></div>
              <div id="mebQuizOpts" class="space-y-2">${{optsHtml}}</div>
              ${{hintBtn}}
            </div>
          `;

          const hBtn = document.getElementById("mebQuizHintBtn");
          if (hBtn) {{
            hBtn.onclick = async () => {{
              const zone = VVPlugin.getConfig().monetag_zone_id;
              const fn = window["show_" + zone];
              if (typeof fn !== "function") {{
                VVPlugin.showToast("🚫 AdBlocker বন্ধ করুন বা Monetag লোড হয়নি!", "error");
                return;
              }}
              hBtn.disabled = true;
              try {{
                const stRes = await VVPlugin.api("/api/p/movie_boost/quiz/hint/start", "POST", {{
                  initData: window.Telegram.WebApp.initData
                }});
                const t0 = Date.now();
                await fn();
                if (Date.now() - t0 < 1200) throw new Error("⚠️ বিজ্ঞাপন ব্লক হয়েছে!");
                const hRes = await VVPlugin.api("/api/p/movie_boost/quiz/hint/complete", "POST", {{
                  initData: window.Telegram.WebApp.initData, token: stRes.token
                }});
                (hRes.eliminated || []).forEach(ei => {{
                  const b = body.querySelector(`[data-qopt="${{ei}}"]`);
                  if (b) {{ b.disabled = true; b.className = "w-full p-3 rounded-xl bg-white/5 border border-white/5 text-left text-xs text-gray-600 line-through opacity-40"; }}
                }});
                if (hRes.hint_text) {{
                  const hn = document.getElementById("mebQuizHintNote");
                  hn.innerText = "💡 Hint: " + hRes.hint_text;
                  hn.classList.remove("hidden");
                }}
                hBtn.classList.add("hidden");
              }} catch (e) {{
                VVPlugin.showToast(e.message || "বিজ্ঞাপন সম্পূর্ণ দেখুন!", "error");
                hBtn.disabled = false;
              }}
            }};
          }}

          let answered = false;
          body.querySelectorAll("[data-qopt]").forEach(btn => {{
            btn.onclick = async () => {{
              if (answered) return;
              answered = true;
              const optIdx = Number(btn.getAttribute("data-qopt"));
              body.querySelectorAll("[data-qopt]").forEach(b => b.disabled = true);
              try {{
                const res = await VVPlugin.api("/api/p/movie_boost/quiz/answer", "POST", {{
                  initData: window.Telegram.WebApp.initData, option: optIdx
                }});
                VVPlugin.setCoins(res.coins);
                const rightBtn = body.querySelector(`[data-qopt="${{res.correct_ans}}"]`);
                if (rightBtn) rightBtn.className = "w-full p-3 rounded-xl bg-emerald-500/30 border-2 border-emerald-400 text-left text-xs font-extrabold text-emerald-200";
                if (!res.is_correct) {{
                  btn.className = "w-full p-3 rounded-xl bg-rose-500/30 border-2 border-rose-400 text-left text-xs font-bold text-rose-200";
                  VVPlugin.showToast("❌ ভুল উত্তর!", "error");
                }} else {{
                  VVPlugin.showToast(`✅ সঠিক! +${{res.gained}} কয়েন!`, "success");
                }}

                setTimeout(() => {{
                  if (res.finished) {{
                    renderQuizSummary(res.summary);
                  }} else {{
                    renderQuizQuestion(res.next_question);
                  }}
                }}, 1100);
              }} catch (e) {{
                VVPlugin.showToast(e.message, "error");
                answered = false;
                body.querySelectorAll("[data-qopt]").forEach(b => b.disabled = false);
              }}
            }};
          }});
        }}

        function renderQuizSummary(sum) {{
          const body = document.getElementById("pluginModalBody");
          if (!body) return;
          body.innerHTML = `
            <div class="text-center space-y-3 py-2">
              <div class="text-4xl">${{sum.score >= 4 ? "🏆" : (sum.score >= 2 ? "🎉" : "😅")}}</div>
              <h4 class="text-base font-extrabold text-white">রাউন্ড সম্পন্ন!</h4>
              <div class="p-3.5 rounded-2xl bg-black/40 border border-white/10 space-y-1 text-xs">
                <div>সঠিক উত্তর: <b class="text-cyan-300">${{sum.score}} / ${{sum.total}}</b></div>
                <div>মোট অর্জিত কয়েন: <b class="text-amber-300">+${{sum.earned}} 🪙</b></div>
                ${{sum.bonus > 0 ? `<div class="text-emerald-300 font-bold">🔥 পারফেক্ট ৫/৫ জ্যাকপট: +${{sum.bonus}} কয়েন!</div>` : ""}}
              </div>
              <button id="mebQuizAgainBtn" class="w-full py-3 rounded-2xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black font-extrabold text-xs">🔄 আবার খেলুন / লবি দেখুন</button>
            </div>
          `;
          document.getElementById("mebQuizAgainBtn").onclick = openQuizArena;
        }}
      }}
    }})();
    """
    return {"slot": "detail_below", "html": detail_html, "script": script}
