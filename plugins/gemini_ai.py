import re, html, time
import httpx
from aiogram import types
from aiogram.filters import Command

PLUGIN_META = {
    "id": "gemini_ai",
    "name": "✨ Google Gemini AI (AI Studio)",
    "version": "1.7",
    "description": "ফাস্ট Gemini Flash + অটো Groq ব্যাকআপ (বাংলা লেখার ফুল টোকেন সাপোর্টসহ)।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {"key": "gemini_keys", "label": "Gemini API Keys (AQ... বা AIza..., প্রতি লাইনে একটি)", "type": "textarea", "default": ""},
        {"key": "preferred_model", "label": "মডেল নাম (যেমন: gemini-2.5-flash)", "type": "text", "default": "gemini-2.5-flash"},
        {"key": "fallback_to_groq", "label": "Gemini ব্যর্থ হলে অটো Groq ব্যাকআপ চলবে?", "type": "boolean", "default": True}
    ]
}

_KEY_IDX = {"i": 0}
_MODELS_CACHE = {"models": [], "expires": 0.0}
_DEAD_MODELS = set()
_AI_STATS = {"gemini_ok": 0, "groq_ok": 0, "last_provider": "-", "last_ms": 0}

def _parse_keys(raw: str) -> list:
    return [line.strip().strip('"').strip("'") for line in str(raw or "").splitlines() if line.strip()]

def _clean_err_text(raw_text: str) -> str:
    txt = re.sub(r"<style[\s\S]*?</style>", " ", raw_text or "", flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:180]

def _build_gemini_contents(history_msgs: list) -> list:
    contents = []
    for m in (history_msgs or []):
        role = "model" if m.get("role") == "assistant" else "user"
        text = str(m.get("content") or "").strip()
        if not text:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n" + text
        else:
            contents.append({"role": role, "parts": [{"text": text}]})

    if not contents:
        return [{"role": "user", "parts": [{"text": "হাই"}]}]
    if contents[0]["role"] == "model":
        contents.insert(0, {"role": "user", "parts": [{"text": "হাই"}]})
    return contents

async def _get_live_gemini_models(client: httpx.AsyncClient, key: str, preferred: str) -> list:
    now = time.time()
    cached = _MODELS_CACHE["models"] if now < _MODELS_CACHE["expires"] else []
    if not cached:
        try:
            r = await client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"X-goog-api-key": key}
            )
            if r.status_code == 200:
                items = (r.json() or {}).get("models") or []
                flash_models = []
                for m in items:
                    name = (m.get("name") or "").replace("models/", "")
                    methods = m.get("supportedGenerationMethods") or []
                    if not name or "generateContent" not in methods or name in _DEAD_MODELS:
                        continue
                    low = name.lower()
                    if any(skip in low for skip in ("tts", "image", "audio", "robotics", "computer-use", "embedding", "aqa")):
                        continue
                    if "flash" in low:
                        flash_models.append(name)

                def _rank(n: str):
                    nl = n.lower()
                    if nl == "gemini-2.5-flash":
                        return (0, nl)
                    if nl == "gemini-flash-latest":
                        return (1, nl)
                    if "3" in nl and "flash" in nl:
                        return (2, nl)
                    return (3, nl)

                flash_models.sort(key=_rank)
                if flash_models:
                    cached = flash_models[:5]
                    _MODELS_CACHE["models"] = cached
                    _MODELS_CACHE["expires"] = now + 600
        except Exception:
            pass

    if not cached:
        cached = ["gemini-2.5-flash", "gemini-flash-latest"]

    out = []
    pref = (preferred or "").strip()
    if pref and pref not in _DEAD_MODELS:
        out.append(pref)
    for m in cached:
        if m not in out and m not in _DEAD_MODELS:
            out.append(m)
    return (out or ["gemini-2.5-flash", "gemini-flash-latest"])[:5]

