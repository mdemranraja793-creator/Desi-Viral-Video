import re, html
from datetime import datetime, timezone
from bson import ObjectId
from fastapi import Request, HTTPException
from aiogram import F, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

PLUGIN_META = {
    "id": "cash_withdraw",
    "name": "💸 Cash Withdraw & 20% Commission",
    "version": "1.0",
    "description": "কয়েন দিয়ে মোবাইল রিচার্জ/বিকাশ/নগদ Withdraw, এডমিন অ্যাপ্রুভাল ও বন্ধুদের আয় থেকে ২০% লাইফটাইম কমিশন।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "coins_per_10_bdt", "label": "কত কয়েন = ১০ টাকা? (যেমন: 500)", "type": "number", "default": 500},
        {"key": "min_withdraw_coins", "label": "সর্বনিম্ন কত কয়েন হলে Withdraw করা যাবে?", "type": "number", "default": 1000},
        {"key": "min_refs_required", "label": "Withdraw করতে ন্যূনতম কতজন রেফার লাগবে?", "type": "number", "default": 3},
        {"key": "commission_pct", "label": "বন্ধুর আয় থেকে লাইফটাইম কমিশন (%)", "type": "number", "default": 20},
        {"key": "methods", "label": "পেমেন্ট মাধ্যম (কমা দিয়ে)", "type": "text", "default": "bKash, Nagad, Mobile Recharge"},
        {"key": "notice", "label": "ইউজারদের জন্য Withdraw নোটিশ", "type": "textarea", "default": "💸 প্রতি ৫০০ কয়েন = ১০ টাকা! সর্বনিম্ন ১০০০ কয়েন (২০৳) ও ৩ জন বন্ধু ইনভাইট করলে বিকাশ, নগদ বা মোবাইল রিচার্জে টাকা তুলতে পারবেন।"}
    ]
}

