import io, re, html, asyncio
from urllib.parse import quote_plus
from difflib import SequenceMatcher
from datetime import datetime, timedelta, timezone
import httpx
from bson import ObjectId
from pymongo import UpdateOne

from fastapi import Request, HTTPException
from aiogram import F, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, BufferedInputFile, InputMediaPhoto
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest, TelegramForbiddenError

PLUGIN_META = {
    "id": "smart_db_matcher",
    "name": "🗄️ Smart DB Auto-Matcher",
    "version": "2.3",
    "description": "১০০% স্ট্রিক্ট টাইটেল ম্যাচিং সহ /missing (বাংলা/হিন্দি/সব), /upgrade, ১৬:৯ YouTube-সাইজ মাল্টি-থাম্বনেইল পিকার, অটো-কার্ড ও ডুপ্লিকেট ব্লকার।",
    "default_enabled": True,
    "ui_slot": "profile_tools",
    "config_schema": [
        {"key": "db_channels", "label": "ডাটাবেস চ্যানেল ID (-100..., প্রতি লাইনে একটি)", "type": "textarea", "default": ""},
        {"key": "auto_expire_minutes", "label": "রিকোয়েস্ট অটো-ডিলিট (মিনিট, 0 = বন্ধ)", "type": "number", "default": 0},
        {"key": "ai_match", "label": "Groq AI দিয়ে বাংলা/ভুল বানান ম্যাচ করবে?", "type": "boolean", "default": True},
        {"key": "notify_requester", "label": "আপলোড হলে রিকোয়েস্ট করা ইউজারকে জানাবে?", "type": "boolean", "default": True}
    ]
}

class DbMatcherState(StatesGroup):
    waiting_thumb = State()
    waiting_title = State()
    waiting_admin_reply = State()

WAITING_ADDDB_ADMINS = set()
SCAN_CONTROL = {"stop": False, "task": None}

MIN_MATCH_SCORE = 72.0
LIVE_MATCH_SCORE = 75.0

STOP_WORDS = {
    "movie", "movies", "full", "hd", "fhd", "uhd", "hindi", "hin", "bangla", "bengali", "beng",
    "bangladeshi", "kolkata", "tollywood", "dubbed", "dub", "english", "eng", "tamil", "telugu",
    "dual", "audio", "sub", "esub", "esubs", "hcsub", "bsub", "msub",
    "download", "video", "series", "web", "season", "episode", "please",
    "plz", "pls", "vai", "bhai", "bro", "sir", "upload", "need", "want",
    "hoichoi", "chorki", "bongo", "svf", "addatimes", "bioscope", "toffee",
    "netflix", "nf", "amzn", "amazon", "prime", "dsnp", "hotstar", "zee5", "jiocinema", "sonyliv",
    "hq", "org", "original", "cleaned", "extended", "unrated", "remastered", "prehd", "hdts",
    "মুভি", "ছবি", "ভিডিও", "সিরিজ", "নাটক", "চাই", "দিন", "দেন", "ভাই", "আপলোড", "করুন", "হিন্দি", "বাংলা", "ইংলিশ", "কলকাতা"
}

TITLE_CONNECTOR_WORDS = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "for", "with"}
SEQUEL_CONNECTOR_WORDS = {"part", "chapter", "vol", "volume", "ep", "episode"}
ROMAN_SEQUEL_MAP = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8"}

NOISE_TOKENS_RE = re.compile(
    r"(?i)\b(?:4k|2160p|1440p|1080p|720p|480p|360p|240p|fhd|uhd|hdrip|hdcam|camrip|predvd|prehd|hdts|telesync|dvdscr|"
    r"web[\s\-]*dl|webrip|bluray|brrip|x264|x265|h264|h265|hevc|10bit|8bit|aac|dd5|atmos|esub|esubs|hcsub|bsub|msub|"
    r"hindi|hin|bangla|bengali|beng|bangladeshi|kolkata|tollywood|english|eng|tamil|tam|telugu|tel|malayalam|kannada|korean|"
    r"hoichoi|chorki|bongo|svf|addatimes|bioscope|toffee|nf|amzn|dsnp|zee5|jiocinema|sonyliv|mx|ullu|"
    r"dual[\s\-]*audio|multi[\s\-]*audio|dubbed|uncut|extended|unrated|remastered|original|org|cleaned|"
    r"full[\s\-]*movie|movie|movies|natok|telefilm|mkv|mp4|avi|sample|hq|v2|1cd|"
    r"s\d{1,2}e\d{1,3}|s\d{1,2}|e\d{1,3}|ep\d{1,3}|part\s*\d+|season\s*\d+|episode\s*\d+)\b"
)

GENERIC_FILENAME_RE = re.compile(r"^(?:vid|video|img|mov|file|document)[\s_\-\d]*$", flags=re.I)
CAPTION_PREFIX_RE = re.compile(r"(?i)^(?:movie|film|series|web\s*series|title|name|মুভি|ছবি|নাম|সিরিজ|নাটক)\s*[:\-–—]+\s*")
PROMO_LINE_RE = re.compile(r"(?i)(?:join\s+our|subscribe|telegram|t\.me/|download\s+link|more\s+movies|requested\s+by|upload\s+by)")

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

def _bn_to_en_digits(text: str) -> str:
    return (text or "").translate(_BN_DIGITS)

def _collapse_dotted_acronyms(text: str) -> str:
    return re.sub(
        r"\b(?:[A-Za-z]\.){2,}[A-Za-z]?\b",
        lambda m: m.group(0).replace(".", ""),
        text or ""
    )

def _normalize_text(text: str) -> str:
    s = _bn_to_en_digits(text or "")
    s = _collapse_dotted_acronyms(s.lower())
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[._\-|/\[\](){}:;,+!?~*\"#]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def _extract_keywords(query: str) -> list:
    norm = _normalize_text(query)
    words = [w for w in norm.split() if (w.isdigit() or len(w) >= 2) and w not in STOP_WORDS]
    if not words:
        words = [w for w in norm.split() if len(w) >= 1 and w not in STOP_WORDS]
    if not words:
        words = [w for w in norm.split() if len(w) >= 1]
    out = []
    for w in words:
        if w not in out:
            out.append(w)
    return out[:7]

def _whole_word_regex(word: str) -> str:
    return rf"(?:^|\s){re.escape(word)}(?=\s|$)"

def _pick_caption_title_lines(caption: str) -> list:
    lines = []
    for ln in (caption or "").splitlines():
        s = re.sub(r"@[A-Za-z0-9_]+", " ", ln).strip()
        s = CAPTION_PREFIX_RE.sub("", s).strip()
        s = re.sub(r"^[^\w\u0980-\u09FF]+", "", s).strip()
        if not s or PROMO_LINE_RE.search(s):
            continue
        lines.append(s)
        if len(lines) >= 2:
            break
    return lines

def _extract_clean_movie_title(file_name: str, caption: str, year_hint: str = "") -> tuple:
    raw = (file_name or "").strip()
    base_no_ext = re.sub(r"\.[a-z0-9]{2,4}$", "", raw, flags=re.I).strip()
    if not raw or GENERIC_FILENAME_RE.match(base_no_ext):
        cap_lines = _pick_caption_title_lines(caption)
        raw = cap_lines[0] if cap_lines else ((caption or "").splitlines()[0] if caption else raw)
    s = _bn_to_en_digits(raw)
    s = re.sub(r"\.[a-z0-9]{2,4}$", "", s, flags=re.I)
    s = _collapse_dotted_acronyms(s)
    s = re.sub(r"[._|]+", " ", s)
    s = re.sub(r"@[A-Za-z0-9_]+", " ", s)
    s = CAPTION_PREFIX_RE.sub("", s)
    m_se = re.search(r"(?i)\b(?:s\d{1,2}\s*e\d{1,3}|season\s*\d+|episode\s*\d+|ep\s*\d+)\b", s)
    if m_se and m_se.start() >= 2:
        s = s[:m_se.start()]
    if year_hint:
        m_y = re.search(rf"\b{re.escape(year_hint)}\b", s)
        if m_y and m_y.start() >= 2:
            s = s[:m_y.start()]
    else:
        all_yrs = list(re.finditer(r"\b(19[6-9]\d|20[0-3]\d)\b", s))
        if all_yrs and all_yrs[-1].start() >= 3:
            s = s[:all_yrs[-1].start()]
    s = NOISE_TOKENS_RE.sub(" ", s)
    s = re.sub(r"[\[\](){}\-]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    clean_title = s[:75].strip() or "Untitled Movie"
    key = re.sub(r"[^a-z0-9\u0980-\u09FF\s]", "", clean_title.lower()).strip()
    key = re.sub(r"\s+", " ", key)
    if year_hint and key:
        key = f"{key} {year_hint}"
    return clean_title, (key or clean_title.lower())

def _analyze_title_tokens(raw_title: str, explicit_year: str = "", strip_noise: bool = False) -> tuple:
    base_str = raw_title or ""
    if strip_noise:
        base_str = NOISE_TOKENS_RE.sub(" ", _bn_to_en_digits(base_str))
    norm = _normalize_text(base_str)
    raw_tokens = [ROMAN_SEQUEL_MAP.get(t, t) for t in norm.split() if t]
    yr = str(explicit_year or "").strip()

    year_indices = [i for i, t in enumerate(raw_tokens) if re.fullmatch(r"(19[6-9]\d|20[0-3]\d)", t)]
    if yr and yr in raw_tokens:
        other = [t for t in raw_tokens if t != yr]
        if other:
            raw_tokens = other
    elif not yr and year_indices and len(raw_tokens) > 1:
        last_yi = year_indices[-1]
        if last_yi > 0:
            yr = raw_tokens[last_yi]
            raw_tokens = raw_tokens[:last_yi] + raw_tokens[last_yi + 1:]

    clean_tokens = [t for t in raw_tokens if t not in {"mkv", "mp4", "avi", "hd", "fhd", "4k", "1080p", "720p", "480p"}]
    if strip_noise:
        core = [t for t in clean_tokens if t not in STOP_WORDS]
        if core:
            clean_tokens = core
    if not clean_tokens:
        clean_tokens = raw_tokens

    nums = {t for t in clean_tokens if t.isdigit() and not re.fullmatch(r"(19[6-9]\d|20[0-3]\d)", t)}
    return " ".join(clean_tokens), yr, clean_tokens, nums

def _token_matches(qw: str, c_tokens: list) -> bool:
    if qw in c_tokens:
        return True
    if qw.isdigit() or len(qw) < 5:
        return False
    for cw in c_tokens:
        if cw.isdigit() or len(cw) < 5:
            continue
        if SequenceMatcher(None, qw, cw).ratio() >= 0.88:
            return True
    return False

def _is_ordered_subseq(sub_tokens: list, main_tokens: list) -> bool:
    if not sub_tokens:
        return False
    idx = 0
    for mt in main_tokens:
        if idx < len(sub_tokens) and (sub_tokens[idx] == mt or _token_matches(sub_tokens[idx], [mt])):
            idx += 1
    return idx == len(sub_tokens)

def _score_title_match(query_title: str, query_year: str, cand_title: str, cand_year: str = "", strip_noise: bool = False) -> float:
    q_norm, q_yr, q_tokens, q_nums = _analyze_title_tokens(query_title, query_year, strip_noise=strip_noise)
    c_norm, c_yr, c_tokens, c_nums = _analyze_title_tokens(cand_title, cand_year, strip_noise=strip_noise)

    if not q_tokens or not c_tokens:
        return 0.0

    if q_yr and c_yr:
        diff_yr = abs(int(q_yr) - int(c_yr))
        if diff_yr > 1:
            return 0.0

    if q_nums and not q_nums.issubset(c_nums):
        return 0.0

    q_sig = [w for w in q_tokens if w not in TITLE_CONNECTOR_WORDS] or list(q_tokens)
    c_sig = [w for w in c_tokens if w not in TITLE_CONNECTOR_WORDS] or list(c_tokens)

    for qw in q_sig:
        if not _token_matches(qw, c_tokens):
            return 0.0

    if q_norm == c_norm:
        score = 100.0
    elif q_sig == c_sig:
        score = 97.0
    else:
        seq_ratio = SequenceMatcher(None, q_norm, c_norm).ratio()
        sig_cov = len(q_sig) / max(1, len(c_sig))
        ordered = _is_ordered_subseq(q_sig, c_sig)
        starts_phrase = c_norm.startswith(q_norm + " ")

        score = (seq_ratio * 45.0) + (sig_cov * 45.0) + (10.0 if ordered else 0.0)

        if starts_phrase and (len(q_sig) >= 2 or q_nums):
            score = max(score, 86.0)

        if q_nums and q_nums == c_nums and ordered:
            c_no_conn = [w for w in c_sig if w not in SEQUEL_CONNECTOR_WORDS]
            if c_no_conn == q_sig:
                score = max(score, 90.0)
            else:
                score += 12.0

        extra_seq_nums = {n for n in (c_nums - q_nums) if n in {"2", "3", "4", "5", "6", "7", "8", "9"}}
        if extra_seq_nums:
            score -= 35.0

    if q_yr and c_yr:
        if q_yr == c_yr:
            score = min(100.0, score + 3.0)
        elif abs(int(q_yr) - int(c_yr)) == 1:
            score -= 12.0

    return round(max(0.0, min(100.0, score)), 2)

def _score_doc_match(query_title: str, query_year: str, doc: dict) -> float:
    doc_yr = str(doc.get("year") or "") if doc.get("year") else ""
    best = 0.0

    if doc.get("clean_title"):
        best = max(best, _score_title_match(query_title, query_year, doc["clean_title"], doc_yr))

    fn = (doc.get("file_name") or "").strip()
    fn_base = re.sub(r"\.[a-z0-9]{2,4}$", "", fn, flags=re.I).strip()
    if fn and not GENERIC_FILENAME_RE.match(fn_base):
        ct_fn, _ = _extract_clean_movie_title(fn, "", "")
        best = max(best, _score_title_match(query_title, query_year, ct_fn, doc_yr))

    cap = doc.get("caption") or ""
    for cap_ln in _pick_caption_title_lines(cap):
        ct_cap, _ = _extract_clean_movie_title("", cap_ln, "")
        best = max(best, _score_title_match(query_title, query_year, ct_cap, doc_yr))

    if best == 0.0 and doc.get("display_name"):
        ct_dn, _ = _extract_clean_movie_title(doc["display_name"], "", "")
        best = max(best, _score_title_match(query_title, query_year, ct_dn, doc_yr))

    return best

def _smart_parse_series_info(file_name: str, caption: str, detect_se_fn) -> dict:
    raw = _bn_to_en_digits(f"{file_name or ''} {caption or ''}".strip())
    cleaned = re.sub(
        r"(?i)\b(?:2160p|1440p|1080p|720p|480p|360p|240p|x264|x265|h264|h265|10bit|8bit|dd5|19[6-9]\d|20[0-3]\d)\b",
        " ",
        raw
    )

    season_num = 0
    m_s = re.search(
        r"(?i)(?:^|[\s._\-\[\(\|])s(?:eason)?[\s._\-]*0*(\d{1,2})(?=[\s._\-\]\)\|]|e\d|ep\d|complete|full|pack|all|$)",
        cleaned
    )
    if m_s:
        season_num = int(m_s.group(1))

    ep_start, ep_end = 0, 0
    m_rng = re.search(
        r"(?i)(?:e|ep|episodes?|part)[\s._\-]*0*(\d{1,3})[\s._]*(?:-|to|–|—|&)[\s._]*(?:e|ep|episodes?|part)?[\s._\-]*0*(\d{1,3})\b",
        cleaned
    )
    if not m_rng and season_num > 0:
        m_rng = re.search(
            r"(?i)\bs(?:eason)?[\s._\-]*0*\d{1,2}[\s._\-\[\(]+0*(\d{1,3})\s*(?:-|to|–|—)\s*0*(\d{1,3})\b",
            cleaned
        )
    if m_rng:
        a, b = int(m_rng.group(1)), int(m_rng.group(2))
        if 1 <= a < b <= 250 and (b - a) <= 120:
            ep_start, ep_end = a, b

    is_complete = bool(re.search(
        r"(?i)\b(?:complete[\s._\-]*season|season[\s._\-]*\d{1,2}[\s._\-]*(?:complete|full|pack|all|zip|combined)|"
        r"s\d{1,2}[\s._\-]*(?:complete|full|pack|all|zip|combined)|full[\s._\-]*season|all[\s._\-]*episodes?|"
        r"season[\s._\-]*complete|complete[\s._\-]*pack)\b",
        cleaned
    ))
    if not is_complete and season_num > 0 and ep_end == 0:
        if re.search(r"(?i)\bcomplete\b", cleaned) and not re.search(r"(?i)\b(?:e|ep|episode)[\s._\-]*0*\d{1,3}\b", cleaned):
            is_complete = True

    s_det, e_det, comp_det = detect_se_fn(file_name or "", caption or "")
    if season_num <= 0 and s_det > 0:
        season_num = s_det

    if is_complete:
        ep_start, ep_end = 0, 0
    elif ep_end == 0:
        if e_det > 0:
            ep_start = e_det
        else:
            m_ep = re.search(
                r"(?i)(?:^|[\s._\-\[\(\|]|s\d{1,2}[\s._\-]*)(?:e|ep|episode)[\s._\-]*0*(\d{1,3})(?=[\s._\-\]\)\|]|$)",
                cleaned
            )
            if m_ep:
                val = int(m_ep.group(1))
                if 1 <= val <= 350:
                    ep_start = val
            elif comp_det:
                is_complete = True

    if season_num <= 0:
        season_num = 1

    is_pack = is_complete or (ep_end > ep_start)
    if is_complete:
        title = f"📦 Season {season_num:02d} Complete"
        short_tag = f"S{season_num:02d} Complete"
    elif ep_end > ep_start:
        title = f"📦 Ep {ep_start:02d}-{ep_end:02d}"
        short_tag = f"S{season_num:02d} Ep{ep_start:02d}-{ep_end:02d}"
    elif ep_start > 0:
        title = f"Episode {ep_start:02d}"
        short_tag = f"S{season_num:02d}E{ep_start:02d}"
    else:
        title = f"Season {season_num:02d} File"
        short_tag = f"S{season_num:02d}"

    return {
        "season": season_num,
        "ep_start": ep_start,
        "ep_end": ep_end,
        "is_complete": is_complete,
        "is_pack": is_pack,
        "title": title,
        "short_tag": short_tag
    }

def _is_series_file(file_name: str, caption: str, detect_se_fn) -> bool:
    s_num, e_num, is_comp = detect_se_fn(file_name, caption)
    if s_num > 0 or e_num > 0 or is_comp:
        return True
    txt = f"{file_name or ''} {caption or ''}"
    return bool(re.search(r"(?i)\b(?:web[\s\-]*series|season|episode|ep\s*\d+|s\d{1,2}e\d{1,3})\b", txt))

def _detect_language(file_name: str, caption: str) -> tuple:
    raw = f"{file_name or ''} {caption or ''}"
    norm = f" {_normalize_text(raw)} "

    has_hin = bool(re.search(r"(?i)(?:hindi|হিন্দি)", raw) or re.search(r"\bhin\b", norm))
    has_ban = bool(
        re.search(r"(?i)(?:bangla|bengali|bangladeshi|kolkata|tollywood|hoichoi|chorki|bongo|addatimes|svf|বাংলা|কলকাতা|হইচই|চরকি)", raw)
        or re.search(r"\b(?:ban|ben|beng|bd|natok|telefilm)\b", norm)
    )
    has_eng = bool(re.search(r"(?i)(?:english|hollywood)", raw) or re.search(r"\beng\b", norm))
    has_tam = bool(re.search(r"\b(?:tamil|tam)\b", norm))
    has_tel = bool(re.search(r"\b(?:telugu|tel)\b", norm))
    has_mal = bool(re.search(r"\b(?:malayalam|mal)\b", norm))
    has_kan = bool(re.search(r"\b(?:kannada|kan)\b", norm))
    has_kor = bool(re.search(r"\b(?:korean|kor)\b", norm))
    has_jap = bool(re.search(r"\b(?:japanese|jap)\b", norm))
    has_chi = bool(re.search(r"\b(?:chinese|mandarin)\b", norm))
    has_pun = bool(re.search(r"\bpunjabi\b", norm))
    has_dual = bool(re.search(r"\b(?:dual\s*audio|multi\s*audio|dual)\b", norm))
    has_sub = bool(re.search(r"\b(?:esub|esubs|eng\s*sub|subtitle|subtitles|hcsub|bsub|msub|sub)\b", norm))

    lang_count = sum([has_hin, has_ban, has_eng, has_tam, has_tel, has_mal, has_kan, has_kor, has_jap, has_chi, has_pun])

    if has_dual or lang_count >= 2:
        if has_hin and has_ban:
            return "🎧 Dual (Hin+Ban)", "Hindi + Bangla"
        if has_hin and has_eng:
            return "🎧 Dual (Hin+Eng)", "Dual Audio"
        if has_hin:
            return "🎧 Multi (Hindi+)", "Hindi + Dual"
        if has_ban:
            return "🎧 Multi (Bangla+)", "Bangla + Dual"
        return "🎧 Dual Audio", "Dual Audio"

    badge, tag = "", ""
    if has_ban:
        badge, tag = "🇧🇩 Bangla", "Bangla"
    elif has_hin:
        badge, tag = "🇮🇳 Hindi", "Hindi"
    elif has_eng:
        badge, tag = "🇺🇸 English", "English"
    elif has_tam:
        badge, tag = "Tamil", "Tamil"
    elif has_tel:
        badge, tag = "Telugu", "Telugu"
    elif has_mal:
        badge, tag = "Malayalam", "Malayalam"
    elif has_kan:
        badge, tag = "Kannada", "Kannada"
    elif has_kor:
        badge, tag = "🇰🇷 Korean", "Korean"
    elif has_jap:
        badge, tag = "🇯🇵 Japanese", "Japanese"
    elif has_chi:
        badge, tag = "🇨🇳 Chinese", "Chinese"
    elif has_pun:
        badge, tag = "Punjabi", "Punjabi"

    if badge and has_sub:
        return f"{badge} +Sub", tag
    if badge:
        return badge, tag
    if has_sub:
        return "📝 ESub", "ESub"
    return "❓ অজানা", ""

def _detect_requested_language(query: str) -> str:
    q = f" {_normalize_text(query)} "
    if re.search(r"(?i)(?:hindi|হিন্দি)", query) or re.search(r"\bhin\b", q):
        return "Hindi"
    if re.search(r"(?i)(?:bangla|bengali|বাংলা)", query) or re.search(r"\b(?:ban|ben|beng)\b", q):
        return "Bangla"
    if re.search(r"(?i)(?:english|ইংলিশ)", query) or re.search(r"\beng\b", q):
        return "English"
    if re.search(r"\bdual\b", q):
        return "Dual"
    if re.search(r"\btamil\b", q):
        return "Tamil"
    if re.search(r"\btelugu\b", q):
        return "Telugu"
    if re.search(r"\bkorean\b", q):
        return "Korean"
    return ""

def _parse_missing_filter(arg_text: str) -> tuple:
    raw = _bn_to_en_digits((arg_text or "").strip())
    yr = ""
    yr_matches = list(re.finditer(r"\b(19[6-9]\d|20[0-3]\d)\b", raw))
    if yr_matches:
        tokens_all = raw.split()
        if len(tokens_all) == 1:
            yr = yr_matches[0].group(1)
        elif yr_matches[-1].start() >= 2:
            yr = yr_matches[-1].group(1)

    rem = raw
    if yr:
        rem = re.sub(rf"\b{re.escape(yr)}\b", " ", rem)
    rem_raw = re.sub(r"\s+", " ", rem).strip()

    s_low = f" {rem_raw.lower()} "
    flt = "all"
    if re.search(r"\b(?:bangla|bengali|beng)\b|বাংলা", s_low):
        flt = "bangla"
    elif re.search(r"\b(?:hindi|hin)\b|হিন্দি", s_low):
        flt = "hindi"
    elif re.search(r"\b(?:english|eng)\b|ইংলিশ", s_low):
        flt = "english"
    elif re.search(r"\bdual(?:\s*audio)?\b", s_low):
        flt = "dual"
    elif re.search(r"\b(?:web[\s\-]*series|series)\b|সিরিজ", s_low):
        flt = "series"

    rem_no_flt = re.sub(
        r"(?i)\b(?:hindi|hin|bangla|bengali|beng|english|eng|dual(?:\s*audio)?|web[\s\-]*series|series|movie|movies)\b|হিন্দি|বাংলা|ইংলিশ|সিরিজ",
        " ",
        rem_raw
    )
    rem_no_flt = re.sub(r"\s+", " ", rem_no_flt).strip()
    movie_name = rem_no_flt if len(rem_no_flt) >= 2 else ""
    return yr, flt, movie_name, rem_raw

def _matches_filter_code(file_name: str, caption: str, flt: str, detect_se_fn) -> bool:
    if not flt or flt == "all":
        return True
    if flt == "series":
        return _is_series_file(file_name, caption, detect_se_fn)
    lb, lt = _detect_language(file_name, caption)
    low_all = f"{lb} {lt}".lower()
    if flt == "bangla":
        return ("bangla" in low_all) or ("বাংলা" in low_all)
    if flt == "hindi":
        return "hindi" in low_all
    if flt == "english":
        return ("english" in low_all) or ("eng" in low_all)
    if flt == "dual":
        return ("dual" in low_all) or ("multi" in low_all)
    return True

def _get_configured_channel_ids(p_cfg: dict) -> list:
    raw = str(p_cfg.get("db_channels") or "")
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if s and s.lstrip("-").isdigit():
            out.append(int(s))
    return out

def _extract_forward_channel(message: types.Message):
    origin = getattr(message, "forward_origin", None)
    if origin and getattr(origin, "type", "") == "channel":
        chat = getattr(origin, "chat", None)
        if chat:
            return chat.id, (getattr(chat, "title", "") or str(chat.id)), origin.message_id

    f_chat = getattr(message, "forward_from_chat", None)
    f_mid = getattr(message, "forward_from_message_id", None)
    if f_chat and f_mid:
        return f_chat.id, (getattr(f_chat, "title", "") or str(f_chat.id)), f_mid

    txt = (message.text or message.caption or "").strip()
    m = re.search(r"t\.me/c/(\d+)/(\d+)", txt)
    if m:
        ch_id = int(f"-100{m.group(1)}")
        return ch_id, str(ch_id), int(m.group(2))
    return None, "", 0

def _build_video_doc(channel_id: int, message_id: int, msg: types.Message, detect_quality_fn):
    v = getattr(msg, "video", None)
    if not v:
        return None
    f_name = getattr(v, "file_name", "") or ""
    cap = getattr(msg, "caption", "") or ""
    f_size = round((getattr(v, "file_size", 0) or 0) / (1024 * 1024), 2)
    dur = getattr(v, "duration", 0) or 0
    w = getattr(v, "width", 0) or 0
    h = getattr(v, "height", 0) or 0
    q_lbl, q_rnk = detect_quality_fn(f_name, cap, w, h)
    lang_badge, lang_tag = _detect_language(f_name, cap)
    display_name = (f_name or cap.splitlines()[0] if cap else "") or f"Video #{message_id}"
    search_txt = _normalize_text(f"{f_name} {cap}")
    m_yr = re.search(r"\b(19[6-9]\d|20[0-3]\d)\b", search_txt)
    clean_title, _ = _extract_clean_movie_title(f_name, cap, "")
    return {
        "channel_id": int(channel_id),
        "message_id": int(message_id),
        "file_id": v.file_id,
        "file_name": f_name[:180],
        "caption": cap[:500],
        "display_name": display_name[:120],
        "clean_title": clean_title[:100],
        "search_text": search_txt[:700],
        "year": int(m_yr.group(1)) if m_yr else 0,
        "file_size": f_size,
        "duration": dur,
        "quality": q_lbl,
        "quality_rank": q_rnk,
        "lang_badge": lang_badge,
        "lang_tag": lang_tag,
        "indexed_at": datetime.now(timezone.utc)
    }

def _dedup_raw_docs(docs: list, detect_se_fn) -> list:
    out = []
    seen_fids = set()
    seen_sigs = set()
    for m in docs:
        fid = str(m.get("file_id") or "").strip()
        if fid and fid in seen_fids:
            continue
        fn = m.get("file_name", "")
        cap = m.get("caption", "")
        sz = round(float(m.get("file_size") or 0), 2)
        q_low = str(m.get("quality") or "").strip().lower()
        lang_low = str(m.get("lang_tag") or "").strip().lower()
        is_ser = _is_series_file(fn, cap, detect_se_fn)
        if is_ser:
            si = _smart_parse_series_info(fn, cap, detect_se_fn)
            tag_sig = si["short_tag"]
        else:
            tag_sig = str(m.get("clean_title") or "").strip().lower()
        sig = (sz, tag_sig, q_low, lang_low) if sz > 0 else None
        if sig and sig in seen_sigs:
            continue
        if fid:
            seen_fids.add(fid)
        if sig:
            seen_sigs.add(sig)
        out.append(m)
    return out

def _format_age_bn(dt: datetime) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    mins = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 60))
    if mins < 1:
        return "এইমাত্র"
    if mins < 60:
        return f"{mins} মি. আগে"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs} ঘ. আগে"
    return f"{hrs // 24} দিন আগে"

