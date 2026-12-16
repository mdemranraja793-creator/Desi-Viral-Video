import html, time, secrets, random, asyncio
from datetime import datetime, timedelta, timezone
from fastapi import Request, HTTPException
from aiogram import types, F
from aiogram.filters import Command
from aiogram.types import LabeledPrice

PLUGIN_META = {
    "id": "vip_earn_hub",
    "name": "💎 VIP Plans, Stars Store & Monetag Hub",
    "version": "2.0",
    "description": "VIP প্যাকেজ, Telegram Stars দিয়ে কয়েন কেনা, Monetag অ্যাড-কয়েন (Anti-AdBlocker সহ), ৭-দিনের স্ট্রিক, ব্যালেন্সড স্পিন হুইল ও প্রোমো কোড।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "vip_plans", "label": "VIP প্ল্যান (দিন:কয়েন:লেবেল, কমা দিয়ে)", "type": "text", "default": "1:80:Starter, 3:200:Popular 🔥, 7:420:Weekly ⭐, 30:1500:Monthly 👑"},
        {"key": "enable_stars", "label": "⭐ Telegram Stars দিয়ে কয়েন কেনা চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "star_packs", "label": "স্টার প্যাক (স্টার:কয়েন:ব্যাজ, কমা দিয়ে)", "type": "text", "default": "15:60:Starter, 35:160:+15% Bonus 🔥, 75:400:+35% Popular ⭐, 150:900:+50% Best 👑"},
        {"key": "ads_per_claim", "label": "১ বার কয়েন পেতে কয়টি Monetag অ্যাড দেখতে হবে?", "type": "number", "default": 2},
        {"key": "ad_reward_coins", "label": "অ্যাড কমপ্লিট করলে কত কয়েন পাবে?", "type": "number", "default": 10},
        {"key": "daily_ad_limit", "label": "দিনে সর্বোচ্চ কতবার অ্যাড-কয়েন নিতে পারবে?", "type": "number", "default": 8},
        {"key": "ad_cooldown_sec", "label": "প্রতি অ্যাডের পর বিরতি (সেকেন্ড)", "type": "number", "default": 20},
        {"key": "block_adblocker", "label": "AdBlocker চালু থাকলে কাজ বন্ধ রাখবে?", "type": "boolean", "default": True},
        {"key": "streak_rewards", "label": "৭-দিনের স্ট্রিক কয়েন (কমা দিয়ে ৭টি)", "type": "text", "default": "5,8,10,12,15,20,35"},
        {"key": "streak_require_ad", "label": "স্ট্রিক ক্লেইম করতে ১টি Monetag অ্যাড দেখা বাধ্যতামূলক?", "type": "boolean", "default": False},
        {"key": "enable_spin", "label": "🎡 লাকি স্পিন হুইল চালু রাখবে?", "type": "boolean", "default": True},
        {"key": "spin_vip_hours", "label": "স্পিনের ছোট VIP পুরস্কার (কত ঘণ্টা: যেমন 1 বা 2)", "type": "number", "default": 2},
        {"key": "daily_free_spins", "label": "দিনে ফ্রি স্পিন কয়টি?", "type": "number", "default": 1},
        {"key": "daily_ad_spins", "label": "অ্যাড দেখে অতিরিক্ত স্পিন (দিনে সর্বোচ্চ)", "type": "number", "default": 3},
        {"key": "promo_codes", "label": "প্রোমো কোড (CODE:COINS বা CODE:COINS:LIMIT, প্রতি লাইনে ১টি)", "type": "textarea", "default": "WELCOME15:15"}
    ]
}

BD_TZ = timezone(timedelta(hours=6))


def _bd_today_str() -> str:
    return datetime.now(BD_TZ).strftime("%Y-%m-%d")