async def _call_gemini_api(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int, temperature: float):
    contents = _build_gemini_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _KEY_IDX["i"] % n_keys
    errors = []

    async with httpx.AsyncClient(timeout=15.0) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            req_headers = {
                "Content-Type": "application/json",
                "X-goog-api-key": key
            }
            models = await _get_live_gemini_models(client, key, preferred_model)

            for mdl in models:
                t0 = time.time()
                gen_cfg = {
                    "temperature": float(temperature),
                    "maxOutputTokens": max(int(max_tokens), 1200)
                }
                low_m = mdl.lower()
                if "2.5" in low_m:
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
                elif "3" in low_m:
                    gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}

                payload = {
                    "system_instruction": {"parts": [{"text": sys_prompt}]},
                    "contents": contents,
                    "generationConfig": gen_cfg
                }

                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                try:
                    resp = await client.post(url, headers=req_headers, json=payload)
                    if resp.status_code == 400 and "thinking" in resp.text.lower():
                        gen_cfg.pop("thinkingConfig", None)
                        resp = await client.post(url, headers=req_headers, json=payload)

                    if resp.status_code == 200:
                        data = resp.json()
                        cands = data.get("candidates") or []
                        if cands:
                            parts = ((cands[0].get("content") or {}).get("parts")) or []
                            txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                            if not txt:
                                txt = "".join(p.get("text", "") for p in parts).strip()
                            txt = re.sub(r"<think>[\s\S]*?</think>", "", txt).strip()
                            if txt:
                                _KEY_IDX["i"] = (idx + 1) % n_keys
                                _AI_STATS["last_ms"] = int((time.time() - t0) * 1000)
                                return txt, "", mdl
                        errors.append(f"{mdl}: Empty")
                    else:
                        if resp.status_code == 404:
                            _DEAD_MODELS.add(mdl)
                        clean_msg = _clean_err_text(resp.text)
                        errors.append(f"{mdl}({resp.status_code}): {clean_msg[:75]}")
                        if resp.status_code in (401, 403):
                            break
                except Exception as ex:
                    errors.append(f"{mdl}: {ex}")
    return "", " | ".join(errors[-2:]), ""

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    orig_call_groq = main_ns.get("call_groq_chat")
    orig_get_cached_settings = main_ns.get("get_cached_settings")
    ai_state = main_ns.get("AI_STATE", {})

    async def smart_get_cached_settings() -> dict:
        cfg = await orig_get_cached_settings()
        p_saved = (cfg.get("plugins_config") or {}).get("gemini_ai") or {}
        enabled = p_saved.get("enabled")
        if enabled is None:
            enabled = bool(PLUGIN_META.get("default_enabled", True))
        gem_keys = _parse_keys(p_saved.get("gemini_keys", ""))
        if enabled and gem_keys and not cfg.get("groq_api_keys"):
            return {**cfg, "groq_api_keys": ["__gemini_fallback__"]}
        return cfg

    async def smart_call_ai(keys: list, sys_prompt: str, history_msgs: list, max_tokens: int = 300, temperature: float = 0.85):
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        gem_keys = _parse_keys(p_cfg.get("gemini_keys", "")) if enabled else []
        real_groq_keys = [k for k in (keys or []) if k and k != "__gemini_fallback__"]

        if gem_keys:
            pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()
            txt, err, mdl = await _call_gemini_api(gem_keys, pref_mdl, sys_prompt, history_msgs, max_tokens, temperature)
            if txt:
                _AI_STATS["gemini_ok"] += 1
                _AI_STATS["last_provider"] = f"Gemini ({mdl})"
                if isinstance(ai_state, dict):
                    ai_state["last_error"] = ""
                return txt, "", mdl
            if isinstance(ai_state, dict):
                ai_state["last_error"] = f"Gemini: {err}"
            if not p_cfg.get("fallback_to_groq", True) or not real_groq_keys:
                return "", err, ""

        if real_groq_keys and orig_call_groq:
            groq_tokens = max(int(max_tokens), 700) if int(max_tokens) >= 200 else int(max_tokens)
            txt, err, mdl = await orig_call_groq(real_groq_keys, sys_prompt, history_msgs, max_tokens=groq_tokens, temperature=temperature)
            if txt:
                _AI_STATS["groq_ok"] += 1
                _AI_STATS["last_provider"] = f"Groq ({mdl})"
            return txt, err, mdl
        return "", "কোনো কার্যকর Gemini বা Groq API Key পাওয়া যায়নি!", ""

    if callable(orig_get_cached_settings):
        main_ns["get_cached_settings"] = smart_get_cached_settings
    if callable(orig_call_groq):
        main_ns["call_groq_chat"] = smart_call_ai

    @ctx.bot_router.message(Command("testgemini"))
    async def cmd_test_gemini(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
        _MODELS_CACHE["expires"] = 0.0
        _DEAD_MODELS.clear()
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        if not enabled:
            await message.reply("⚠️ Gemini AI প্লাগইনটি Admin থেকে বন্ধ করা আছে!")
            return
        gem_keys = _parse_keys(p_cfg.get("gemini_keys", ""))
        if not gem_keys:
            await message.reply("⚠️ আগে <code>/admin</code> -> <b>🧩 প্লাগইনস</b> থেকে Gemini API Key সেভ করুন!", parse_mode="HTML")
            return
        pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()
        cfg = await ctx.get_settings()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        txt, err, mdl = await _call_gemini_api(
            gem_keys,
            pref_mdl,
            f"You are '{bot_name}', a warm playful Bangladeshi girl. Start with @রাকিব and reply casually in spoken Bangladeshi Bengali in 1 short sentence.",
            [{"role": "user", "content": "[রাকিব]: হাই, কেমন আছো? একটা মজার কথা বলো!"}],
            max_tokens=300,
            temperature=0.85
        )
        stats_line = (
            f"\n\n📊 <b>চ্যাট হিস্ট্রি:</b> Gemini: <b>{_AI_STATS['gemini_ok']}</b> | Groq ব্যাকআপ: <b>{_AI_STATS['groq_ok']}</b>\n"
            f"• সর্বশেষ উত্তর: <code>{html.escape(_AI_STATS['last_provider'])}</code>"
        )
        if txt:
            await message.reply(
                f"✅ <b>Google Gemini AI সুপার ফাস্ট!</b>\n\n"
                f"• মডেল: <code>{html.escape(mdl)}</code> ({_AI_STATS['last_ms']} ms)\n"
                f"• উত্তর: {html.escape(txt)}{stats_line}",
                parse_mode="HTML"
            )
        else:
            groq_note = "\n\n🟢 <i>চিন্তা নেই: অটো Groq ব্যাকআপ চালু আছে, তাই চ্যাট বক্স চলতেই থাকবে!</i>" if p_cfg.get("fallback_to_groq", True) else ""
            await message.reply(f"⚠️ <b>Gemini Status:</b>\n<code>{html.escape(err[:350])}</code>{stats_line}{groq_note}", parse_mode="HTML")
