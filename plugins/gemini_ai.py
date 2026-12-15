import re
import html
import json
import time
import asyncio
from collections import defaultdict, deque
import httpx
from aiogram import types, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest

PLUGIN_META = {
    "id": "gemini_ai",
    "name": "✨ Google Gemini AI (Smart Live + Inbox)",
    "version": "2.0",
    "description": "অটো-টোন স্মার্ট Gemini Streaming + বটের ইনবক্সে লাইভ পার্সোনাল চ্যাট ও অটো Groq ব্যাকআপ।",
    "default_enabled": True,
    "ui_slot": "",
    "config_schema": [
        {"key": "gemini_keys", "label": "Gemini API Keys (AQ... বা AIza..., প্রতি লাইনে একটি)", "type": "textarea", "default": ""},
        {"key": "preferred_model", "label": "মডেল নাম (যেমন: gemini-2.5-flash)", "type": "text", "default": "gemini-2.5-flash"},
        {"key": "fallback_to_groq", "label": "Gemini ব্যর্থ হলে অটো Groq ব্যাকআপ চলবে?", "type": "boolean", "default": True},
        {"key": "inbox_enabled", "label": "বটের ইনবক্সে (Private DM) AI চ্যাট চালু?", "type": "boolean", "default": True},
        {"key": "inbox_daily_limit", "label": "ইনবক্স ডেইলি মেসেজ লিমিট (প্রতি ইউজার, 0 = আনলিমিটেড)", "type": "text", "default": "40"},
        {"key": "inbox_cooldown_sec", "label": "ইনবক্স কুলডাউন (সেকেন্ড)", "type": "text", "default": "2"},
        {"key": "extra_system_rules", "label": "অ্যাডমিন এক্সট্রা সিস্টেম প্রম্পট (ঐচ্ছিক)", "type": "textarea", "default": ""}
    ]
}

_KEY_IDX = {"i": 0}
_MODELS_CACHE = {"models": [], "expires": 0.0}
_DEAD_MODELS = set()
_AI_STATS = {"gemini_ok": 0, "groq_ok": 0, "last_provider": "-", "last_ms": 0}

# বটের ইনবক্সের জন্য পার-ইউজার মেমোরি, কুলডাউন ও ডেইলি লিমিট ট্র্যাকার
_INBOX_HISTORIES = defaultdict(lambda: deque(maxlen=16))
_INBOX_LAST_TS = {}
_INBOX_DAILY_COUNT = {}  # key: (user_id, YYYY-MM-DD) -> int


def _parse_keys(raw: str) -> list:
    return [line.strip().strip('"').strip("'") for line in str(raw or "").splitlines() if line.strip()]


def _safe_int(val, default: int) -> int:
    try:
        return int(str(val).strip())
    except Exception:
        return default


def _clean_err_text(raw_text: str) -> str:
    txt = re.sub(r"<style[\s\S]*?</style>", " ", raw_text or "", flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:180]


def _format_telegram_html(text: str) -> str:
    """AI আউটপুট থেকে নিরাপদ Telegram HTML তৈরি করে (লিঙ্ক ও বোল্ড সাপোর্টসহ)।"""
    safe = html.escape(text or "")
    # Markdown লিংক [Title](https://...) -> <a href="...">Title</a>
    safe = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>',
        safe
    )
    # **bold** -> <b>bold</b>
    safe = re.sub(r"\*\*([^\*\n]+)\*\*", r"<b>\1</b>", safe)
    return safe[:4000]


def _build_adaptive_system_prompt(base_prompt: str, bot_name: str, extra_rules: str = "", db_context: str = "") -> str:
    auto_tone_rules = (
        f"\n\n[SMART ADAPTIVE PERSONA RULES]\n"
        f"- তোমার নাম '{bot_name}'. তুমি সবসময় স্বাভাবিক বাংলাদেশি বাংলায় কথা বলবে (প্রয়োজনে হালকা বাংলিশ/ইংরেজি)।\n"
        f"- ইউজার যেভাবে ও যে সুরে কথা বলবে, অটোমেটিক সেই মুড ধরে উত্তর দেবে:\n"
        f"  1) ইউজার রোমান্টিক, মিষ্টি বা ফ্লার্টি কথা বললে তুমিও আন্তরিক, মিষ্টি ও রোমান্টিক সুরে উত্তর দেবে।\n"
        f"  2) ইউজার মজা বা দুষ্টুমি করলে তুমিও প্রাণবন্ত ও ফানি উত্তর দেবে।\n"
        f"  3) ইউজার মুভি বা ওয়েব সিরিজ চাইলে বা কাজের কথা বললে একদম হেল্পফুল ও স্মার্টভাবে উত্তর দেবে।\n"
        f"- কখনোই বলবে না 'কোন মুডে কথা বলবো' বা কোনো মেনু দেখাবে না।\n"
        f"- লিংক দেওয়ার ক্ষেত্রে কঠোর নিয়ম: নিচে দেওয়া ডাটাবেজ কনটেক্সটে যে আসল লিংক থাকবে, শুধু সেগুলোই দেবে। কখনোই নিজে থেকে বানানো বা ভুয়া লিংক দেবে না।\n"
        f"- উত্তর অযথা লম্বা না করে প্রাণবন্ত, স্পষ্ট ও পড়তে সুন্দর রাখবে।"
    )
    parts = [p.strip() for p in (base_prompt, auto_tone_rules, extra_rules) if p and p.strip()]
    if db_context and db_context.strip():
        parts.append(f"\n[LIVE MOVIE / WEB SERIES DATABASE CONTEXT]\n{db_context.strip()}")
    return "\n".join(parts)