def _bd_yesterday_str() -> str:
    return (datetime.now(BD_TZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def _parse_vip_plans(raw: str) -> list:
    plans = []
    for idx, chunk in enumerate(str(raw or "").split(",")):
        parts = [p.strip() for p in chunk.split(":")]
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            days = max(1, int(parts[0]))
            coins = max(1, int(parts[1]))
            label = parts[2] if len(parts) >= 3 and parts[2] else f"{days} দিন"
            plans.append({"id": idx, "days": days, "coins": coins, "label": label})
    if not plans:
        plans = [
            {"id": 0, "days": 1, "coins": 80, "label": "Starter"},
            {"id": 1, "days": 3, "coins": 200, "label": "Popular 🔥"},
            {"id": 2, "days": 7, "coins": 420, "label": "Weekly ⭐"},
            {"id": 3, "days": 30, "coins": 1500, "label": "Monthly 👑"}
        ]
    return plans


def _parse_star_packs(raw: str) -> list:
    packs = []
    for idx, chunk in enumerate(str(raw or "").split(",")):
        parts = [p.strip() for p in chunk.split(":")]
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            stars = max(1, int(parts[0]))
            coins = max(1, int(parts[1]))
            badge = parts[2] if len(parts) >= 3 and parts[2] else ""
            packs.append({"id": idx, "stars": stars, "coins": coins, "badge": badge})
    if not packs:
        packs = [
            {"id": 0, "stars": 15, "coins": 60, "badge": "Starter"},
            {"id": 1, "stars": 35, "coins": 160, "badge": "+15% Bonus 🔥"},
            {"id": 2, "stars": 75, "coins": 400, "badge": "+35% Popular ⭐"},
            {"id": 3, "stars": 150, "coins": 900, "badge": "+50% Best 👑"}
        ]
    return packs


def _parse_streak_rewards(raw: str) -> list:
    nums = []
    for x in str(raw or "").split(","):
        x = x.strip()
        if x.isdigit():
            nums.append(max(1, int(x)))
    defaults = [5, 8, 10, 12, 15, 20, 35]
    while len(nums) < 7:
        nums.append(defaults[len(nums)])
    return nums[:7]


def _parse_promo_codes(raw: str) -> dict:
    out = {}
    for line in str(raw or "").splitlines():
        s = line.strip()
        if not s or ":" not in s:
            continue
        parts = [p.strip() for p in s.split(":")]
        code = parts[0].upper()
        if len(parts) >= 2 and parts[1].isdigit() and code:
            coins = max(1, int(parts[1]))
            limit = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
            out[code] = {"coins": coins, "limit": limit}
    return out


def _format_vip_left(vip_until) -> tuple:
    if not vip_until:
        return False, "Free Member"
    if vip_until.tzinfo is None:
        vip_until = vip_until.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if vip_until <= now:
        return False, "Free Member"
    secs = int((vip_until - now).total_seconds())
    days = secs // 86400
    hrs = (secs % 86400) // 3600
    mins = (secs % 3600) // 60
    if days > 0:
        return True, f"👑 VIP সক্রিয়: {days} দিন {hrs} ঘণ্টা বাকি"
    if hrs > 0:
        return True, f"👑 VIP সক্রিয়: {hrs} ঘণ্টা {mins} মি. বাকি"
    return True, f"👑 VIP সক্রিয়: {max(1, mins)} মিনিট বাকি"


def setup(ctx):
    user_locks = {}
    promo_lock = asyncio.Lock()
    stats_lock = asyncio.Lock()

    def _get_u_lock(uid: int) -> asyncio.Lock:
        if len(user_locks) > 5000:
            for k in list(user_locks.keys()):
                if not user_locks[k].locked():
                    user_locks.pop(k, None)
        if uid not in user_locks:
            user_locks[uid] = asyncio.Lock()
        return user_locks[uid]

    async def _bump_stats(**increments):
        async with stats_lock:
            cur = await ctx.get_data("vip_earn_hub", "stats_global", {}) or {}
            for k, v in increments.items():
                cur[k] = int(cur.get(k) or 0) + int(v)
            await ctx.set_data("vip_earn_hub", "stats_global", cur)

    async def _get_u_state(uid: int) -> dict:
        today = _bd_today_str()
        st = await ctx.get_data("vip_earn_hub", f"u_{uid}", {}) or {}
        if st.get("date") != today:
            st["date"] = today
            st["ad_claims_today"] = 0
            st["free_spins_used"] = 0
            st["ad_spins_today"] = 0
            # অর্জিত ad_step_prog এবং bonus_spins রেখে দেওয়া হবে যেন ইউজার প্রতারিত না হয়
            st.pop("pending_ad", None)
        return st

    async def _save_u_state(uid: int, st: dict):
        await ctx.set_data("vip_earn_hub", f"u_{uid}", st)

    async def _build_status_payload(uid: int, p_cfg: dict) -> dict:
        user = await ctx.users_col.find_one({"user_id": uid}) or {}
        st = await _get_u_state(uid)
        is_vip, vip_text = _format_vip_left(user.get("vip_until"))
        today = _bd_today_str()
        yest = _bd_yesterday_str()

        s_last = st.get("streak_last_date", "")
        s_day = int(st.get("streak_day", 0))
        if s_last not in (today, yest):
            s_day = 0
        streak_claimed_today = (s_last == today)

        ads_per_claim = max(1, int(p_cfg.get("ads_per_claim") or 2))
        daily_ad_limit = max(1, int(p_cfg.get("daily_ad_limit") or 8))
        cooldown_sec = max(0, int(p_cfg.get("ad_cooldown_sec") or 20))
        elapsed = time.time() - float(st.get("last_ad_ts") or 0)
        cd_left = max(0, int(cooldown_sec - elapsed))

        free_total = max(0, int(p_cfg.get("daily_free_spins") or 1))
        free_left = max(0, free_total - int(st.get("free_spins_used") or 0))
        ad_spin_total = max(0, int(p_cfg.get("daily_ad_spins") or 3))
        ad_spin_left = max(0, ad_spin_total - int(st.get("ad_spins_today") or 0))
        spin_vip_hrs = max(1, min(6, int(p_cfg.get("spin_vip_hours") or 2)))

        return {
            "coins": user.get("coins", 0),
            "is_vip": is_vip,
            "vip_text": vip_text,
            "vip_plans": _parse_vip_plans(p_cfg.get("vip_plans")),
            "enable_stars": bool(p_cfg.get("enable_stars", True)),
            "star_packs": _parse_star_packs(p_cfg.get("star_packs")),
            "ads_per_claim": ads_per_claim,
            "ad_step_prog": int(st.get("ad_step_prog") or 0),
            "ad_reward_coins": max(1, int(p_cfg.get("ad_reward_coins") or 10)),
            "ad_claims_today": int(st.get("ad_claims_today") or 0),
            "daily_ad_limit": daily_ad_limit,
            "cooldown_left": cd_left,
            "block_adblocker": bool(p_cfg.get("block_adblocker", True)),
            "streak_day": s_day,
            "streak_claimed_today": streak_claimed_today,
            "streak_require_ad": bool(p_cfg.get("streak_require_ad", False)),
            "streak_rewards": _parse_streak_rewards(p_cfg.get("streak_rewards")),
            "enable_spin": bool(p_cfg.get("enable_spin", True)),
            "spin_vip_hours": spin_vip_hrs,
            "free_spins_left": free_left,
            "bonus_spins": int(st.get("bonus_spins") or 0),
            "ad_spins_left": ad_spin_left
        }

    @ctx.api_router.get("/vip_earn_hub/status")
    async def api_hub_status(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            raise HTTPException(400, "এই ফিচারটি বর্তমানে বন্ধ আছে।")
        tg_user = ctx.verify_telegram_init_data(request.headers.get("x-init-data", ""))
        return await _build_status_payload(tg_user["id"], p_cfg)

    @ctx.api_router.post("/vip_earn_hub/buy-vip")
    async def api_hub_buy_vip(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            raise HTTPException(400, "VIP প্ল্যান বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        plan_id = int(body.get("plan_id", -1))

        plans = _parse_vip_plans(p_cfg.get("vip_plans"))
        plan = next((p for p in plans if p["id"] == plan_id), None)
        if not plan:
            raise HTTPException(404, "প্ল্যান পাওয়া যায়নি!")

        price = plan["coins"]
        days = plan["days"]

        async with _get_u_lock(uid):
            res = await ctx.users_col.update_one(
                {"user_id": uid, "coins": {"$gte": price}},
                {"$inc": {"coins": -price}}
            )
            if res.modified_count == 0:
                raise HTTPException(400, f"এই VIP প্ল্যানটি নিতে {price} কয়েন প্রয়োজন!")

            user = await ctx.users_col.find_one({"user_id": uid}) or {}
            now = datetime.now(timezone.utc)
            cur_vip = user.get("vip_until")
            base = cur_vip.replace(tzinfo=timezone.utc) if (cur_vip and cur_vip.replace(tzinfo=timezone.utc) > now) else now
            new_vip = base + timedelta(days=days)
            await ctx.users_col.update_one({"user_id": uid}, {"$set": {"vip_until": new_vip}})

        await _bump_stats(vip_sold=1, coins_spent_vip=price)
        u_name = str(user.get("name") or tg_user.get("first_name", "User"))[:14]
        await ctx.log_live_activity(f"👑 {u_name} মাত্র {days} দিনের VIP প্যাক নিয়েছে!")
        _, vip_txt = _format_vip_left(new_vip)
        return {"ok": True, "coins": user.get("coins", 0), "days": days, "vip_text": vip_txt}

    @ctx.api_router.post("/vip_earn_hub/stars/invoice")
    async def api_hub_stars_invoice(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled or not p_cfg.get("enable_stars", True):
            raise HTTPException(400, "Telegram Stars কয়েন শপ বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        pack_id = int(body.get("pack_id", -1))

        packs = _parse_star_packs(p_cfg.get("star_packs"))
        pack = next((p for p in packs if p["id"] == pack_id), None)
        if not pack:
            raise HTTPException(404, "কয়েন প্যাক পাওয়া যায়নি!")

        stars = pack["stars"]
        coins = pack["coins"]
        payload = f"veh_c:{uid}:{pack_id}:{coins}:{stars}:{secrets.token_hex(4)}"

        try:
            invoice_url = await ctx.bot.create_invoice_link(
                title=f"{coins} Coins Pack",
                description=f"ইনস্ট্যান্ট +{coins} কয়েন (VIP মেম্বারশিপ ও ভিডিও আনলক করার জন্য)",
                payload=payload,
                provider_token="",
                currency="XTR",
                prices=[LabeledPrice(label=f"{coins} Coins", amount=stars)]
            )
        except Exception as e:
            raise HTTPException(500, f"ইনভয়েস তৈরি করা যায়নি: {str(e)[:80]}")

        return {"ok": True, "invoice_url": invoice_url, "stars": stars, "coins": coins}

    @ctx.api_router.post("/vip_earn_hub/ad/start")
    async def api_hub_ad_start(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            raise HTTPException(400, "ফিচারটি বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        kind = str(body.get("kind") or "earn")

        cfg = await ctx.get_settings()
        if not str(cfg.get("monetag_zone_id") or "").strip():
            raise HTTPException(400, "Admin-এ Monetag Zone ID বসানো নেই!")

        async with _get_u_lock(uid):
            st = await _get_u_state(uid)
            today = _bd_today_str()
            if kind == "earn":
                limit = max(1, int(p_cfg.get("daily_ad_limit") or 8))
                if int(st.get("ad_claims_today") or 0) >= limit:
                    raise HTTPException(400, f"আজকের সর্বোচ্চ {limit} বারের লিমিট শেষ! আগামীকাল আবার চেষ্টা করুন।")
            elif kind == "spin":
                if not p_cfg.get("enable_spin", True):
                    raise HTTPException(400, "স্পিন হুইল বন্ধ আছে।")
                spin_limit = max(0, int(p_cfg.get("daily_ad_spins") or 3))
                if int(st.get("ad_spins_today") or 0) >= spin_limit:
                    raise HTTPException(400, "আজকের অ্যাড-স্পিন লিমিট শেষ!")
            elif kind == "streak":
                if st.get("streak_last_date") == today:
                    raise HTTPException(400, "আজকের স্ট্রিক বোনাস ইতিমধ্যেই নিয়েছেন!")
            else:
                raise HTTPException(400, "Invalid ad kind")

            cd_sec = max(0, int(p_cfg.get("ad_cooldown_sec") or 20))
            elapsed = time.time() - float(st.get("last_ad_ts") or 0)
            if elapsed < cd_sec:
                raise HTTPException(429, f"⏳ {max(1, int(cd_sec - elapsed))} সেকেন্ড পর আবার অ্যাড দেখুন!")

            token = secrets.token_hex(8)
            st["pending_ad"] = {"token": token, "started_at": time.time(), "kind": kind}
            await _save_u_state(uid, st)
            return {"ok": True, "ad_token": token}

    @ctx.api_router.post("/vip_earn_hub/ad/complete")
    async def api_hub_ad_complete(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            raise HTTPException(400, "ফিচারটি বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        token = str(body.get("ad_token") or "")

        async with _get_u_lock(uid):
            st = await _get_u_state(uid)
            pend = st.get("pending_ad")
            if not pend or pend.get("token") != token:
                raise HTTPException(400, "অবৈধ বা মেয়াদোত্তীর্ণ সেশন! আবার চেষ্টা করুন।")

            st.pop("pending_ad", None)
            if (time.time() - float(pend.get("started_at") or 0)) < 1.2:
                await _save_u_state(uid, st)
                raise HTTPException(400, "⚠️ বিজ্ঞাপনটি ব্লক হয়েছে বা সম্পূর্ণ দেখা হয়নি!")

            kind = pend.get("kind", "earn")
            st["last_ad_ts"] = time.time()
            await _bump_stats(ads_completed=1)

            if kind == "spin":
                st["ad_spins_today"] = int(st.get("ad_spins_today") or 0) + 1
                st["bonus_spins"] = int(st.get("bonus_spins") or 0) + 1
                await _save_u_state(uid, st)
                return {"ok": True, "kind": "spin", "status": await _build_status_payload(uid, p_cfg)}

            if kind == "streak":
                today = _bd_today_str()
                yest = _bd_yesterday_str()
                if st.get("streak_last_date") == today:
                    await _save_u_state(uid, st)
                    raise HTTPException(400, "আজকের স্ট্রিক ইতিমধ্যেই নেওয়া হয়েছে!")
                prev_day = int(st.get("streak_day") or 0) if st.get("streak_last_date") == yest else 0
                new_day = (prev_day % 7) + 1
                rewards = _parse_streak_rewards(p_cfg.get("streak_rewards"))
                reward = rewards[new_day - 1]
                st["streak_day"] = new_day
                st["streak_last_date"] = today
                await _save_u_state(uid, st)
                await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": reward}})
                return {"ok": True, "kind": "streak", "day": new_day, "reward": reward, "status": await _build_status_payload(uid, p_cfg)}

            ads_req = max(1, int(p_cfg.get("ads_per_claim") or 2))
            prog = int(st.get("ad_step_prog") or 0) + 1
            rewarded = 0
            if prog >= ads_req:
                st["ad_step_prog"] = 0
                st["ad_claims_today"] = int(st.get("ad_claims_today") or 0) + 1
                rewarded = max(1, int(p_cfg.get("ad_reward_coins") or 10))
                await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": rewarded}})
            else:
                st["ad_step_prog"] = prog

            await _save_u_state(uid, st)
            return {
                "ok": True,
                "kind": "earn",
                "rewarded": rewarded,
                "progress": st["ad_step_prog"] if rewarded == 0 else ads_req,
                "required": ads_req,
                "status": await _build_status_payload(uid, p_cfg)
            }

    @ctx.api_router.post("/vip_earn_hub/streak/claim")
    async def api_hub_streak_claim(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            raise HTTPException(400, "বন্ধ আছে।")
        if p_cfg.get("streak_require_ad", False):
            raise HTTPException(400, "স্ট্রিক ক্লেইম করতে আগে ১টি অ্যাড দেখতে হবে!")

        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]

        async with _get_u_lock(uid):
            st = await _get_u_state(uid)
            today = _bd_today_str()
            yest = _bd_yesterday_str()
            if st.get("streak_last_date") == today:
                raise HTTPException(400, "আজকের স্ট্রিক বোনাস ইতিমধ্যেই নিয়েছেন! আগামীকাল আবার আসুন।")

            prev_day = int(st.get("streak_day") or 0) if st.get("streak_last_date") == yest else 0
            new_day = (prev_day % 7) + 1
            rewards = _parse_streak_rewards(p_cfg.get("streak_rewards"))
            reward = rewards[new_day - 1]

            st["streak_day"] = new_day
            st["streak_last_date"] = today
            await _save_u_state(uid, st)
            await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": reward}})

            return {"ok": True, "day": new_day, "reward": reward, "status": await _build_status_payload(uid, p_cfg)}

    @ctx.api_router.post("/vip_earn_hub/spin/play")
    async def api_hub_spin_play(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled or not p_cfg.get("enable_spin", True):
            raise HTTPException(400, "স্পিন হুইল বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        vip_hrs = max(1, min(6, int(p_cfg.get("spin_vip_hours") or 2)))

        async with _get_u_lock(uid):
            st = await _get_u_state(uid)
            free_total = max(0, int(p_cfg.get("daily_free_spins") or 1))
            free_used = int(st.get("free_spins_used") or 0)
            bonus_spins = int(st.get("bonus_spins") or 0)

            if free_used < free_total:
                st["free_spins_used"] = free_used + 1
            elif bonus_spins > 0:
                st["bonus_spins"] = bonus_spins - 1
            else:
                raise HTTPException(400, "আপনার স্পিন শেষ! নিচের বাটন থেকে Monetag অ্যাড দেখে বোনাস স্পিন নিন।")

            # সর্বোচ্চ ২০ কয়েন এবং ১-২ ঘণ্টার ছোট টেস্টিং VIP
            slices = [
                {"idx": 0, "type": "coin", "val": 5, "label": "+5 🪙", "w": 32},
                {"idx": 1, "type": "coin", "val": 8, "label": "+8 🪙", "w": 28},
                {"idx": 2, "type": "coin", "val": 10, "label": "+10 🪙", "w": 20},
                {"idx": 3, "type": "coin", "val": 15, "label": "+15 🪙", "w": 12},
                {"idx": 4, "type": "coin", "val": 20, "label": "+20 🪙", "w": 5},
                {"idx": 5, "type": "viph", "val": vip_hrs, "label": f"👑 {vip_hrs}h VIP", "w": 3}
            ]
            win = random.choices(slices, weights=[s["w"] for s in slices], k=1)[0]
            await _save_u_state(uid, st)

            if win["type"] == "coin":
                await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": win["val"]}})
            else:
                user = await ctx.users_col.find_one({"user_id": uid}) or {}
                now = datetime.now(timezone.utc)
                cur_vip = user.get("vip_until")
                base = cur_vip.replace(tzinfo=timezone.utc) if (cur_vip and cur_vip.replace(tzinfo=timezone.utc) > now) else now
                await ctx.users_col.update_one({"user_id": uid}, {"$set": {"vip_until": base + timedelta(hours=win["val"])}})
                await ctx.log_live_activity(f"🎡 {tg_user.get('first_name', 'User')[:12]} লাকি স্পিনে 👑 {vip_hrs}h VIP জিতেছে!")

            return {"ok": True, "win": win, "status": await _build_status_payload(uid, p_cfg)}

    @ctx.api_router.post("/vip_earn_hub/promo/redeem")
    async def api_hub_promo_redeem(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            raise HTTPException(400, "বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        code = str(body.get("code") or "").strip().upper()
        if not code:
            raise HTTPException(400, "প্রোমো কোড লিখুন!")

        codes = _parse_promo_codes(p_cfg.get("promo_codes"))
        info = codes.get(code)
        if not info:
            raise HTTPException(400, "❌ ভুল বা মেয়াদোত্তীর্ণ প্রোমো কোড!")

        async with promo_lock:
            used_key = f"promo_used_{code}_{uid}"
            if await ctx.get_data("vip_earn_hub", used_key):
                raise HTTPException(400, "⚠️ আপনি এই প্রোমো কোডটি আগেই ব্যবহার করেছেন!")

            count_key = f"promo_cnt_{code}"
            cur_cnt = int((await ctx.get_data("vip_earn_hub", count_key, 0)) or 0)
            if info["limit"] > 0 and cur_cnt >= info["limit"]:
                raise HTTPException(400, "😔 এই প্রোমো কোডের সর্বোচ্চ সীমা শেষ হয়ে গেছে!")

            await ctx.set_data("vip_earn_hub", used_key, True)
            await ctx.set_data("vip_earn_hub", count_key, cur_cnt + 1)

        await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": info["coins"]}})
        await ctx.log_live_activity(f"🎟️ {tg_user.get('first_name', 'User')[:12]} প্রোমো কোডে +{info['coins']} কয়েন পেয়েছে!")
        return {"ok": True, "reward": info["coins"], "status": await _build_status_payload(uid, p_cfg)}

    # ================= Telegram Stars Bot Handlers =================
    @ctx.bot_router.pre_checkout_query(F.invoice_payload.startswith("veh_c:"))
    async def on_veh_pre_checkout(query: types.PreCheckoutQuery):
        enabled, _ = await ctx.get_plugin_config("vip_earn_hub")
        if not enabled:
            await query.answer(ok=False, error_message="এই পেমেন্ট সিস্টেম বর্তমানে বন্ধ আছে।")
            return
        if query.currency != "XTR":
            await query.answer(ok=False, error_message="শুধুমাত্র Telegram Stars সাপোর্টেড।")
            return
        parts = str(query.invoice_payload or "").split(":")
        if len(parts) < 5 or not parts[1].isdigit() or not parts[3].isdigit() or not parts[4].isdigit():
            await query.answer(ok=False, error_message="অবৈধ ইনভয়েস পেলোড।")
            return
        await query.answer(ok=True)

    @ctx.bot_router.message(F.successful_payment)
    async def on_veh_successful_payment(message: types.Message):
        sp = message.successful_payment
        if not sp:
            return
        payload = str(sp.invoice_payload or "")
        if not payload.startswith("veh_c:"):
            return

        parts = payload.split(":")
        if len(parts) < 5 or not parts[1].isdigit() or not parts[3].isdigit():
            return

        uid = int(parts[1])
        coins = max(1, int(parts[3]))
        stars = int(sp.total_amount or 0)
        charge_id = str(sp.telegram_payment_charge_id or "").strip()

        if charge_id:
            tx_key = f"star_tx_{charge_id}"
            if await ctx.get_data("vip_earn_hub", tx_key):
                return
            await ctx.set_data("vip_earn_hub", tx_key, {
                "uid": uid,
                "coins": coins,
                "stars": stars,
                "ts": time.time()
            })

        await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": coins}})
        await _bump_stats(stars_earned=stars, star_orders=1, coins_sold_stars=coins)

        user_doc = await ctx.users_col.find_one({"user_id": uid}) or {}
        u_name = str(user_doc.get("name") or (message.from_user.first_name if message.from_user else "User"))[:14]
        await ctx.log_live_activity(f"⭐ {u_name} {stars} Stars দিয়ে +{coins} কয়েন কিনেছে!")

        try:
            await message.answer(
                f"✅ <b>পেমেন্ট সফল হয়েছে!</b>\n\n"
                f"⭐ ব্যয়: <b>{stars} Stars</b>\n"
                f"🪙 প্রাপ্ত কয়েন: <b>+{coins} কয়েন</b>\n"
                f"💰 মোট ব্যালেন্স: <b>{user_doc.get('coins', coins)} কয়েন</b>\n\n"
                f"ধন্যবাদ! এখন মিনি অ্যাপ থেকে VIP প্যাক নিতে পারবেন।",
                parse_mode="HTML"
            )
        except Exception:
            pass

    @ctx.bot_router.message(Command("starstats"))
    async def cmd_star_stats(message: types.Message):
        if not message.from_user or message.from_user.id not in ctx.ADMIN_IDS:
            return
        st = await ctx.get_data("vip_earn_hub", "stats_global", {}) or {}
        text = (
            "📊 <b>VIP &amp; Stars Revenue স্ট্যাটাস</b>\n\n"
            f"⭐ <b>মোট আয় (Telegram Stars):</b> {int(st.get('stars_earned') or 0)} Stars\n"
            f"🛒 <b>মোট স্টার অর্ডার:</b> {int(st.get('star_orders') or 0)} টি\n"
            f"🪙 <b>স্টারে বিক্রি হওয়া কয়েন:</b> {int(st.get('coins_sold_stars') or 0)} কয়েন\n"
            f"📺 <b>সম্পন্ন Monetag অ্যাড:</b> {int(st.get('ads_completed') or 0)} টি\n"
            f"👑 <b>বিক্রি হওয়া VIP প্যাক:</b> {int(st.get('vip_sold') or 0)} টি "
            f"({int(st.get('coins_spent_vip') or 0)} কয়েন)"
        )
        await message.reply(text, parse_mode="HTML")


async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    has_monetag = bool(str(cfg.get("monetag_zone_id") or "").strip())
    is_vip, vip_text = _format_vip_left(user_doc.get("vip_until"))
    ads_req = max(1, int(p_cfg.get("ads_per_claim") or 2))
    ad_coins = max(1, int(p_cfg.get("ad_reward_coins") or 10))
    daily_lim = max(1, int(p_cfg.get("daily_ad_limit") or 8))
    enable_stars = bool(p_cfg.get("enable_stars", True))
    enable_spin = bool(p_cfg.get("enable_spin", True))
    spin_vip_hrs = max(1, min(6, int(p_cfg.get("spin_vip_hours") or 2)))
    has_promos = bool(_parse_promo_codes(p_cfg.get("promo_codes")))

    widget_html = f"""
    <div id="vehHubCard" class="glass rounded-3xl p-4 border border-amber-400/25 space-y-3">
      <div class="flex items-center justify-between gap-2">
        <div class="text-xs font-extrabold text-amber-300">💎 কয়েন আয় ও VIP সেন্টার</div>
        <span id="vehVipLeftBadge" class="px-2.5 py-0.5 rounded-full text-[10px] font-bold {'bg-amber-400/20 text-amber-300 border border-amber-400/40' if is_vip else 'bg-white/10 text-gray-300'}">{html.escape(vip_text)}</span>
      </div>

      <div class="space-y-2">
        <button id="vehOpenVipPlansBtn" class="w-full p-3 rounded-2xl bg-gradient-to-r from-amber-400/20 via-orange-500/15 to-pink-500/15 border border-amber-400/40 flex items-center justify-between gap-2 active:scale-[0.98] transition text-left">
          <div>
            <div class="text-xs font-extrabold text-amber-300">👑 VIP মেম্বারশিপ প্যাকেজসমূহ</div>
            <div class="text-[10px] text-gray-300">কয়েন দিয়ে ১ দিন / ৩ দিন / ৭ দিন / ৩০ দিনের VIP নিন</div>
          </div>
          <span class="px-2.5 py-1 rounded-xl bg-amber-400 text-black text-[11px] font-extrabold shrink-0">প্ল্যান দেখুন</span>
        </button>

        {"" if not enable_stars else '''
        <button id="vehOpenStarShopBtn" class="w-full p-3 rounded-2xl bg-gradient-to-r from-yellow-400/20 via-amber-500/15 to-orange-500/20 border border-yellow-400/45 flex items-center justify-between gap-2 active:scale-[0.98] transition text-left">
          <div>
            <div class="text-xs font-extrabold text-yellow-300">⭐ Telegram Stars দিয়ে কয়েন কিনুন</div>
            <div class="text-[10px] text-gray-300">অ্যাড ছাড়াই ইনস্ট্যান্ট কয়েন ও ৫০% পর্যন্ত বোনাস!</div>
          </div>
          <span class="px-2.5 py-1 rounded-xl bg-gradient-to-r from-yellow-300 to-amber-400 text-black text-[11px] font-extrabold shrink-0">⭐ কিনুন</span>
        </button>
        '''}

        {"" if not has_monetag else f'''
        <button id="vehWatchAdEarnBtn" class="w-full p-3 rounded-2xl bg-gradient-to-r from-purple-500/20 to-cyan-500/15 border border-purple-400/40 flex items-center justify-between gap-2 active:scale-[0.98] transition text-left">
          <div>
            <div class="text-xs font-extrabold text-purple-200">📺 বিজ্ঞাপন দেখে +{ad_coins} কয়েন</div>
            <div id="vehAdSubText" class="text-[10px] text-gray-300">ধাপ: 0/{ads_req} অ্যাড • আজ: 0/{daily_lim}</div>
          </div>
          <span id="vehAdActionBadge" class="px-2.5 py-1 rounded-xl bg-gradient-to-r from-purple-500 to-pink-500 text-white text-[11px] font-extrabold shrink-0">অ্যাড দেখুন</span>
        </button>
        '''}

        <button id="vehOpenStreakBtn" class="w-full p-3 rounded-2xl bg-gradient-to-r from-emerald-500/15 to-teal-500/15 border border-emerald-400/30 flex items-center justify-between gap-2 active:scale-[0.98] transition text-left">
          <div>
            <div class="text-xs font-extrabold text-emerald-300">🔥 ৭-দিনের ডেইলি স্ট্রিক রিওয়ার্ড</div>
            <div id="vehStreakSubText" class="text-[10px] text-gray-300">টানা লগইন করলে প্রতিদিন বেশি কয়েন পাবেন</div>
          </div>
          <span id="vehStreakBadge" class="px-2.5 py-1 rounded-xl bg-emerald-400 text-black text-[11px] font-extrabold shrink-0">ক্লেইম</span>
        </button>

        <div class="grid grid-cols-{'2' if (enable_spin and has_promos) else '1'} gap-2">
          {"" if not enable_spin else f'''
          <button id="vehOpenSpinBtn" class="p-2.5 rounded-2xl bg-gradient-to-r from-pink-500/20 to-amber-500/15 border border-pink-400/35 text-xs font-extrabold text-pink-200 active:scale-95 transition">
            🎡 লাকি স্পিন (সর্বোচ্চ ২০🪙 / {spin_vip_hrs}h VIP)
          </button>
          '''}
          {"" if not has_promos else '''
          <button id="vehOpenPromoBtn" class="p-2.5 rounded-2xl bg-gradient-to-r from-cyan-500/20 to-blue-500/15 border border-cyan-400/35 text-xs font-extrabold text-cyan-200 active:scale-95 transition">
            🎟️ প্রোমো কোড
          </button>
          '''}
        </div>
      </div>
    </div>
    """

    widget_script = """
    (function(){
      let HUB = null;
      let cdTimer = null;
      let spinBusy = false;

      const oldVipBtn = document.getElementById('buyVipBtn');
      if (oldVipBtn) {
        oldVipBtn.innerText = '👑 VIP প্যাকেজ দেখুন (১ / ৩ / ৭ / ৩০ দিন)';
        oldVipBtn.onclick = () => openVipPlansModal();
      }

      async function refreshHubStatus() {
        try {
          HUB = await VVPlugin.api('/api/p/vip_earn_hub/status');
          VVPlugin.setCoins(HUB.coins);
          const u = VVPlugin.getUser();
          if (u) {
            u.is_vip = HUB.is_vip;
            const vb = document.getElementById('vipBadge');
            if (vb) vb.classList.toggle('hidden', !HUB.is_vip);
            const pv = document.getElementById('profVip');
            if (pv && HUB.is_vip) {
              pv.innerText = '👑 Active VIP Member';
              pv.className = 'inline-block mt-0.5 px-2.5 py-0.5 rounded-full bg-amber-400/20 border border-amber-400/40 text-[11px] font-bold text-amber-300';
            }
          }
          const badge = document.getElementById('vehVipLeftBadge');
          if (badge) {
            badge.innerText = HUB.vip_text;
            badge.className = 'px-2.5 py-0.5 rounded-full text-[10px] font-bold ' +
              (HUB.is_vip ? 'bg-amber-400/20 text-amber-300 border border-amber-400/40' : 'bg-white/10 text-gray-300');
          }
          const adSub = document.getElementById('vehAdSubText');
          if (adSub) {
            adSub.innerText = `ধাপ: ${HUB.ad_step_prog}/${HUB.ads_per_claim} অ্যাড • আজ: ${HUB.ad_claims_today}/${HUB.daily_ad_limit}`;
          }
          const stSub = document.getElementById('vehStreakSubText');
          const stBdg = document.getElementById('vehStreakBadge');
          if (stSub && stBdg) {
            stSub.innerText = HUB.streak_claimed_today
              ? `✅ আজকের দিন ${HUB.streak_day}/7 নেওয়া হয়েছে`
              : `পরবর্তী বোনাস: দিন ${(HUB.streak_day % 7) + 1}/7 (+${HUB.streak_rewards[HUB.streak_day % 7]} কয়েন)`;
            stBdg.innerText = HUB.streak_claimed_today ? 'দেখুন' : 'ক্লেইম';
          }
          startCooldownTicker();
        } catch {}
      }

      function startCooldownTicker() {
        clearInterval(cdTimer);
        const adBtnBadge = document.getElementById('vehAdActionBadge');
        if (!HUB || !adBtnBadge) return;
        const renderCd = () => {
          if (HUB.ad_claims_today >= HUB.daily_ad_limit) {
            adBtnBadge.innerText = 'লিমিট শেষ';
            return;
          }
          if (HUB.cooldown_left > 0) {
            adBtnBadge.innerText = `⏳ ${HUB.cooldown_left}s`;
            HUB.cooldown_left--;
          } else {
            adBtnBadge.innerText = HUB.ads_per_claim > 1
              ? `দেখুন (${HUB.ad_step_prog}/${HUB.ads_per_claim})`
              : 'অ্যাড দেখুন';
          }
        };
        renderCd();
        cdTimer = setInterval(renderCd, 1000);
      }

      async function runMonetagWithAdBlockCheck(kind) {
        const cfg = VVPlugin.getConfig();
        const zone = cfg.monetag_zone_id;
        if (!zone) {
          VVPlugin.showToast('অ্যাডমিন প্যানেলে Monetag Zone ID সেট করা নেই!', 'error');
          return null;
        }

        const blockEnabled = !HUB || HUB.block_adblocker !== false;
        const fn = window['show_' + zone];

        if (typeof fn !== 'function') {
          if (blockEnabled) {
            VVPlugin.openModal('🚫 AdBlocker শনাক্ত হয়েছে!', `
              <div class="p-3 rounded-2xl bg-rose-500/15 border border-rose-400/40 text-rose-200 space-y-2 leading-relaxed">
                <p class="font-bold">⚠️ আপনার ফোনে AdBlocker অথবা Private DNS (যেমন AdGuard) চালু আছে!</p>
                <p>কয়েন আয় করতে হলে ফোনের Settings থেকে <b>Private DNS / AdBlocker বন্ধ</b> করে মিনি অ্যাপটি রিলোড করুন।</p>
              </div>
              <button onclick="location.reload()" class="w-full py-2.5 rounded-xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black font-bold">🔄 রিলোড করুন</button>
            `);
            return null;
          }
          throw new Error('বিজ্ঞাপন লোড করা যায়নি, অনুগ্রহ করে পেজ রিলোড করুন।');
        }

        const startRes = await VVPlugin.api('/api/p/vip_earn_hub/ad/start', 'POST', {
          initData: window.Telegram.WebApp.initData,
          kind
        });

        const t0 = Date.now();
        try {
          await fn();
        } catch {
          throw new Error('🚫 বিজ্ঞাপনটি ব্লক করা হয়েছে বা সম্পূর্ণ দেখা হয়নি! AdBlocker বন্ধ করুন।');
        }

        const elapsedMs = Date.now() - t0;
        if (blockEnabled && elapsedMs < 1200) {
          throw new Error('🚫 বিজ্ঞাপনটি লোড হতে পারেনি (সম্ভবত AdBlocker চালু আছে)! কয়েন যোগ হয়নি।');
        }

        const compRes = await VVPlugin.api('/api/p/vip_earn_hub/ad/complete', 'POST', {
          initData: window.Telegram.WebApp.initData,
          ad_token: startRes.ad_token
        });
        if (compRes.status) HUB = compRes.status;
        refreshHubStatus();
        return compRes;
      }

      async function openStarShopModal() {
        if (!HUB) await refreshHubStatus();
        if (!HUB) return;
        const packsHtml = HUB.star_packs.map(pk => `
          <div class="p-3 rounded-2xl bg-black/45 border border-yellow-400/35 flex items-center justify-between gap-2">
            <div>
              <div class="text-sm font-extrabold text-white flex items-center gap-1.5">
                <span>🪙 ${pk.coins} কয়েন</span>
                ${pk.badge ? `<span class="px-2 py-0.5 rounded-full bg-yellow-400/20 text-yellow-300 text-[10px] font-bold">${VVPlugin.esc(pk.badge)}</span>` : ''}
              </div>
              <div class="text-[11px] text-gray-300 mt-0.5">পেমেন্টের সাথে সাথেই একাউন্টে যোগ হবে</div>
            </div>
            <button data-veh-star="${pk.id}" class="px-3.5 py-2 rounded-xl bg-gradient-to-r from-yellow-300 to-amber-400 text-black text-xs font-extrabold shrink-0 active:scale-95 transition">
              ⭐ ${pk.stars}
            </button>
          </div>
        `).join('');

        VVPlugin.openModal('⭐ Telegram Stars কয়েন শপ', `
          <div class="p-2.5 rounded-xl bg-yellow-400/10 border border-yellow-400/25 text-center text-xs text-yellow-200">
            বর্তমান ব্যালেন্স: 🪙 <b class="text-amber-300">${HUB.coins} কয়েন</b> • ১০০% নিরাপদ Telegram পেমেন্ট
          </div>
          <div class="space-y-2.5">${packsHtml}</div>
        `);

        document.querySelectorAll('[data-veh-star]').forEach(btn => {
          btn.onclick = async () => {
            const pkId = Number(btn.getAttribute('data-veh-star'));
            btn.disabled = true;
            const prevTxt = btn.innerText;
            btn.innerText = '⏳...';
            try {
              const res = await VVPlugin.api('/api/p/vip_earn_hub/stars/invoice', 'POST', {
                initData: window.Telegram.WebApp.initData,
                pack_id: pkId
              });
              const tgApp = window.Telegram && window.Telegram.WebApp;
              if (tgApp && typeof tgApp.openInvoice === 'function') {
                const beforeCoins = HUB.coins;
                tgApp.openInvoice(res.invoice_url, async (status) => {
                  if (status === 'paid') {
                    VVPlugin.showToast(`🎉 পেমেন্ট সফল! +${res.coins} কয়েন যোগ হচ্ছে...`, 'success');
                    for (let i = 0; i < 4; i++) {
                      await new Promise(r => setTimeout(r, 700));
                      await refreshHubStatus();
                      if (HUB && HUB.coins > beforeCoins) break;
                    }
                    VVPlugin.closeModal();
                  } else if (status === 'cancelled') {
                    VVPlugin.showToast('পেমেন্ট বাতিল করা হয়েছে।', 'info');
                  } else if (status === 'failed') {
                    VVPlugin.showToast('পেমেন্ট সম্পন্ন হয়নি! আবার চেষ্টা করুন।', 'error');
                  }
                  btn.disabled = false;
                  btn.innerText = prevTxt;
                });
              } else if (tgApp && typeof tgApp.openTelegramLink === 'function') {
                tgApp.openTelegramLink(res.invoice_url);
                btn.disabled = false;
                btn.innerText = prevTxt;
              } else {
                window.open(res.invoice_url, '_blank');
                btn.disabled = false;
                btn.innerText = prevTxt;
              }
            } catch (e) {
              VVPlugin.showToast(e.message, 'error');
              btn.disabled = false;
              btn.innerText = prevTxt;
            }
          };
        });
      }

      async function openVipPlansModal() {
        if (!HUB) await refreshHubStatus();
        if (!HUB) return;
        const plansHtml = HUB.vip_plans.map(p => `
          <div class="p-3 rounded-2xl bg-black/45 border border-amber-400/30 flex items-center justify-between gap-2">
            <div>
              <div class="text-sm font-extrabold text-white">👑 ${p.days} দিন <span class="text-[11px] text-amber-300 font-bold">(${VVPlugin.esc(p.label)})</span></div>
              <div class="text-[11px] text-gray-300 mt-0.5">সব মুভি ও সিরিজ ১০০% অ্যাড-মুক্ত</div>
            </div>
            <button data-veh-buy="${p.id}" class="px-3.5 py-2 rounded-xl bg-gradient-to-r from-amber-400 to-orange-500 text-black text-xs font-extrabold shrink-0 active:scale-95 transition">
              🪙 ${p.coins}
            </button>
          </div>
        `).join('');

        VVPlugin.openModal('👑 VIP মেম্বারশিপ প্যাকেজ', `
          <div class="p-2.5 rounded-xl bg-white/5 border border-white/10 text-center text-xs font-bold ${HUB.is_vip ? 'text-amber-300' : 'text-gray-300'}">
            ${VVPlugin.esc(HUB.vip_text)} • আপনার কয়েন: 🪙 <b class="text-amber-400">${HUB.coins}</b>
          </div>
          <div class="space-y-2.5">${plansHtml}</div>
          ${HUB.enable_stars ? `
          <button id="vehNeedCoinsStarBtn" class="w-full py-2.5 rounded-2xl bg-gradient-to-r from-yellow-400/20 to-amber-500/20 border border-yellow-400/45 text-yellow-200 text-xs font-extrabold">
            ⭐ কয়েন কম আছে? Telegram Stars দিয়ে ইনস্ট্যান্ট নিন
          </button>` : ''}
        `);

        const starShortBtn = document.getElementById('vehNeedCoinsStarBtn');
        if (starShortBtn) starShortBtn.onclick = openStarShopModal;

        document.querySelectorAll('[data-veh-buy]').forEach(btn => {
          btn.onclick = async () => {
            const pid = Number(btn.getAttribute('data-veh-buy'));
            btn.disabled = true;
            try {
              const res = await VVPlugin.api('/api/p/vip_earn_hub/buy-vip', 'POST', {
                initData: window.Telegram.WebApp.initData,
                plan_id: pid
              });
              VVPlugin.setCoins(res.coins);
              await refreshHubStatus();
              VVPlugin.closeModal();
              VVPlugin.showToast(`🎉 অভিনন্দন! ${res.days} দিনের VIP অ্যাক্টিভ হয়েছে!`, 'success');
            } catch (e) {
              VVPlugin.showToast(e.message, 'error');
              btn.disabled = false;
            }
          };
        });
      }

      async function openStreakModal() {
        if (!HUB) await refreshHubStatus();
        if (!HUB) return;
        const curDay = HUB.streak_day;
        const nextDay = HUB.streak_claimed_today ? curDay : ((curDay % 7) + 1);
        const grid = HUB.streak_rewards.map((rew, idx) => {
          const d = idx + 1;
          const done = d <= curDay && (HUB.streak_claimed_today || d < nextDay);
          const isTarget = !HUB.streak_claimed_today && d === nextDay;
          const cls = done
            ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-300'
            : (isTarget ? 'bg-amber-400/25 border-2 border-amber-400 text-amber-200 scale-105' : 'bg-white/5 border-white/10 text-gray-400');
          return `
            <div class="p-2 rounded-xl border ${cls} text-center">
              <div class="text-[10px] font-bold">দিন ${d}</div>
              <div class="text-xs font-extrabold mt-0.5">+${rew}🪙</div>
              <div class="text-[9px] mt-0.5">${done ? '✅' : (isTarget ? '🎁' : '🔒')}</div>
            </div>`;
        }).join('');

        const claimLabel = HUB.streak_claimed_today
          ? '✅ আজকের বোনাস নেওয়া হয়েছে'
          : (HUB.streak_require_ad
              ? `📺 অ্যাড দেখে দিন ${nextDay}-এর (+${HUB.streak_rewards[nextDay - 1]} কয়েন) নিন`
              : `🎁 দিন ${nextDay}-এর (+${HUB.streak_rewards[nextDay - 1]} কয়েন) নিন`);

        VVPlugin.openModal('🔥 ৭-দিনের ডেইলি স্ট্রিক', `
          <p class="text-[11px] text-gray-300">টানা ৭ দিন অ্যাপে লগইন করে ক্লেইম করলে প্রতিদিন বেশি কয়েন পাবেন!</p>
          <div class="grid grid-cols-4 gap-2">${grid}</div>
          <button id="vehClaimStreakBtn" ${HUB.streak_claimed_today ? 'disabled' : ''} class="w-full py-3 rounded-2xl ${HUB.streak_claimed_today ? 'bg-white/10 text-gray-400' : 'bg-gradient-to-r from-emerald-400 to-teal-500 text-black font-extrabold'} text-xs shadow-lg">
            ${claimLabel}
          </button>
        `);

        const cBtn = document.getElementById('vehClaimStreakBtn');
        if (cBtn && !HUB.streak_claimed_today) {
          cBtn.onclick = async () => {
            cBtn.disabled = true;
            try {
              let res;
              if (HUB.streak_require_ad) {
                res = await runMonetagWithAdBlockCheck('streak');
                if (!res) {
                  cBtn.disabled = false;
                  return;
                }
              } else {
                res = await VVPlugin.api('/api/p/vip_earn_hub/streak/claim', 'POST', {
                  initData: window.Telegram.WebApp.initData
                });
              }
              HUB = res.status;
              refreshHubStatus();
              VVPlugin.showToast(`🔥 দিন ${res.day} কমপ্লিট! +${res.reward} কয়েন পেয়েছেন!`, 'success');
              openStreakModal();
            } catch (e) {
              VVPlugin.showToast(e.message, 'error');
              cBtn.disabled = false;
            }
          };
        }
      }

      async function openSpinModal() {
        if (!HUB) await refreshHubStatus();
        if (!HUB) return;
        const totalAvail = HUB.free_spins_left + HUB.bonus_spins;
        const vipHrs = HUB.spin_vip_hours || 2;
        VVPlugin.openModal('🎡 লাকি স্পিন হুইল', `
          <div class="flex flex-col items-center space-y-3 py-1">
            <div class="text-sm text-amber-300 leading-none">▼</div>
            <div id="vehSpinWheel" class="w-48 h-48 rounded-full border-4 border-amber-400 shadow-2xl relative overflow-hidden transition-transform duration-[3500ms] ease-out"
              style="background: conic-gradient(#06b6d4 0deg 60deg, #8b5cf6 60deg 120deg, #10b981 120deg 180deg, #ec4899 180deg 240deg, #f59e0b 240deg 300deg, #ef4444 300deg 360deg);">
              <div class="absolute inset-0 flex items-center justify-center">
                <div class="w-12 h-12 rounded-full bg-[#0f172a] border-2 border-amber-300 flex items-center justify-center text-lg shadow-lg">🎁</div>
              </div>
              <span class="absolute top-3 left-1/2 -translate-x-1/2 text-[10px] font-extrabold text-black">+5🪙</span>
              <span class="absolute top-11 right-4 text-[10px] font-extrabold text-white">+8🪙</span>
              <span class="absolute bottom-11 right-4 text-[10px] font-extrabold text-black">+10🪙</span>
              <span class="absolute bottom-3 left-1/2 -translate-x-1/2 text-[10px] font-extrabold text-white">+15🪙</span>
              <span class="absolute bottom-11 left-4 text-[10px] font-extrabold text-black">+20🪙</span>
              <span class="absolute top-11 left-2.5 text-[9px] font-extrabold text-white">${vipHrs}h VIP</span>
            </div>
            <div class="text-xs text-gray-300">অবশিষ্ট স্পিন: <b id="vehSpinLeftTxt" class="text-amber-300">${totalAvail} টি</b></div>
            <button id="vehPlaySpinBtn" ${totalAvail <= 0 ? 'disabled' : ''} class="w-full py-3 rounded-2xl ${totalAvail > 0 ? 'bg-gradient-to-r from-pink-500 to-amber-400 text-black font-extrabold' : 'bg-white/10 text-gray-400'} text-xs shadow-lg">
              ${totalAvail > 0 ? '🎯 চাকা ঘোরান (SPIN)' : 'স্পিন শেষ হয়েছে'}
            </button>
            ${HUB.ad_spins_left > 0 ? `<button id="vehAdSpinBtn" class="w-full py-2.5 rounded-2xl bg-purple-500/25 border border-purple-400/40 text-purple-200 font-bold text-xs">📺 Monetag অ্যাড দেখে +১ স্পিন নিন (বাকি: ${HUB.ad_spins_left})</button>` : ''}
          </div>
        `);

        const playBtn = document.getElementById('vehPlaySpinBtn');
        if (playBtn && totalAvail > 0) {
          playBtn.onclick = async () => {
            if (spinBusy) return;
            spinBusy = true;
            playBtn.disabled = true;
            try {
              const res = await VVPlugin.api('/api/p/vip_earn_hub/spin/play', 'POST', {
                initData: window.Telegram.WebApp.initData
              });
              const wheel = document.getElementById('vehSpinWheel');
              const sliceAngles = [330, 270, 210, 150, 90, 30];
              const targetDeg = 1440 + (sliceAngles[res.win.idx] || 0);
              if (wheel) wheel.style.transform = `rotate(${targetDeg}deg)`;
              setTimeout(() => {
                const stillOpen = !!document.getElementById('vehSpinWheel');
                HUB = res.status;
                refreshHubStatus();
                VVPlugin.showToast(`🎉 অভিনন্দন! আপনি ${res.win.label} জিতেছেন!`, 'success');
                spinBusy = false;
                if (stillOpen) openSpinModal();
              }, 3700);
            } catch (e) {
              VVPlugin.showToast(e.message, 'error');
              spinBusy = false;
              playBtn.disabled = false;
            }
          };
        }

        const adSpinBtn = document.getElementById('vehAdSpinBtn');
        if (adSpinBtn) {
          adSpinBtn.onclick = async () => {
            adSpinBtn.disabled = true;
            try {
              const r = await runMonetagWithAdBlockCheck('spin');
              if (r) {
                VVPlugin.showToast('✅ +১টি বোনাস স্পিন যুক্ত হয়েছে!', 'success');
                openSpinModal();
              } else {
                adSpinBtn.disabled = false;
              }
            } catch (e) {
              VVPlugin.showToast(e.message, 'error');
              adSpinBtn.disabled = false;
            }
          };
        }
      }

      function openPromoModal() {
        VVPlugin.openModal('🎟️ প্রোমো কোড রিডিম', `
          <p class="text-[11px] text-gray-300">আমাদের মেইন টেলিগ্রাম চ্যানেলে দেওয়া গিফট/প্রোমো কোডটি নিচে লিখুন:</p>
          <input id="vehPromoInp" type="text" placeholder="কোড লিখুন (যেমন: WELCOME15)" class="w-full px-4 py-3 rounded-2xl bg-black/50 border border-white/15 text-sm uppercase focus:outline-none focus:border-cyan-400"/>
          <button id="vehPromoSubmitBtn" class="w-full py-3 rounded-2xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black font-extrabold text-xs">✅ কয়েন ক্লেইম করুন</button>
        `);
        document.getElementById('vehPromoSubmitBtn').onclick = async () => {
          const code = document.getElementById('vehPromoInp').value.trim();
          const btn = document.getElementById('vehPromoSubmitBtn');
          btn.disabled = true;
          try {
            const res = await VVPlugin.api('/api/p/vip_earn_hub/promo/redeem', 'POST', {
              initData: window.Telegram.WebApp.initData,
              code
            });
            HUB = res.status;
            refreshHubStatus();
            VVPlugin.closeModal();
            VVPlugin.showToast(`🎉 প্রোমো কোডে +${res.reward} কয়েন পেয়েছেন!`, 'success');
          } catch (e) {
            VVPlugin.showToast(e.message, 'error');
          }
          btn.disabled = false;
        };
      }

      document.getElementById('vehOpenVipPlansBtn').onclick = openVipPlansModal;
      document.getElementById('vehOpenStreakBtn').onclick = openStreakModal;

      const starBtn = document.getElementById('vehOpenStarShopBtn');
      if (starBtn) starBtn.onclick = openStarShopModal;

      const adBtn = document.getElementById('vehWatchAdEarnBtn');
      if (adBtn) {
        adBtn.onclick = async () => {
          adBtn.disabled = true;
          try {
            const res = await runMonetagWithAdBlockCheck('earn');
            if (res) {
              if (res.rewarded > 0) {
                VVPlugin.showToast(`🎉 অভিনন্দন! +${res.rewarded} কয়েন যুক্ত হয়েছে!`, 'success');
              } else {
                VVPlugin.showToast(`✅ ধাপ ${res.progress}/${res.required} সম্পন্ন! কয়েন পেতে পরের অ্যাডটি দেখুন।`, 'info');
              }
            }
          } catch (e) {
            VVPlugin.showToast(e.message, 'error');
          }
          adBtn.disabled = false;
        };
      }

      const spBtn = document.getElementById('vehOpenSpinBtn');
      if (spBtn) spBtn.onclick = openSpinModal;

      const prBtn = document.getElementById('vehOpenPromoBtn');
      if (prBtn) prBtn.onclick = openPromoModal;

      refreshHubStatus();
    })();
    """
    return {"slot": "profile_tools", "html": widget_html, "script": widget_script}
