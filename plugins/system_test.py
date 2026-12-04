import html
from fastapi import Request, HTTPException
from aiogram import types
from aiogram.filters import Command

PLUGIN_META = {
    "id": "system_test",
    "name": "🧪 System Test",
    "version": "1.0",
    "description": "Plugin, DB, Mini App UI ও Telegram Bot সব ঠিকমতো কাজ করছে কি না চেক করার টেস্ট প্লাগইন।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "btn_text", "label": "টেস্ট বাটনের লেখা", "type": "text", "default": "🧪 System Health Check"},
        {"key": "test_note", "label": "কাস্টম টেস্ট মেসেজ", "type": "text", "default": "সব ৪টি ফাইল ও প্লাগইন সিস্টেম ১০০% চালু আছে!"},
        {"key": "admin_only", "label": "শুধু Admin দেখবে?", "type": "boolean", "default": True}
    ]
}

_CTX = None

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
            f"• Note: {html.escape(str(p_cfg.get('test_note') or ''))}",
            parse_mode="HTML"
        )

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
