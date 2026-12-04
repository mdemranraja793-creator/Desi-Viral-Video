# CTG-Movie-HD

এখানে আপনার পুরো প্রজেক্টের জন্য একটি পূর্ণাঙ্গ **`README.md`** ফাইল দিলাম। এটি যেকোনো ডেভেলপার বা AI-কে দিলে সাথে সাথেই পুরো সিস্টেম, প্রতিটি ফাইলের কাজ এবং **নতুন প্লাগইন লেখার নিয়ম** ১০০% বুঝে যাবে।

---

### `README.md` (পুরো কোডটি কপি করে `README.md`-তে বসান)

```markdown
# ⚡ VideoVault — Telegram Mini App & Bot System

VideoVault is a full-stack **Telegram Mini App + Bot** media library platform built with **FastAPI**, **Aiogram 3**, **MongoDB (Motor)**, **Tailwind CSS**, and a built-in **Auto-Discovery Plugin Architecture**.

---

## 📁 Project Structure

```text
.
├── db.py           # MongoDB client, collections, indexes & default global settings
├── main.py         # FastAPI backend, Telegram Bot (Aiogram 3), workers & Plugin Loader
├── index.html      # Telegram Mini App frontend (SPA + VVPlugin UI Bridge & Slots)
├── admin.html      # Admin Dashboard (Analytics, Videos, Chat, Marketing, Plugins, Settings)
├── plugins/        # Optional directory: drop single-file plugins (*.py) here
└── README.md       # System architecture & Plugin Development Guide
```

---

## ⚙️ Environment Variables (`.env`)

| Variable | Description |
|---|---|
| `MONGO_URI` | MongoDB connection URI (database used: `videovault_db`) |
| `BOT_TOKEN` | Primary Telegram Bot Token |
| `ADMIN_IDS` | Comma-separated Telegram User IDs of admins (e.g. `123456,789012`) |
| `ADMIN_PASSWORD` | Password for `/admin` panel (`x-admin-pass` header) |
| `STORAGE_CHANNEL_ID` | Private Telegram Channel ID (e.g. `-100...`) storing video/thumb files |
| `MINI_APP_URL` | Public HTTPS URL of this FastAPI server |
| `BOT_USERNAME` | Bot username without `@` (auto-fetched via `bot.get_me()` if omitted) |
| `IMGBB_API_KEY` | ImgBB API key(s) — supports comma-separated multiple keys for failover |

---

## 🧠 How the System Works

### 1. Database Layer (`db.py`)
- Uses `motor.motor_asyncio` (`videovault_db`).
- Collections:
  - `users_col` (`users`): user coins, VIP expiry, referrals, tasks, country geo, mute status.
  - `videos_col` (`videos`): serial numbers, content type (`movie` / `series` / `video`), category, `parts` array, thumbnail URL + `thumb_file_id` Telegram backup, `is_published`, `publish_at`.
  - `unlocks_col` (`unlocks`): TTL-indexed temporary unlocks (`part_num: 0` = all parts unlocked).
  - `trending_col` (`trending_logs`): 24h TTL logs for trending calculation.
  - `bot_msgs_col` (`bot_messages`): tracks bot messages for auto-deletion.
  - `settings_col` (`settings`): single `{"_id": "global"}` document including `plugins_config`.
  - `analytics_col`, `requests_col`, `support_col`, `chat_col`, `activity_col`.
  - `plugins_data_col` (`plugins_data`): namespaced key-value storage (`(plugin_id, key)`) for plugins.

### 2. Backend & Bot (`main.py`)
- **Single-Instance Bot Lock:** Uses `fcntl.flock` (`/tmp/videovault_bot_polling.lock`) so multi-worker setups run only one Telegram polling instance.
- **Zero-Command Admin Upload:** Admins forward/send a video or video-document directly to the bot -> copies to `STORAGE_CHANNEL_ID`, auto-detects quality (`4K`, `1080p`, `720p`, etc.) & Season/Episode, prompts for type/category/thumbnail/title, and supports batch upload, season switching, and BD AM/PM scheduling.
- **Dual CDN Thumbnail Pipeline + Auto-Healer:**
  - Processes thumbnails in a thread (`Pillow`: capped at `1600px`, `1280x720` blurred backdrop + sharp center JPEG at quality `85`).
  - Uploads with fast timeouts: **ImgBB (10s, multi-key)** -> **Catbox.moe (12s, browser headers)**.
  - Backup `thumb_file_id` is stored in Telegram; `auto_thumb_healer_worker` periodically repairs missing/placeholder thumbnails.
- **Unlock & Monetization Flow:** Supports Monetag SDK, Direct Links (with visibility anti-cheat timer), Viral Share Unlock, Coin Unlock (`10` per part / configurable all-parts), VIP membership, Mystery Box (3-day cooldown), Daily Free Hour, and Force-Join verification.
- **Live Chat + Groq AI:** Moderated group chat with anti-link filter, slow mode, and optional Groq AI persona (`maybe_trigger_ai_reply`) + AI smart search (`ai_smart_movie_search`).
- **Background Workers:** `auto_delete_worker`, `scheduled_publish_worker`, `auto_repost_worker`, `auto_thumb_healer_worker`, `keep_alive_worker`.

### 3. Mini App (`index.html`) & Admin Panel (`admin.html`)
- **`index.html`:** Authenticated via Telegram `initData` (`POST /api/auth`). Includes safe JSON error parsing (`api()`), inline SVG dark fallback poster (`FALLBACK_THUMB`), live search suggestions, 18+ age gate modal, History/Saved (`localStorage`), Live Chat, and the **Plugin UI Bridge (`VVPlugin`)**.
- **`admin.html`:** Accessed at `/admin`. Organized into 6 folders (`dashboard`, `videos`, `chat`, `marketing`, `plugins`, `settings`) with auto-generated plugin settings forms.

---

## 🧩 Plugin System Guide (For Developers & AI)

VideoVault uses an **Auto-Discovery Plugin Architecture**.
You can add a new feature **without editing `db.py`, `main.py`, `index.html`, or `admin.html`** — simply drop a single `.py` file inside the `plugins/` folder (files starting with `_` like `__init__.py` are ignored).

### How Auto-Integration Works Across All 4 Files
1. **`main.py`** scans `plugins/*.py` at startup, calls `setup(ctx)` (and `await on_startup(ctx)` in `lifespan`), mounts API routes under `/api/p/...`, and includes bot handlers **before** `fallback_router` (`cleanup_spam`).
2. **`db.py`** automatically persists per-plugin toggle & settings inside `settings["plugins_config"][plugin_id]` and provides `plugins_data_col` via `ctx.get_data` / `ctx.set_data`.
3. **`admin.html`** fetches `GET /api/admin/plugins` and **auto-renders** an ON/OFF selector + form inputs from `PLUGIN_META["config_schema"]` in the **🧩 প্লাগইনস** tab.
4. **`index.html`** receives `res.plugins` from `POST /api/auth`, injects HTML into the target slot, and runs optional JS with `window.VVPlugin`.

---

### Plugin File Contract (`plugins/<name>.py`)

#### 1. Required Metadata: `PLUGIN_META`
```python
PLUGIN_META = {
    "id": "promo_code",                 # Unique snake_case ID (required)
    "name": "🎁 Promo Code",            # Display name in Admin Panel
    "version": "1.0",
    "description": "Users can redeem promo codes for coins.",
    "default_enabled": True,            # Default ON/OFF state
    "ui_slot": "profile_tools",         # Default slot in index.html
    "config_schema": [                  # Auto-rendered in admin.html
        {"key": "btn_text", "label": "Button Text", "type": "text", "default": "🎁 প্রমো কোড ব্যবহার করুন"},
        {"key": "bonus_coins", "label": "Reward Coins", "type": "number", "default": 25},
        {"key": "notice", "label": "Notice", "type": "textarea", "default": ""},
        {"key": "vip_only", "label": "VIP Only?", "type": "boolean", "default": False}
    ]
}
```
Supported `config_schema` field types: `"text"`, `"number"`, `"textarea"`, `"boolean"`.

#### 2. Available UI Slots in `index.html`
- `"header"` — Top header bar (best for a compact pill button)
- `"home_top"` — Top of Home view (above Mystery Box / Hero slider)
- `"home_bottom"` — Inside Home view (above the Latest feed grid)
- `"profile_tools"` — Inside Profile view (below the VIP card, above Tasks)
- `"detail_below"` — Inside Video Detail view (below the parts/episodes list)

#### 3. Lifecycle Hooks
- `setup(ctx)` *(sync, optional)*: Register FastAPI routes on `ctx.api_router` and Aiogram handlers on `ctx.bot_router`.
- `async def on_startup(ctx)` *(async, optional)*: Run async initialization or start background tasks after DB is initialized.
- `async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict) -> dict | None` *(async, optional)*:
  Called during `POST /api/auth` only when the plugin is enabled. Return:
  ```python
  return {
      "slot": "profile_tools",
      "html": "<button id='myPlgBtn' ...>...</button>",
      "script": "document.getElementById('myPlgBtn').onclick = () => { ... };"
  }
  ```

#### 4. `PluginContext` (`ctx`) Reference
- **Routers & App:**
  - `ctx.api_router`: FastAPI `APIRouter` already prefixed with `/api/p` (e.g. `@ctx.api_router.post("/promo/redeem")` -> `/api/p/promo/redeem`).
  - `ctx.bot_router`: Aiogram 3 `Router` mounted before spam-cleanup (e.g. `@ctx.bot_router.message(Command("promo"))`).
  - `ctx.bot`, `ctx.dp`, `ctx.app`
- **Database Collections:**
  - `ctx.users_col`, `ctx.videos_col`, `ctx.unlocks_col`, `ctx.settings_col`, `ctx.chat_col`, `ctx.activity_col`, `ctx.plugins_data_col`
- **Config & Storage Helpers:**
  - `await ctx.get_settings()` -> Global settings dict
  - `await ctx.get_plugin_config(plugin_id)` -> `(enabled: bool, config: dict)`
  - `await ctx.get_data(plugin_id, key, default=None)` -> Read from `plugins_data`
  - `await ctx.set_data(plugin_id, key, value)` -> Write to `plugins_data`
- **Auth & App Helpers:**
  - `ctx.verify_telegram_init_data(init_data)` -> Returns Telegram user dict or raises 401
  - `ctx.verify_admin` -> FastAPI header check (`x-admin-pass`)
  - `ctx.ADMIN_IDS`, `ctx.bot_username`, `ctx.mini_app_url`
  - `await ctx.log_live_activity(text)`, `ctx.clear_feed_cache()`, `ctx.clear_chat_cache()`

#### 5. Frontend Bridge (`window.VVPlugin`) inside `index.html`
In your plugin's `script` string, `VVPlugin` is passed as an argument (`new Function("VVPlugin", script)`):
- `await VVPlugin.api(url, method="GET", body=null)` — Authenticated fetch with `x-init-data` & safe JSON handling
- `VVPlugin.showToast(msg, type)` — `type`: `"info"` | `"success"` | `"error"`
- `VVPlugin.esc(str)` — HTML-escape untrusted strings
- `VVPlugin.getUser()` / `VVPlugin.getConfig()`
- `VVPlugin.setCoins(newCoins)` / `VVPlugin.refreshUserUI()`
- `VVPlugin.openVideo(vidId)`
- `VVPlugin.openModal(title, bodyHtml)` / `VVPlugin.closeModal()` — Uses built-in `#pluginModal` (automatically wired to Telegram `BackButton`)

---

### 📝 Complete Example Plugin (`plugins/promo_code.py`)

```python
import html
from fastapi import Request, HTTPException

PLUGIN_META = {
    "id": "promo_code",
    "name": "🎁 Promo Code",
    "version": "1.0",
    "description": "Users redeem a secret promo code for bonus coins.",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "code", "label": "Active Promo Code", "type": "text", "default": "BONUS20"},
        {"key": "reward", "label": "Bonus Coins", "type": "number", "default": 20},
        {"key": "btn_label", "label": "Button Label", "type": "text", "default": "🎟️ প্রমো কোড রিডিম করুন"}
    ]
}

def setup(ctx):
    @ctx.api_router.post("/promo_code/redeem")
    async def redeem_promo(request: Request):
        enabled, p_cfg = await ctx.get_plugin_config("promo_code")
        if not enabled:
            raise HTTPException(400, "Promo Code বর্তমানে বন্ধ আছে!")

        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        user_code = str(body.get("code") or "").strip().upper()
        active_code = str(p_cfg.get("code") or "").strip().upper()

        if not active_code or user_code != active_code:
            raise HTTPException(400, "❌ ভুল প্রমো কোড!")

        used_key = f"used_{uid}_{active_code}"
        if await ctx.get_data("promo_code", used_key):
            raise HTTPException(400, "⚠️ আপনি এই প্রমো কোডটি আগেই ব্যবহার করেছেন!")

        reward = max(1, int(p_cfg.get("reward", 20)))
        await ctx.set_data("promo_code", used_key, True)
        await ctx.users_col.update_one({"user_id": uid}, {"$inc": {"coins": reward}})
        user_doc = await ctx.users_col.find_one({"user_id": uid}) or {}
        await ctx.log_live_activity(f"🎟️ {tg_user.get('first_name', 'User')[:12]} প্রমো কোডে +{reward} কয়েন পেয়েছে!")
        return {"ok": True, "reward": reward, "coins": user_doc.get("coins", 0)}

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    btn_text = html.escape(str(p_cfg.get("btn_label") or "🎟️ প্রমো কোড রিডিম করুন"))
    widget_html = f"""
    <button id="plgPromoOpenBtn" class="w-full py-3.5 rounded-2xl glass border border-cyan-400/30 text-xs font-bold text-cyan-300 active:scale-[0.98] transition">
      {btn_text}
    </button>
    """
    widget_script = """
    const btn = document.getElementById('plgPromoOpenBtn');
    if (btn) {
      btn.onclick = () => {
        VVPlugin.openModal('🎟️ প্রমো কোড ব্যবহার করুন', `
          <input id="plgPromoInp" type="text" placeholder="কোড লিখুন..." class="w-full px-4 py-3 rounded-2xl bg-black/50 border border-white/10 text-sm uppercase focus:outline-none focus:border-cyan-400" />
          <button id="plgPromoSubmit" class="w-full py-3 rounded-2xl bg-gradient-to-r from-cyan-400 to-blue-500 text-black font-bold text-sm">✅ সাবমিট করুন</button>
        `);
        document.getElementById('plgPromoSubmit').onclick = async () => {
          const code = document.getElementById('plgPromoInp').value.trim();
          try {
            const res = await VVPlugin.api('/api/p/promo_code/redeem', 'POST', {
              initData: window.Telegram.WebApp.initData,
              code
            });
            VVPlugin.setCoins(res.coins);
            VVPlugin.closeModal();
            VVPlugin.showToast('🎉 +' + res.reward + ' কয়েন যুক্ত হয়েছে!', 'success');
          } catch (e) {
            VVPlugin.showToast(e.message, 'error');
          }
        };
      };
    }
    """
    return {"slot": "profile_tools", "html": widget_html, "script": widget_script}
```

---

## ⚠️ Rules for Writing New Plugins (Checklist for AI & Developers)
1. Never put secrets or hardcoded tokens inside `plugins/*.py`.
2. Always guard API endpoints with `ctx.verify_telegram_init_data` (user routes) or `ctx.verify_admin` (admin routes).
3. Always check `enabled, p_cfg = await ctx.get_plugin_config("<id>")` inside custom plugin endpoints/handlers.
4. Keep bot handlers on `ctx.bot_router` specific (use `Command(...)` or `F.data.startswith(...)`) so they don't swallow unrelated messages.
5. Escape any user/admin dynamic text inserted into HTML via `html.escape()` (Python) or `VVPlugin.esc()` (JS).
```

---

এই `README.md` ফাইলটি সেভ করে নিলে ভবিষ্যতে আপনি নিজে বা যেকোনো ডেভেলপার/AI এই ফাইল দেখেই পুরো সিস্টেম এবং প্লাগইন বানানোর নিয়ম একদম নির্ভুলভাবে বুঝতে পারবে। 

আর কোনো পরিবর্তন বা নতুন কোনো প্লাগইন বানিয়ে টেস্ট করতে চাইলে বলুন!