def _extract_media_context_from_main(main_ns: dict, query: str) -> str:
    """
    আপনার মেইন বট ফাইলের (main_ns) মুভি/সিরিজ ডাটাবেজ খোঁজার স্মার্ট হুক।
    যদি মেইন ফাইলে পরিচিত কোনো সার্চ ফাংশন থাকে, অটোমেটিক সেটি ব্যবহার করবে।
    """
    if not isinstance(main_ns, dict) or not query:
        return ""

    # কমন ফাংশন নাম চেক (আপনার মেইন ফাইলের ফাংশন নাম অনুযায়ী এখানে যোগ করতে পারেন)
    candidate_fn_names = (
        "search_media_for_ai",
        "search_movies_for_ai",
        "search_media",
        "search_movies",
        "find_media",
        "query_media_db",
    )
    for fn_name in candidate_fn_names:
        fn = main_ns.get(fn_name)
        if callable(fn):
            try:
                res = fn(query)
                if asyncio.iscoroutine(res):
                    # sync helper-এ async না চালিয়ে নিচে async wrapper ব্যবহার করা হবে
                    continue
                if res:
                    return str(res)[:3500]
            except Exception:
                pass
    return ""


async def _find_media_context_async(main_ns: dict, query: str) -> str:
    """মেইন বটের sync বা async যেকোনো মুভি/সিরিজ সার্চ ফাংশন সাপোর্ট করে।"""
    if not isinstance(main_ns, dict) or not query:
        return ""

    candidate_fn_names = (
        "search_media_for_ai",
        "search_movies_for_ai",
        "search_media",
        "search_movies",
        "find_media",
        "query_media_db",
    )
    for fn_name in candidate_fn_names:
        fn = main_ns.get(fn_name)
        if callable(fn):
            try:
                res = fn(query)
                if asyncio.iscoroutine(res):
                    res = await res
                if isinstance(res, (list, dict)):
                    return json.dumps(res, ensure_ascii=False)[:3500]
                if res:
                    return str(res)[:3500]
            except Exception:
                pass
    return ""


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


def _make_payload(mdl: str, sys_prompt: str, contents: list, max_tokens: int, temperature: float, use_thinking: bool = True) -> dict:
    gen_cfg = {
        "temperature": float(temperature),
        "maxOutputTokens": max(int(max_tokens), 1200)
    }
    if use_thinking:
        low_m = mdl.lower()
        if "2.5" in low_m:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif "3" in low_m:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}

    return {
        "system_instruction": {"parts": [{"text": sys_prompt}]},
        "contents": contents,
        "generationConfig": gen_cfg
    }


async def _call_gemini_api(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int, temperature: float):
    contents = _build_gemini_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _KEY_IDX["i"] % n_keys
    errors = []

    async with httpx.AsyncClient(timeout=20.0) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            req_headers = {"Content-Type": "application/json", "X-goog-api-key": key}
            models = await _get_live_gemini_models(client, key, preferred_model)

            for mdl in models:
                t0 = time.time()
                payload = _make_payload(mdl, sys_prompt, contents, max_tokens, temperature, use_thinking=True)
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                try:
                    resp = await client.post(url, headers=req_headers, json=payload)
                    if resp.status_code == 400 and "thinking" in resp.text.lower():
                        payload = _make_payload(mdl, sys_prompt, contents, max_tokens, temperature, use_thinking=False)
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


