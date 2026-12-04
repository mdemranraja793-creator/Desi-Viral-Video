import re, html
import httpx
from aiogram import types
from aiogram.filters import Command

PLUGIN_META = {
    "id": "gemini_ai",
    "name": "✨ Google Gemini AI (AI Studio / Vertex)",
    "version": "1.3",
    "description": "AIza (AI Studio) ও AQ (Vertex Express) দুই ধরনের Gemini Key দিয়েই চ্যাট, সার্চ ও ম্যাচিং চালায় (অটো Groq ব্যাকআপসহ)।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {"key": "gemini_keys", "label": "Gemini API Keys (AIza... বা AQ..., প্রতি লাইনে একটি)", "type": "textarea", "default": ""},
        {"key": "preferred_model", "label": "মডেল নাম (যেমন: gemini-2.5-flash)", "type": "text", "default": "gemini-2.5-flash"},
        {"key": "fallback_to_groq", "label": "Gemini ব্যর্থ হলে অটো Groq ব্যাকআপ চলবে?", "type": "boolean", "default": True}
    ]
}

GEMINI_FALLBACK_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-1.5-flash"
]

_KEY_IDX = {"i": 0}

def _parse_keys(raw: str) -> list:
    return [line.strip().strip('"').strip("'") for line in str(raw or "").splitlines() if line.strip()]

def _clean_err_text(raw_text: str) -> str:
    txt = re.sub(r"<style[\s\S]*?</style>", " ", raw_text or "", flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:220]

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

async def _call_gemini_api(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int, temperature: float):
    models = []
    pref = (preferred_model or "").strip()
    if pref:
        models.append(pref)
    for m in GEMINI_FALLBACK_MODELS:
        if m not in models:
            models.append(m)

    contents = _build_gemini_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _KEY_IDX["i"] % n_keys
    last_err = ""

    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
    async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            is_vertex_aq = key.startswith("AQ.")

            base_headers = {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            }

            for mdl in models:
                gen_cfg = {
                    "temperature": float(temperature),
                    "maxOutputTokens": max(int(max_tokens), 120)
                }
                if "2.5" in mdl:
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}

                payload = {
                    "systemInstruction": {"parts": [{"text": sys_prompt}]},
                    "contents": contents,
                    "generationConfig": gen_cfg
                }

                if is_vertex_aq:
                    url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{mdl}:generateContent?key={key}"
                    req_headers = base_headers
                else:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                    req_headers = {**base_headers, "x-goog-api-key": key}

                try:
                    resp = await client.post(url, headers=req_headers, json=payload)
                    if resp.status_code == 400 and "thinkingConfig" in resp.text:
                        gen_cfg.pop("thinkingConfig", None)
                        resp = await client.post(url, headers=req_headers, json=payload)

                    if resp.status_code == 200:
                        data = resp.json()
                        cands = data.get("candidates") or []
                        if cands:
                            parts = ((cands[0].get("content") or {}).get("parts")) or []
                            txt = "".join(p.get("text", "") for p in parts).strip()
                            txt = re.sub(r"<think>[\s\S]*?</think>", "", txt).strip()
                            if txt:
                                _KEY_IDX["i"] = (idx + 1) % n_keys
                                return txt, "", mdl
                        last_err = f"Key #{idx+1} ({mdl}) -> Empty response"
                    else:
                        clean_msg = _clean_err_text(resp.text)
                        last_err = f"Key #{idx+1} ({mdl}) -> HTTP {resp.status_code}: {clean_msg}"
                        if resp.status_code in (401, 403, 429):
                            break
                except Exception as ex:
                    last_err = f"Key #{idx+1} ({mdl}) -> {ex}"
    return "", last_err, ""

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
                if isinstance(ai_state, dict):
                    ai_state["last_error"] = ""
                return txt, "", mdl
            if isinstance(ai_state, dict):
                ai_state["last_error"] = f"Gemini: {err}"
            if not p_cfg.get("fallback_to_groq", True) or not real_groq_keys:
                return "", err, ""

        if real_groq_keys and orig_call_groq:
            return await orig_call_groq(real_groq_keys, sys_prompt, history_msgs, max_tokens=max_tokens, temperature=temperature)
        return "", "কোনো কার্যকর Gemini বা Groq API Key পাওয়া যায়নি!", ""

    if callable(orig_get_cached_settings):
        main_ns["get_cached_settings"] = smart_get_cached_settings
    if callable(orig_call_groq):
        main_ns["call_groq_chat"] = smart_call_ai

    @ctx.bot_router.message(Command("testgemini"))
    async def cmd_test_gemini(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS:
            return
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
            [{"role": "user", "content": "[রাকিব]: হাই, কেমন আছো?"}],
            max_tokens=150,
            temperature=0.85
        )
        if txt:
            await message.reply(
                f"✅ <b>Google Gemini AI কাজ করছে!</b>\n\n"
                f"• মডেল: <code>{html.escape(mdl)}</code>\n"
                f"• উত্তর: {html.escape(txt)}",
                parse_mode="HTML"
            )
        else:
            await message.reply(f"❌ <b>Gemini Error:</b>\n<code>{html.escape(err[:350])}</code>", parse_mode="HTML")
