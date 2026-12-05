import html, time, re
from datetime import datetime, timezone
import httpx
from fastapi import Request, HTTPException
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

PLUGIN_META = {
    "id": "tmdb_request",
    "name": "🎬 TMDB Visual Request",
    "version": "1.1",
    "description": "কিবোর্ড-ফ্রেন্ডলি টপ-অ্যাংকরড পোস্টার স্লাইডার, গাইড নির্দেশনা ও পোস্টারে ট্যাপ করলে কনফার্ম বাটন।",
    "default_enabled": True,
    "ui_slot": "home_top",
    "config_schema": [
        {"key": "tmdb_api_key", "label": "TMDB API Key (v3 Key অথবা v4 Bearer Token)", "type": "text", "default": ""},
        {"key": "include_adult", "label": "18+ রেজাল্ট দেখাবে?", "type": "boolean", "default": False}
    ]
}

_SEARCH_CACHE = {}

async def _search_tmdb(query: str, api_key: str, include_adult: bool = False) -> list:
    q = (query or "").strip()
    if len(q) < 2 or not api_key:
        return []

    cache_k = (q.lower(), bool(include_adult))
    cached = _SEARCH_CACHE.get(cache_k)
    if cached and time.time() < cached["exp"]:
        return cached["items"]

    key = api_key.strip()
    headers = {"Accept": "application/json"}
    params = {
        "query": q,
        "include_adult": "true" if include_adult else "false",
        "language": "en-US",
        "page": 1
    }
    if len(key) > 45 and "." in key:
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key

    items = []
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get("https://api.themoviedb.org/3/search/multi", headers=headers, params=params)
            if resp.status_code != 200:
                return []
            results = (resp.json() or {}).get("results") or []
            for r in results:
                mtype = r.get("media_type")
                if mtype not in ("movie", "tv"):
                    continue
                title = (r.get("title") or r.get("name") or "").strip()
                if not title:
                    continue
                date_str = r.get("release_date") or r.get("first_air_date") or ""
                year = date_str[:4] if len(date_str) >= 4 else ""
                p_path = r.get("poster_path") or ""
                if not p_path:
                    continue
                rating = round(float(r.get("vote_average") or 0), 1)
                items.append({
                    "tmdb_id": r.get("id"),
                    "title": title[:100],
                    "year": year,
                    "media_type": "series" if mtype == "tv" else "movie",
                    "type_label": "📺 Series" if mtype == "tv" else "🎬 Movie",
                    "rating": rating,
                    "poster_url": f"https://image.tmdb.org/t/p/w342{p_path}",
                    "poster_large": f"https://image.tmdb.org/t/p/w500{p_path}"
                })
                if len(items) >= 10:
                    break
    except Exception as ex:
        print(f"[TMDB Search Error] {ex}")
        return []

    if len(_SEARCH_CACHE) > 250:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[cache_k] = {"items": items, "exp": time.time() + 300}
    return items

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    requests_col = ctx.users_col.database["video_requests"]

    @ctx.api_router.get("/tmdb_request/search")
    async def api_tmdb_search(request: Request, q: str = ""):
        init_data = request.headers.get("x-init-data", "")
        ctx.verify_telegram_init_data(init_data)

        enabled, p_cfg = await ctx.get_plugin_config("tmdb_request")
        api_key = str(p_cfg.get("tmdb_api_key") or "").strip()
        if not enabled or not api_key:
            return {"enabled": False, "items": []}

        items = await _search_tmdb(q, api_key, bool(p_cfg.get("include_adult", False)))
        return {"enabled": True, "items": items}

    @ctx.api_router.post("/tmdb_request/submit")
    async def api_tmdb_submit(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        uid = tg_user["id"]
        u_name = tg_user.get("first_name", "User")

        raw_title = (body.get("title") or "").strip()
        year = re.sub(r"[^0-9]", "", str(body.get("year") or ""))[:4]
        media_type = str(body.get("media_type") or "movie")
        rating = body.get("rating") or 0
        poster_url = str(body.get("poster_url") or "").strip()
        if poster_url and not poster_url.startswith("https://image.tmdb.org/"):
            poster_url = ""

        if len(raw_title) < 2:
            raise HTTPException(400, "মুভির নাম সঠিক নয়!")

        full_title = f"{raw_title} ({year})" if (year and year not in raw_title) else raw_title

        dbm_active = False
        loaded = main_ns.get("LOADED_PLUGINS") or {}
        if "smart_db_matcher" in loaded:
            dbm_en, _ = await ctx.get_plugin_config("smart_db_matcher")
            dbm_active = bool(dbm_en)

        doc = {
            "user_id": uid,
            "name": u_name,
            "title": full_title[:120],
            "poster_url": poster_url,
            "tmdb_year": year,
            "tmdb_type": media_type,
            "tmdb_rating": rating,
            "created_at": datetime.now(timezone.utc)
        }
        if not dbm_active:
            doc["dbm_checked"] = True

        res = await requests_col.insert_one(doc)
        req_id = str(res.inserted_id)

        if not dbm_active:
            type_lbl = "📺 Series" if media_type == "series" else "🎬 Movie"
            rate_txt = f" • ⭐ {rating}" if rating else ""
            cap = (
                f"📩 <b>নতুন মুভি রিকোয়েস্ট এসেছে!</b>\n\n"
                f"👤 ইউজার: <b>{html.escape(u_name)}</b> (<code>{uid}</code>)\n"
                f"🎬 নাম: <b>{html.escape(full_title)}</b>\n"
                f"📌 ধরন: {type_lbl}{rate_txt}"
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ ডান / মুছে দিন", callback_data=f"tmdb_done:{req_id}")
            ]])
            for aid in ctx.ADMIN_IDS:
                try:
                    if poster_url:
                        await ctx.bot.send_photo(aid, photo=poster_url, caption=cap, parse_mode="HTML", reply_markup=kb)
                    else:
                        await ctx.bot.send_message(aid, text=cap, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass

        return {"ok": True, "title": full_title}

    @ctx.bot_router.callback_query(lambda c: c.data and c.data.startswith("tmdb_done:"))
    async def cb_tmdb_done(call):
        if call.from_user.id not in ctx.ADMIN_IDS:
            return
        req_id = call.data.split(":", 1)[1]
        from bson import ObjectId
        if ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        try:
            if call.message.photo:
                await call.message.edit_caption(caption="✅ রিকোয়েস্টটি ডান/রিমুভ করা হয়েছে।")
            else:
                await call.message.edit_text("✅ রিকোয়েস্টটি ডান/রিমুভ করা হয়েছে।")
        except Exception:
            pass
        await call.answer()

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    if not str(p_cfg.get("tmdb_api_key") or "").strip():
        return None

    widget_script = """
    (function(){
      const modal = document.getElementById('requestModal');
      const card = modal ? modal.querySelector('.glass') : null;
      const inp = document.getElementById('reqTitleInput');
      if (!modal || !card || !inp || document.getElementById('tmdbSuggestWrap')) return;

      // Anchor modal to top so mobile keyboard never covers suggestions
      modal.className = 'hidden fixed inset-0 z-50 bg-black/85 backdrop-blur-md flex items-start justify-center p-2.5 pt-2';
      card.className = 'glass w-full max-w-sm rounded-3xl p-4 space-y-2.5 overflow-y-auto';

      function syncModalViewportHeight() {
        const vh = (window.visualViewport && window.visualViewport.height)
          ? window.visualViewport.height
          : window.innerHeight;
        card.style.maxHeight = Math.max(240, Math.floor(vh - 16)) + 'px';
      }
      syncModalViewportHeight();
      if (window.visualViewport) {
        window.visualViewport.addEventListener('resize', syncModalViewportHeight);
      }
      if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.onEvent) {
        window.Telegram.WebApp.onEvent('viewportChanged', syncModalViewportHeight);
      }

      // Upgrade helper description with clear 2-step guide
      const origDesc = card.querySelector('p');
      if (origDesc) {
        origDesc.id = 'tmdbReqGuide';
        origDesc.className = 'p-2.5 rounded-2xl bg-cyan-500/10 border border-cyan-400/20 text-[11px] text-cyan-100 leading-relaxed';
        origDesc.innerHTML = '💡 <b>কীভাবে রিকোয়েস্ট করবেন?</b><br>১) নিচে মুভির নাম লিখুন → ছবিসহ পোস্টার আসবে<br>২) সঠিক <b>পোস্টারে ট্যাপ</b> করে কনফার্ম বাটনে চাপুন! <span class="text-gray-300">(না পেলে নিচে সরাসরি নাম লিখেই পাঠান)</span>';
      }

      inp.placeholder = '🔍 মুভি বা সিরিজের নাম লিখুন (২ অক্ষর)...';
      inp.className = 'w-full px-3.5 py-2.5 rounded-2xl bg-black/50 border border-white/15 text-sm focus:outline-none focus:border-cyan-400';

      const wrap = document.createElement('div');
      wrap.id = 'tmdbSuggestWrap';
      wrap.className = 'hidden space-y-2';
      wrap.innerHTML = `
        <div class="flex items-center justify-between gap-2">
          <span id="tmdbGridTitle" class="text-[11px] font-bold text-cyan-300">🎬 পোস্টারে ট্যাপ করুন (ডানে সোয়াইপ করুন →)</span>
          <button type="button" id="tmdbHideKbBtn" class="px-2 py-0.5 rounded-lg bg-white/10 text-[10px] font-bold text-gray-300 shrink-0">⌨️ কিবোর্ড নামান</button>
        </div>
        <div id="tmdbPosterGrid" class="flex gap-2.5 overflow-x-auto no-scrollbar snap-x pb-1"></div>
        <div id="tmdbConfirmBar" class="hidden p-2.5 rounded-2xl bg-gradient-to-r from-emerald-500/20 via-cyan-500/15 to-purple-500/20 border border-emerald-400/45 space-y-2">
          <div class="flex items-center gap-2.5">
            <img id="tmdbSelImg" class="w-11 h-16 rounded-lg object-cover shrink-0 border border-white/20"/>
            <div class="min-w-0 flex-1">
              <div class="text-[10px] text-emerald-300 font-bold">✅ সিলেক্ট করা হয়েছে:</div>
              <div id="tmdbSelTitle" class="text-xs font-extrabold text-white line-clamp-2"></div>
              <div id="tmdbSelMeta" class="text-[10px] text-cyan-200 mt-0.5"></div>
            </div>
          </div>
          <button type="button" id="tmdbConfirmSendBtn" class="w-full py-2.5 rounded-xl bg-gradient-to-r from-emerald-400 to-cyan-400 text-black font-extrabold text-xs shadow-lg active:scale-[0.98] transition">
            ✅ হ্যাঁ, এই মুভিটি রিকোয়েস্ট করুন
          </button>
        </div>
      `;
      inp.insertAdjacentElement('afterend', wrap);

      const manualBtn = card.querySelector('button[onclick="submitRequest()"]');
      if (manualBtn) {
        manualBtn.innerText = '📝 অথবা সরাসরি নাম লিখে পাঠান';
        manualBtn.className = 'w-full py-2.5 rounded-2xl bg-purple-500/25 border border-purple-400/40 text-purple-200 font-bold text-xs active:scale-[0.98] transition';
      }

      let tmdbTimer = null;
      let tmdbItems = [];
      let selectedItem = null;

      function setCompactGuide(compact) {
        const g = document.getElementById('tmdbReqGuide');
        if (g) g.classList.toggle('hidden', Boolean(compact));
      }

      function resetTmdbBox() {
        selectedItem = null;
        tmdbItems = [];
        setCompactGuide(false);
        document.getElementById('tmdbSuggestWrap').classList.add('hidden');
        document.getElementById('tmdbConfirmBar').classList.add('hidden');
        document.getElementById('tmdbPosterGrid').innerHTML = '';
      }

      if (typeof window.openRequestModal === 'function') {
        const origOpenReq = window.openRequestModal;
        window.openRequestModal = function() {
          origOpenReq();
          resetTmdbBox();
          setTimeout(syncModalViewportHeight, 50);
        };
      }

      document.getElementById('tmdbHideKbBtn').onclick = () => {
        inp.blur();
        setTimeout(syncModalViewportHeight, 120);
      };

      function selectTmdbItem(idx) {
        selectedItem = tmdbItems[idx];
        if (!selectedItem) return;

        // Close mobile keyboard immediately so user sees the full confirmation button clearly
        inp.blur();
        setTimeout(syncModalViewportHeight, 150);

        document.querySelectorAll('[data-tmdb-idx]').forEach(el => {
          const isMe = Number(el.getAttribute('data-tmdb-idx')) === idx;
          el.className = isMe
            ? 'w-[106px] shrink-0 snap-start rounded-2xl overflow-hidden bg-black/60 border-2 border-emerald-400 ring-2 ring-emerald-400/40 text-left transition scale-[0.98]'
            : 'w-[106px] shrink-0 snap-start rounded-2xl overflow-hidden bg-black/40 border border-white/10 text-left opacity-65 transition';
        });

        document.getElementById('tmdbSelImg').src = selectedItem.poster_url;
        document.getElementById('tmdbSelTitle').innerText = selectedItem.title + (selectedItem.year ? ` (${selectedItem.year})` : '');
        document.getElementById('tmdbSelMeta').innerText = `${selectedItem.type_label}${selectedItem.rating ? ' • ⭐ ' + selectedItem.rating : ''}`;
        const bar = document.getElementById('tmdbConfirmBar');
        bar.classList.remove('hidden');
        setTimeout(() => bar.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 180);
      }

      document.getElementById('tmdbConfirmSendBtn').onclick = async () => {
        if (!selectedItem) return;
        const btn = document.getElementById('tmdbConfirmSendBtn');
        btn.disabled = true;
        btn.innerText = '⏳ পাঠানো হচ্ছে...';
        try {
          await VVPlugin.api('/api/p/tmdb_request/submit', 'POST', {
            initData: window.Telegram.WebApp.initData,
            title: selectedItem.title,
            year: selectedItem.year,
            media_type: selectedItem.media_type,
            rating: selectedItem.rating,
            poster_url: selectedItem.poster_large || selectedItem.poster_url
          });
          resetTmdbBox();
          if (typeof goBackOneStep === 'function') goBackOneStep();
          VVPlugin.showToast('🎉 পোস্টারসহ আপনার রিকোয়েস্ট পাঠানো হয়েছে!', 'success');
        } catch (e) {
          VVPlugin.showToast(e.message, 'error');
        }
        btn.disabled = false;
        btn.innerText = '✅ হ্যাঁ, এই মুভিটি রিকোয়েস্ট করুন';
      };

      inp.addEventListener('focus', () => {
        setTimeout(syncModalViewportHeight, 180);
      });

      inp.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          inp.blur();
          setTimeout(syncModalViewportHeight, 120);
        }
      });

      inp.addEventListener('input', () => {
        const q = inp.value.trim();
        selectedItem = null;
        document.getElementById('tmdbConfirmBar').classList.add('hidden');
        clearTimeout(tmdbTimer);
        if (q.length < 2) {
          resetTmdbBox();
          return;
        }
        tmdbTimer = setTimeout(async () => {
          try {
            const res = await VVPlugin.api('/api/p/tmdb_request/search?q=' + encodeURIComponent(q));
            if (inp.value.trim() !== q) return;
            tmdbItems = res.items || [];
            const grid = document.getElementById('tmdbPosterGrid');
            if (!tmdbItems.length) {
              setCompactGuide(false);
              document.getElementById('tmdbSuggestWrap').classList.add('hidden');
              return;
            }
            setCompactGuide(true);
            grid.innerHTML = tmdbItems.map((m, i) => `
              <button type="button" data-tmdb-idx="${i}" class="w-[106px] shrink-0 snap-start rounded-2xl overflow-hidden bg-black/45 border border-white/10 text-left transition active:scale-95">
                <div class="relative">
                  <img src="${VVPlugin.esc(m.poster_url)}" class="w-full h-[146px] object-cover bg-white/5" />
                  <span class="absolute top-1 left-1 px-1.5 py-0.5 rounded bg-black/80 text-[9px] font-bold text-cyan-300">${VVPlugin.esc(m.type_label)}</span>
                  ${m.rating ? `<span class="absolute bottom-1 right-1 px-1.5 py-0.5 rounded bg-black/80 text-[9px] font-bold text-amber-300">⭐ ${m.rating}</span>` : ''}
                </div>
                <div class="p-1.5">
                  <div class="text-[11px] font-bold text-white line-clamp-1 leading-tight">${VVPlugin.esc(m.title)}</div>
                  ${m.year ? `<div class="text-[9px] text-gray-400 mt-0.5">${VVPlugin.esc(m.year)}</div>` : ''}
                </div>
              </button>
            `).join('');
            grid.querySelectorAll('[data-tmdb-idx]').forEach(btn => {
              btn.onclick = () => selectTmdbItem(Number(btn.getAttribute('data-tmdb-idx')));
            });
            document.getElementById('tmdbSuggestWrap').classList.remove('hidden');
            syncModalViewportHeight();
          } catch {}
        }, 380);
      });
    })();
    """
    return {"slot": "home_top", "html": "", "script": widget_script}