async def _stream_gemini_api(keys: list, preferred_model: str, sys_prompt: str, history_msgs: list, max_tokens: int, temperature: float):
    """SSE লাইভ স্ট্রিমিং জেনারেটর: ধীরে ধীরে পূর্ণ টেক্সট (accumulated, done, model, error) ইয়েল্ড করে।"""
    contents = _build_gemini_contents(history_msgs)
    n_keys = len(keys)
    start_idx = _KEY_IDX["i"] % n_keys
    errors = []

    async with httpx.AsyncClient(timeout=30.0) as client:
        for offset in range(n_keys):
            idx = (start_idx + offset) % n_keys
            key = keys[idx]
            req_headers = {"Content-Type": "application/json", "X-goog-api-key": key}
            models = await _get_live_gemini_models(client, key, preferred_model)

            for mdl in models:
                t0 = time.time()
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:streamGenerateContent?alt=sse"
                use_thinking = True

                for attempt in range(2):
                    payload = _make_payload(mdl, sys_prompt, contents, max_tokens, temperature, use_thinking=use_thinking)
                    try:
                        async with client.stream("POST", url, headers=req_headers, json=payload) as resp:
                            if resp.status_code == 400 and attempt == 0:
                                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                                if "thinking" in err_body.lower():
                                    use_thinking = False
                                    continue
                                errors.append(f"{mdl}(400): {_clean_err_text(err_body)[:75]}")
                                break

                            if resp.status_code != 200:
                                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                                if resp.status_code == 404:
                                    _DEAD_MODELS.add(mdl)
                                errors.append(f"{mdl}({resp.status_code}): {_clean_err_text(err_body)[:75]}")
                                if resp.status_code in (401, 403):
                                    # এই key বাদ দিয়ে পরের key-তে যাও
                                    use_thinking = False
                                break

                            acc = []
                            async for line in resp.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                raw_json = line[5:].strip()
                                if not raw_json or raw_json == "[DONE]":
                                    continue
                                try:
                                    chunk = json.loads(raw_json)
                                except Exception:
                                    continue
                                cands = chunk.get("candidates") or []
                                if not cands:
                                    continue
                                parts = ((cands[0].get("content") or {}).get("parts")) or []
                                delta = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                                if delta:
                                    acc.append(delta)
                                    full_now = re.sub(r"<think>[\s\S]*?</think>", "", "".join(acc)).strip()
                                    if full_now:
                                        yield full_now, False, mdl, ""

                            final_txt = re.sub(r"<think>[\s\S]*?</think>", "", "".join(acc)).strip()
                            if final_txt:
                                _KEY_IDX["i"] = (idx + 1) % n_keys
                                _AI_STATS["last_ms"] = int((time.time() - t0) * 1000)
                                _AI_STATS["gemini_ok"] += 1
                                _AI_STATS["last_provider"] = f"Gemini Live ({mdl})"
                                yield final_txt, True, mdl, ""
                                return
                            errors.append(f"{mdl}: Empty stream")
                            break
                    except Exception as ex:
                        errors.append(f"{mdl}: {ex}")
                        break

    yield "", True, "", " | ".join(errors[-2:])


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

    async def smart_call_ai(keys: list, sys_prompt: str, history_msgs: list, max_tokens: int = 450, temperature: float = 0.85):
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        gem_keys = _parse_keys(p_cfg.get("gemini_keys", "")) if enabled else []
        real_groq_keys = [k for k in (keys or []) if k and k != "__gemini_fallback__"]

        cfg = await ctx.get_settings()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        extra_rules = str(p_cfg.get("extra_system_rules") or "").strip() if enabled else ""
        smart_prompt = _build_adaptive_system_prompt(sys_prompt, bot_name, extra_rules=extra_rules)

        if gem_keys:
            pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()
            txt, err, mdl = await _call_gemini_api(gem_keys, pref_mdl, smart_prompt, history_msgs, max_tokens, temperature)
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
            groq_tokens = max(int(max_tokens), 750) if int(max_tokens) >= 200 else int(max_tokens)
            txt, err, mdl = await orig_call_groq(real_groq_keys, smart_prompt, history_msgs, max_tokens=groq_tokens, temperature=temperature)
            if txt:
                _AI_STATS["groq_ok"] += 1
                _AI_STATS["last_provider"] = f"Groq ({mdl})"
            return txt, err, mdl
        return "", "কোনো কার্যকর Gemini বা Groq API Key পাওয়া যায়নি!", ""

    if callable(orig_get_cached_settings):
        main_ns["get_cached_settings"] = smart_get_cached_settings
    if callable(orig_call_groq):
        main_ns["call_groq_chat"] = smart_call_ai
    # মেইন অ্যাপের WebApp স্ট্রিমিং রুট চাইলে সরাসরি ব্যবহার করতে পারবে
    main_ns["stream_gemini_chat"] = _stream_gemini_api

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

    @ctx.bot_router.message(F.chat.type == "private", F.text, ~F.text.startswith("/"))
    async def inbox_smart_chat(message: types.Message):
        """বটের ইনবক্সে (Private DM) ইউজারের জন্য সিম্পল, অটো-টোন লাইভ চ্যাট।"""
        enabled, p_cfg = await ctx.get_plugin_config("gemini_ai")
        if not enabled or not p_cfg.get("inbox_enabled", True):
            return

        user_id = message.from_user.id
        is_admin = user_id in ctx.ADMIN_IDS
        user_text = (message.text or "").strip()
        if not user_text:
            return

        # কুলডাউন ও ডেইলি লিমিট (শুধু সাধারণ ইউজারের জন্য)
        now = time.time()
        if not is_admin:
            cooldown = max(0, _safe_int(p_cfg.get("inbox_cooldown_sec", 2), 2))
            last_t = _INBOX_LAST_TS.get(user_id, 0.0)
            if cooldown and (now - last_t) < cooldown:
                return
            _INBOX_LAST_TS[user_id] = now

            daily_limit = _safe_int(p_cfg.get("inbox_daily_limit", 40), 40)
            if daily_limit > 0:
                today_key = (user_id, time.strftime("%Y-%m-%d"))
                used = _INBOX_DAILY_COUNT.get(today_key, 0)
                if used >= daily_limit:
                    await message.reply("আজকের মতো তোমার ফ্রি মেসেজ লিমিট শেষ হয়ে গেছে সোনা! আবার আগামীকাল কথা হবে ❤️")
                    return
                _INBOX_DAILY_COUNT[today_key] = used + 1

        try:
            await message.bot.send_chat_action(message.chat.id, "typing")
        except Exception:
            pass

        cfg = await ctx.get_settings()
        bot_name = (cfg.get("ai_bot_name") or "তানহা").strip()
        base_prompt = (cfg.get("ai_system_prompt") or f"You are {bot_name}.").strip()
        extra_rules = str(p_cfg.get("extra_system_rules") or "").strip()

        # মেইন বটের মুভি/সিরিজ ডাটাবেজ থেকে প্রাসঙ্গিক তথ্য খোঁজা
        db_ctx = await _find_media_context_async(main_ns, user_text)
        sys_prompt = _build_adaptive_system_prompt(base_prompt, bot_name, extra_rules=extra_rules, db_context=db_ctx)

        user_name = (message.from_user.first_name or "বন্ধু").strip()
        hist = _INBOX_HISTORIES[user_id]
        hist.append({"role": "user", "content": f"[{user_name}]: {user_text}"})
        history_list = list(hist)

        gem_keys = _parse_keys(p_cfg.get("gemini_keys", ""))
        pref_mdl = str(p_cfg.get("preferred_model") or "gemini-2.5-flash").strip()

        sent_msg = None
        last_edit_ts = 0.0
        last_rendered = ""
        final_reply = ""

        # ১) আগে Gemini Live SSE Streaming দিয়ে ইনবক্সে লাইভ লেখা দেখানোর চেষ্টা
        if gem_keys:
            async for partial, is_done, mdl, err in _stream_gemini_api(
                gem_keys, pref_mdl, sys_prompt, history_list, max_tokens=700, temperature=0.88
            ):
                if partial:
                    final_reply = partial
                    now_ts = time.time()
                    formatted = _format_telegram_html(partial)
                    if sent_msg is None and (len(partial) >= 20 or is_done):
                        try:
                            sent_msg = await message.reply(formatted, parse_mode="HTML", disable_web_page_preview=True)
                            last_edit_ts = now_ts
                            last_rendered = formatted
                        except Exception:
                            pass
                    elif sent_msg is not None and formatted != last_rendered and (is_done or (now_ts - last_edit_ts) >= 0.9):
                        try:
                            await sent_msg.edit_text(formatted, parse_mode="HTML", disable_web_page_preview=True)
                            last_edit_ts = now_ts
                            last_rendered = formatted
                        except TelegramBadRequest:
                            pass
                        except Exception:
                            pass

        # ২) Gemini ব্যর্থ হলে অটো Groq ব্যাকআপসহ নরমাল কল
        if not final_reply:
            groq_keys = cfg.get("groq_api_keys") or []
            txt, err, mdl = await smart_call_ai(groq_keys, base_prompt, history_list, max_tokens=700, temperature=0.88)
            final_reply = txt

        if final_reply:
            hist.append({"role": "assistant", "content": final_reply})
            if sent_msg is None:
                await message.reply(_format_telegram_html(final_reply), parse_mode="HTML", disable_web_page_preview=True)
        else:
            # উত্তর না এলে শেষ ইউজার মেসেজ হিস্ট্রি থেকে বাদ দেওয়া যাতে হিস্ট্রি নষ্ট না হয়
            if hist and hist[-1]["role"] == "user":
                hist.pop()
            await message.reply("একটু নেটওয়ার্ক জ্যাম হচ্ছে জান, কয়েক সেকেন্ড পর আবার মেসেজ দাও তো! ✨")