def _calc_bdt(coins: int, coins_per_10: int) -> int:
    c10 = max(50, int(coins_per_10 or 500))
    return int((coins * 10) // c10)

def _parse_methods(raw: str) -> list:
    arr = [x.strip() for x in str(raw or "").split(",") if x.strip()]
    return arr or ["bKash", "Nagad", "Mobile Recharge"]

def setup(ctx):
    withdraw_col = ctx.users_col.database["withdraw_requests"]

    async def _get_u_comm(uid: int) -> int:
        val = await ctx.get_data("cash_withdraw", f"comm_{uid}", 0)
        return int(val or 0)

    async def _pay_lifetime_commission(earner_uid: int, earned_coins: int):
        if earned_coins <= 0:
            return
        enabled, p_cfg = await ctx.get_plugin_config("cash_withdraw")
        if not enabled:
            return
        pct = max(0, min(100, int(p_cfg.get("commission_pct") or 20)))
        if pct <= 0:
            return
        earner = await ctx.users_col.find_one({"user_id": earner_uid}, {"referred_by": 1})
        ref_by = earner.get("referred_by") if earner else None
        if not ref_by or int(ref_by) == int(earner_uid):
            return
        bonus = max(1, round((earned_coins * pct) / 100))
        await ctx.users_col.update_one({"user_id": int(ref_by)}, {"$inc": {"coins": bonus}})
        old_c = await _get_u_comm(int(ref_by))
        await ctx.set_data("cash_withdraw", f"comm_{int(ref_by)}", old_c + bonus)

    setup._pay_comm = _pay_lifetime_commission

    @ctx.api_router.get("/cash_withdraw/info")
    async def api_cw_info(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cash_withdraw")
        if not enabled:
            raise HTTPException(400, "Withdraw সিস্টেম বর্তমানে বন্ধ আছে।")
        tg_user = ctx.verify_telegram_init_data(request.headers.get("x-init-data", ""))
        uid = tg_user["id"]
        user = await ctx.users_col.find_one({"user_id": uid}) or {}
        coins = int(user.get("coins") or 0)
        refs = int(user.get("total_refs") or 0)
        c10 = max(50, int(p_cfg.get("coins_per_10_bdt") or 500))
        min_c = max(c10, int(p_cfg.get("min_withdraw_coins") or 1000))
        min_refs = max(0, int(p_cfg.get("min_refs_required") or 3))

        hist_docs = await withdraw_col.find({"user_id": uid}).sort("created_at", -1).limit(10).to_list(10)
        history = [
            {
                "id": str(d["_id"]),
                "coins": d.get("coins", 0),
                "bdt": d.get("amount_bdt", 0),
                "method": d.get("method", ""),
                "account": d.get("account", ""),
                "status": d.get("status", "pending"),
                "date": d["created_at"].strftime("%d %b")
            }
            for d in hist_docs
        ]
        return {
            "coins": coins,
            "bdt_value": _calc_bdt(coins, c10),
            "coins_per_10_bdt": c10,
            "min_withdraw_coins": min_c,
            "min_bdt": _calc_bdt(min_c, c10),
            "total_refs": refs,
            "min_refs_required": min_refs,
            "commission_pct": int(p_cfg.get("commission_pct") or 20),
            "comm_earned": await _get_u_comm(uid),
            "methods": _parse_methods(p_cfg.get("methods")),
            "notice": str(p_cfg.get("notice") or ""),
            "history": history
        }

    @ctx.api_router.post("/cash_withdraw/request")
    async def api_cw_request(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("cash_withdraw")
        if not enabled:
            raise HTTPException(400, "Withdraw সিস্টেম বর্তমানে বন্ধ আছে।")
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]

        method = str(body.get("method") or "").strip()
        account = re.sub(r"[\s\-]+", "", str(body.get("account") or "")).strip()
        try:
            req_coins = int(body.get("coins") or 0)
        except Exception:
            req_coins = 0

        valid_methods = _parse_methods(p_cfg.get("methods"))
        if method not in valid_methods:
            raise HTTPException(400, "সঠিক পেমেন্ট মাধ্যম সিলেক্ট করুন!")
        if not re.match(r"^(?:\+?88)?01[3-9]\d{8}$", account):
            raise HTTPException(400, "সঠিক ১১ সংখ্যার বাংলাদেশি মোবাইল নম্বর দিন (যেমন: 017XXXXXXXX)!")

        c10 = max(50, int(p_cfg.get("coins_per_10_bdt") or 500))
        min_c = max(c10, int(p_cfg.get("min_withdraw_coins") or 1000))
        min_refs = max(0, int(p_cfg.get("min_refs_required") or 3))

        if req_coins < min_c:
            raise HTTPException(400, f"সর্বনিম্ন {min_c} কয়েন ({_calc_bdt(min_c, c10)} টাকা) Withdraw করা যাবে!")

        user = await ctx.users_col.find_one({"user_id": uid})
        if not user:
            raise HTTPException(404, "ইউজার পাওয়া যায়নি!")
        if int(user.get("total_refs") or 0) < min_refs:
            raise HTTPException(400, f"Withdraw করতে অন্তত {min_refs} জন আসল বন্ধু ইনভাইট করতে হবে! (আপনার আছে: {user.get('total_refs', 0)})")

        if await withdraw_col.find_one({"user_id": uid, "status": "pending"}):
            raise HTTPException(400, "আপনার একটি Withdraw রিকোয়েস্ট ইতিমধ্যেই পেন্ডিং আছে! সেটি সম্পন্ন হওয়ার পর আবার দিন।")

        res = await ctx.users_col.update_one(
            {"user_id": uid, "coins": {"$gte": req_coins}},
            {"$inc": {"coins": -req_coins}}
        )
        if res.modified_count == 0:
            raise HTTPException(400, "আপনার পর্যাপ্ত কয়েন নেই!")

        amount_bdt = _calc_bdt(req_coins, c10)
        now = datetime.now(timezone.utc)
        u_name = str(user.get("name") or tg_user.get("first_name", "User"))

        w_doc = {
            "user_id": uid,
            "name": u_name,
            "total_refs": int(user.get("total_refs") or 0),
            "coins": req_coins,
            "amount_bdt": amount_bdt,
            "method": method,
            "account": account,
            "status": "pending",
            "created_at": now
        }
        ins = await withdraw_col.insert_one(w_doc)
        w_id = str(ins.inserted_id)

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"✅ Paid ({amount_bdt}৳ পেমেন্ট সম্পন্ন)", callback_data=f"cw_act:paid:{w_id}")],
            [
                InlineKeyboardButton(text="↩️ Reject + কয়েন ফেরত", callback_data=f"cw_act:refund:{w_id}"),
                InlineKeyboardButton(text="🚫 Fake (ফেরত নয়)", callback_data=f"cw_act:ban:{w_id}")
            ]
        ])
        adm_txt = (
            f"💸 <b>নতুন Withdraw রিকোয়েস্ট!</b>\n\n"
            f"👤 ইউজার: <b>{html.escape(u_name)}</b> (<code>{uid}</code>)\n"
            f"👥 মোট রেফার: <b>{int(user.get('total_refs') or 0)} জন</b>\n"
            f"🪙 কয়েন: <b>{req_coins}</b> → 💵 টাকা: <b>{amount_bdt}৳</b>\n"
            f"🏦 মাধ্যম: <b>{html.escape(method)}</b>\n"
            f"📱 নম্বর: <code>{html.escape(account)}</code>\n\n"
            f"যাচাই করে নিচের বাটনে চাপুন 👇"
        )
        for aid in ctx.ADMIN_IDS:
            try:
                await ctx.bot.send_message(aid, adm_txt, parse_mode="HTML", reply_markup=kb)
            except Exception:
                pass

        return {"ok": True, "coins": int(user.get("coins", 0)) - req_coins, "amount_bdt": amount_bdt}

    @ctx.bot_router.callback_query(F.data.startswith("cw_act:"))
    async def cb_cw_admin_action(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        _, act, w_id = call.data.split(":", 2)
        if not ObjectId.is_valid(w_id):
            await call.answer("Invalid ID!", show_alert=True)
            return

        doc = await withdraw_col.find_one({"_id": ObjectId(w_id)})
        if not doc:
            await call.answer("রিকোয়েস্ট পাওয়া যায়নি!", show_alert=True)
            return
        if doc.get("status") != "pending":
            await call.answer(f"⚠️ এটি ইতিমধ্যেই '{doc.get('status')}' করা হয়েছে!", show_alert=True)
            return

        uid = int(doc["user_id"])
        bdt = doc["amount_bdt"]
        coins = doc["coins"]
        method = doc["method"]
        account = doc["account"]
        u_name = doc.get("name", "User")

        if act == "paid":
            await withdraw_col.update_one({"_id": doc["_id"]}, {"$set": {"status": "paid", "updated_at": datetime.now(timezone.utc)}})
            await ctx.log_live_activity(f"💸 {u_name[:12]} মাত্র {bdt}৳ ({method}) পেমেন্ট পেয়েছে!")
            try:
                await ctx.bot.send_message(
                    uid,
                    f"🎉 <b>অভিনন্দন! আপনার পেমেন্ট সম্পন্ন হয়েছে!</b>\n\n"
                    f"💵 পরিমাণ: <b>{bdt} টাকা</b>\n"
                    f"🏦 মাধ্যম: <b>{html.escape(method)}</b>\n"
                    f"📱 নম্বর: <code>{html.escape(account)}</code>\n\n"
                    f"❤️ বন্ধুদের ইনভাইট করে আরও আয় করুন!",
                    parse_mode="HTML"
                )
            except Exception:
                pass
            await call.message.edit_text(
                f"✅ <b>PAID সম্পন্ন!</b>\n👤 {html.escape(u_name)} (<code>{uid}</code>)\n💵 {bdt}৳ • {html.escape(method)} (<code>{html.escape(account)}</code>)",
                parse_mode="HTML"
            )
        elif act == "refund":
            await withdraw_col.update_one({"_id": doc["_id"]}, {"$set": {"status": "refunded", "updated_at": datetime.now(timezone.utc)}})
            await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": coins}})
            try:
                await ctx.bot.send_message(
                    uid,
                    f"⚠️ <b>Withdraw রিকোয়েস্ট বাতিল ও রিফান্ড:</b>\n\n"
                    f"আপনার <b>{bdt}৳</b> ({html.escape(method)}) রিকোয়েস্টটি বাতিল করা হয়েছে এবং <b>{coins} কয়েন</b> আপনার ব্যালেন্সে ফেরত দেওয়া হয়েছে।",
                    parse_mode="HTML"
                )
            except Exception:
                pass
            await call.message.edit_text(f"↩️ <b>Rejected & Refunded:</b> {coins} কয়েন <code>{uid}</code>-কে ফেরত দেওয়া হয়েছে।", parse_mode="HTML")
        elif act == "ban":
            await withdraw_col.update_one({"_id": doc["_id"]}, {"$set": {"status": "rejected", "updated_at": datetime.now(timezone.utc)}})
            try:
                await ctx.bot.send_message(
                    uid,
                    f"🚫 <b>Withdraw বাতিল:</b>\nভুয়া রেফার বা নিয়ম ভঙ্গের কারণে আপনার <b>{bdt}৳</b> Withdraw রিকোয়েস্টটি বাতিল করা হয়েছে।",
                    parse_mode="HTML"
                )
            except Exception:
                pass
            await call.message.edit_text(f"🚫 <b>Fake Reject:</b> <code>{uid}</code> (কয়েন ফেরত দেওয়া হয়নি)।", parse_mode="HTML")

        await call.answer("✅ সম্পন্ন!")

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    coins = int(user_doc.get("coins") or 0)
    c10 = max(50, int(p_cfg.get("coins_per_10_bdt") or 500))
    bdt_val = _calc_bdt(coins, c10)
    pct = int(p_cfg.get("commission_pct") or 20)

    widget_html = f"""
    <button id="cwOpenModalBtn" class="w-full p-3.5 rounded-2xl bg-gradient-to-r from-emerald-500/20 via-teal-500/15 to-cyan-500/20 border border-emerald-400/40 flex items-center justify-between gap-2 text-left active:scale-[0.98] transition">
      <div class="flex items-center gap-3">
        <span class="text-2xl">💸</span>
        <div>
          <div class="text-xs font-extrabold text-emerald-300">টাকা / মোবাইল রিচার্জ তুলুন (Withdraw)</div>
          <div id="cwSubInfo" class="text-[10px] text-gray-200">ব্যালেন্স ≈ {bdt_val}৳ • বন্ধুর আয়ে {pct}% লাইফটাইম কমিশন</div>
        </div>
      </div>
      <span class="px-3 py-1.5 rounded-xl bg-emerald-400 text-black text-xs font-extrabold shrink-0">Withdraw</span>
    </button>
    """

    widget_script = """
    (function(){
      const openBtn = document.getElementById('cwOpenModalBtn');
      if (!openBtn) return;

      async function openWithdrawModal() {
        VVPlugin.openModal('💸 ক্যাশ / রিচার্জ Withdraw', '<p class="text-xs text-gray-400 text-center py-6">লোড হচ্ছে...</p>');
        try {
          const info = await VVPlugin.api('/api/p/cash_withdraw/info');
          VVPlugin.setCoins(info.coins);
          const subEl = document.getElementById('cwSubInfo');
          if (subEl) subEl.innerText = `ব্যালেন্স ≈ ${info.bdt_value}৳ • বন্ধুর আয়ে ${info.commission_pct}% লাইফটাইম কমিশন`;

          const refOk = info.total_refs >= info.min_refs_required;
          const coinOk = info.coins >= info.min_withdraw_coins;
          const canSubmit = refOk && coinOk;

          const opts = info.methods.map(m => `<option value="${VVPlugin.esc(m)}">${VVPlugin.esc(m)}</option>`).join('');
          const histHtml = info.history.length ? info.history.map(h => {
            const stBadge = h.status === 'paid'
              ? '<span class="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">✅ Paid</span>'
              : (h.status === 'pending'
                ? '<span class="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 text-[10px] font-bold">⏳ Pending</span>'
                : '<span class="px-2 py-0.5 rounded bg-rose-500/20 text-rose-300 text-[10px] font-bold">❌ Rejected</span>');
            return `
              <div class="p-2 rounded-xl bg-black/40 border border-white/10 flex items-center justify-between text-[11px]">
                <div><b>${h.bdt}৳ (${VVPlugin.esc(h.method)})</b><div class="text-[10px] text-gray-400">${VVPlugin.esc(h.account)} • ${h.date}</div></div>
                ${stBadge}
              </div>`;
          }).join('') : '<p class="text-[11px] text-gray-400 text-center py-2">এখনো কোনো Withdraw হিস্ট্রি নেই।</p>';

          const body = document.getElementById('pluginModalBody');
          if (!body) return;
          body.innerHTML = `
            <div class="space-y-3 text-xs">
              <div class="p-2.5 rounded-2xl bg-emerald-500/10 border border-emerald-400/25 text-[11px] text-emerald-100 leading-relaxed">
                ${VVPlugin.esc(info.notice)}
              </div>
              <div class="grid grid-cols-3 gap-2 text-center">
                <div class="p-2 rounded-xl bg-black/40 border border-white/10">
                  <div class="text-[10px] text-gray-400">কয়েন ≈ টাকা</div>
                  <div class="font-extrabold text-amber-300">${info.bdt_value}৳</div>
                </div>
                <div class="p-2 rounded-xl bg-black/40 border border-white/10">
                  <div class="text-[10px] text-gray-400">রেফার শর্ত</div>
                  <div class="font-extrabold ${refOk ? 'text-emerald-300' : 'text-rose-300'}">${info.total_refs} / ${info.min_refs_required}</div>
                </div>
                <div class="p-2 rounded-xl bg-black/40 border border-white/10">
                  <div class="text-[10px] text-gray-400">কমিশন আয়</div>
                  <div class="font-extrabold text-cyan-300">+${info.comm_earned}🪙</div>
                </div>
              </div>
              <div class="space-y-2 p-3 rounded-2xl bg-white/5 border border-white/10">
                <select id="cwMethodInp" class="w-full px-3 py-2.5 rounded-xl bg-black/50 border border-white/15 text-xs text-white">${opts}</select>
                <input id="cwAccInp" type="tel" placeholder="মোবাইল নম্বর (017XXXXXXXX)" class="w-full px-3 py-2.5 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-emerald-400"/>
                <input id="cwCoinsInp" type="number" min="${info.min_withdraw_coins}" value="${Math.max(info.min_withdraw_coins, info.coins)}" placeholder="কত কয়েন তুলবেন (${info.min_withdraw_coins}+)" class="w-full px-3 py-2.5 rounded-xl bg-black/50 border border-white/15 text-xs text-white focus:outline-none focus:border-emerald-400"/>
                <div id="cwCalcPreview" class="text-[11px] text-emerald-300 font-bold">পাবে: ${Math.floor((Math.max(info.min_withdraw_coins, info.coins) * 10) / info.coins_per_10_bdt)} টাকা</div>
                <button id="cwSubmitBtn" ${!canSubmit ? 'disabled' : ''} class="w-full py-2.5 rounded-xl ${canSubmit ? 'bg-gradient-to-r from-emerald-400 to-teal-500 text-black font-extrabold' : 'bg-white/10 text-gray-400 font-bold'} text-xs">
                  ${!refOk ? `আরও ${info.min_refs_required - info.total_refs} জন রেফার প্রয়োজন` : (!coinOk ? `ন্যূনতম ${info.min_withdraw_coins} কয়েন লাগবে` : '✅ Withdraw রিকোয়েস্ট পাঠান')}
                </button>
              </div>
              <div class="space-y-1.5">
                <div class="text-[11px] font-bold text-gray-300">📜 সাম্প্রতিক Withdraw হিস্ট্রি</div>
                <div class="space-y-1.5 max-h-36 overflow-y-auto">${histHtml}</div>
              </div>
            </div>
          `;

          const cInp = document.getElementById('cwCoinsInp');
          const cPrev = document.getElementById('cwCalcPreview');
          if (cInp && cPrev) {
            cInp.oninput = () => {
              const v = Math.max(0, Number(cInp.value || 0));
              cPrev.innerText = `পাবে: ${Math.floor((v * 10) / info.coins_per_10_bdt)} টাকা`;
            };
          }

          const subBtn = document.getElementById('cwSubmitBtn');
          if (subBtn && canSubmit) {
            subBtn.onclick = async () => {
              subBtn.disabled = true;
              subBtn.innerText = '⏳ পাঠানো হচ্ছে...';
              try {
                const res = await VVPlugin.api('/api/p/cash_withdraw/request', 'POST', {
                  initData: window.Telegram.WebApp.initData,
                  method: document.getElementById('cwMethodInp').value,
                  account: document.getElementById('cwAccInp').value.trim(),
                  coins: Number(document.getElementById('cwCoinsInp').value || 0)
                });
                VVPlugin.setCoins(res.coins);
                VVPlugin.showToast(`🎉 ${res.amount_bdt}৳ Withdraw রিকোয়েস্ট পাঠানো হয়েছে!`, 'success');
                openWithdrawModal();
              } catch (e) {
                VVPlugin.showToast(e.message, 'error');
                subBtn.disabled = false;
                subBtn.innerText = '✅ Withdraw রিকোয়েস্ট পাঠান';
              }
            };
          }
        } catch (e) {
          VVPlugin.showToast(e.message, 'error');
        }
      }

      openBtn.onclick = openWithdrawModal;
    })();
    """
    return {"slot": "profile_tools", "html": widget_html, "script": widget_script}

async def on_startup(ctx):
    withdraw_col = ctx.users_col.database["withdraw_requests"]
    try:
        await withdraw_col.create_index([("user_id", 1), ("status", 1), ("created_at", -1)])
    except Exception:
        pass

    # Hook lifetime 20% commission onto Monetag Ad Earn & Quiz Answer routes cleanly
    pay_comm = setup._pay_comm
    target_paths = {
        "/api/p/vip_earn_hub/ad/complete": "rewarded",
        "/api/p/movie_boost/quiz/answer": "gained"
    }
    for route in ctx.app.router.routes:
        r_path = getattr(route, "path", "")
        if r_path in target_paths and hasattr(route, "dependant") and route.dependant.call:
            reward_field = target_paths[r_path]
            orig_ep = route.dependant.call
            if getattr(orig_ep, "_cw_wrapped", False):
                continue

            def _make_wrapper(fn, fld):
                async def wrapped_ep(**values):
                    res = await fn(**values)
                    try:
                        if isinstance(res, dict) and int(res.get(fld) or 0) > 0:
                            req = values.get("request")
                            if req is not None:
                                body = await req.json()
                                tg_u = ctx.verify_telegram_init_data(body.get("initData", ""))
                                await pay_comm(int(tg_u["id"]), int(res[fld]))
                    except Exception:
                        pass
                    return res
                wrapped_ep._cw_wrapped = True
                return wrapped_ep

            route.dependant.call = _make_wrapper(orig_ep, reward_field)