async def _safe_update_msg(msg: types.Message, text: str, kb=None, long_text_new_msg: bool = False):
    try:
        if msg.photo:
            if long_text_new_msg or len(text) > 950:
                try:
                    await msg.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await msg.answer(text, parse_mode="HTML", reply_markup=kb)
            else:
                await msg.edit_caption(caption=text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        await msg.answer(text, parse_mode="HTML", reply_markup=kb)

async def _lookup_tmdb_poster(title: str, year: str, api_key: str, is_series: bool = False) -> dict:
    if not api_key or not title:
        return {}
    key = api_key.strip()
    headers = {"Accept": "application/json"}
    use_bearer = len(key) > 45 and "." in key
    if use_bearer:
        headers["Authorization"] = f"Bearer {key}"

    clean_q, _ = _extract_clean_movie_title(title, "", year)
    q_words = [w for w in clean_q.split() if w.lower() not in {"bangla", "bengali", "hindi", "kolkata", "hoichoi", "chorki", "full", "movie"}]
    search_q = " ".join(q_words).strip() or clean_q or title.strip()
    has_bangla = bool(re.search(r"[\u0980-\u09FF]", search_q))

    async def _search_ep(client: httpx.AsyncClient, endpoint: str, q_txt: str, yr_val: str, lang_val: str = "") -> list:
        params = {"query": q_txt, "include_adult": "false", "page": 1}
        if lang_val:
            params["language"] = lang_val
        if yr_val:
            params["first_air_date_year" if endpoint == "tv" else "year"] = yr_val
        if not use_bearer:
            params["api_key"] = key
        try:
            r = await client.get(f"https://api.themoviedb.org/3/search/{endpoint}", headers=headers, params=params)
            if r.status_code == 200:
                return (r.json() or {}).get("results") or []
        except Exception:
            pass
        return []

    async def _fetch_multi_backdrops(client: httpx.AsyncClient, ep: str, tmdb_id: int, main_bd_path: str, main_p_path: str) -> list:
        urls = []
        if main_bd_path:
            urls.append(f"https://image.tmdb.org/t/p/w1280{main_bd_path}")
        if tmdb_id:
            params = {"include_image_language": "en,hi,bn,null"}
            if not use_bearer:
                params["api_key"] = key
            try:
                r = await client.get(f"https://api.themoviedb.org/3/{ep}/{tmdb_id}/images", headers=headers, params=params)
                if r.status_code == 200:
                    bds = (r.json() or {}).get("backdrops") or []
                    # Prioritize backdrops with title/language or high rating
                    bds.sort(key=lambda x: (0 if x.get("iso_639_1") in ("en", "hi", "bn") else 1, -float(x.get("vote_average") or 0), -int(x.get("width") or 0)))
                    for bd in bds:
                        fp = bd.get("file_path") or ""
                        if not fp:
                            continue
                        u1280 = f"https://image.tmdb.org/t/p/w1280{fp}"
                        if u1280 not in urls:
                            urls.append(u1280)
                        if len(urls) >= 5:
                            break
            except Exception:
                pass
        if len(urls) < 5 and main_p_path:
            pu = f"https://image.tmdb.org/t/p/w780{main_p_path}"
            if pu not in urls:
                urls.append(pu)
        return urls[:5]

    def _pick_best(results: list):
        best_item, best_rank = None, -1.0
        for item in results:
            p_path = item.get("poster_path") or ""
            b_path = item.get("backdrop_path") or ""
            if not p_path and not b_path:
                continue
            t_name = (item.get("title") or item.get("name") or "").strip()
            orig_name = (item.get("original_title") or item.get("original_name") or "").strip()
            if not t_name:
                continue
            dt = item.get("release_date") or item.get("first_air_date") or ""
            item_yr = dt[:4] if len(dt) >= 4 else ""

            sc_t = _score_title_match(search_q, year, t_name, item_yr, strip_noise=True)
            if orig_name:
                sc_t = max(sc_t, _score_title_match(search_q, year, orig_name, item_yr, strip_noise=True))

            yr_bonus = 0.0
            if year and item_yr:
                diff = abs(int(year) - int(item_yr))
                if diff == 0:
                    yr_bonus = 25.0
                elif diff == 1:
                    yr_bonus = 10.0
                else:
                    yr_bonus = -30.0

            pop_bonus = min(8.0, float(item.get("popularity") or 0) * 0.15)
            lang_bonus = 6.0 if item.get("original_language") in ("bn", "hi", "en") else 0.0
            total = sc_t + yr_bonus + pop_bonus + lang_bonus
            if total > best_rank:
                best_rank = total
                best_item = (item, t_name, item_yr, p_path, b_path)

        if not best_item or best_rank < 35.0:
            return None
        return best_item

    async def _build_res(client: httpx.AsyncClient, ep: str, picked_tuple) -> dict:
        item, t_name, item_yr, p_path, b_path = picked_tuple
        yr_show = item_yr or year
        rating = round(float(item.get("vote_average") or 0), 1)
        backdrops = await _fetch_multi_backdrops(client, ep, item.get("id") or 0, b_path, p_path)
        return {
            "title": f"{t_name} ({yr_show})" if (yr_show and yr_show not in t_name) else t_name,
            "base_title": t_name,
            "poster_url": f"https://image.tmdb.org/t/p/w500{p_path}" if p_path else "",
            "backdrop_url": f"https://image.tmdb.org/t/p/w1280{b_path}" if b_path else "",
            "thumb_choices": backdrops,
            "rating": rating
        }

    endpoints = ["tv", "movie"] if is_series else ["movie", "tv"]
    lang_mode = "bn-BD" if has_bangla else "en-US"

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            for ep in endpoints:
                if year:
                    res_list = await _search_ep(client, ep, search_q, year, lang_mode)
                    picked = _pick_best(res_list)
                    if picked:
                        return await _build_res(client, ep, picked)

                res_list = await _search_ep(client, ep, search_q, "", lang_mode)
                picked = _pick_best(res_list)
                if picked:
                    return await _build_res(client, ep, picked)

                if has_bangla:
                    res_list = await _search_ep(client, ep, search_q, "", "")
                    picked = _pick_best(res_list)
                    if picked:
                        return await _build_res(client, ep, picked)
    except Exception:
        pass
    return {}

def _load_pil_font(size: int):
    from PIL import ImageFont
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    for fp in font_paths:
        try:
            return ImageFont.truetype(fp, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()

def _generate_16x9_youtube_thumb(raw_bytes: bytes, title: str, rating: float = 0.0) -> bytes:
    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    W, H = 1280, 720
    src = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")

    # 1) Blurred dark cinematic 16:9 background
    bg = ImageOps.fit(src.convert("RGB"), (W, H), method=Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=28)).convert("RGBA")
    dark_overlay = Image.new("RGBA", (W, H), (8, 12, 26, 175))
    bg = Image.alpha_composite(bg, dark_overlay)

    # 2) Check if source is already landscape or portrait
    is_portrait = src.height >= src.width
    ascii_title = re.sub(r"[^\x20-\x7E]+", " ", str(title or "")).strip()
    ascii_title = re.sub(r"\s+", " ", ascii_title)

    if is_portrait and len(ascii_title) >= 2:
        # Place crisp framed poster on left + sleek title & badge on right
        p_h = 620
        p_w = max(240, min(460, int(src.width * (p_h / max(1, src.height)))))
        poster = src.resize((p_w, p_h), Image.Resampling.LANCZOS)

        mask = Image.new("L", (p_w, p_h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, p_w, p_h), radius=28, fill=255)
        poster.putalpha(mask)

        px, py = 72, (H - p_h) // 2
        glow = Image.new("RGBA", (p_w + 12, p_h + 12), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle((0, 0, p_w + 11, p_h + 11), radius=32, fill=(34, 211, 238, 120))
        bg.paste(glow, (px - 6, py - 6), glow)
        bg.paste(poster, (px, py), poster)

        draw = ImageDraw.Draw(bg)
        tx = px + p_w + 64
        max_tw = W - tx - 64

        f_badge = _load_pil_font(26)
        f_title = _load_pil_font(56)
        f_sub = _load_pil_font(28)

        # Top badge pill
        badge_txt = f"TMDB {rating}  |  FULL HD" if rating > 0 else "FULL HD  |  STREAM NOW"
        draw.rounded_rectangle((tx, 155, tx + 360, 206), radius=24, fill=(34, 211, 238, 230))
        draw.text((tx + 24, 166), badge_txt, font=f_badge, fill=(7, 10, 20, 255))

        # Word-wrap ASCII title into max 3 lines
        words = ascii_title.split()
        lines, cur = [], ""
        for w_tok in words:
            test = (cur + " " + w_tok).strip()
            bbox = draw.textbbox((0, 0), test, font=f_title)
            if (bbox[2] - bbox[0]) <= max_tw:
                cur = test
            else:
                if cur:
                    lines.append(cur)
                cur = w_tok
            if len(lines) >= 3:
                break
        if cur and len(lines) < 3:
            lines.append(cur)

        ty = 245
        for ln in lines:
            draw.text((tx + 3, ty + 3), ln, font=f_title, fill=(0, 0, 0, 200))
            draw.text((tx, ty), ln, font=f_title, fill=(255, 255, 255, 255))
            ty += 74

        # Bottom watch pill
        draw.rounded_rectangle((tx, min(580, ty + 28), tx + 270, min(638, ty + 86)), radius=28, fill=(244, 63, 94, 235))
        draw.text((tx + 34, min(592, ty + 40)), "WATCH NOW  >", font=f_sub, fill=(255, 255, 255, 255))
    else:
        # Center framed image on blurred 16:9 canvas (safe for Bangla-only titles or wide images)
        scale = min((W - 80) / max(1, src.width), (H - 60) / max(1, src.height))
        nw, nh = max(100, int(src.width * scale)), max(100, int(src.height * scale))
        fg = src.resize((nw, nh), Image.Resampling.LANCZOS)
        mask = Image.new("L", (nw, nh), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, nw, nh), radius=24, fill=255)
        fg.putalpha(mask)
        bg.paste(fg, ((W - nw) // 2, (H - nh) // 2), fg)

        if rating > 0:
            draw = ImageDraw.Draw(bg)
            f_badge = _load_pil_font(26)
            draw.rounded_rectangle((36, 36, 235, 86), radius=20, fill=(250, 204, 21, 235))
            draw.text((54, 46), f"TMDB {rating}", font=f_badge, fill=(10, 12, 20, 255))

    out = io.BytesIO()
    bg.convert("RGB").save(out, format="JPEG", quality=92)
    return out.getvalue()

def setup(ctx):
    main_ns = ctx.verify_telegram_init_data.__globals__
    db = ctx.users_col.database
    index_col = db["channel_index"]
    requests_col = db["video_requests"]
    detect_quality_fn = main_ns["detect_video_quality"]
    detect_se_fn = main_ns["detect_season_episode"]

    async def _get_tmdb_key() -> str:
        loaded = main_ns.get("LOADED_PLUGINS") or {}
        if "tmdb_request" in loaded:
            _, t_cfg = await ctx.get_plugin_config("tmdb_request")
            k = str(t_cfg.get("tmdb_api_key") or "").strip()
            if k:
                return k
        if "cinema_extras" in loaded:
            _, c_cfg = await ctx.get_plugin_config("cinema_extras")
            k = str(c_cfg.get("tmdb_api_key") or "").strip()
            if k:
                return k
        return ""

    # ---------------- MINI APP API FOR LIVE REQUEST LIST ----------------
    @ctx.api_router.get("/smart_db_matcher/requests")
    async def api_list_user_requests(request: Request):
        init_data = request.headers.get("x-init-data", "")
        tg_user = ctx.verify_telegram_init_data(init_data)
        is_adm = tg_user["id"] in ctx.ADMIN_IDS

        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        exp_mins = int(p_cfg.get("auto_expire_minutes") or 0)
        if exp_mins > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=exp_mins)
            await requests_col.delete_many({"dbm_checked": True, "created_at": {"$lte": cutoff}})

        docs = await requests_col.find().sort("created_at", -1).limit(30).to_list(30)
        items = [
            {
                "id": str(d["_id"]), "title": d.get("title", ""), "name": d.get("name", "User"),
                "poster_url": d.get("poster_url", ""), "age": _format_age_bn(d.get("created_at")),
                "matched": int(d.get("dbm_match_count", 0))
            }
            for d in docs
        ]
        return {"items": items, "is_admin": is_adm, "auto_expire_minutes": exp_mins}

    @ctx.api_router.post("/smart_db_matcher/requests/clear")
    async def api_clear_user_requests(request: Request):
        body = await request.json()
        tg_user = ctx.verify_telegram_init_data(body.get("initData", ""))
        if tg_user["id"] not in ctx.ADMIN_IDS:
            raise HTTPException(403, "শুধু অ্যাডমিন ডিলিট করতে পারবেন!")
        req_id = str(body.get("req_id") or "")
        if req_id == "all":
            await requests_col.delete_many({})
        elif ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        return {"ok": True}

    async def _ensure_channel_saved(ch_id: int):
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        existing = _get_configured_channel_ids(p_cfg)
        if ch_id not in existing:
            existing.append(ch_id)
            new_str = "\n".join(str(x) for x in existing)
            await ctx.settings_col.update_one(
                {"_id": "global"},
                {"$set": {"plugins_config.smart_db_matcher.db_channels": new_str, "plugins_config.smart_db_matcher.enabled": True}},
                upsert=True
            )
            sc = main_ns.get("SETTINGS_CACHE")
            if isinstance(sc, dict):
                sc["data"] = None

    async def _flush_index_batch(docs: list):
        if not docs:
            return
        ops = [UpdateOne({"channel_id": d["channel_id"], "message_id": d["message_id"]}, {"$set": d}, upsert=True) for d in docs]
        try:
            await index_col.bulk_write(ops, ordered=False)
        except Exception as ex:
            print(f"[SmartDB BulkWrite Error] {ex}")

    async def _run_scan_job(job: dict):
        SCAN_CONTROL["stop"] = False
        ch_id, cur_id, end_id = int(job["channel_id"]), int(job["cur_id"]), int(job["end_id"])
        scanned, vids_found = int(job.get("scanned", 0)), int(job.get("videos_found", 0))
        admin_id = int(job.get("admin_id", ctx.ADMIN_IDS[0] if ctx.ADMIN_IDS else 0))
        dump_chat = main_ns.get("STORAGE_CHANNEL_ID") or admin_id
        batch_docs, del_ids = [], []

        try:
            while cur_id <= end_id:
                if SCAN_CONTROL["stop"]:
                    await _flush_index_batch(batch_docs)
                    if del_ids:
                        try: await ctx.bot.delete_messages(dump_chat, del_ids)
                        except Exception: pass
                    job.update({"active": False, "cur_id": cur_id, "scanned": scanned, "videos_found": vids_found})
                    await ctx.set_data("smart_db_matcher", "scan_job", job)
                    if admin_id:
                        await ctx.bot.send_message(admin_id, f"🛑 স্ক্যান থামানো হয়েছে (#{cur_id} পর্যন্ত)। মোট পাওয়া Video: <b>{vids_found} টি</b>", parse_mode="HTML")
                    return

                try:
                    fwd = await ctx.bot.forward_message(chat_id=dump_chat, from_chat_id=ch_id, message_id=cur_id, disable_notification=True)
                    del_ids.append(fwd.message_id)
                    if fwd.video:
                        doc = _build_video_doc(ch_id, cur_id, fwd, detect_quality_fn)
                        if doc:
                            batch_docs.append(doc)
                            vids_found += 1
                except TelegramRetryAfter as ra:
                    await asyncio.sleep(ra.retry_after + 2)
                    continue
                except TelegramBadRequest:
                    pass
                except Exception as ex:
                    print(f"[SmartDB Scan Skip {cur_id}] {ex}")

                scanned += 1
                cur_id += 1

                if len(del_ids) >= 15:
                    try: await ctx.bot.delete_messages(dump_chat, del_ids)
                    except Exception:
                        for mid in del_ids:
                            try: await ctx.bot.delete_message(dump_chat, mid)
                            except Exception: pass
                    del_ids.clear()

                if len(batch_docs) >= 20 or (scanned % 25 == 0):
                    await _flush_index_batch(batch_docs)
                    batch_docs.clear()
                    job.update({"active": True, "cur_id": cur_id, "scanned": scanned, "videos_found": vids_found})
                    await ctx.set_data("smart_db_matcher", "scan_job", job)

                await asyncio.sleep(2.2)

            await _flush_index_batch(batch_docs)
            if del_ids:
                try: await ctx.bot.delete_messages(dump_chat, del_ids)
                except Exception: pass
            job.update({"active": False, "cur_id": cur_id, "scanned": scanned, "videos_found": vids_found})
            await ctx.set_data("smart_db_matcher", "scan_job", job)
            if admin_id:
                await ctx.bot.send_message(admin_id, f"🎉 <b>চ্যানেল স্ক্যান সম্পন্ন!</b>\n• মোট Video সেভ হয়েছে: <b>{vids_found} টি</b>", parse_mode="HTML")
        except Exception as e:
            print(f"[SmartDB Scan Critical Error] {e}")

    def _start_scan_bg(job: dict):
        if SCAN_CONTROL["task"] and not SCAN_CONTROL["task"].done():
            SCAN_CONTROL["stop"] = True
        SCAN_CONTROL["task"] = asyncio.create_task(_run_scan_job(job))

    async def _handle_adddb_forward(message: types.Message):
        WAITING_ADDDB_ADMINS.discard(message.from_user.id)
        ch_id, ch_title, last_mid = _extract_forward_channel(message)
        if not ch_id or not last_mid:
            await message.reply("⚠️ <b>চ্যানেল আইডি পাওয়া যায়নি!</b> Hide sender name ছাড়া শেষ ভিডিওটি Forward করুন অথবা লিংক দিন।", parse_mode="HTML")
            return
        try:
            chat_info = await ctx.bot.get_chat(ch_id)
            ch_title = chat_info.title or ch_title
        except Exception:
            await message.reply(f"❌ বটটি চ্যানেল <code>{ch_id}</code>-এ অ্যাক্সেস পাচ্ছে না! আগে বটকে Admin বানান।", parse_mode="HTML")
            return

        await _ensure_channel_saved(ch_id)
        if message.video:
            doc = _build_video_doc(ch_id, last_mid, message, detect_quality_fn)
            if doc:
                await _flush_index_batch([doc])

        last_1000_start = max(1, last_mid - 999)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"🚀 পুরো চ্যানেল স্ক্যান (1 → {last_mid})", callback_data=f"dbm_scan:all:{ch_id}:{last_mid}")],
            [InlineKeyboardButton(text=f"⚡ শেষ ১০০০ পোস্ট স্ক্যান ({last_1000_start} → {last_mid})", callback_data=f"dbm_scan:1k:{ch_id}:{last_mid}")],
            [InlineKeyboardButton(text="🟢 শুধু নতুন পোস্ট অটো-সেভ রাখুন", callback_data="dbm_scan:none:0:0")]
        ])
        await message.reply(f"✅ <b>ডাটাবেস চ্যানেল যুক্ত হয়েছে!</b>\n📢 <b>{html.escape(ch_title)}</b> (<code>{ch_id}</code>)\n🔢 শেষ মেসেজ: <b>#{last_mid}</b>", parse_mode="HTML", reply_markup=kb)

    async def dbm_outer_middleware(handler, event: types.Message, data: dict):
        if event.from_user and event.from_user.id in WAITING_ADDDB_ADMINS:
            if event.text and event.text.startswith("/"):
                WAITING_ADDDB_ADMINS.discard(event.from_user.id)
                return await handler(event, data)
            await _handle_adddb_forward(event)
            return None
        return await handler(event, data)

    ctx.dp.message.outer_middleware(dbm_outer_middleware)

    @ctx.bot_router.channel_post()
    async def on_db_channel_post(message: types.Message):
        if not message.video:
            return
        enabled, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        if not enabled:
            return
        if message.chat.id not in _get_configured_channel_ids(p_cfg):
            return
        doc = _build_video_doc(message.chat.id, message.message_id, message, detect_quality_fn)
        if doc:
            await _flush_index_batch([doc])

    @ctx.bot_router.message(Command("adddb"))
    async def cmd_adddb(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        WAITING_ADDDB_ADMINS.add(message.from_user.id)
        await message.reply("📥 <b>ডাটাবেস চ্যানেল যুক্ত করুন:</b>\nশেষ ভিডিওটি Forward করুন (অথবা <code>t.me/c/...</code> লিংক দিন)।\n<i>(বাতিল করতে /cancel লিখুন)</i>", parse_mode="HTML")

    @ctx.bot_router.message(Command("cancel"))
    async def cmd_cancel_dbm(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        WAITING_ADDDB_ADMINS.discard(message.from_user.id)
        if (await state.get_state() or "").startswith("DbMatcherState"):
            await state.clear()
            await message.reply("❌ বাতিল করা হয়েছে।")

    @ctx.bot_router.message(Command("scanstatus"))
    async def cmd_scanstatus(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        job = await ctx.get_data("smart_db_matcher", "scan_job", {}) or {}
        total_idx = await index_col.count_documents({})
        if not job:
            await message.reply(f"📊 মোট ইনডেক্স করা Video: <b>{total_idx} টি</b>", parse_mode="HTML")
            return
        tot = max(1, (job.get("end_id", 1) - job.get("start_id", 1) + 1))
        done = max(0, job.get("cur_id", 1) - job.get("start_id", 1))
        pct = min(100, round((done / tot) * 100, 1))
        await message.reply(f"📊 <b>স্ক্যান:</b> {'🟢 চলমান' if job.get('active') else '⏸️ থামানো/সম্পন্ন'} • <b>{done}/{tot} ({pct}%)</b>\n• মোট ইনডেক্সড Video: <b>{total_idx} টি</b>", parse_mode="HTML")

    @ctx.bot_router.message(Command("stopscan"))
    async def cmd_stopscan(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        SCAN_CONTROL["stop"] = True
        await message.reply("⏳ স্ক্যান থামানোর নির্দেশ দেওয়া হয়েছে...")

    @ctx.bot_router.message(Command("dbstats"))
    async def cmd_dbstats(message: types.Message):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        chs = _get_configured_channel_ids(p_cfg)
        tot = await index_col.count_documents({})
        await message.reply(f"🗄️ <b>Smart DB Stats</b>\n• যুক্ত চ্যানেল: <b>{len(chs)} টি</b>\n• মোট ইনডেক্সড Video: <b>{tot} টি</b>", parse_mode="HTML")

    @ctx.bot_router.callback_query(F.data.startswith("dbm_scan:"))
    async def cb_dbm_scan(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, mode, ch_str, last_str = call.data.split(":", 3)
        if mode == "none":
            await call.message.edit_text("✅ চ্যানেলটি যুক্ত আছে। নতুন সব Video অটো-ইনডেক্স হবে।")
            await call.answer(); return
        ch_id, last_mid = int(ch_str), int(last_str)
        start_id = 1 if mode == "all" else max(1, last_mid - 999)
        if SCAN_CONTROL["task"] and not SCAN_CONTROL["task"].done():
            await call.answer("⚠️ একটি স্ক্যান ইতিমধ্যেই চলছে! /stopscan দিয়ে আগে থামান।", show_alert=True); return
        job = {"active": True, "channel_id": ch_id, "start_id": start_id, "cur_id": start_id, "end_id": last_mid, "scanned": 0, "videos_found": 0, "admin_id": call.from_user.id}
        await ctx.set_data("smart_db_matcher", "scan_job", job)
        _start_scan_bg(job)
        await call.message.edit_text(f"🚀 <b>স্ক্যান শুরু হয়েছে!</b> (#{start_id} → #{last_mid})। /scanstatus দিয়ে দেখতে পারবেন।", parse_mode="HTML")
        await call.answer()

    # ---------------- STRICT LIVE APP & DB INDEX MATCHING HELPERS ----------------
    def _serialize_matched_files(matches: list, max_items: int = 80) -> list:
        clean_matches = _dedup_raw_docs(matches, detect_se_fn)
        files_data = []
        for m in clean_matches[:max_items]:
            fn = m.get("file_name", "")
            cap = m.get("caption", "")
            lb, lt = _detect_language(fn, cap)
            is_ser = _is_series_file(fn, cap, detect_se_fn)
            s_info = _smart_parse_series_info(fn, cap, detect_se_fn) if is_ser else {}
            files_data.append({
                "channel_id": m["channel_id"],
                "message_id": m["message_id"],
                "file_id": m["file_id"],
                "file_name": fn,
                "caption": cap,
                "display_name": m.get("display_name", "Video"),
                "file_size": m.get("file_size", 0),
                "duration": m.get("duration", 0),
                "quality": m.get("quality", ""),
                "quality_rank": m.get("quality_rank", 0),
                "lang_badge": lb,
                "lang_tag": lt,
                "is_series": is_ser,
                "season": s_info.get("season", 0),
                "ep_start": s_info.get("ep_start", 0),
                "ep_end": s_info.get("ep_end", 0),
                "is_complete": bool(s_info.get("is_complete", False)),
                "is_pack": bool(s_info.get("is_pack", False)),
                "series_title": s_info.get("title", ""),
                "short_tag": s_info.get("short_tag", "")
            })
        return files_data

    def _build_series_parts_clean(raw_parts: list, existing_parts: list = None) -> tuple:
        clean_part = main_ns["clean_part_for_db"]
        parts = list(existing_parts or [])
        seen_fids = set()
        seen_sigs = set()

        for ep in parts:
            fid = str(ep.get("file_id") or "").strip()
            if fid:
                seen_fids.add(fid)
            sz = round(float(ep.get("file_size") or 0), 2)
            if sz > 0:
                seen_sigs.add((
                    int(ep.get("season") or 1),
                    int(ep.get("ep_num") or 0),
                    bool(ep.get("is_season_complete")),
                    str(ep.get("title") or "").strip(),
                    str(ep.get("quality") or "").strip().lower(),
                    sz
                ))

        nxt_num = max((int(p.get("part_num", 0)) for p in parts), default=0) + 1
        added_lbls = []

        for raw_p in raw_parts:
            fid = str(raw_p.get("file_id") or "").strip()
            if fid and fid in seen_fids:
                continue
            fn = raw_p.get("file_name", "")
            cap = raw_p.get("caption", "")
            s_info = _smart_parse_series_info(fn, cap, detect_se_fn)
            q_val = str(raw_p.get("quality") or "").strip()
            q_rank = int(raw_p.get("quality_rank") or 0)
            title = s_info["title"]
            ep_num_val = 0 if s_info["is_complete"] else s_info["ep_start"]
            sz = round(float(raw_p.get("file_size") or 0), 2)

            sig = (s_info["season"], ep_num_val, bool(s_info["is_complete"]), title, q_val.lower(), sz) if sz > 0 else None
            if sig and sig in seen_sigs:
                continue

            if fid:
                seen_fids.add(fid)
            if sig:
                seen_sigs.add(sig)

            item = clean_part({
                "file_id": raw_p["file_id"],
                "message_id": raw_p["message_id"],
                "file_size": raw_p.get("file_size", 0),
                "duration": raw_p.get("duration", 0),
                "quality": q_val,
                "quality_rank": q_rank,
                "part_num": nxt_num,
                "title": title,
                "season": s_info["season"],
                "ep_num": ep_num_val,
                "is_season_complete": bool(s_info["is_complete"]),
            })
            item["part_num"] = nxt_num
            item["title"] = title
            item["season"] = s_info["season"]
            item["ep_num"] = ep_num_val
            item["is_season_complete"] = bool(s_info["is_complete"])
            item["quality"] = q_val
            item["quality_rank"] = q_rank
            item["_ep_end"] = s_info["ep_end"]
            parts.append(item)
            added_lbls.append(f"{s_info['short_tag']}{' (' + q_val + ')' if q_val else ''}")
            nxt_num += 1

        def _sort_key(p):
            s = int(p.get("season") or 1)
            is_c = 0 if p.get("is_season_complete") else 1
            ep_s = int(p.get("ep_num") or 9999)
            ep_e = int(p.get("_ep_end") or ep_s)
            m_rng = re.search(r"Ep\s*0*(\d+)\s*-\s*0*(\d+)", str(p.get("title") or ""))
            if m_rng:
                ep_s = int(m_rng.group(1))
                ep_e = int(m_rng.group(2))
            qr = int(p.get("quality_rank") or 9999)
            return (s, is_c, ep_s, ep_e, qr, int(p.get("message_id") or 0))

        parts.sort(key=_sort_key)
        for i, p in enumerate(parts, start=1):
            p.pop("_ep_end", None)
            p["part_num"] = i

        all_complete = len(parts) > 0 and all(bool(p.get("is_season_complete")) for p in parts)
        s_mode = "season_complete" if all_complete else "auto"
        return parts, added_lbls, s_mode

    async def _find_matching_live_video(title_query: str, year_hint: str = "", only_published: bool = False, strip_noise: bool = True):
        q_norm, q_yr, q_tokens, _ = _analyze_title_tokens(title_query, year_hint, strip_noise=strip_noise)
        q_sig = [w for w in q_tokens if w not in TITLE_CONNECTOR_WORDS] or list(q_tokens)
        if not q_sig:
            return None

        base_q = {"is_published": {"$ne": False}} if only_published else {}
        and_conds = [{"title": {"$regex": rf"\b{re.escape(w)}\b", "$options": "i"}} for w in q_sig[:5] if len(w) >= 1]
        if not and_conds:
            return None

        try:
            candidates = await ctx.videos_col.find({**base_q, "$and": and_conds}).limit(30).to_list(30)
        except Exception:
            return None

        best_doc, best_score = None, 0.0
        for v in candidates:
            sc = _score_title_match(q_norm, q_yr, v.get("title", ""), "", strip_noise=strip_noise)
            if sc >= LIVE_MATCH_SCORE and sc > best_score:
                best_score = sc
                best_doc = v
        return best_doc

    async def _strict_query_index(title_str: str, year_hint: str, db_chs: list, req_lang: str) -> list:
        q_norm, q_yr, q_tokens, _ = _analyze_title_tokens(title_str, year_hint)
        q_sig = [w for w in q_tokens if w not in TITLE_CONNECTOR_WORDS] or list(q_tokens)
        if not q_sig:
            return []

        base_filter = {"channel_id": {"$in": db_chs}} if db_chs else {}
        and_conds = [{"search_text": {"$regex": _whole_word_regex(w), "$options": "i"}} for w in q_sig[:6]]
        raw_docs = await index_col.find({**base_filter, "$and": and_conds}).limit(150).to_list(150)

        scored = []
        for m in raw_docs:
            sc = _score_doc_match(q_norm, q_yr, m)
            if sc >= MIN_MATCH_SCORE:
                scored.append((sc, m))

        if not scored:
            return []

        def _sort_key(item):
            sc, m = item
            lb, lt = _detect_language(m.get("file_name", ""), m.get("caption", ""))
            lang_prio = 0 if (req_lang and (req_lang.lower() in lt.lower() or req_lang.lower() in lb.lower())) else (0 if (not req_lang and any(x in lt.lower() for x in ("hindi", "bangla", "dual"))) else 1)
            return (-round(sc / 5.0), lang_prio, m.get("quality_rank") or 9999, -(m.get("message_id", 0)))

        scored.sort(key=_sort_key)
        deduped = _dedup_raw_docs([m for _, m in scored], detect_se_fn)
        return deduped[:30]

    async def _search_index_for_title(title: str, p_cfg: dict, cfg: dict, year_hint: str = "") -> tuple:
        db_chs = _get_configured_channel_ids(p_cfg)
        req_lang = _detect_requested_language(title)

        _, parsed_yr, clean_name, raw_no_yr = _parse_missing_filter(title)
        eff_year = year_hint or parsed_yr

        matches = []
        if raw_no_yr:
            matches = await _strict_query_index(raw_no_yr, eff_year, db_chs, req_lang)

        if not matches and clean_name and clean_name.lower() != raw_no_yr.lower():
            matches = await _strict_query_index(clean_name, eff_year, db_chs, req_lang)

        if not matches and p_cfg.get("ai_match", True) and cfg.get("groq_api_keys"):
            call_groq = main_ns.get("call_groq_chat")
            if callable(call_groq):
                keys = [str(k).strip() for k in cfg.get("groq_api_keys", []) if str(k).strip()]
                if keys:
                    ai_txt, _, _ = await call_groq(
                        keys,
                        "Convert or spell-correct this movie/series request into the exact English title only (no year, no language, no extra words). If already valid English title, return it unchanged.",
                        [{"role": "user", "content": clean_name or raw_no_yr or title}],
                        max_tokens=25,
                        temperature=0.0
                    )
                    ai_clean = re.sub(r"[\"'`]+", "", (ai_txt or "").splitlines()[0]).strip()
                    if ai_clean and len(ai_clean) >= 2 and ai_clean.lower() not in {(clean_name or "").lower(), (raw_no_yr or "").lower()}:
                        matches = await _strict_query_index(ai_clean, eff_year, db_chs, req_lang)

        return matches[:30], req_lang

    async def _pull_all_series_episodes(clean_title: str, base_files: list, db_chs: list, year_hint: str = "") -> list:
        has_ep = any(_is_series_file(f.get("file_name", ""), f.get("caption", ""), detect_se_fn) for f in base_files)
        if not has_ep:
            return _dedup_raw_docs(base_files, detect_se_fn)
        q_norm, q_yr, q_tokens, _ = _analyze_title_tokens(clean_title, year_hint)
        q_sig = [w for w in q_tokens if w not in TITLE_CONNECTOR_WORDS] or list(q_tokens)
        if not q_sig:
            return _dedup_raw_docs(base_files, detect_se_fn)
        base_f = {"channel_id": {"$in": db_chs}} if db_chs else {}
        and_c = [{"search_text": {"$regex": _whole_word_regex(w), "$options": "i"}} for w in q_sig[:5]]
        try:
            more_docs = await index_col.find({**base_f, "$and": and_c}).limit(250).to_list(250)
        except Exception:
            return _dedup_raw_docs(base_files, detect_se_fn)
        merged = {(f["channel_id"], f["message_id"]): f for f in base_files}
        for m in more_docs:
            k = (m["channel_id"], m["message_id"])
            if k not in merged and _score_doc_match(q_norm, q_yr, m) >= MIN_MATCH_SCORE:
                merged[k] = m
        all_docs = _dedup_raw_docs(list(merged.values()), detect_se_fn)

        def _ep_sort_key(m):
            si = _smart_parse_series_info(m.get("file_name", ""), m.get("caption", ""), detect_se_fn)
            return (
                si["season"],
                0 if si["is_complete"] else 1,
                si["ep_start"] or 9999,
                si["ep_end"] or si["ep_start"] or 9999,
                m.get("quality_rank") or 9999,
                m.get("message_id") or 0
            )
        all_docs.sort(key=_ep_sort_key)
        return all_docs[:80]

    async def _fetch_year_docs(year_str: str, db_chs: list, flt: str = "all") -> list:
        and_conds = []
        if db_chs:
            and_conds.append({"channel_id": {"$in": db_chs}})

        y_int = int(year_str)
        and_conds.append({
            "$or": [
                {"year": y_int},
                {"search_text": {"$regex": rf"\b{re.escape(year_str)}\b"}},
                {"caption": {"$regex": re.escape(year_str)}}
            ]
        })

        if flt == "bangla":
            and_conds.append({
                "$or": [
                    {"lang_tag": {"$regex": "bangla", "$options": "i"}},
                    {"search_text": {"$regex": r"(?:bangla|bengali|\bbeng\b|\bban\b|\bben\b|kolkata|tollywood|hoichoi|chorki|bongo|svf|addatimes|natok|বাংলা|কলকাতা)", "$options": "i"}}
                ]
            })
        elif flt == "hindi":
            and_conds.append({
                "$or": [
                    {"lang_tag": {"$regex": "hindi", "$options": "i"}},
                    {"search_text": {"$regex": r"(?:hindi|\bhin\b|হিন্দি)", "$options": "i"}}
                ]
            })
        elif flt == "english":
            and_conds.append({
                "$or": [
                    {"lang_tag": {"$regex": "english", "$options": "i"}},
                    {"search_text": {"$regex": r"(?:english|\beng\b|hollywood)", "$options": "i"}}
                ]
            })
        elif flt == "dual":
            and_conds.append({
                "$or": [
                    {"lang_tag": {"$regex": "dual", "$options": "i"}},
                    {"search_text": {"$regex": r"(?:dual|multi\s*audio)", "$options": "i"}}
                ]
            })
        elif flt == "series":
            and_conds.append({"search_text": {"$regex": r"(?:s\d{1,2}e\d{1,3}|season|episode|web\s*series)", "$options": "i"}})

        query = {"$and": and_conds} if len(and_conds) > 1 else (and_conds[0] if and_conds else {})
        return await index_col.find(query).sort("message_id", -1).limit(3000).to_list(3000)

    # ---------------- 1) DIRECT NAMED SEARCH FOR /missing <Movie Name> & /upgrade <Movie Name> ----------------
    async def _start_named_missing_search(admin_uid: int, movie_name: str, raw_no_yr: str, yr: str, flt: str, reply_target=None, upgrade_only: bool = False):
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        cfg = await ctx.get_settings()
        db_chs = _get_configured_channel_ids(p_cfg)

        shown_q = raw_no_yr or movie_name
        wait_txt = f"🔍 <b>'{html.escape(shown_q)}'</b> ডাটাবেস চ্যানেল ও অ্যাপে যাচাই করা হচ্ছে..."
        wait_m = await (reply_target.reply(wait_txt, parse_mode="HTML") if reply_target else ctx.bot.send_message(admin_uid, wait_txt, parse_mode="HTML"))

        matches, req_lang = [], ""
        eff_title = movie_name or raw_no_yr
        eff_flt = flt

        if raw_no_yr and raw_no_yr.lower() != eff_title.lower():
            raw_matches = await _strict_query_index(raw_no_yr, yr, db_chs, "")
            if raw_matches:
                matches = raw_matches
                eff_title = raw_no_yr
                eff_flt = "all"

        if not matches:
            matches, req_lang = await _search_index_for_title(eff_title, p_cfg, cfg, year_hint=yr)

        try:
            await wait_m.delete()
        except Exception:
            pass

        if not matches:
            await ctx.bot.send_message(
                admin_uid,
                f"❌ আপনার ডাটাবেস চ্যানেলের ইনডেক্সে <b>'{html.escape(shown_q)}'</b> নামে কোনো ম্যাচিং Video ফাইল পাওয়া যায়নি!",
                parse_mode="HTML"
            )
            return

        full_docs = await _pull_all_series_episodes(eff_title, matches, db_chs, year_hint=yr)
        filtered_docs = [m for m in full_docs if _matches_filter_code(m.get("file_name", ""), m.get("caption", ""), eff_flt, detect_se_fn)] if eff_flt != "all" else full_docs
        flt_note = ""
        if eff_flt != "all" and not filtered_docs:
            filtered_docs = full_docs
            flt_note = f"\n⚠️ <i>সরাসরি '{eff_flt.upper()}' ট্যাগ পাওয়া যায়নি—তাই এই টাইটেলের পাওয়া সবগুলো ফাইল দেখানো হলো:</i>"

        files_data = _serialize_matched_files(filtered_docs, max_items=80)
        is_series = any(f.get("is_series") for f in files_data)

        existing_vid = await _find_matching_live_video(eff_title, yr, only_published=False, strip_noise=True)

        if upgrade_only and not existing_vid:
            await ctx.bot.send_message(
                admin_uid,
                f"ℹ️ <b>'{html.escape(eff_title)}'</b> এখনো অ্যাপে আপলোড করা নেই! (তবে ডাটাবেস চ্যানেলে <b>{len(files_data)}টি</b> ফাইল রয়েছে)\nআপলোড করতে লিখুন: <code>/missing {html.escape(shown_q)}</code>",
                parse_mode="HTML"
            )
            return

        tmdb_key = await _get_tmdb_key()
        tmdb_info = await _lookup_tmdb_poster(eff_title, yr, tmdb_key, is_series=is_series)
        display_title = tmdb_info.get("title") or (f"{eff_title} ({yr})" if yr else eff_title)
        poster_url = tmdb_info.get("poster_url") or (existing_vid.get("thumbnail", "") if existing_vid else "")
        backdrop_url = tmdb_info.get("backdrop_url") or ""
        thumb_choices = tmdb_info.get("thumb_choices") or []
        rating = tmdb_info.get("rating") or 0

        langs = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
        quals = " • ".join(dict.fromkeys(f["quality"] for f in files_data if f.get("quality"))) or "HD"
        rate_str = f" • ⭐ {rating}" if rating else ""

        seasons_found = sorted({f["season"] for f in files_data if f.get("season", 0) > 0})
        packs_cnt = sum(1 for f in files_data if f.get("is_pack"))
        series_line = ""
        if is_series:
            s_txt = ", ".join(f"S{s:02d}" for s in seasons_found) if seasons_found else "S01"
            p_txt = f" • 📦 প্যাক/কমপ্লিট: <b>{packs_cnt}টি</b>" if packs_cnt else ""
            series_line = f"\n📺 সিজন: <b>{s_txt}</b>{p_txt}"

        fake_req_id = str(ObjectId())
        is_up_mode = bool(upgrade_only and existing_vid)
        match_doc = {
            "req_id": fake_req_id,
            "req_user_id": 0,
            "req_user_name": f"Direct Search: {eff_title}",
            "req_title": existing_vid["title"] if is_up_mode else display_title,
            "req_lang": eff_flt.title() if eff_flt in ("hindi", "bangla", "english", "dual") else req_lang,
            "is_upgrade": is_up_mode,
            "upgrade_vid_id": str(existing_vid["_id"]) if existing_vid else "",
            "missing_poster_url": poster_url,
            "missing_backdrop_url": backdrop_url,
            "thumb_choices": thumb_choices,
            "tmdb_rating": rating,
            "files": files_data,
            "selected": list(range(len(files_data))),
            "vpage": 0,
            "status": "pending"
        }
        await ctx.set_data("smart_db_matcher", f"match_{fake_req_id}", match_doc)

        btns = []
        if existing_vid and not upgrade_only:
            up_req_id = str(ObjectId())
            up_doc = {**match_doc, "req_id": up_req_id, "is_upgrade": True, "upgrade_vid_id": str(existing_vid["_id"]), "req_title": existing_vid["title"]}
            await ctx.set_data("smart_db_matcher", f"match_{up_req_id}", up_doc)
            btns.append([InlineKeyboardButton(text=f"➕ আগের পোস্টে (#{existing_vid.get('serial_num',0):02d}) যোগ করুন", callback_data=f"dbm_open:{up_req_id}")])
            btns.append([InlineKeyboardButton(text=f"🆕 নতুন পোস্ট হিসেবে যাচাই ও আপলোড ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")])
            exists_note = f"\n💡 <b>অ্যাপে ইতিমধ্যেই আছে:</b> #{existing_vid.get('serial_num',0):02d} {html.escape(existing_vid.get('title', ''))}"
        elif is_up_mode:
            btns.append([InlineKeyboardButton(text=f"➕ বাছাই করে পুরোনো পোস্টে যোগ ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")])
            exists_note = f"\n📌 <b>অ্যাপের পোস্ট:</b> #{existing_vid.get('serial_num',0):02d} {html.escape(existing_vid.get('title', ''))}"
        else:
            btns.append([InlineKeyboardButton(text=f"🔍 যাচাই ও আপলোড ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")])
            exists_note = ""

        btns.append([InlineKeyboardButton(text="❌ বন্ধ করুন", callback_data=f"dbm_ign:{fake_req_id}")])

        cap = (
            f"🎬 <b>{html.escape(display_title)}</b>{rate_str}\n"
            f"📦 ডাটাবেসে পাওয়া গেছে: <b>{len(files_data)}টি ইউনিক Video ফাইল</b>{series_line}\n"
            f"🗣️ ভাষা: <b>{html.escape(langs or '❓ অজানা')}</b>\n"
            f"🎞️ কোয়ালিটি: <code>{html.escape(quals)}</code>"
            f"{exists_note}{flt_note}\n\n"
            f"নিচ থেকে ১ ক্লিকে যাচাই ও আপলোড করুন 👇"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=btns)
        preview_photo = backdrop_url or poster_url
        try:
            if preview_photo:
                await ctx.bot.send_photo(admin_uid, photo=preview_photo, caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else:
                await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)
        except Exception:
            await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)

    # ---------------- 2) YEAR-BASED /missing <year> [hindi|bangla|series] ----------------
    async def _build_missing_queue_for_year(admin_uid: int, year_str: str, flt: str = "all") -> list:
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        db_chs = _get_configured_channel_ids(p_cfg)
        docs = await _fetch_year_docs(year_str, db_chs, flt=flt)
        if not docs:
            return []

        live_docs = await ctx.videos_col.find({}, {"title": 1, "parts.file_id": 1}).to_list(5000)
        live_entries = []
        live_fids = set()
        for d in live_docs:
            for p in (d.get("parts") or []):
                fid = str(p.get("file_id") or "").strip()
                if fid:
                    live_fids.add(fid)
            t = d.get("title", "")
            if t:
                _, _, core_toks, _ = _analyze_title_tokens(t, strip_noise=True)
                live_entries.append((t, set(core_toks)))

        skipped_keys = set(await ctx.get_data("smart_db_matcher", "missing_skipped", []) or [])

        groups = {}
        for m in docs:
            if not _matches_filter_code(m.get("file_name", ""), m.get("caption", ""), flt, detect_se_fn):
                continue
            clean_t, g_key = _extract_clean_movie_title(m.get("file_name", ""), m.get("caption", ""), year_str)
            if g_key in skipped_keys:
                continue
            if g_key not in groups:
                groups[g_key] = {"clean_title": clean_t, "g_key": g_key, "files": []}
            if len(groups[g_key]["files"]) < 80:
                groups[g_key]["files"].append(m)

        queue = []
        for g_key, g in groups.items():
            if any(str(f.get("file_id") or "").strip() in live_fids for f in g["files"]):
                continue

            _, _, q_toks, _ = _analyze_title_tokens(g["clean_title"], year_str, strip_noise=True)
            q_sig = {w for w in q_toks if w not in TITLE_CONNECTOR_WORDS} or set(q_toks)
            if not q_sig:
                continue

            already_in_app = False
            for lv_title, lv_tok_set in live_entries:
                if (q_sig.issubset(lv_tok_set) or lv_tok_set.issubset(q_sig)) and \
                   _score_title_match(g["clean_title"], year_str, lv_title, strip_noise=True) >= MIN_MATCH_SCORE:
                    already_in_app = True
                    break
            if already_in_app:
                continue

            g["files"].sort(key=lambda x: ((x.get("quality_rank") or 9999), -(x.get("message_id") or 0)))
            queue.append({
                "g_key": g_key, "clean_title": g["clean_title"], "year": year_str, "flt": flt,
                "files": _serialize_matched_files(g["files"], max_items=80)
            })

        await ctx.set_data("smart_db_matcher", f"missing_q_{admin_uid}", queue)
        return queue

    async def _show_next_missing_movie(admin_uid: int):
        queue = list(await ctx.get_data("smart_db_matcher", f"missing_q_{admin_uid}", []) or [])
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        db_chs = _get_configured_channel_ids(p_cfg)
        tmdb_key = await _get_tmdb_key()

        while queue:
            item = queue[0]
            year_str = item["year"]
            clean_t = item["clean_title"]
            flt = item.get("flt", "all")

            full_docs = await _pull_all_series_episodes(clean_t, item["files"], db_chs, year_hint=year_str)
            files_data = _serialize_matched_files(full_docs, max_items=80)
            is_series = any(f.get("is_series") for f in files_data)

            tmdb_info = await _lookup_tmdb_poster(clean_t, year_str, tmdb_key, is_series=is_series)
            tmdb_base = tmdb_info.get("base_title") or ""

            if tmdb_base:
                live_hit = await _find_matching_live_video(tmdb_base, year_str, only_published=False, strip_noise=True)
                if live_hit:
                    queue.pop(0)
                    await ctx.set_data("smart_db_matcher", f"missing_q_{admin_uid}", queue)
                    continue

            total_left = len(queue)
            display_title = tmdb_info.get("title") or f"{clean_t} ({year_str})"
            poster_url = tmdb_info.get("poster_url") or ""
            backdrop_url = tmdb_info.get("backdrop_url") or ""
            thumb_choices = tmdb_info.get("thumb_choices") or []
            rating = tmdb_info.get("rating") or 0

            fake_req_id = str(ObjectId())
            match_doc = {
                "req_id": fake_req_id, "req_user_id": 0,
                "req_user_name": f"Missing {year_str}" + (f" [{flt}]" if flt != "all" else ""),
                "req_title": display_title,
                "req_lang": flt.title() if flt in ("hindi", "bangla", "english", "dual") else "",
                "from_missing": True, "missing_g_key": item["g_key"], "missing_admin_uid": admin_uid,
                "missing_poster_url": poster_url,
                "missing_backdrop_url": backdrop_url,
                "thumb_choices": thumb_choices,
                "tmdb_rating": rating,
                "files": files_data,
                "selected": list(range(len(files_data))), "vpage": 0, "status": "pending"
            }
            await ctx.set_data("smart_db_matcher", f"match_{fake_req_id}", match_doc)

            langs = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
            quals = " • ".join(dict.fromkeys(f["quality"] for f in files_data if f.get("quality"))) or "HD"
            rate_str = f" • ⭐ {rating}" if rating else ""
            type_lbl = "📺 ওয়েব সিরিজ (সব এপিসোড)" if is_series else "🎬 মুভি"
            flt_badge = f" [{flt.upper()}]" if flt != "all" else ""

            cap = (
                f"📋 <b>{year_str}{flt_badge} মিসিং {type_lbl} (বাকি: {total_left} টি)</b>\n\n"
                f"🎬 <b>{html.escape(display_title)}</b>{rate_str}\n"
                f"📦 ডাটাবেসে পাওয়া গেছে: <b>{len(files_data)}টি ইউনিক Video ফাইল</b>\n"
                f"🗣️ ভাষা: <b>{html.escape(langs or '❓ অজানা')}</b>\n"
                f"🎞️ কোয়ালিটি: <code>{html.escape(quals)}</code>\n\n"
                f"নিচ থেকে ১ ক্লিকে যাচাই ও আপলোড করুন 👇"
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=f"🔍 যাচাই ও আপলোড ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")],
                [InlineKeyboardButton(text="⏭️ স্কিপ / লিস্ট থেকে সরান", callback_data=f"dbm_ms_skip:{fake_req_id}"), InlineKeyboardButton(text="🛑 কিউ বন্ধ করুন", callback_data="dbm_ms_stop")]
            ])

            preview_photo = backdrop_url or poster_url
            try:
                if preview_photo: await ctx.bot.send_photo(admin_uid, photo=preview_photo, caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
                else: await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)
            except Exception:
                await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)
            return

        await ctx.bot.send_message(admin_uid, "🎉 <b>অভিনন্দন! এই ফিল্টারের আর কোনো মিসিং মুভি/সিরিজ বাকি নেই!</b>", parse_mode="HTML")

    async def _start_missing_year_flow(admin_uid: int, year_str: str, flt: str = "all", reply_target=None):
        flt_txt = f" ({flt.upper()})" if flt != "all" else ""
        wait_txt = f"🔍 <b>{year_str}{flt_txt} মিসিং মুভি/সিরিজ</b> খোঁজা হচ্ছে..."
        wait_m = await (reply_target.reply(wait_txt, parse_mode="HTML") if reply_target else ctx.bot.send_message(admin_uid, wait_txt, parse_mode="HTML"))
        queue = await _build_missing_queue_for_year(admin_uid, year_str, flt)
        try: await wait_m.delete()
        except Exception: pass
        if not queue:
            await ctx.bot.send_message(admin_uid, f"✅ <b>{year_str}{flt_txt}</b>-এর সব ইনডেক্সড মুভি ইতিমধ্যেই আপনার অ্যাপে আছে (বা কোনো ম্যাচ পাওয়া যায়নি)!", parse_mode="HTML")
            return
        await _show_next_missing_movie(admin_uid)

    setup._start_missing_year = _start_missing_year_flow

    @ctx.bot_router.message(Command("missing"))
    async def cmd_missing_year(message: types.Message, command: CommandObject):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        yr, flt, movie_name, raw_no_yr = _parse_missing_filter(command.args or "")

        if movie_name or (raw_no_yr and not yr):
            await _start_named_missing_search(message.from_user.id, movie_name or raw_no_yr, raw_no_yr, yr, flt, reply_target=message, upgrade_only=False)
            return

        if yr:
            await _start_missing_year_flow(message.from_user.id, yr, flt, reply_target=message)
            return

        cur_yr = datetime.now().year
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"📅 {cur_yr} (সব)", callback_data=f"dbm_ms_yr:{cur_yr}:all"), InlineKeyboardButton(text=f"📅 {cur_yr - 1} (সব)", callback_data=f"dbm_ms_yr:{cur_yr - 1}:all")],
            [InlineKeyboardButton(text=f"🇮🇳 {cur_yr} Hindi", callback_data=f"dbm_ms_yr:{cur_yr}:hindi"), InlineKeyboardButton(text=f"🇧🇩 {cur_yr} Bangla", callback_data=f"dbm_ms_yr:{cur_yr}:bangla")],
            [InlineKeyboardButton(text=f"🇮🇳 {cur_yr - 1} Hindi", callback_data=f"dbm_ms_yr:{cur_yr - 1}:hindi"), InlineKeyboardButton(text=f"🇧🇩 {cur_yr - 1} Bangla", callback_data=f"dbm_ms_yr:{cur_yr - 1}:bangla")],
            [InlineKeyboardButton(text=f"📺 {cur_yr} Series", callback_data=f"dbm_ms_yr:{cur_yr}:series"), InlineKeyboardButton(text=f"📅 {cur_yr - 2} (সব)", callback_data=f"dbm_ms_yr:{cur_yr - 2}:all")]
        ])
        await message.reply(
            "🗓️ <b>মুভির নাম অথবা সাল লিখে সার্চ করুন:</b>\n\n"
            "• নাম দিয়ে: <code>/missing Ink Master Hindi</code>\n"
            "• সাল দিয়ে: <code>/missing 2024 hindi</code> বা <code>/missing 2024 bangla</code>\n\n"
            "অথবা নিচের বাটন থেকে সাল বাছাই করুন 👇",
            parse_mode="HTML", reply_markup=kb
        )

    @ctx.bot_router.callback_query(F.data.startswith("dbm_ms_yr:"))
    async def cb_dbm_missing_year(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        parts = call.data.split(":")
        yr, flt = parts[1], (parts[2] if len(parts) > 2 else "all")
        await call.message.edit_text(f"🔍 <b>{yr} ({flt.upper()})</b> মিসিং মুভি খোঁজা হচ্ছে...", parse_mode="HTML")
        await call.answer()
        await _start_missing_year_flow(call.from_user.id, yr, flt)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_ms_skip:"))
    async def cb_dbm_missing_skip(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        admin_uid = call.from_user.id
        if match_doc and match_doc.get("missing_g_key"):
            g_key = match_doc["missing_g_key"]
            skipped = list(await ctx.get_data("smart_db_matcher", "missing_skipped", []) or [])
            if g_key not in skipped:
                skipped.append(g_key)
                await ctx.set_data("smart_db_matcher", "missing_skipped", skipped[-1000:])
            queue = [q for q in (await ctx.get_data("smart_db_matcher", f"missing_q_{admin_uid}", []) or []) if q.get("g_key") != g_key]
            await ctx.set_data("smart_db_matcher", f"missing_q_{admin_uid}", queue)
        await _safe_update_msg(call.message, "⏭️ স্কিপ করে লিস্ট থেকে সরানো হয়েছে। পরের মুভি আসছে...")
        await call.answer()
        await _show_next_missing_movie(admin_uid)

    @ctx.bot_router.callback_query(F.data == "dbm_ms_stop")
    async def cb_dbm_missing_stop(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        await ctx.set_data("smart_db_matcher", f"missing_q_{call.from_user.id}", [])
        await _safe_update_msg(call.message, "🛑 মিসিং মুভি কিউ বন্ধ করা হয়েছে।")
        await call.answer()

    # ---------------- 3) /upgrade <name or year> ----------------
    async def _build_upgrade_queue_for_year(admin_uid: int, year_str: str) -> list:
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        db_chs = _get_configured_channel_ids(p_cfg)
        docs = await _fetch_year_docs(year_str, db_chs)
        if not docs: return []

        live_docs = await ctx.videos_col.find({}, {"serial_num": 1, "title": 1, "parts": 1, "thumbnail": 1, "content_type": 1}).to_list(5000)
        live_entries = []
        for d in live_docs:
            t = d.get("title", "")
            if t:
                _, _, core_toks, _ = _analyze_title_tokens(t, strip_noise=True)
                live_entries.append((d, t, set(core_toks)))

        skipped_up = set(await ctx.get_data("smart_db_matcher", "upgrade_skipped", []) or [])

        groups = {}
        for m in docs:
            clean_t, g_key = _extract_clean_movie_title(m.get("file_name", ""), m.get("caption", ""), year_str)
            if g_key in skipped_up: continue
            if g_key not in groups: groups[g_key] = {"clean_title": clean_t, "g_key": g_key, "files": []}
            if len(groups[g_key]["files"]) < 30: groups[g_key]["files"].append(m)

        queue = []
        for g_key, g in groups.items():
            _, _, q_toks, _ = _analyze_title_tokens(g["clean_title"], year_str, strip_noise=True)
            q_sig = {w for w in q_toks if w not in TITLE_CONNECTOR_WORDS} or set(q_toks)
            if not q_sig: continue

            matched_live, best_sc = None, 0.0
            for lv_doc, lv_title, lv_tok_set in live_entries:
                if q_sig.issubset(lv_tok_set):
                    sc = _score_title_match(g["clean_title"], year_str, lv_title, strip_noise=True)
                    if sc >= 78.0 and sc > best_sc:
                        best_sc = sc
                        matched_live = lv_doc
            if not matched_live: continue

            existing_parts = matched_live.get("parts") or []
            existing_quals = {str(p.get("quality") or "").strip().lower() for p in existing_parts if p.get("quality")}
            existing_fids = {str(p.get("file_id") or "") for p in existing_parts if p.get("file_id")}
            existing_sizes = {round(float(p.get("file_size") or 0), 1) for p in existing_parts}
            max_existing_rank = max((int(p.get("quality_rank") or 0) for p in existing_parts), default=0)

            new_upgrade_files = []
            for m in _dedup_raw_docs(g["files"], detect_se_fn):
                if str(m.get("file_id") or "") in existing_fids or round(float(m.get("file_size") or 0), 1) in existing_sizes:
                    continue
                mq, mr = str(m.get("quality") or "").strip().lower(), int(m.get("quality_rank") or 0)
                if (mq and mq not in existing_quals) or (mr > max_existing_rank):
                    new_upgrade_files.append(m)
            if not new_upgrade_files: continue

            new_upgrade_files.sort(key=lambda x: ((x.get("quality_rank") or 9999), -(x.get("message_id") or 0)), reverse=True)
            queue.append({
                "g_key": g_key, "target_vid_id": str(matched_live["_id"]),
                "target_serial": matched_live.get("serial_num", 0), "target_title": matched_live.get("title", g["clean_title"]),
                "target_thumb": matched_live.get("thumbnail", ""), "existing_summary": " • ".join(p.get("title", "") for p in existing_parts[:5]),
                "year": year_str, "files": _serialize_matched_files(new_upgrade_files, max_items=20)
            })

        await ctx.set_data("smart_db_matcher", f"upgrade_q_{admin_uid}", queue)
        return queue

    async def _show_next_upgrade_movie(admin_uid: int):
        queue = await ctx.get_data("smart_db_matcher", f"upgrade_q_{admin_uid}", []) or []
        if not queue:
            await ctx.bot.send_message(admin_uid, "✅ <b>এই সালের আর কোনো কোয়ালিটি আপগ্রেড বাকি নেই!</b>", parse_mode="HTML")
            return

        item, total_left, fake_req_id = queue[0], len(queue), str(ObjectId())
        files_data = item["files"]
        match_doc = {
            "req_id": fake_req_id, "req_user_id": 0, "req_user_name": f"Upgrade #{item['target_serial']:02d}",
            "req_title": item["target_title"], "req_lang": "", "is_upgrade": True,
            "upgrade_vid_id": item["target_vid_id"], "upgrade_g_key": item["g_key"], "upgrade_admin_uid": admin_uid,
            "files": files_data, "selected": list(range(len(files_data))), "vpage": 0, "status": "pending"
        }
        await ctx.set_data("smart_db_matcher", f"match_{fake_req_id}", match_doc)

        new_info = " • ".join(dict.fromkeys(f"{f.get('quality') or 'HD'} ({f.get('lang_badge') or ''})" for f in files_data))
        cap = (
            f"🎞️ <b>কোয়ালিটি আপগ্রেড পাওয়া গেছে! (বাকি: {total_left} টি)</b>\n\n"
            f"🎬 <b>#{item['target_serial']:02d} {html.escape(item['target_title'])}</b>\n"
            f"📌 অ্যাপে আছে: <code>{html.escape(item['existing_summary'] or '1 File')}</code>\n"
            f"✨ নতুন পাওয়া গেছে: <b>{html.escape(new_info)}</b>\n\n"
            f"কনফার্ম করলে পুরোনো পোস্টেই নতুন কোয়ালিটি যুক্ত হবে 👇"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"➕ বাছাই করে পুরোনো পোস্টে যোগ ({len(files_data)} টি)", callback_data=f"dbm_open:{fake_req_id}")],
            [InlineKeyboardButton(text="⏭️ স্কিপ / সরান", callback_data=f"dbm_up_skip:{fake_req_id}"), InlineKeyboardButton(text="🛑 বন্ধ করুন", callback_data="dbm_up_stop")]
        ])
        p_url = item.get("target_thumb") or ""
        try:
            if p_url: await ctx.bot.send_photo(admin_uid, photo=p_url, caption=cap[:1000], parse_mode="HTML", reply_markup=kb)
            else: await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)
        except Exception:
            await ctx.bot.send_message(admin_uid, text=cap, parse_mode="HTML", reply_markup=kb)

    async def _start_upgrade_year_flow(admin_uid: int, year_str: str, reply_target=None):
        wait_txt = f"🎞️ <b>{year_str} সালের মুভিগুলোতে</b> নতুন কোয়ালিটি বা ভাষা পাওয়া যায় কি না চেক হচ্ছে..."
        wait_m = await (reply_target.reply(wait_txt, parse_mode="HTML") if reply_target else ctx.bot.send_message(admin_uid, wait_txt, parse_mode="HTML"))
        queue = await _build_upgrade_queue_for_year(admin_uid, year_str)
        try: await wait_m.delete()
        except Exception: pass
        if not queue:
            await ctx.bot.send_message(admin_uid, f"✅ <b>{year_str} সালের</b> অ্যাপে থাকা মুভিগুলোতে নতুন কোনো কোয়ালিটি আপগ্রেড পাওয়া যায়নি!", parse_mode="HTML")
            return
        await _show_next_upgrade_movie(admin_uid)

    @ctx.bot_router.message(Command("upgrade"))
    async def cmd_upgrade_year(message: types.Message, command: CommandObject):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        yr, flt, movie_name, raw_no_yr = _parse_missing_filter(command.args or "")
        if movie_name or (raw_no_yr and not yr):
            await _start_named_missing_search(message.from_user.id, movie_name or raw_no_yr, raw_no_yr, yr, flt, reply_target=message, upgrade_only=True)
            return
        if yr:
            await _start_upgrade_year_flow(message.from_user.id, yr, reply_target=message)
            return
        cur_yr = datetime.now().year
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"🎞️ {cur_yr}", callback_data=f"dbm_up_yr:{cur_yr}"), InlineKeyboardButton(text=f"🎞️ {cur_yr - 1}", callback_data=f"dbm_up_yr:{cur_yr - 1}")],
            [InlineKeyboardButton(text=f"🎞️ {cur_yr - 2}", callback_data=f"dbm_up_yr:{cur_yr - 2}"), InlineKeyboardButton(text=f"🎞️ {cur_yr - 3}", callback_data=f"dbm_up_yr:{cur_yr - 3}")]
        ])
        await message.reply("🎞️ <b>কোন মুভি বা সালের নতুন কোয়ালিটি খুঁজবেন?</b>\n• নাম দিয়ে: <code>/upgrade Pushpa 2</code>\n• সাল দিয়ে: <code>/upgrade 2024</code>", parse_mode="HTML", reply_markup=kb)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_up_yr:"))
    async def cb_dbm_upgrade_yr(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        yr = call.data.split(":", 1)[1]
        await call.message.edit_text(f"🎞️ <b>{yr} সালের</b> কোয়ালিটি আপগ্রেড খোঁজা হচ্ছে...", parse_mode="HTML")
        await call.answer()
        await _start_upgrade_year_flow(call.from_user.id, yr)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_up_skip:"))
    async def cb_dbm_upgrade_skip(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        admin_uid = call.from_user.id
        if match_doc and match_doc.get("upgrade_g_key"):
            g_key = match_doc["upgrade_g_key"]
            skipped = list(await ctx.get_data("smart_db_matcher", "upgrade_skipped", []) or [])
            if g_key not in skipped:
                skipped.append(g_key)
                await ctx.set_data("smart_db_matcher", "upgrade_skipped", skipped[-1000:])
            queue = [q for q in (await ctx.get_data("smart_db_matcher", f"upgrade_q_{admin_uid}", []) or []) if q.get("g_key") != g_key]
            await ctx.set_data("smart_db_matcher", f"upgrade_q_{admin_uid}", queue)
        await _safe_update_msg(call.message, "⏭️ আপগ্রেড স্কিপ করা হয়েছে। পরের মুভি আসছে...")
        await call.answer()
        await _show_next_upgrade_movie(admin_uid)

    @ctx.bot_router.callback_query(F.data == "dbm_up_stop")
    async def cb_dbm_upgrade_stop(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        await ctx.set_data("smart_db_matcher", f"upgrade_q_{call.from_user.id}", [])
        await _safe_update_msg(call.message, "🛑 কোয়ালিটি আপগ্রেড কিউ বন্ধ করা হয়েছে।")
        await call.answer()

    # ---------------- ADMIN QUICK REPLY & CUSTOM REPLY HANDLERS ----------------
    async def _get_req_meta(req_id: str) -> dict:
        meta = await ctx.get_data("smart_db_matcher", f"reqmeta_{req_id}")
        if isinstance(meta, dict) and meta.get("user_id"): return meta
        if ObjectId.is_valid(req_id):
            doc = await requests_col.find_one({"_id": ObjectId(req_id)})
            if doc: return {"user_id": doc.get("user_id"), "name": doc.get("name", "User"), "title": doc.get("title", "")}
        return {}

    @ctx.bot_router.callback_query(F.data.startswith("dbm_rep:"))
    async def cb_dbm_reply_menu(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        meta = await _get_req_meta(req_id)
        if not meta or not meta.get("user_id"):
            await call.answer("⚠️ ইউজার তথ্য পাওয়া যায়নি!", show_alert=True); return
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎬 এখনো OTT/HD রিলিজ হয়নি", callback_data=f"dbm_qr:unreleased:{req_id}")],
            [InlineKeyboardButton(text="⏳ শীঘ্রই আপলোড করা হবে", callback_data=f"dbm_qr:soon:{req_id}")],
            [InlineKeyboardButton(text="❌ পাওয়া যায়নি / সঠিক নাম দিন", callback_data=f"dbm_qr:notfound:{req_id}")],
            [InlineKeyboardButton(text="✏️ নিজে লিখে উত্তর দিন (Text/Photo)", callback_data=f"dbm_qr:custom:{req_id}")],
            [InlineKeyboardButton(text="❌ বন্ধ করুন", callback_data=f"dbm_qr:close:{req_id}")]
        ])
        await call.message.answer(f"💬 <b>ইউজারকে উত্তর দিন:</b>\n👤 <b>{html.escape(str(meta.get('name', 'User')))}</b> (<code>{meta['user_id']}</code>)\n🎬 <b>{html.escape(str(meta.get('title', '')))}</b>", parse_mode="HTML", reply_markup=kb)
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_qr:"))
    async def cb_dbm_quick_reply(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, mode, req_id = call.data.split(":", 2)
        if mode == "close":
            try: await call.message.delete()
            except Exception: await call.message.edit_text("❌ বন্ধ করা হয়েছে।")
            await call.answer(); return
        meta = await _get_req_meta(req_id)
        target_uid, req_title = meta.get("user_id"), str(meta.get("title") or "মুভিটি")
        if not target_uid: await call.answer("⚠️ ইউজার পাওয়া যায়নি!", show_alert=True); return
        if mode == "custom":
            await state.set_state(DbMatcherState.waiting_admin_reply)
            await state.update_data(reply_uid=int(target_uid), reply_title=req_title, reply_req_id=req_id)
            await call.message.edit_text(f"✏️ <b>{html.escape(str(meta.get('name', 'User')))}</b>-কে পাঠানোর উত্তর লিখুন (বা ছবি দিন):\n🎬 <b>{html.escape(req_title)}</b>\n<i>(/cancel দিয়ে বাতিল)</i>", parse_mode="HTML")
            await call.answer(); return

        safe_t = html.escape(req_title)
        presets = {
            "unreleased": f"📢 <b>রিকোয়েস্ট আপডেট:</b>\n\nআপনার রিকোয়েস্ট করা <b>{safe_t}</b> এখনো অফিশিয়ালি OTT বা HD-তে রিলিজ হয়নি! রিলিজ হলেই অ্যাপে পেয়ে যাবেন। ❤️",
            "soon": f"⏳ <b>রিকোয়েস্ট আপডেট:</b>\n\nআপনার রিকোয়েস্ট করা <b>{safe_t}</b> আপলোড লিস্টে যুক্ত হয়েছে! খুব শীঘ্রই অ্যাপে পাবেন। ❤️",
            "notfound": f"⚠️ <b>রিকোয়েস্ট আপডেট:</b>\n\nদুঃখিত! <b>{safe_t}</b> এই মুহূর্তে পাওয়া যায়নি। সঠিক ইংরেজি নাম ও সাল লিখে আবার রিকোয়েস্ট করুন! 🙏"
        }
        msg_to_user = presets.get(mode)
        if not msg_to_user: await call.answer(); return
        try:
            await ctx.bot.send_message(int(target_uid), msg_to_user, parse_mode="HTML")
            kb_done = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗑️ রিকোয়েস্টটি লিস্ট থেকে মুছুন", callback_data=f"dbm_done:{req_id}")]])
            await call.message.edit_text(f"✅ <b>উত্তর পাঠানো হয়েছে!</b> (<code>{target_uid}</code>)", parse_mode="HTML", reply_markup=kb_done)
            await call.answer("✅ পাঠানো হয়েছে!")
        except TelegramForbiddenError:
            await call.message.edit_text("⚠️ ইউজারটি বট ব্লক করেছে বা /start দেয়নি!"); await call.answer("পাঠানো যায়নি!", show_alert=True)
        except Exception as ex:
            await call.answer(f"❌ এরর: {str(ex)[:60]}", show_alert=True)

    @ctx.bot_router.message(DbMatcherState.waiting_admin_reply)
    async def handle_dbm_custom_reply(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        data = await state.get_data()
        target_uid, req_title, req_id = data.get("reply_uid"), str(data.get("reply_title") or ""), str(data.get("reply_req_id") or "")
        await state.clear()
        if not target_uid: return
        header = f"💬 <b>রিকোয়েস্ট উত্তর ({html.escape(req_title)}):</b>\n\n"
        try:
            if message.photo: await ctx.bot.send_photo(int(target_uid), photo=message.photo[-1].file_id, caption=(header + html.escape(message.caption or ""))[:1024], parse_mode="HTML")
            elif message.text: await ctx.bot.send_message(int(target_uid), text=header + html.escape(message.text), parse_mode="HTML")
            else:
                await ctx.bot.send_message(int(target_uid), text=header.strip(), parse_mode="HTML")
                await ctx.bot.copy_message(int(target_uid), message.chat.id, message.message_id)
            kb_done = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗑️ রিকোয়েস্টটি লিস্ট থেকে মুছুন", callback_data=f"dbm_done:{req_id}")]]) if req_id else None
            await message.reply("✅ আপনার উত্তর পাঠানো হয়েছে!", reply_markup=kb_done)
        except TelegramForbiddenError:
            await message.reply("⚠️ ইউজারটি বট ব্লক করেছে বা /start দেয়নি!")
        except Exception as ex:
            await message.reply(f"❌ পাঠানো যায়নি: {html.escape(str(ex)[:120])}")

    # ---------------- REQUEST SEARCH & VERIFY UI ----------------
    def _build_verify_ui(match_doc: dict):
        req_id = match_doc["req_id"]
        files = match_doc["files"]
        sel = set(match_doc["selected"])
        req_lang = match_doc.get("req_lang", "")
        is_series = any(f.get("is_series") for f in files)

        btns, lines = [], []
        use_compact = len(files) > 10
        page_size = 24 if use_compact else 10
        total_pages = max(1, (len(files) + page_size - 1) // page_size)
        vpage = max(0, min(int(match_doc.get("vpage", 0)), total_pages - 1))
        start_i = vpage * page_size
        end_i = min(len(files), start_i + page_size)

        if len(files) > 2:
            avail_quals = []
            for f in files:
                qv = str(f.get("quality") or "").strip()
                if qv and qv not in avail_quals:
                    avail_quals.append(qv)
            q_row = [InlineKeyboardButton(text="✅ সব", callback_data=f"dbm_qsel:{req_id}:all"), InlineKeyboardButton(text="❌ বাদ", callback_data=f"dbm_qsel:{req_id}:none")]
            for qv in avail_quals[:3]:
                q_row.append(InlineKeyboardButton(text=f"🎯 {qv}", callback_data=f"dbm_qsel:{req_id}:q_{qv}"))
            btns.append(q_row)
            if is_series and any(f.get("is_pack") for f in files):
                btns.append([
                    InlineKeyboardButton(text="📦 শুধু Pack/Complete", callback_data=f"dbm_qsel:{req_id}:pack"),
                    InlineKeyboardButton(text="🎞️ শুধু Single Ep", callback_data=f"dbm_qsel:{req_id}:single")
                ])

        row_buf = []
        for idx in range(start_i, end_i):
            f = files[idx]
            mark = "✅" if idx in sel else "❌"
            q_val = f.get("quality") or ""
            sz = round(f.get("file_size", 0))
            if f.get("is_series") and f.get("short_tag"):
                s_tag = f["short_tag"]
                meta_lbl = f"{s_tag} • {q_val}" if q_val else s_tag
                lines.append(f"<b>{idx+1}.</b> {html.escape(meta_lbl)} ({sz}MB)")
                btn_lbl = f"{mark} #{idx+1} {s_tag} {q_val} ({sz}M)".strip()
            else:
                lb = f.get("lang_badge") or "❓"
                meta_str = " | ".join(x for x in [q_val, lb] if x)
                lines.append(f"<b>{idx+1}.</b> {html.escape(f['display_name'][:48])} • <b>{html.escape(lb)}</b> ({sz}MB)")
                btn_lbl = f"{mark} #{idx+1} {q_val or ''} ({sz}M)"

            if use_compact:
                row_buf.append(InlineKeyboardButton(text=btn_lbl[:28], callback_data=f"dbm_tog:{req_id}:{idx}"))
                if len(row_buf) == 2:
                    btns.append(row_buf); row_buf = []
            else:
                lbl_full = f"{mark} {idx+1}. [{meta_lbl if f.get('is_series') and f.get('short_tag') else meta_str}] ({sz}MB)"
                btns.append([
                    InlineKeyboardButton(text=lbl_full[:46], callback_data=f"dbm_tog:{req_id}:{idx}"),
                    InlineKeyboardButton(text="👁️ দেখুন", callback_data=f"dbm_prev:{req_id}:{idx}")
                ])
        if row_buf:
            btns.append(row_buf)

        if total_pages > 1:
            p_row = []
            if vpage > 0:
                p_row.append(InlineKeyboardButton(text="◀️ আগের পাতা", callback_data=f"dbm_vpage:{req_id}:{vpage - 1}"))
            p_row.append(InlineKeyboardButton(text=f"📄 {vpage + 1}/{total_pages}", callback_data="dbm_noop"))
            if vpage < total_pages - 1:
                p_row.append(InlineKeyboardButton(text="পরের পাতা ▶️", callback_data=f"dbm_vpage:{req_id}:{vpage + 1}"))
            btns.append(p_row)

        if match_doc.get("is_upgrade"):
            btns.append([
                InlineKeyboardButton(text=f"➕ পুরোনো পোস্টেই যোগ করুন ({len(sel)} টি)", callback_data=f"dbm_go:{req_id}"),
                InlineKeyboardButton(text="⏭️ স্কিপ", callback_data=f"dbm_up_skip:{req_id}")
            ])
        elif match_doc.get("from_missing"):
            btns.append([
                InlineKeyboardButton(text=f"🚀 কনফার্ম — আপলোড ({len(sel)} টি)", callback_data=f"dbm_go:{req_id}"),
                InlineKeyboardButton(text="⏭️ স্কিপ", callback_data=f"dbm_ms_skip:{req_id}")
            ])
        else:
            btns.append([
                InlineKeyboardButton(text=f"🚀 কনফার্ম — আপলোড ({len(sel)} টি)", callback_data=f"dbm_go:{req_id}"),
                InlineKeyboardButton(text="💬 রিপ্লাই", callback_data=f"dbm_rep:{req_id}"),
                InlineKeyboardButton(text="❌ বাতিল", callback_data=f"dbm_ign:{req_id}")
            ])

        lang_hint = f" (🎯 ইউজার চেয়েছে: <b>{html.escape(req_lang)}</b>)" if req_lang else ""
        hdr = "➕ <b>আপগ্রেড ফাইল যাচাই করুন:</b>" if match_doc.get("is_upgrade") else "🔍 <b>ফাইল ও কোয়ালিটি যাচাই করুন:</b>"
        txt = f"{hdr}\n🎬 <b>{html.escape(match_doc['req_title'])}</b>{lang_hint}\n👤 {html.escape(match_doc['req_user_name'])} • সিলেক্টেড: <b>{len(sel)}/{len(files)} টি</b>\n\n{chr(10).join(lines)[:2800]}\n\n<i>বাটনে ট্যাপ করে ✅/❌ পরিবর্তন করুন 👇</i>"
        return txt, InlineKeyboardMarkup(inline_keyboard=btns)

    @ctx.bot_router.callback_query(F.data == "dbm_noop")
    async def cb_dbm_noop(call: types.CallbackQuery):
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_vpage:"))
    async def cb_dbm_vpage(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, req_id, pg_s = call.data.split(":", 2)
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc or match_doc.get("status") == "done":
            await call.answer("⚠️ ইতিমধ্যেই সম্পন্ন বা বাতিল হয়েছে!", show_alert=True); return
        match_doc["vpage"] = int(pg_s)
        await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_qsel:"))
    async def cb_dbm_qsel(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, req_id, flt_key = call.data.split(":", 2)
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc or match_doc.get("status") == "done":
            await call.answer("⚠️ ইতিমধ্যেই সম্পন্ন বা বাতিল হয়েছে!", show_alert=True); return
        files = match_doc.get("files") or []
        if flt_key == "all":
            new_sel = list(range(len(files)))
        elif flt_key == "none":
            new_sel = []
        elif flt_key == "pack":
            new_sel = [i for i, f in enumerate(files) if f.get("is_pack")]
        elif flt_key == "single":
            new_sel = [i for i, f in enumerate(files) if not f.get("is_pack")]
        elif flt_key.startswith("q_"):
            target_q = flt_key[2:].strip().lower()
            new_sel = [i for i, f in enumerate(files) if str(f.get("quality") or "").strip().lower() == target_q]
        else:
            new_sel = list(match_doc.get("selected") or [])

        match_doc["selected"] = new_sel
        await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer(f"✅ {len(new_sel)}টি ফাইল সিলেক্ট হয়েছে!")

    @ctx.bot_router.callback_query(F.data.startswith("dbm_recheck:"))
    async def cb_dbm_recheck(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        req = await requests_col.find_one({"_id": ObjectId(req_id)}) if ObjectId.is_valid(req_id) else None
        if not req:
            await call.answer("❌ রিকোয়েস্টটি ইতিমধ্যেই ডিলিট হয়েছে!", show_alert=True); return
        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        matches, req_lang = await _search_index_for_title(req.get("title", ""), p_cfg, await ctx.get_settings())
        if not matches:
            await call.answer("❌ এখনো ডাটাবেসে এই নামের কোনো ম্যাচ পাওয়া যায়নি!", show_alert=True); return
        db_chs = _get_configured_channel_ids(p_cfg)
        full_m = await _pull_all_series_episodes(req.get("title", ""), matches, db_chs)
        files_data = _serialize_matched_files(full_m, max_items=80)
        match_doc = {"req_id": req_id, "req_user_id": req.get("user_id"), "req_user_name": req.get("name", "User"), "req_title": req.get("title", ""), "req_lang": req_lang, "files": files_data, "selected": list(range(len(files_data))), "vpage": 0, "status": "pending"}
        await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        await requests_col.update_one({"_id": req["_id"]}, {"$set": {"dbm_match_count": len(files_data)}})
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer(f"✅ {len(files_data)}টি ফাইল পাওয়া গেছে!")

    @ctx.bot_router.callback_query(F.data.startswith("dbm_done:"))
    async def cb_dbm_done(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        if ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        await _safe_update_msg(call.message, "✅ রিকোয়েস্টটি লিস্ট থেকে রিমুভ করা হয়েছে।")
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_open:"))
    async def cb_dbm_open(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc:
            await call.answer("❌ ডেটা পাওয়া যায়নি!", show_alert=True); return
        if match_doc.get("status") == "done":
            await call.answer("✅ এটি ইতিমধ্যেই আপলোড হয়ে গেছে!", show_alert=True); return
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_tog:"))
    async def cb_dbm_tog(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, req_id, idx_s = call.data.split(":", 2)
        idx = int(idx_s)
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc or match_doc.get("status") == "done":
            await call.answer("⚠️ ইতিমধ্যেই সম্পন্ন বা বাতিল হয়েছে!", show_alert=True); return
        sel = set(match_doc["selected"])
        sel.remove(idx) if idx in sel else sel.add(idx)
        match_doc["selected"] = sorted(sel)
        await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        txt, kb = _build_verify_ui(match_doc)
        await _safe_update_msg(call.message, txt, kb, long_text_new_msg=True)
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_prev:"))
    async def cb_dbm_prev(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        _, req_id, idx_s = call.data.split(":", 2)
        idx = int(idx_s)
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc or idx >= len(match_doc["files"]):
            await call.answer("❌ ফাইল পাওয়া যায়নি!", show_alert=True); return
        f = match_doc["files"][idx]
        try:
            tag_info = f"{f.get('short_tag') or f['display_name']} • {f.get('quality') or 'HD'}"
            await ctx.bot.copy_message(chat_id=call.from_user.id, from_chat_id=f["channel_id"], message_id=f["message_id"], caption=f"👁️ <b>প্রিভিউ #{idx+1}:</b> {html.escape(tag_info)}\n📦 {f.get('file_size', 0)} MB", parse_mode="HTML")
            await call.answer("✅ প্রিভিউ পাঠানো হয়েছে!")
        except Exception as ex:
            await call.answer(f"❌ প্রিভিউ পাঠানো যায়নি: {str(ex)[:60]}", show_alert=True)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_ign:"))
    async def cb_dbm_ign(call: types.CallbackQuery):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if match_doc:
            match_doc["status"] = "ignored"
            await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
        if ObjectId.is_valid(req_id):
            await requests_col.delete_one({"_id": ObjectId(req_id)})
        await _safe_update_msg(call.message, "🗑️ বাতিল ও রিমুভ করা হয়েছে।")
        await call.answer()

    @ctx.bot_router.callback_query(F.data.startswith("dbm_go:"))
    async def cb_dbm_go(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        req_id = call.data.split(":", 1)[1]
        match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
        if not match_doc:
            await call.answer("❌ ডেটা পাওয়া যায়নি!", show_alert=True); return
        if match_doc.get("status") == "done":
            await call.answer("✅ এটি ইতিমধ্যেই সম্পন্ন হয়েছে!", show_alert=True); return
        sel = match_doc.get("selected") or []
        if not sel:
            await call.answer("⚠️ অন্তত ১টি ফাইল সিলেক্ট করুন!", show_alert=True); return

        storage_id = main_ns.get("STORAGE_CHANNEL_ID")
        if not storage_id:
            await call.answer("❌ STORAGE_CHANNEL_ID সেট করা নেই!", show_alert=True); return

        await _safe_update_msg(call.message, f"⏳ বাছাই করা {len(sel)}টি ফাইল Storage Channel-এ কপি করা হচ্ছে...")
        await call.answer()

        copied_parts, sel_langs = [], []
        seen_copy_fids = set()
        seen_copy_sigs = set()
        for idx in sel:
            if idx >= len(match_doc["files"]): continue
            f = match_doc["files"][idx]
            fid = str(f.get("file_id") or "").strip()
            sz = round(float(f.get("file_size") or 0), 2)
            tag_sig = f.get("short_tag") or f.get("display_name") or ""
            q_low = str(f.get("quality") or "").strip().lower()
            lt_low = str(f.get("lang_tag") or "").strip().lower()
            sig = (sz, tag_sig, q_low, lt_low) if sz > 0 else None
            if (fid and fid in seen_copy_fids) or (sig and sig in seen_copy_sigs):
                continue
            if fid: seen_copy_fids.add(fid)
            if sig: seen_copy_sigs.add(sig)
            try:
                copied = await ctx.bot.copy_message(chat_id=storage_id, from_chat_id=f["channel_id"], message_id=f["message_id"])
                lt = f.get("lang_tag") or ""
                if lt and lt not in sel_langs: sel_langs.append(lt)
                copied_parts.append({
                    "file_id": f["file_id"], "message_id": copied.message_id,
                    "file_size": f.get("file_size", 0), "duration": f.get("duration", 0),
                    "quality": f.get("quality", ""), "quality_rank": f.get("quality_rank", 0),
                    "file_name": f.get("file_name", ""), "caption": f.get("caption", "")
                })
                await asyncio.sleep(0.18)
            except Exception as ex:
                print(f"[SmartDB Copy Error] {ex}")

        if not copied_parts:
            await call.message.answer("❌ ফাইলগুলো কপি করা যায়নি!"); return

        if match_doc.get("is_upgrade"):
            target_vid_id = match_doc.get("upgrade_vid_id")
            vid = await ctx.videos_col.find_one({"_id": ObjectId(target_vid_id)}) if ObjectId.is_valid(str(target_vid_id)) else None
            if not vid:
                await call.message.answer("❌ মূল ভিডিওটি অ্যাপে খুঁজে পাওয়া যায়নি!"); return

            ctype = vid.get("content_type", "movie")
            parts = list(vid.get("parts", []))
            added_lbls = []
            s_mode = vid.get("series_mode") or "auto"

            if ctype == "movie":
                upsert_movie, clean_part = main_ns["upsert_movie_part"], main_ns["clean_part_for_db"]
                for p in copied_parts:
                    parts, al, _ = upsert_movie(parts, clean_part({**p, "part_num": 1, "title": ""}), sort_parts=True)
                    added_lbls.append(al)
            elif ctype == "series":
                parts, added_lbls, s_mode = _build_series_parts_clean(copied_parts, existing_parts=parts)
            else:
                clean_part, fmt_title = main_ns["clean_part_for_db"], main_ns["format_part_title"]
                nxt = max((p.get("part_num", 0) for p in parts), default=0) + 1
                for p in copied_parts:
                    item = dict(p); item["part_num"] = nxt
                    item["title"] = fmt_title(ctype, nxt, item.get("quality", ""), item.get("file_size", 0))
                    added_lbls.append(item["title"]); parts.append(clean_part(item)); nxt += 1

            update_fields = {"parts": parts}
            if ctype == "series":
                update_fields["series_mode"] = s_mode
            await ctx.videos_col.update_one({"_id": vid["_id"]}, {"$set": update_fields})
            ctx.clear_feed_cache()
            match_doc["status"] = "done"
            await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)

            u_uid = match_doc.get("upgrade_admin_uid")
            g_key = match_doc.get("upgrade_g_key", "")
            if u_uid:
                u_q = [q for q in (await ctx.get_data("smart_db_matcher", f"upgrade_q_{u_uid}", []) or []) if q.get("g_key") != g_key]
                await ctx.set_data("smart_db_matcher", f"upgrade_q_{u_uid}", u_q)

            await call.message.answer(
                f"✅ <b>কোয়ালিটি আপগ্রেড সম্পন্ন!</b>\n🎬 <b>#{vid.get('serial_num', 0):02d} {html.escape(vid.get('title', ''))}</b>\n➕ যুক্ত হয়েছে: <b>{html.escape(', '.join(added_lbls[:15]))}</b>",
                parse_mode="HTML"
            )
            if u_uid:
                await asyncio.sleep(0.8)
                await _show_next_upgrade_movie(int(u_uid))
            return

        lang_summary = sel_langs[0] if len(sel_langs) == 1 else (" / ".join(sel_langs[:2]) if sel_langs else "")
        await state.update_data(
            dbm_req_id=req_id, dbm_req_uid=match_doc.get("req_user_id"),
            dbm_req_title=match_doc.get("req_title", "Untitled"), dbm_lang_tag=lang_summary, dbm_parts=copied_parts,
            dbm_from_missing=bool(match_doc.get("from_missing")),
            dbm_missing_g_key=match_doc.get("missing_g_key", ""),
            dbm_missing_admin_uid=match_doc.get("missing_admin_uid") or call.from_user.id,
            dbm_missing_poster_url=match_doc.get("missing_poster_url", ""),
            dbm_missing_backdrop_url=match_doc.get("missing_backdrop_url", ""),
            dbm_thumb_choices=match_doc.get("thumb_choices") or [],
            dbm_tmdb_rating=match_doc.get("tmdb_rating") or 0
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎬 Movie", callback_data="dbm_type:movie"), InlineKeyboardButton(text="📺 Web Series", callback_data="dbm_type:series")],
            [InlineKeyboardButton(text="🎥 সাধারণ ভিডিও", callback_data="dbm_type:video"), InlineKeyboardButton(text="❌ বাতিল", callback_data="dbm_ign:" + req_id)]
        ])
        lang_txt = f"\n🗣️ ভাষা: <b>{html.escape(lang_summary)}</b>" if lang_summary else ""
        msg_txt = f"✅ <b>{len(copied_parts)}টি ইউনিক ফাইল</b> প্রস্তুত!{lang_txt}\n\nএটি কোন ধরনের কনটেন্ট?"
        if call.message.photo: await call.message.answer(msg_txt, parse_mode="HTML", reply_markup=kb)
        else: await call.message.edit_text(msg_txt, parse_mode="HTML", reply_markup=kb)

    @ctx.bot_router.callback_query(F.data.startswith("dbm_type:"))
    async def cb_dbm_type(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        ctype = call.data.split(":", 1)[1]
        await state.update_data(dbm_ctype=ctype, dbm_cat="", dbm_cat_name="", dbm_is18=False)
        cfg = await ctx.get_settings()
        cats = main_ns["get_cfg_categories"](cfg)
        btns, row = [], []
        for c in cats:
            row.append(InlineKeyboardButton(text=f"{'🔞 ' if c.get('is_18') else '📂 '}{c['name']}", callback_data=f"dbm_cat:{c['id']}"))
            if len(row) == 2: btns.append(row); row = []
        if row: btns.append(row)
        btns.append([InlineKeyboardButton(text="🟡 Skip Category", callback_data="dbm_cat:skip")])
        await call.message.edit_text("📂 <b>Category</b> সিলেক্ট করুন:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
        await call.answer()

    def _build_thumb_menu_kb(data: dict) -> InlineKeyboardMarkup:
        rows = []
        bd_url = str(data.get("dbm_missing_backdrop_url") or "").strip()
        p_url = str(data.get("dbm_missing_poster_url") or "").strip()
        choices = data.get("thumb_choices") or data.get("dbm_thumb_choices") or []

        if bd_url:
            rows.append([InlineKeyboardButton(text="🎞️ TMDB ১৬:৯ থাম্বনেইল ব্যবহার করুন", callback_data="dbm_use_tmdb_bd")])
        elif p_url:
            rows.append([InlineKeyboardButton(text="🖼️ TMDB পোস্টারটাই ব্যবহার করুন", callback_data="dbm_use_tmdb_thumb")])

        if len(choices) >= 2:
            rows.append([InlineKeyboardButton(text=f"🖼️ {len(choices)}টি থাম্বনেইল গ্যালারি দেখুন ও বাছাই করুন", callback_data="dbm_pick_gallery")])

        if p_url or bd_url:
            rows.append([InlineKeyboardButton(text="🎨 ১৬:৯ অটো-কার্ড বানান (YouTube সাইজ)", callback_data="dbm_make_16x9")])

        req_t = str(data.get("dbm_req_title") or "").strip()
        clean_search, _ = _extract_clean_movie_title(req_t, "", "")
        g_q = quote_plus(f"{clean_search or req_t} movie 16:9 thumbnail hd")
        google_url = f"https://www.google.com/search?tbm=isch&q={g_q}"
        rows.append([
            InlineKeyboardButton(text="🔍 Google-এ খুঁজুন", url=google_url),
            InlineKeyboardButton(text="🟡 Skip", callback_data="dbm_skip_thumb")
        ])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def _save_image_bytes_as_thumb(raw_bytes: bytes, title_hint: str = "thumb.jpg") -> tuple:
        proc_bytes = await asyncio.to_thread(main_ns["process_image_bytes_to_webp"], raw_bytes)
        thumb_url, fid, thumb_mid = "", "", None
        try:
            thumb_url = await main_ns["upload_to_any_cdn"](proc_bytes)
        except Exception:
            thumb_url = ""
        storage_id = main_ns.get("STORAGE_CHANNEL_ID")
        if storage_id:
            try:
                sent_p = await ctx.bot.send_photo(storage_id, photo=BufferedInputFile(raw_bytes, filename=title_hint))
                fid, thumb_mid = sent_p.photo[-1].file_id, sent_p.message_id
            except Exception:
                pass
        return thumb_url, fid, thumb_mid

    async def _download_image_bytes(url: str) -> bytes:
        if not url or not url.startswith(("http://", "https://")):
            return b""
        hdrs = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
        }
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=hdrs) as client:
                r = await client.get(url)
                ctype = (r.headers.get("content-type") or "").lower()
                if r.status_code == 200 and len(r.content) > 800 and ("image" in ctype or url.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
                    return r.content
                # Fallback verify via PIL in case server didn't send image content-type
                if r.status_code == 200 and len(r.content) > 800:
                    try:
                        from PIL import Image
                        Image.open(io.BytesIO(r.content)).verify()
                        return r.content
                    except Exception:
                        pass
        except Exception:
            pass
        return b""

    @ctx.bot_router.callback_query(F.data.startswith("dbm_cat:"))
    async def cb_dbm_cat(call: types.CallbackQuery, state: FSMContext):
        if call.from_user.id not in ctx.ADMIN_IDS: return
        cat_id = call.data.split(":", 1)[1]
        if cat_id != "skip":
            cfg = await ctx.get_settings()
            cat_obj = next((c for c in main_ns["get_cfg_categories"](cfg) if c.get("id") == cat_id), None)
            if cat_obj: await state.update_data(dbm_cat=cat_obj["id"], dbm_cat_name=cat_obj["name"], dbm_is18=bool(cat_obj.get("is_18", False)))

        data = await state.get_data()
        # If user request didn't fetch TMDB backdrops yet, fetch now!
        if not data.get("dbm_missing_backdrop_url") and not data.get("dbm_missing_poster_url"):
            tmdb_key = await _get_tmdb_key()
            if tmdb_key and data.get("dbm_req_title"):
                is_ser = (data.get("dbm_ctype") == "series")
                t_info = await _lookup_tmdb_poster(str(data.get("dbm_req_title")), "", tmdb_key, is_series=is_ser)
                if t_info:
                    await state.update_data(
                        dbm_missing_poster_url=t_info.get("poster_url") or "",
                        dbm_missing_backdrop_url=t_info.get("backdrop_url") or "",
                        dbm_thumb_choices=t_info.get("thumb_choices") or [],
                        dbm_tmdb_rating=t_info.get("rating") or 0
                    )
                    data = await state.get_data()

        await state.set_state(DbMatcherState.waiting_thumb)
        kb = _build_thumb_menu_kb(data)
        await call.message.edit_text(
            "🖼️ এখন মুভির <b>Thumbnail (১৬:৯ YouTube সাইজ)</b> সেট করুন:\n\n"
            "• সরাসরি গ্যালারি থেকে <b>ছবি পাঠান</b>, অথবা\n"
            "• Google থেকে কপি করা <b>ছবির লিংক (https://...) পেস্ট করুন</b>, অথবা\n"
            "• নিচের স্মার্ট অপশনগুলো থেকে ১ ক্লিকে বেছে নিন 👇",
            parse_mode="HTML", reply_markup=kb
        )
        await call.answer()

    async def _ask_title_step(target_msg, state: FSMContext, edit_mode: bool):
        data = await state.get_data()
        sug_title = str(data.get("dbm_req_title") or "Untitled").strip()
        lang_tag = str(data.get("dbm_lang_tag") or "").strip()
        await state.set_state(DbMatcherState.waiting_title)
        rows = []
        if lang_tag and lang_tag.lower() not in sug_title.lower():
            titled_with_lang = f"{sug_title} ({lang_tag})"
            rows.append([InlineKeyboardButton(text=f"✅ \"{titled_with_lang[:30]}\" ব্যবহার করুন", callback_data="dbm_use_title_lang")])
            rows.append([InlineKeyboardButton(text=f"📝 \"{sug_title[:28]}\" (ভাষা ছাড়া)", callback_data="dbm_use_req_title")])
        else:
            rows.append([InlineKeyboardButton(text=f"✅ \"{sug_title[:28]}\" ব্যবহার করুন", callback_data="dbm_use_req_title")])
        kb = InlineKeyboardMarkup(inline_keyboard=rows)
        lang_note = f"\n🗣️ ভাষা: <b>{html.escape(lang_tag)}</b>" if lang_tag else ""
        txt = f"✏️ এখন মুভির <b>Title</b> লিখুন{lang_note}\n(অথবা নিচের রেডি বাটনে চাপুন):"
        await (target_msg.edit_text(txt, parse_mode="HTML", reply_markup=kb) if edit_mode else target_msg.reply(txt, parse_mode="HTML", reply_markup=kb))

    async def _apply_url_as_thumb(target_msg, state: FSMContext, img_url: str, edit_mode: bool, label: str = "ছবি"):
        raw_bytes = await _download_image_bytes(img_url)
        thumb_url, fid, thumb_mid = "", "", None
        if raw_bytes:
            thumb_url, fid, thumb_mid = await _save_image_bytes_as_thumb(raw_bytes, "thumb.jpg")
        if not thumb_url and not fid:
            thumb_url = img_url
        await state.update_data(dbm_thumb=thumb_url or img_url, dbm_thumb_fid=fid, dbm_thumb_mid=thumb_mid)
        await _ask_title_step(target_msg, state, edit_mode=edit_mode)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_use_tmdb_bd")
    async def cb_dbm_use_tmdb_bd(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        bd_url = str(data.get("dbm_missing_backdrop_url") or data.get("dbm_missing_poster_url") or "").strip()
        if not bd_url:
            await call.answer("১৬:৯ থাম্বনেইল পাওয়া যায়নি!", show_alert=True); return
        await call.message.edit_text("⏳ TMDB ১৬:৯ থাম্বনেইল প্রসেসিং ও সেভ হচ্ছে...")
        await call.answer()
        await _apply_url_as_thumb(call.message, state, bd_url, edit_mode=True)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_use_tmdb_thumb")
    async def cb_dbm_use_tmdb_thumb(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        p_url = str(data.get("dbm_missing_poster_url") or "").strip()
        if not p_url:
            await call.answer("পোস্টার পাওয়া যায়নি!", show_alert=True); return
        await call.message.edit_text("⏳ TMDB পোস্টার প্রসেসিং ও সেভ হচ্ছে...")
        await call.answer()
        await _apply_url_as_thumb(call.message, state, p_url, edit_mode=True)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_make_16x9")
    async def cb_dbm_make_16x9(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        src_url = str(data.get("dbm_missing_poster_url") or data.get("dbm_missing_backdrop_url") or "").strip()
        if not src_url:
            await call.answer("ছবি পাওয়া যায়নি!", show_alert=True); return
        await call.message.edit_text("🎨 <b>১৬:৯ YouTube-সাইজ থাম্বনেইল</b> তৈরি ও সেভ হচ্ছে...", parse_mode="HTML")
        await call.answer()

        raw_bytes = await _download_image_bytes(src_url)
        if not raw_bytes:
            await call.message.edit_text("⚠️ সোর্স ছবি ডাউনলোড করা যায়নি! নিচের অপশন থেকে বেছে নিন:", reply_markup=_build_thumb_menu_kb(data))
            return
        try:
            card_bytes = await asyncio.to_thread(
                _generate_16x9_youtube_thumb,
                raw_bytes,
                str(data.get("dbm_req_title") or ""),
                float(data.get("dbm_tmdb_rating") or 0)
            )
            thumb_url, fid, thumb_mid = await _save_image_bytes_as_thumb(card_bytes, "yt_card_16x9.jpg")
            await state.update_data(dbm_thumb=thumb_url, dbm_thumb_fid=fid, dbm_thumb_mid=thumb_mid)
            try:
                await call.message.answer_photo(photo=BufferedInputFile(card_bytes, filename="preview.jpg"), caption="✅ <b>১৬:৯ অটো-কার্ড তৈরি হয়েছে!</b>", parse_mode="HTML")
            except Exception:
                pass
            await _ask_title_step(call.message, state, edit_mode=False)
        except Exception as ex:
            print(f"[SmartDB 16x9 Gen Error] {ex}")
            await _apply_url_as_thumb(call.message, state, src_url, edit_mode=True)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_pick_gallery")
    async def cb_dbm_pick_gallery(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        choices = list(data.get("dbm_thumb_choices") or [])
        if not choices:
            await call.answer("অতিরিক্ত থাম্বনেইল পাওয়া যায়নি!", show_alert=True); return
        await call.answer("⏳ গ্যালারি পাঠানো হচ্ছে...")
        await call.message.edit_text("⏳ ৪-৫টি থাম্বনেইল ডাউনলোড করে পাঠানো হচ্ছে...")

        dl_results = await asyncio.gather(*[_download_image_bytes(u) for u in choices[:5]])
        media, valid_urls = [], []
        for idx, (u, b) in enumerate(zip(choices[:5], dl_results)):
            if b:
                valid_urls.append(u)
                num_i = len(valid_urls)
                media.append(InputMediaPhoto(media=BufferedInputFile(b, filename=f"t{num_i}.jpg"), caption=f"🖼️ অপশন #{num_i}" if num_i == 1 else f"#{num_i}"))

        if not media:
            await call.message.edit_text("⚠️ ছবিগুলো লোড করা যায়নি। Google থেকে লিংক বা ছবি পাঠান:", reply_markup=_build_thumb_menu_kb(data))
            return

        await state.update_data(dbm_thumb_choices=valid_urls)
        try:
            await call.message.answer_media_group(media=media)
        except Exception:
            for i, u in enumerate(valid_urls, start=1):
                try: await call.message.answer_photo(photo=u, caption=f"🖼️ অপশন #{i}")
                except Exception: pass

        num_emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]
        pick_row = [InlineKeyboardButton(text=f"{num_emojis[i]} #{i+1}", callback_data=f"dbm_choose_thumb:{i}") for i in range(len(valid_urls))]
        kb_rows = [pick_row]
        if data.get("dbm_missing_poster_url") or data.get("dbm_missing_backdrop_url"):
            kb_rows.append([InlineKeyboardButton(text="🎨 ১৬:৯ অটো-কার্ড বানান", callback_data="dbm_make_16x9")])
        kb_rows.append([InlineKeyboardButton(text="🔙 ফিরে যান", callback_data="dbm_thumb_back"), InlineKeyboardButton(text="🟡 Skip", callback_data="dbm_skip_thumb")])
        await call.message.answer("👆 ওপরের ছবিগুলো থেকে পছন্দের <b>নম্বর বাটনে ক্লিক করুন</b> (অথবা Google থেকে ছবির লিংক পেস্ট করুন):", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_thumb_back")
    async def cb_dbm_thumb_back(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        await call.message.edit_text(
            "🖼️ <b>Thumbnail (১৬:৯)</b> অপশন বেছে নিন অথবা ছবি / ছবির লিংক পাঠান:",
            parse_mode="HTML", reply_markup=_build_thumb_menu_kb(data)
        )
        await call.answer()

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data.startswith("dbm_choose_thumb:"))
    async def cb_dbm_choose_thumb(call: types.CallbackQuery, state: FSMContext):
        idx = int(call.data.split(":", 1)[1])
        data = await state.get_data()
        choices = list(data.get("dbm_thumb_choices") or [])
        if idx >= len(choices):
            await call.answer("❌ অপশনটি পাওয়া যায়নি!", show_alert=True); return
        await call.message.edit_text(f"⏳ অপশন #{idx + 1} থাম্বনেইল প্রসেসিং ও সেভ হচ্ছে...")
        await call.answer()
        await _apply_url_as_thumb(call.message, state, choices[idx], edit_mode=True)

    @ctx.bot_router.callback_query(DbMatcherState.waiting_thumb, F.data == "dbm_skip_thumb")
    async def cb_dbm_skip_thumb(call: types.CallbackQuery, state: FSMContext):
        await state.update_data(dbm_thumb="", dbm_thumb_fid="", dbm_thumb_mid=None)
        await _ask_title_step(call.message, state, edit_mode=True); await call.answer()

    @ctx.bot_router.message(DbMatcherState.waiting_thumb, F.text)
    async def handle_dbm_thumb_url(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        txt = (message.text or "").strip()
        m_url = re.search(r"https?://\S+", txt)
        if not m_url:
            await message.reply("⚠️ অনুগ্রহ করে সরাসরি একটি <b>ছবি পাঠান</b> অথবা সঠিক <b>ছবির লিংক (https://...)</b> পেস্ট করুন!", parse_mode="HTML")
            return
        img_url = m_url.group(0).rstrip(".,;)>\"'")
        wait_m = await message.reply("⏳ লিংক থেকে ছবি ডাউনলোড ও WebP প্রসেসিং হচ্ছে...")
        raw_bytes = await _download_image_bytes(img_url)
        if not raw_bytes:
            await wait_m.edit_text("⚠️ এই লিংকে সরাসরি কোনো ছবি পাওয়া যায়নি! (Google Images-এ ছবির ওপর চেপে ধরে <b>Copy Image Link / Open Image</b> দিয়ে সরাসরি ছবির লিংক দিন অথবা ছবিটি সেভ করে পাঠান।)")
            return
        thumb_url, fid, thumb_mid = await _save_image_bytes_as_thumb(raw_bytes, "google_thumb.jpg")
        await state.update_data(dbm_thumb=thumb_url or img_url, dbm_thumb_fid=fid, dbm_thumb_mid=thumb_mid)
        await _ask_title_step(wait_m, state, edit_mode=True)

    @ctx.bot_router.message(DbMatcherState.waiting_thumb, F.photo | F.document)
    async def handle_dbm_thumb(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        if message.photo: fid, is_p = message.photo[-1].file_id, True
        elif message.document and (message.document.mime_type or "").startswith("image/"): fid, is_p = message.document.file_id, False
        else: await message.reply("⚠️ অনুগ্রহ করে একটি ছবি পাঠান অথবা Skip চাপুন।"); return
        wait_m = await message.reply("⏳ Thumbnail প্রসেসিং ও সেভ হচ্ছে...")
        try: thumb_url = await main_ns["process_and_upload_thumb"](fid)
        except Exception: thumb_url = ""
        storage_id, thumb_mid = main_ns.get("STORAGE_CHANNEL_ID"), None
        if storage_id:
            try:
                if is_p:
                    c = await ctx.bot.copy_message(storage_id, message.chat.id, message.message_id); thumb_mid = c.message_id
                else:
                    s = await ctx.bot.send_photo(storage_id, photo=fid); fid, thumb_mid = s.photo[-1].file_id, s.message_id
            except Exception: pass
        await state.update_data(dbm_thumb=thumb_url, dbm_thumb_fid=fid, dbm_thumb_mid=thumb_mid)
        await _ask_title_step(wait_m, state, edit_mode=True)

    async def _publish_final_movie(target_msg, state: FSMContext, title: str, edit_mode: bool):
        data = await state.get_data()
        req_id, req_uid = data.get("dbm_req_id", ""), data.get("dbm_req_uid")
        ctype, raw_parts = data.get("dbm_ctype", "movie"), data.get("dbm_parts") or []
        from_missing, m_g_key, m_admin_uid = bool(data.get("dbm_from_missing")), str(data.get("dbm_missing_g_key") or ""), data.get("dbm_missing_admin_uid")
        await state.clear()
        if not raw_parts:
            txt = "⚠️ কোনো ফাইল পাওয়া যায়নি!"
            await (target_msg.edit_text(txt) if edit_mode else target_msg.reply(txt)); return

        upsert_movie, clean_part, fmt_title = main_ns["upsert_movie_part"], main_ns["clean_part_for_db"], main_ns["format_part_title"]
        s_mode = ""
        if ctype == "movie":
            final_parts = []
            for p in raw_parts: final_parts, _, _ = upsert_movie(final_parts, clean_part({**p, "part_num": 1, "title": ""}), sort_parts=True)
        elif ctype == "series":
            final_parts, _, s_mode = _build_series_parts_clean(raw_parts)
        else:
            final_parts = []
            for i, p in enumerate(raw_parts, start=1):
                item = dict(p); item["part_num"] = i; item["title"] = fmt_title(ctype, i, item.get("quality", ""), item.get("file_size", 0))
                final_parts.append(clean_part(item))

        now = datetime.now(timezone.utc)
        last_v = await ctx.videos_col.find_one({"serial_num": {"$exists": True}}, sort=[("serial_num", -1)])
        next_serial = (last_v["serial_num"] + 1) if last_v else 1
        doc = {
            "serial_num": next_serial, "title": title, "content_type": ctype,
            "series_mode": s_mode if ctype == "series" else "",
            "category": data.get("dbm_cat", ""), "category_name": data.get("dbm_cat_name", ""),
            "is_18": bool(data.get("dbm_is18", False)), "thumbnail": data.get("dbm_thumb", ""),
            "thumb_file_id": data.get("dbm_thumb_fid", ""), "thumb_msg_id": data.get("dbm_thumb_mid"),
            "parts": final_parts, "protect_content": False, "is_published": True,
            "views": 0, "repost_count": 0, "last_viewed_at": now, "created_at": now, "original_created_at": now
        }
        res = await ctx.videos_col.insert_one(doc)
        vid_id = str(res.inserted_id); doc["_id"] = res.inserted_id; ctx.clear_feed_cache()
        try: await main_ns["send_channel_notification"](doc)
        except Exception: pass

        if req_id:
            match_doc = await ctx.get_data("smart_db_matcher", f"match_{req_id}")
            if match_doc: match_doc["status"] = "done"; await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
            if ObjectId.is_valid(req_id): await requests_col.delete_one({"_id": ObjectId(req_id)})

        _, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
        if p_cfg.get("notify_requester", True) and req_uid and ctx.mini_app_url:
            try:
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🟢 এখনই দেখুন (Watch Now)", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={vid_id}"))]])
                await ctx.bot.send_message(int(req_uid), f"🎉 <b>সুখবর! আপনার রিকোয়েস্ট করা মুভিটি আপলোড হয়েছে!</b>\n\n🎬 <b>#{next_serial:02d} {html.escape(title)}</b>", parse_mode="HTML", reply_markup=kb)
            except Exception: pass

        done_txt = f"🎉 <b>সফলভাবে পোস্ট হয়েছে!</b>\n\n🎬 <b>#{next_serial:02d} {html.escape(title)}</b>\n📦 মোট ফাইল: <b>{len(final_parts)} টি</b>"
        await (target_msg.edit_text(done_txt, parse_mode="HTML") if edit_mode else target_msg.reply(done_txt, parse_mode="HTML"))

        if from_missing and m_admin_uid:
            queue = list(await ctx.get_data("smart_db_matcher", f"missing_q_{m_admin_uid}", []) or [])
            queue = [q for q in queue if q.get("g_key") != m_g_key] if m_g_key else queue[1:]
            await ctx.set_data("smart_db_matcher", f"missing_q_{m_admin_uid}", queue)
            await asyncio.sleep(0.8)
            await _show_next_missing_movie(int(m_admin_uid))

    @ctx.bot_router.callback_query(DbMatcherState.waiting_title, F.data == "dbm_use_title_lang")
    async def cb_dbm_use_title_lang(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        sug, lt = str(data.get("dbm_req_title") or "Untitled").strip(), str(data.get("dbm_lang_tag") or "").strip()
        title = f"{sug} ({lt})" if (lt and lt.lower() not in sug.lower()) else sug
        await _publish_final_movie(call.message, state, title, edit_mode=True); await call.answer()

    @ctx.bot_router.callback_query(DbMatcherState.waiting_title, F.data == "dbm_use_req_title")
    async def cb_dbm_use_req_title(call: types.CallbackQuery, state: FSMContext):
        data = await state.get_data()
        await _publish_final_movie(call.message, state, str(data.get("dbm_req_title") or "Untitled").strip(), edit_mode=True); await call.answer()

    @ctx.bot_router.message(DbMatcherState.waiting_title, F.text)
    async def handle_dbm_title_text(message: types.Message, state: FSMContext):
        if message.from_user.id not in ctx.ADMIN_IDS: return
        title = message.text.strip()
        if len(title) < 2: await message.reply("⚠️ সঠিক টাইটেল লিখুন!"); return
        await _publish_final_movie(message, state, title, edit_mode=False)

    # ---------------- BACKGROUND REQUEST WATCHER (EVERY 5s) ----------------
    async def _send_admin_alert(poster_url: str, txt: str, kb: InlineKeyboardMarkup):
        for aid in ctx.ADMIN_IDS:
            try:
                if poster_url: await ctx.bot.send_photo(aid, photo=poster_url, caption=txt[:1000], parse_mode="HTML", reply_markup=kb)
                else: await ctx.bot.send_message(aid, text=txt, parse_mode="HTML", reply_markup=kb)
            except Exception:
                try: await ctx.bot.send_message(aid, text=txt, parse_mode="HTML", reply_markup=kb)
                except Exception: pass

    async def _request_watcher_loop():
        await asyncio.sleep(5)
        while True:
            try:
                enabled, p_cfg = await ctx.get_plugin_config("smart_db_matcher")
                if enabled:
                    exp_mins = int(p_cfg.get("auto_expire_minutes") or 0)
                    if exp_mins > 0:
                        await requests_col.delete_many({"dbm_checked": True, "created_at": {"$lte": datetime.now(timezone.utc) - timedelta(minutes=exp_mins)}})
                    new_reqs = await requests_col.find({"dbm_checked": {"$ne": True}}).sort("created_at", -1).limit(5).to_list(5)
                    cfg = await ctx.get_settings() if new_reqs else None
                    for req in new_reqs:
                        r_title, r_uid, r_name, poster_url, tmdb_rating, req_id = (req.get("title") or "").strip(), req.get("user_id"), req.get("name", "User"), (req.get("poster_url") or "").strip(), req.get("tmdb_rating") or 0, str(req["_id"])
                        await requests_col.update_one({"_id": req["_id"]}, {"$set": {"dbm_checked": True}})
                        if len(r_title) < 2: continue
                        await ctx.set_data("smart_db_matcher", f"reqmeta_{req_id}", {"user_id": r_uid, "name": r_name, "title": r_title})

                        _, parsed_yr, clean_name, raw_no_yr = _parse_missing_filter(r_title)
                        already_live = await _find_matching_live_video(clean_name or raw_no_yr or r_title, parsed_yr, only_published=True, strip_noise=True)
                        if already_live:
                            if p_cfg.get("notify_requester", True) and r_uid and ctx.mini_app_url:
                                try:
                                    kb_u = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎬 এখনই দেখুন", web_app=WebAppInfo(url=f"{ctx.mini_app_url}?vid={str(already_live['_id'])}"))]])
                                    await ctx.bot.send_message(int(r_uid), f"💡 <b>{html.escape(already_live['title'])}</b> ইতিমধ্যেই আমাদের অ্যাপে রয়েছে! 👇", parse_mode="HTML", reply_markup=kb_u)
                                except Exception: pass
                            kb_a = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"), InlineKeyboardButton(text="✅ ডান / রিমুভ", callback_data=f"dbm_done:{req_id}")]])
                            await _send_admin_alert(poster_url, f"📩 <b>নতুন মুভি রিকোয়েস্ট:</b>\n👤 {html.escape(r_name)} (<code>{r_uid}</code>)\n🎬 <b>{html.escape(r_title)}</b>\n\n💡 <i>অ্যাপে পাওয়া গেছে ও ইউজারকে পাঠানো হয়েছে।</i>", kb_a)
                            continue

                        matches, req_lang = await _search_index_for_title(r_title, p_cfg, cfg)
                        rate_line = f" • ⭐ {tmdb_rating}" if tmdb_rating else ""
                        if matches:
                            db_chs = _get_configured_channel_ids(p_cfg)
                            full_m = await _pull_all_series_episodes(clean_name or raw_no_yr or r_title, matches, db_chs, year_hint=parsed_yr)
                            files_data = _serialize_matched_files(full_m, max_items=80)
                            match_doc = {"req_id": req_id, "req_user_id": r_uid, "req_user_name": r_name, "req_title": r_title, "req_lang": req_lang, "missing_poster_url": poster_url, "tmdb_rating": tmdb_rating, "files": files_data, "selected": list(range(len(files_data))), "vpage": 0, "status": "pending"}
                            await ctx.set_data("smart_db_matcher", f"match_{req_id}", match_doc)
                            await requests_col.update_one({"_id": req["_id"]}, {"$set": {"dbm_match_count": len(files_data)}})
                            langs_found = ", ".join(dict.fromkeys(f["lang_badge"] for f in files_data if f.get("lang_badge")))
                            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"🔍 ভাষা ও ফাইল যাচাই ({len(files_data)} টি)", callback_data=f"dbm_open:{req_id}")], [InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"), InlineKeyboardButton(text="❌ ডিলিট", callback_data=f"dbm_ign:{req_id}")]])
                            alert_txt = f"📩 <b>নতুন মুভি রিকোয়েস্ট ম্যাচ পাওয়া গেছে!</b>\n\n👤 <b>{html.escape(r_name)}</b> (<code>{r_uid}</code>)\n🎬 <b>{html.escape(r_title)}</b>{rate_line}\n📦 পাওয়া গেছে: <b>{len(files_data)}টি ইউনিক Video ফাইল</b>\n🗣️ ভাষা: <b>{html.escape(langs_found or '❓ অজানা')}</b>"
                        else:
                            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💬 রিপ্লাই দিন", callback_data=f"dbm_rep:{req_id}"), InlineKeyboardButton(text="🔄 আবার খুঁজুন", callback_data=f"dbm_recheck:{req_id}")], [InlineKeyboardButton(text="✅ ডান / মুছে দিন", callback_data=f"dbm_done:{req_id}")]])
                            alert_txt = f"📩 <b>নতুন মুভি রিকোয়েস্ট এসেছে!</b>\n\n👤 <b>{html.escape(r_name)}</b> (<code>{r_uid}</code>)\n🎬 <b>{html.escape(r_title)}</b>{rate_line}\n⚠️ ডাটাবেস ইনডেক্সে এই মুভিটি এখনো নেই।"
                        await _send_admin_alert(poster_url, alert_txt, kb)
            except Exception as e:
                print(f"[SmartDB Watcher Error] {e}")
            await asyncio.sleep(5)

    setup._start_scan_bg = _start_scan_bg
    setup._watcher_fn = _request_watcher_loop
    setup._index_col = index_col

async def get_client_widget(user_doc: dict, cfg: dict, p_cfg: dict):
    widget_html = """
    <button id="plgDbmReqListBtn" class="w-full py-3 rounded-2xl glass border border-purple-400/35 text-xs font-bold text-purple-300 active:scale-[0.98] transition">
      📋 সব মুভি রিকোয়েস্ট লিস্ট দেখুন
    </button>
    """
    widget_script = """
    async function openDbmRequestListModal() {
      VVPlugin.openModal('📋 রিকোয়েস্ট লিস্ট', '<p class="text-xs text-gray-400 text-center py-6">লোড হচ্ছে...</p>');
      try {
        const res = await VVPlugin.api('/api/p/smart_db_matcher/requests');
        const items = res.items || [];
        const isAdm = Boolean(res.is_admin);
        const expNote = res.auto_expire_minutes > 0 ? `<div class="text-[10px] text-amber-300 bg-amber-500/10 border border-amber-400/20 px-2.5 py-1.5 rounded-xl">⏳ রিকোয়েস্টগুলো ${res.auto_expire_minutes} মিনিট পর অটোমেটিক ক্লিয়ার হয়</div>` : '';
        const admClearAll = (isAdm && items.length) ? `<button id="dbmAdmClearAllBtn" class="w-full py-2 rounded-xl bg-rose-500/20 border border-rose-400/35 text-rose-300 text-xs font-bold">🧹 সব রিকোয়েস্ট ক্লিয়ার করুন</button>` : '';
        const rows = items.length ? items.map(r => `
          <div class="p-2.5 rounded-xl bg-black/40 border border-white/10 flex items-center justify-between gap-2.5">
            ${r.poster_url ? `<img src="${VVPlugin.esc(r.poster_url)}" class="w-9 h-12 rounded-lg object-cover shrink-0 border border-white/10"/>` : ''}
            <div class="min-w-0 flex-1">
              <div class="text-xs font-bold text-white truncate">🎬 ${VVPlugin.esc(r.title)}</div>
              <div class="text-[10px] text-gray-400">👤 ${VVPlugin.esc(r.name)} • ${VVPlugin.esc(r.age)}${r.matched > 0 ? ` • <span class="text-emerald-400">📦 ${r.matched} টি ম্যাচ</span>` : ''}</div>
            </div>
            ${isAdm ? `<button data-dbm-del="${VVPlugin.esc(r.id)}" class="px-2 py-1 rounded-lg bg-rose-500/20 text-rose-300 text-[11px] font-bold shrink-0">🗑️</button>` : ''}
          </div>
        `).join('') : '<p class="text-xs text-gray-400 text-center py-6">বর্তমানে কোনো পেন্ডিং রিকোয়েস্ট নেই।</p>';

        const body = document.getElementById('pluginModalBody');
        if (!body) return;
        body.innerHTML = `${expNote}${admClearAll}<div class="space-y-2 max-h-64 overflow-y-auto">${rows}</div><button id="dbmNewReqFromListBtn" class="w-full py-2.5 rounded-xl bg-gradient-to-r from-purple-500 to-pink-500 text-white text-xs font-bold">+ নতুন মুভি রিকোয়েস্ট করুন</button>`;
        if (isAdm) {
          const clrBtn = document.getElementById('dbmAdmClearAllBtn');
          if (clrBtn) clrBtn.onclick = async () => { await VVPlugin.api('/api/p/smart_db_matcher/requests/clear', 'POST', { initData: window.Telegram.WebApp.initData, req_id: 'all' }); VVPlugin.showToast('সব রিকোয়েস্ট ক্লিয়ার হয়েছে!', 'success'); openDbmRequestListModal(); };
          body.querySelectorAll('[data-dbm-del]').forEach(b => { b.onclick = async () => { await VVPlugin.api('/api/p/smart_db_matcher/requests/clear', 'POST', { initData: window.Telegram.WebApp.initData, req_id: b.getAttribute('data-dbm-del') }); openDbmRequestListModal(); }; });
        }
        const addBtn = document.getElementById('dbmNewReqFromListBtn');
        if (addBtn) addBtn.onclick = () => { VVPlugin.closeModal(); if (typeof openRequestModal === 'function') openRequestModal(); };
      } catch (e) { VVPlugin.showToast(e.message, 'error'); }
    }
    const profBtn = document.getElementById('plgDbmReqListBtn');
    if (profBtn) profBtn.onclick = openDbmRequestListModal;
    const reqCard = document.querySelector('#requestModal .glass');
    if (reqCard && !document.getElementById('dbmReqModalListBtn')) {
      const listBtn = document.createElement('button');
      listBtn.id = 'dbmReqModalListBtn';
      listBtn.className = 'w-full py-2.5 rounded-2xl bg-white/10 border border-white/10 text-xs font-bold text-cyan-300 active:scale-[0.98] transition';
      listBtn.innerText = '📋 পেন্ডিং রিকোয়েস্ট লিস্ট দেখুন';
      listBtn.onclick = () => { if (typeof goBackOneStep === 'function') goBackOneStep(); setTimeout(openDbmRequestListModal, 120); };
      reqCard.appendChild(listBtn);
    }
    """
    return {"slot": "profile_tools", "html": widget_html, "script": widget_script}

async def on_startup(ctx):
    index_col = setup._index_col
    try:
        await index_col.create_index([("channel_id", 1), ("message_id", 1)], unique=True)
        await index_col.create_index("search_text")
        await index_col.create_index("year")
        await index_col.create_index([("search_text", "text")], name="search_text_txt")
    except Exception:
        pass

    asyncio.create_task(setup._watcher_fn())

    job = await ctx.get_data("smart_db_matcher", "scan_job", {})
    if isinstance(job, dict) and job.get("active") and job.get("cur_id", 1) <= job.get("end_id", 0):
        print(f"[SmartDB] Resuming channel scan {job.get('channel_id')} from #{job.get('cur_id')}")
        setup._start_scan_bg(job)
