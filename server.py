#!/usr/bin/env python3
"""Noah post-call write-back: Bland webhook -> GoHighLevel contact, note, Clint task.

Secrets come only from environment variables. Never log tokens or full phone numbers.
Does not move opportunity stages and never messages the seller.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
GHL_BASE = "https://services.leadconnectorhq.com"
GHL_VERSION = "2021-07-28"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
NOAH_NUMBER_DEFAULT = "+19314633018"
TRANSCRIPT_EXCERPT_CHARS = 1800

# Existing AcreVista contact fields only. Do not add or invent IDs.
# Never write offer-pipeline money fields (Est Retail, Std Offer 45%, Max 55%,
# Resale 85%, Clint Verbal Cap, Offer Approval, Comp Status).
FIELD_IDS = {
    "motivation": "7hGXxVN9czAPM1GuFYzf",
    "asking_price": "Yq1zg9tzIb67lVdV2496",
    "call_summary": "d99IGhSTrsujOyO7rL5A",
    "phone_2": "MBTQiFDOQYuvxDx0EhyV",
    "purchase_date": "bgi4ANqL246KDDgsZoBy",
    "property_address": "PkA1tDjcIEK85oYR5gMi",
    "county": "sReAPqGdNxkUbUDoTuUF",
    "property_state": "15MG6LKHeMY3QjMemDDa",
    "acres": "6aTESW4YjyW7SyfwM9Ba",
    "apn": "BCo6ThqHpm8O5pi0bOaA",
}

US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def cfg() -> dict[str, str]:
    token = os.environ.get("GHL_PIT_TOKEN") or ""
    if not token:
        raise RuntimeError("GHL_PIT_TOKEN is not set")
    return {
        "token": token,
        "location_id": os.environ.get("GHL_LOCATION_ID", "zSYTVvDLgKPWZZ3YPv2Q"),
        "clint_user_id": os.environ.get("GHL_CLINT_USER_ID", "JOVWPRsX1YFDGdYaxYAb"),
        "webhook_secret": os.environ.get("BLAND_WEBHOOK_SECRET") or "",
        "bland_api_key": os.environ.get("BLAND_API_KEY") or "",
        "noah_number": normalize_phone(os.environ.get("NOAH_PHONE_NUMBER", NOAH_NUMBER_DEFAULT))
        or NOAH_NUMBER_DEFAULT,
    }


def normalize_phone(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    # NANP: area code and exchange cannot start with 0 or 1. This also
    # rejects APN digit strings such as 0011634784.
    if len(digits) == 10 and digits[0] not in "01" and digits[3] not in "01":
        return "+1" + digits
    return None


def last10(phone: str | None) -> str | None:
    if not phone:
        return None
    d = re.sub(r"\D", "", phone)
    return d[-10:] if len(d) >= 10 else None


def is_555_test_phone(phone: str | None) -> bool:
    d = last10(phone)
    return bool(d and d.startswith("555"))


# Never store AcreVista's own lines as the seller's callback. Compare last-10 digits.
COMPANY_PHONES = {
    "6156696149",  # AcreVista office
    "9314633018",  # Noah inbound
    "9313693316",  # Clint
    "9313454493",  # Dustin
}


def is_company_phone(phone: str | None) -> bool:
    d = last10(phone)
    return bool(d and d in COMPANY_PHONES)


def mask_phone(phone: str | None) -> str:
    d = re.sub(r"\D", "", phone or "")
    if len(d) < 4:
        return "***"
    return f"***{d[-4:]}"


def ghl_request(method: str, path: str, token: str, body: Any | None = None) -> tuple[int, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Version": GHL_VERSION,
        "Accept": "application/json",
        "User-Agent": UA,
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(GHL_BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
    parsed: Any = None
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"_non_json": True, "bytes": len(raw)}
    return status, parsed


def bland_get_call(call_id: str, api_key: str) -> dict[str, Any] | None:
    if not call_id or not api_key:
        return None
    headers = {"Authorization": api_key, "Accept": "application/json", "User-Agent": UA}
    req = urllib.request.Request(
        f"https://api.bland.ai/v1/calls/{urllib.parse.quote(call_id)}",
        headers=headers,
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError):
        log(f"optional Bland call fetch failed for {call_id}")
        return None
    if isinstance(data, dict):
        return data.get("call") if isinstance(data.get("call"), dict) else data
    return None


def unwrap_payload(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {}
    for key in ("data", "payload", "call", "event"):
        inner = body.get(key)
        if isinstance(inner, dict) and (
            inner.get("call_id") or inner.get("c_id") or inner.get("concatenated_transcript") or inner.get("from")
        ):
            merged = dict(inner)
            for k, v in body.items():
                if k not in merged:
                    merged[k] = v
            return merged
    return body


def seller_phone(payload: dict[str, Any], noah_number: str) -> str | None:
    frm = normalize_phone(payload.get("from") or payload.get("from_number"))
    to = normalize_phone(payload.get("to") or payload.get("to_number"))
    inbound = payload.get("inbound")
    if inbound is None:
        inbound = to == noah_number
    if inbound:
        phone = frm if frm != noah_number else None
    else:
        phone = to if to != noah_number else frm
        if phone == noah_number:
            phone = None
    return phone


def is_completed(payload: dict[str, Any]) -> bool:
    status = str(payload.get("status") or payload.get("queue_status") or payload.get("call_status") or "").lower()
    if status in {"queued", "in-progress", "in_progress", "ringing", "allocated", "started"}:
        return False
    if payload.get("completed") is False and not payload.get("concatenated_transcript") and not payload.get("summary"):
        return False
    return True


def is_test_payload(payload: dict[str, Any], phone: str | None) -> bool:
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    if meta.get("test") or meta.get("is_test") or str(meta.get("tag") or "").lower().find("test") >= 0:
        return True
    call_id = str(payload.get("call_id") or payload.get("c_id") or "")
    if call_id.lower().startswith("test-") or "test-delete" in call_id.lower() or "-replay" in call_id.lower():
        return True
    if meta.get("replay"):
        return True
    name = " ".join(
        str(x or "")
        for x in (
            payload.get("first_name"),
            payload.get("last_name"),
            payload.get("name"),
            (payload.get("variables") or {}).get("first_name") if isinstance(payload.get("variables"), dict) else "",
        )
    ).lower()
    if "test - delete" in name or name.strip() in {"test delete", "test"}:
        return True
    return is_555_test_phone(phone)


def seller_turns(payload: dict[str, Any]) -> list[str]:
    """Return only the seller/user utterances. Never include assistant lines."""
    turns: list[str] = []
    raw = payload.get("transcripts") or payload.get("transcript")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            who = str(item.get("user") or item.get("speaker") or item.get("role") or item.get("id") or "").lower()
            if who in {"assistant", "agent", "bot", "ai", "noah", "system"}:
                continue
            if who in {"user", "human", "seller", "caller", "customer"} or (who and who not in {"assistant"}):
                # Some payloads omit a role and only label assistant; skip empty.
                text = (item.get("text") or item.get("content") or item.get("message") or "").strip()
                if text and who in {"user", "human", "seller", "caller", "customer"}:
                    turns.append(text)
    if not turns:
        concat = payload.get("concatenated_transcript") or ""
        if isinstance(payload.get("transcript"), str) and not concat:
            concat = payload.get("transcript") or ""
        for m in re.finditer(r"(?im)^\s*user\s*:\s*(.+?)(?=\n\s*(?:user|assistant)\s*:|\Z)", concat):
            text = m.group(1).strip()
            if text:
                turns.append(text)
        if not turns and concat:
            # Single-line "user: ... assistant: ..." form
            for m in re.finditer(r"(?i)\buser\s*:\s*(.+?)(?=\s*(?:user|assistant)\s*:|\Z)", concat):
                text = m.group(1).strip()
                if text:
                    turns.append(text)
    return turns


def seller_text(payload: dict[str, Any]) -> str:
    return "\n".join(seller_turns(payload))


def text_blob(payload: dict[str, Any], seller_only: bool = True) -> str:
    if seller_only:
        parts = [seller_text(payload)]
        # Structured analysis/variables are not assistant speech; include when present.
        analysis = payload.get("analysis")
        if isinstance(analysis, dict):
            try:
                parts.append(json.dumps(analysis))
            except (TypeError, ValueError):
                parts.append(str(analysis))
        return "\n".join(p for p in parts if p)
    parts = [
        payload.get("summary") or "",
        payload.get("concatenated_transcript") or payload.get("transcript") or "",
    ]
    analysis = payload.get("analysis")
    if isinstance(analysis, dict):
        try:
            parts.append(json.dumps(analysis))
        except (TypeError, ValueError):
            parts.append(str(analysis))
    elif isinstance(analysis, str):
        parts.append(analysis)
    return "\n".join(p for p in parts if p)


def analysis_value(payload: dict[str, Any], *keys: str) -> str | None:
    sources: list[Any] = []
    # Prefer structured extraction when Bland provided it. Skip metadata (it holds agent_name).
    for cand in (payload.get("analysis"), payload.get("extracted_data"), payload.get("variables")):
        if isinstance(cand, dict):
            sources.append(cand)
            inner = cand.get("answers") or cand.get("extracted") or cand.get("data")
            if isinstance(inner, dict):
                sources.append(inner)
    wanted = {k.lower().replace(" ", "_") for k in keys}
    skip_var_keys = {
        "from", "to", "now", "now_utc", "short_from", "short_to", "call_id", "phone_number",
        "language", "timestamp", "timezone", "direction", "media_plane", "media_plane_node",
        "agent_name",
    }
    for src in sources:
        for k, v in src.items():
            nk = str(k).lower().replace(" ", "_")
            if nk in skip_var_keys:
                continue
            if nk in wanted and v not in (None, "", [], {}):
                return str(v).strip()
    return None


def first_match(pattern: str, text: str, flags: int = re.I) -> str | None:
    m = re.search(pattern, text, flags)
    if not m:
        return None
    val = (m.group(1) if m.lastindex else m.group(0)).strip()
    val = re.sub(r"[\s]+", " ", val).strip(" .,:;")
    return val or None


def call_datetime(payload: dict[str, Any]) -> datetime:
    """Call start in America/New_York. Used so relative times and 'today' follow the call date."""
    candidates = [
        payload.get("started_at"),
        payload.get("start_time"),
        payload.get("created_at"),
        (payload.get("variables") or {}).get("timestamp") if isinstance(payload.get("variables"), dict) else None,
    ]
    for raw in candidates:
        if not raw:
            continue
        text = str(raw).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ET)
        return dt.astimezone(ET)
    return datetime.now(ET)


WORD_ONES = {
    "zero": 0, "oh": 0, "nought": 0,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
WORD_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
WORD_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
AGENT_NAME_BLOCKLIST = {"noah", "acre", "vista", "clint", "acrevista"}
NAME_NOISE = {
    "yeah", "yes", "yep", "yup", "hi", "hello", "hey", "this", "it's", "its",
    "ok", "okay", "right", "correct", "thanks", "thank", "bye", "goodbye",
    "no", "nope", "nah", "um", "uh", "hmm", "mhmm",
}


_UNIQUE_COUNTIES: dict[str, str] | None = None
_COUNTY_SUFFIX = re.compile(
    r"\s+(county|parish|borough|census area|municipality|city and borough)$",
    re.I,
)
_COUNTY_NAME_STOP = {
    "on", "the", "a", "an", "in", "of", "our", "your", "this", "that",
    "road", "rd", "hwy", "highway", "route", "cr", "county", "its", "it's",
}


def unique_counties() -> dict[str, str]:
    global _UNIQUE_COUNTIES
    if _UNIQUE_COUNTIES is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unique_counties.json")
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            _UNIQUE_COUNTIES = {str(k).lower(): str(v).upper() for k, v in data.items()} if isinstance(data, dict) else {}
        except OSError:
            _UNIQUE_COUNTIES = {}
    return _UNIQUE_COUNTIES


def county_state(county: str | None) -> str | None:
    if not county:
        return None
    key = _COUNTY_SUFFIX.sub("", county.strip()).strip().lower()
    return unique_counties().get(key)


def fallback_property_text(payload: dict[str, Any]) -> str:
    """Summary plus assistant lines that state location — not used for name or callback phone."""
    parts: list[str] = []
    summary = (payload.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    transcripts = payload.get("transcripts") or payload.get("transcript") or []
    if isinstance(transcripts, list):
        for item in transcripts:
            if not isinstance(item, dict):
                continue
            who = str(item.get("user") or item.get("speaker") or item.get("role") or item.get("id") or "").lower()
            text = str(item.get("text") or item.get("content") or "").strip()
            if not text:
                continue
            if who in {"assistant", "agent", "bot", "ai"} or who == "false":
                if re.search(r"county|acre|state|california|florida|texas|tennessee", text, re.I):
                    parts.append(text)
    return "\n".join(parts)


def parse_county_name(text: str) -> str | None:
    if not text:
        return None
    patterns = [
        r"\b(?:in|of)\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2})\s+County\b",
        r"\bcounty\s+(?:is|as)\s+([A-Za-z][A-Za-z .'-]{1,40}?)(?:\s+county)?\b",
        r"\bI have the county as\s+([A-Za-z][A-Za-z .'-]{1,40}?)(?:[.?,]|$)",
        r"\b([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2})\s+County\b",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text, re.I):
            name = _COUNTY_SUFFIX.sub("", m.group(1).strip()).strip(" ,.")
            if not name or name.lower() in _COUNTY_NAME_STOP:
                continue
            if name.lower() in {"road", "route", "highway"}:
                continue
            return name.title()
    return None


def looks_like_email_utterance(text: str) -> bool:
    if re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I):
        return True
    if re.search(r"\b(at|@)\s+\w+\s*([.]|dot)\s*(com|net|org|edu|co|io|yahoo|gmail|hotmail|outlook)\b", text, re.I):
        return True
    if re.search(r"\b(gmail|yahoo|hotmail|outlook|icloud|aol)\s*([.]|dot)?\s*com\b", text, re.I):
        return True
    return False


def is_price_utterance(text: str) -> bool:
    """True when a turn is about a selling price, not a phone, APN, email, or address."""
    if not text or looks_like_email_utterance(text):
        return False
    if re.search(r"\b(apn|parcel)\b", text, re.I):
        return False
    digits = spoken_digit_string(text)
    if len(digits) >= 10:
        return False
    if re.search(r"\b(ask|asking|price|ballpark|dollars?|thousand|\$|per acre)\b", text, re.I):
        return True
    tokens = _tokenize_words(text)
    if not tokens:
        return False
    filler = {
        "yeah", "yes", "yep", "ok", "okay", "its", "it's", "it", "is", "about",
        "like", "around", "just", "my", "the", "a", "an", "i", "id", "i'd",
        "say", "maybe", "probably", "looking", "for", "want", "would", "take",
        "dollars", "dollar", "bucks", "thousand", "k", "and",
    }
    numberish = set(WORD_ONES) | set(WORD_TENS) | set(WORD_SCALES) | {"point", "hundred"}
    if all(tok in filler or tok in numberish or re.fullmatch(r"\d+(?:\.\d+)?", tok) or tok in {"k"} for tok in tokens):
        # Must contain at least one number word or digit, and not be a tiny acreage-only "ten"
        has_num = any(tok in numberish or re.fullmatch(r"\d+(?:\.\d+)?", tok) for tok in tokens)
        return bool(has_num)
    return False


def _tokenize_words(text: str) -> list[str]:
    text = text.lower().replace("o'clock", " ").replace("oclock", " ")
    text = text.replace("-", " ").replace(".", " ").replace(",", " ")
    return [t for t in re.split(r"[^a-z0-9]+", text) if t]


def spoken_digit_string(text: str) -> str:
    """Turn 'six one five six six nine' or mixed digits into a digit string."""
    out: list[str] = []
    for tok in _tokenize_words(text):
        if tok.isdigit():
            out.append(tok)
        elif tok in WORD_ONES and WORD_ONES[tok] <= 9:
            out.append(str(WORD_ONES[tok]))
        elif tok == "o":
            out.append("0")
    return "".join(out)


def words_to_int(text: str) -> int | None:
    tokens = _tokenize_words(text)
    if not tokens:
        return None
    if tokens == ["a"]:
        return None
    total = 0
    current = 0
    used = False
    for tok in tokens:
        if tok in WORD_ONES:
            current += WORD_ONES[tok]
            used = True
        elif tok in WORD_TENS:
            current += WORD_TENS[tok]
            used = True
        elif tok in WORD_SCALES:
            scale = WORD_SCALES[tok]
            if current == 0:
                current = 1
            current *= scale
            if scale >= 1000:
                total += current
                current = 0
            used = True
        elif tok.isdigit():
            current += int(tok)
            used = True
        elif tok in {"and", "a", "dollars", "dollar", "bucks"}:
            continue
        else:
            return None
    if not used:
        return None
    return total + current


def parse_asking_price(text: str, *, require_context: bool = False) -> str | None:
    if not text:
        return None
    if require_context and not is_price_utterance(text) and "$" not in text:
        return None
    if looks_like_email_utterance(text):
        return None
    # Explicit currency or thousands first: $149,900 / 179.9k
    m = re.search(r"\$\s*([\d,]+(?:\.\d+)?)\s*(k|thousand)?\b", text, re.I)
    if not m:
        m = re.search(r"\b([\d,]+(?:\.\d+)?)\s*(k|thousand)\b", text, re.I)
    if m and re.search(r"\d", m.group(1)):
        num = float(m.group(1).replace(",", ""))
        if m.group(2):
            num *= 1000
        if 1000 <= num <= 50_000_000:
            return str(int(num) if num == int(num) else num)

    # A turn that is just a written number (149900 / 149,900)
    compact = text.strip().rstrip(".")
    if re.fullmatch(r"\$?\s*[\d,]+(?:\.\d+)?\s*(k|thousand)?", compact, re.I):
        num_s = re.sub(r"[^\d.]", "", compact)
        try:
            num = float(num_s)
        except ValueError:
            num = 0
        if re.search(r"k|thousand", compact, re.I):
            num *= 1000
        if 1000 <= num <= 50_000_000:
            return str(int(num) if num == int(num) else num)

    # Standard spoken: "one hundred seventy-nine thousand nine hundred"
    # Only when the turn is a number phrase, not "three hundred foot" of frontage.
    if not re.search(r"\b(foot|feet|frontage|acres?|miles?|hours?|years?)\b", text, re.I):
        scaled = words_to_int(text)
        if scaled is not None and 1000 <= scaled <= 50_000_000:
            return str(scaled)

    # Real-estate shorthand: "one forty nine nine" / "one seventy-nine nine" -> 149,900 / 179,900
    # Only on price-like utterances so "seven three" in an email cannot become 703000.
    if not is_price_utterance(text) and "$" not in text:
        return None
    tokens = _tokenize_words(text)
    skip = {
        "yeah", "yes", "yep", "ok", "okay", "its", "it's", "it", "is", "about",
        "like", "around", "just", "my", "the", "a", "an", "i", "id", "i'd",
        "say", "maybe", "probably", "looking", "for", "want", "would", "take",
        "dollars", "dollar", "bucks", "and", "ask", "asking", "price", "ballpark",
    }
    tokens = [tok for tok in tokens if tok not in skip]
    vals: list[int] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in WORD_TENS and i + 1 < len(tokens) and tokens[i + 1] in WORD_ONES and WORD_ONES[tokens[i + 1]] < 10:
            vals.append(WORD_TENS[tok] + WORD_ONES[tokens[i + 1]])
            i += 2
            continue
        if tok in WORD_ONES:
            vals.append(WORD_ONES[tok])
        elif tok in WORD_TENS:
            vals.append(WORD_TENS[tok])
        elif tok.isdigit() and len(tok) <= 3:
            vals.append(int(tok))
        else:
            return None
        i += 1
    if len(vals) == 3 and 1 <= vals[0] <= 9 and 0 <= vals[1] <= 99 and 0 <= vals[2] <= 9:
        return str(vals[0] * 100000 + vals[1] * 1000 + vals[2] * 100)
    if len(vals) == 2 and 1 <= vals[0] <= 9 and 1 <= vals[1] <= 99:
        # "two fifty" -> 250,000
        return str(vals[0] * 100000 + vals[1] * 1000)
    return None


def parse_spoken_phone(text: str) -> str | None:
    # Try a compact spoken/digit run first.
    digits = spoken_digit_string(text)
    # Also allow already-formatted numbers.
    if not digits:
        return normalize_phone(text)
    # 10 or 11 digit windows
    for length in (11, 10):
        if len(digits) >= length:
            # Prefer a window that looks like a US number
            for i in range(0, len(digits) - length + 1):
                chunk = digits[i : i + length]
                phone = normalize_phone(chunk)
                if phone:
                    return phone
    return normalize_phone(digits)


def parse_apn(text: str) -> str | None:
    m = re.search(r"(?:apn|parcel(?:\s+number)?)\s*(?:is\s*|[:=]\s*)?(.*)$", text, re.I | re.S)
    if not m:
        return None
    phrase = m.group(1)
    tokens = _tokenize_words(phrase)
    parts: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isdigit():
            parts.append(tok)
        elif tok in WORD_ONES and WORD_ONES[tok] <= 9:
            d = str(WORD_ONES[tok])
            # Skip a spoken leading "zero" when the next token already starts with 0.
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if d == "0" and not parts and nxt.isdigit() and nxt.startswith("0"):
                i += 1
                continue
            parts.append(d)
        i += 1
    raw = "".join(parts)
    raw = re.sub(r"\D", "", raw)
    if len(raw) >= 6:
        return raw
    return None


def extract_email(text: str) -> str | None:
    if not text:
        return None
    # Prefer a real address already in the text (summary, analysis, or typed email).
    m = re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)
    if m:
        return m.group(0).rstrip(".")
    # Spoken emails like "Authors. at. landdev.com." — parse each line separately
    # so neighboring turns are not glued into the local part.
    for line in text.splitlines():
        spoken = re.sub(r"[\s.]+at[\s.]+", "@", line.strip(), flags=re.I)
        spoken = re.sub(r"[\s.]+dot[\s.]+", ".", spoken, flags=re.I)
        spoken = re.sub(r"\s+", "", spoken)
        m = re.search(r"[A-Z0-9._%+-]{1,64}@[A-Z0-9.-]+\.[A-Z]{2,}", spoken, re.I)
        if m:
            return m.group(0).rstrip(".").lower()
    return None


def extract_fields(payload: dict[str, Any], phone: str | None) -> dict[str, str]:
    turns = seller_turns(payload)
    text = "\n".join(turns)
    out: dict[str, str] = {}

    def take(key: str, *aliases: str, pattern: str | None = None) -> None:
        val = analysis_value(payload, key, *aliases)
        if not val and pattern:
            val = first_match(pattern, text)
        if val:
            out[key] = val

    seller = text
    fallback = fallback_property_text(payload)
    loc_text = "\n".join(p for p in (seller, fallback) if p)

    county = analysis_value(payload, "county", "property_county")
    if county and re.search(r"\bcounty\b", str(county), re.I):
        county = parse_county_name(str(county)) or _COUNTY_SUFFIX.sub("", str(county)).strip()
    if not county:
        county = parse_county_name(seller) or parse_county_name(fallback)
    if county:
        out["county"] = _COUNTY_SUFFIX.sub("", county).strip().title()

    take(
        "property_address",
        "address",
        "property_address",
        pattern=r"(?:property(?:'s)? address|address(?:\s+is|\s*[:=]))\s+(.+?)(?:[\n]|$)",
    )

    apn = analysis_value(payload, "apn", "parcel", "parcel_number")
    if not apn:
        for turn in turns:
            apn = parse_apn(turn)
            if apn:
                break
        if not apn:
            apn = parse_apn(seller) or parse_apn(fallback)
    if apn:
        out["apn"] = apn

    acres = analysis_value(payload, "acres", "acreage")
    if acres:
        try:
            num = float(re.sub(r"[^0-9.]", "", str(acres)) or "nan")
            acres = str(int(num) if num == int(num) else num)
        except ValueError:
            acres = None
    if not acres:
        m = re.search(r"(\d+(?:\.\d+)?)\s*-?\s*(?:acres|acre)\b", loc_text, re.I)
        if m:
            acres = m.group(1)
        else:
            for turn in turns:
                raw = turn.strip().rstrip(".")
                tokens = _tokenize_words(raw)
                if not tokens or len(tokens) > 4:
                    continue
                allowed = set(WORD_ONES) | set(WORD_TENS) | {"hundred", "point", "and", "acres", "acre"}
                if all(tok in allowed or re.fullmatch(r"\d+(?:\.\d+)?", tok) for tok in tokens):
                    if any(tok in {"acres", "acre"} for tok in tokens) or len(tokens) <= 3:
                        digitish = [tok for tok in tokens if tok in WORD_ONES or tok.isdigit()]
                        if len(digitish) >= 4:
                            continue
                        if re.fullmatch(r"\d{1,4}(?:\.\d+)?", raw):
                            acres = raw.lstrip("0") or raw
                            break
                        w = words_to_int(re.sub(r"\b(acres|acre)\b", "", raw, flags=re.I))
                        if w is not None and 0 < w <= 640:
                            acres = str(w)
                            break
    if acres:
        try:
            num = float(str(acres).replace(",", ""))
            out["acres"] = str(int(num) if num == int(num) else num)
        except ValueError:
            out["acres"] = str(acres)

    state = analysis_value(payload, "property_state", "state")
    if not state:
        for name, abbr in US_STATES.items():
            if re.search(rf"\b{re.escape(name)}\b", loc_text, re.I):
                state = abbr
                break
        if not state:
            m = re.search(r"\b([A-Z]{2})\b(?:\s+\d{5}(?:-\d{4})?)?(?:[\s,.]|$)", loc_text)
            if m and m.group(1) in set(US_STATES.values()):
                state = m.group(1)
        if not state:
            state = county_state(out.get("county"))
    if state:
        st = state.strip()
        out["property_state"] = US_STATES.get(st.lower(), st.upper() if len(st) == 2 else st)

    take("motivation", "selling_reason", "reason", "timeline", pattern=r"(?:selling because|motivation(?:\s+is|\s*[:=])|reason(?:\s+is|\s*[:=])|timeline would probably be|timeline(?:\s+is|\s*[:=])?)\s+(.+?)(?:[\n]|$)")

    asking = analysis_value(payload, "asking_price", "asking", "ballpark_ask", "seller_ask")
    if asking:
        parsed = parse_asking_price(str(asking)) or (re.sub(r"\D", "", str(asking)) if str(asking).isdigit() else None)
        if parsed:
            out["asking_price"] = parsed
    if "asking_price" not in out:
        # Bind to price phrases / short money utterances only. First hit used to
        # be "Seven Three" in an email -> 703000, skipping "one forty nine nine".
        for turn in turns:
            parsed = parse_asking_price(turn, require_context=True)
            if parsed:
                out["asking_price"] = parsed
                break
        if "asking_price" not in out:
            # Summary often has "ballpark ask of $149,900"
            parsed = parse_asking_price(fallback, require_context=False)
            if parsed and ("$" in fallback or re.search(r"\b(ask|asking|price|ballpark)\b", fallback, re.I)):
                # Prefer the $-amount nearest an ask/ballpark mention
                m = re.search(
                    r"(?:ask|asking|ballpark|price)[^$.]{0,40}\$\s*([\d,]+(?:\.\d+)?)",
                    fallback,
                    re.I,
                )
                if m:
                    out["asking_price"] = m.group(1).replace(",", "").split(".")[0]
                else:
                    out["asking_price"] = parsed

    phone2 = analysis_value(payload, "phone_2", "callback_phone", "best_callback", "best_number")
    if phone2:
        phone2 = normalize_phone(phone2) or parse_spoken_phone(phone2)
    if not phone2:
        for turn in turns:
            if looks_like_email_utterance(turn) or re.search(r"\b(apn|parcel)\b", turn, re.I):
                continue
            cand = parse_spoken_phone(turn)
            if cand:
                phone2 = cand
                break
    ani = normalize_phone(phone)
    if phone2 and (is_company_phone(phone2) or (ani and last10(phone2) == last10(ani))):
        # Stated callback was an AcreVista number (or already the ANI). Use the ANI.
        phone2 = ani
    if not phone2:
        phone2 = ani
    if phone2 and not is_company_phone(phone2):
        out["phone_2"] = phone2

    # Purchase Date only when an exact calendar date is present — never "about 10 years".
    date_val = analysis_value(payload, "purchase_date", "date_purchased", "bought_on")
    if date_val and re.search(r"\d", date_val) and not re.search(r"\babout\b|\baround\b|\byears?\b", date_val, re.I):
        out["purchase_date"] = date_val.strip()
    else:
        exact = first_match(
            r"(?:bought|purchased|owned since|purchase date(?:\s+is)?)\s*(?:it\s*)?(?:on\s*)?"
            r"((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
            r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
            text,
        )
        if exact:
            out["purchase_date"] = exact

    summary = (payload.get("summary") or analysis_value(payload, "call_summary", "summary") or "").strip()
    if summary:
        out["call_summary"] = summary[:2000]

    return out


def extract_name(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    # Structured fields first, then seller turns only. Never parse assistant speech
    # (that is how "this is Noah with" became firstName=Noah lastName=With).
    first = analysis_value(payload, "first_name", "seller_first_name", "seller_name")
    last = analysis_value(payload, "last_name", "seller_last_name")
    if not first:
        first = None
    if first and " " in str(first) and not last:
        parts = str(first).split(None, 1)
        first, last = parts[0], parts[1]

    def clean(n: str | None) -> str | None:
        if not n:
            return None
        n = str(n).strip().strip(".,!?").title()
        if not n or n.lower() in NAME_NOISE or n.lower() in AGENT_NAME_BLOCKLIST:
            return None
        if not re.fullmatch(r"[A-Za-z][A-Za-z'\-]*", n):
            return None
        return n

    if not first:
        for turn in seller_turns(payload):
            t = turn.strip().strip(".,!?")
            m = re.search(
                r"(?:my name is|this is|i'm|i am|it's|name's)\s+([A-Za-z][A-Za-z'\-]*(?:\s+[A-Za-z][A-Za-z'\-]*)?)",
                t,
                re.I,
            )
            if m:
                parts = m.group(1).split()
                first, last = parts[0], (parts[1] if len(parts) > 1 else last)
                break
            # A short stand-alone "Dave Roberts" turn
            parts = t.split()
            if 1 <= len(parts) <= 3 and all(re.fullmatch(r"[A-Za-z][A-Za-z'\-]*\.?", p) for p in parts):
                names = [p.strip(".") for p in parts]
                if all(clean(n) for n in names) and names[0].lower() not in NAME_NOISE:
                    first = names[0]
                    last = " ".join(names[1:]) or last
                    break
    first, last = clean(first), clean(last)
    if first and first.lower() in AGENT_NAME_BLOCKLIST:
        first, last = None, None
    if last and last.lower() in AGENT_NAME_BLOCKLIST:
        last = None
    return first, last


def parse_booked_time(payload: dict[str, Any], call_dt: datetime | None = None) -> datetime | None:
    raw = analysis_value(
        payload,
        "callback_time",
        "callback_at",
        "booked_time",
        "scheduled_callback",
        "appointment_time",
    )
    call_dt = call_dt or call_datetime(payload)
    if raw:
        try:
            iso = str(raw).replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ET)
            return dt.astimezone(ET)
        except ValueError:
            parsed = _parse_when_phrase(str(raw), call_dt)
            if parsed:
                return parsed
    # Seller turns first, then the summary (which is post-call narrative, not assistant speech).
    blobs = [seller_text(payload), payload.get("summary") or ""]
    for blob in blobs:
        parsed = _parse_when_phrase(blob, call_dt)
        if parsed:
            return parsed
    return None


_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3,
    "fri": 4, "sat": 5, "sun": 6,
}


def _parse_when_phrase(blob: str, call_dt: datetime) -> datetime | None:
    if not blob:
        return None
    # "December 2, 2026 at 2:00 PM ET"
    m = re.search(
        r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
        r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
        r"\s+\d{1,2}(?:,?\s+\d{4})?\s+(?:at\s+)?(?:\d{1,2}(?::\d{2})?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(?:o'?clock\s*)?(?:am|pm)",
        blob,
        re.I,
    )
    if m:
        dt = _parse_when(m.group(0), call_dt)
        if dt:
            return dt
    # "next Friday at one o'clock p.m. Eastern" / "this Thursday at 3pm"
    m = re.search(
        r"\b(?:(next|this|coming)\s+)?"
        r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)"
        r"(?:[^\n]{0,40}?)?(?:at\s+)?((?:\d{1,2}(?::\d{2})?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(?:o'?clock\s*)?(?:a\.?m\.?|p\.?m\.?))",
        blob,
        re.I,
    )
    if m:
        clock = _parse_clock(m.group(3))
        if clock:
            return _weekday_due(call_dt, m.group(2), clock[0], clock[1], m.group(1))
    m = re.search(
        r"\b(today|tomorrow)\b(?:[^\n]{0,40})?\b(?:at\s+)?((?:\d{1,2}(?::\d{2})?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(?:o'?clock\s*)?(?:am|pm))",
        blob,
        re.I,
    )
    if m:
        return _parse_relative(m.group(1), m.group(2), call_dt)
    return None


def _weekday_due(call_dt: datetime, weekday: str, hour: int, minute: int, modifier: str | None) -> datetime:
    target = _WEEKDAYS[weekday.lower()]
    days_ahead = (target - call_dt.weekday()) % 7
    # "next Friday" on a Friday (or later that Friday after the time) rolls a week.
    # On Mon–Thu, "next Friday" is the coming Friday of this week.
    if days_ahead == 0:
        days_ahead = 7
    due = (call_dt + timedelta(days=days_ahead)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return due


def _parse_when(phrase: str, call_dt: datetime | None = None) -> datetime | None:
    call_dt = call_dt or datetime.now(ET)
    phrase = re.sub(r"[,\s]+", " ", phrase.strip(), flags=re.I)
    phrase = re.sub(r"\s+at\s+", " ", phrase, flags=re.I)
    phrase = re.sub(r"\s+o'?clock", "", phrase, flags=re.I)
    # Replace spoken hours before strptime
    spoken_hours = {
        "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
        "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
    }
    for w, n in spoken_hours.items():
        phrase = re.sub(rf"\b{w}\b", n, phrase, flags=re.I)
    for fmt in (
        "%B %d %Y %I:%M %p",
        "%B %d %Y %I %p",
        "%b %d %Y %I:%M %p",
        "%b %d %Y %I %p",
        "%B %d %I:%M %p",
        "%B %d %I %p",
        "%b %d %I:%M %p",
        "%b %d %I %p",
    ):
        try:
            dt = datetime.strptime(phrase, fmt)
            if dt.year == 1900:
                dt = dt.replace(year=call_dt.year)
            return dt.replace(tzinfo=ET)
        except ValueError:
            continue
    return None


def _parse_relative(day_word: str, time_str: str, call_dt: datetime | None = None) -> datetime | None:
    call_dt = call_dt or datetime.now(ET)
    t = _parse_clock(time_str)
    if not t:
        return None
    hour, minute = t
    base = call_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day_word.lower() == "tomorrow":
        base = base + timedelta(days=1)
    elif day_word.lower() == "today" and base <= call_dt:
        base = base + timedelta(days=1)
    return base


def _parse_clock(time_str: str) -> tuple[int, int] | None:
    text = time_str.strip()
    text = re.sub(r"o'?clock", "", text, flags=re.I)
    spoken_hours = {
        "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
        "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
    }
    for w, n in spoken_hours.items():
        text = re.sub(rf"\b{w}\b", n, text, flags=re.I)
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)", text, re.I)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ap = re.sub(r"\.", "", m.group(3).lower())
    if hour == 12:
        hour = 0 if ap == "am" else 12
    elif ap == "pm":
        hour += 12
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def default_due(call_dt: datetime | None = None) -> datetime:
    now = call_dt or datetime.now(ET)
    due = now.replace(hour=17, minute=0, second=0, microsecond=0)
    if due <= now:
        due = due + timedelta(days=1)
    return due


def outcome_tags(payload: dict[str, Any], booked: datetime | None) -> list[str]:
    # Seller speech only — Noah's question "email if we send a written offer" must not tag the contact.
    text = seller_text(payload).lower()
    tags: list[str] = []
    if re.search(r"\b(do not call|don't call|dnc|remove me|take me off)\b", text):
        # Contact-only rule: never add GHL status tags (status:dnc, etc.).
        tags.append("noah:dnc")
    if re.search(r"\bnot interested\b", text):
        tags.append("noah:not-interested")
    if re.search(r"\bwritten offer\b", text):
        tags.append("noah:written-offer")
    if booked:
        tags.append("noah:callback-booked")
    elif not tags:
        tags.append("noah:follow-up-today")
    if re.search(r"\bno answer\b", text) and not payload.get("concatenated_transcript"):
        tags.append("noah:no-answer")
    return tags


def search_contact(token: str, location_id: str, phone: str) -> dict[str, Any] | None:
    variants = [phone]
    d10 = last10(phone)
    if d10:
        if f"+1{d10}" not in variants:
            variants.append(f"+1{d10}")
        if f"1{d10}" not in variants:
            variants.append(f"1{d10}")
        if d10 not in variants:
            variants.append(d10)
    seen_ids: set[str] = set()
    found: list[dict[str, Any]] = []

    def add(c: Any) -> None:
        if isinstance(c, dict) and c.get("id") and c["id"] not in seen_ids:
            seen_ids.add(c["id"])
            found.append(c)

    for variant in variants:
        q_loc = urllib.parse.quote(location_id)
        q_num = urllib.parse.quote(variant)
        status, data = ghl_request(
            "GET",
            f"/contacts/search/duplicate?locationId={q_loc}&number={q_num}",
            token,
        )
        if status == 200 and isinstance(data, dict):
            add(data.get("contact"))

    for variant in variants:
        status, data = ghl_request(
            "POST",
            "/contacts/search",
            token,
            {
                "locationId": location_id,
                "page": 1,
                "pageLimit": 5,
                "filters": [{"field": "phone", "operator": "eq", "value": variant}],
            },
        )
        if status != 200 or not isinstance(data, dict):
            continue
        for c in data.get("contacts") or []:
            add(c)
    if not found:
        return None
    tagged = [c for c in found if "noah-intake" in [str(t).lower() for t in (c.get("tags") or [])]]
    return (tagged or found)[0]


class DuplicateContact(RuntimeError):
    """GHL rejected a create because the phone already exists."""


def create_contact(
    token: str,
    location_id: str,
    phone: str,
    first: str | None,
    last: str | None,
    email: str | None,
    test: bool,
) -> dict[str, Any]:
    tags = ["noah-intake"]
    if test:
        tags.append("TEST - delete")
    body: dict[str, Any] = {
        "locationId": location_id,
        "phone": phone,
        "source": "Noah — AcreVista intake",
        "tags": tags,
    }
    if first:
        body["firstName"] = first
    if last:
        body["lastName"] = last
    if first or last:
        body["name"] = " ".join(p for p in (first, last) if p)
    elif test:
        body["firstName"] = "TEST"
        body["lastName"] = "Delete"
        body["name"] = "TEST - delete"
    if email and not test:
        body["email"] = email
    if test:
        body["dnd"] = True
        body["dndSettings"] = {
            "Call": {"status": "active"},
            "Email": {"status": "active"},
            "SMS": {"status": "active"},
            "WhatsApp": {"status": "active"},
            "GMB": {"status": "active"},
            "FB": {"status": "active"},
        }
    status, data = ghl_request("POST", "/contacts/", token, body)
    if status in (200, 201) and isinstance(data, dict) and (data.get("contact") or {}).get("id"):
        return data["contact"]
    if status in (400, 409, 422):
        raise DuplicateContact(f"create contact HTTP {status}")
    raise RuntimeError(f"create contact failed HTTP {status}")


def update_contact(token: str, contact_id: str, body: dict[str, Any]) -> dict[str, Any] | None:
    status, data = ghl_request("PUT", f"/contacts/{contact_id}", token, body)
    if status not in (200, 201):
        log(f"contact update HTTP {status}")
        return None
    return (data or {}).get("contact") if isinstance(data, dict) else None


def list_notes(token: str, contact_id: str) -> list[dict[str, Any]]:
    status, data = ghl_request("GET", f"/contacts/{contact_id}/notes", token)
    if status != 200 or not isinstance(data, dict):
        return []
    notes = data.get("notes") or data.get("data") or []
    return notes if isinstance(notes, list) else []


def add_note(token: str, contact_id: str, body_text: str) -> str | None:
    status, data = ghl_request("POST", f"/contacts/{contact_id}/notes", token, {"body": body_text})
    if status not in (200, 201) or not isinstance(data, dict):
        log(f"create note HTTP {status}")
        return None
    note = data.get("note") or data
    return note.get("id") if isinstance(note, dict) else None


def add_task(token: str, contact_id: str, title: str, body: str, due: datetime, assignee: str) -> str | None:
    # Always create under the contact path so the task is linked. Do not send
    # contactId in the body — GHL may reject the create (200 write-back with no task).
    # GHL does not cascade-delete tasks when a contact is removed; cleanup must
    # DELETE /locations/{locationId}/tasks/{taskId} (contact-scoped DELETE can
    # return 200 and still leave a location orphan).
    status, data = ghl_request(
        "POST",
        f"/contacts/{contact_id}/tasks",
        token,
        {
            "title": title,
            "body": body,
            "dueDate": due.isoformat(),
            "assignedTo": assignee,
            "completed": False,
        },
    )
    if status not in (200, 201) or not isinstance(data, dict):
        log(f"create task HTTP {status}")
        return None
    task = data.get("task") or data
    return task.get("id") if isinstance(task, dict) else None



def list_location_tasks(token: str, location_id: str) -> list[dict[str, Any]]:
    status, data = ghl_request(
        "GET",
        f"/locations/{location_id}/tasks?isLocation=true",
        token,
    )
    if status != 200 or not isinstance(data, dict):
        return []
    tasks = data.get("tasks") or data.get("data") or []
    return tasks if isinstance(tasks, list) else []


def get_location_task(token: str, location_id: str, task_id: str) -> tuple[int, dict[str, Any] | None]:
    status, data = ghl_request("GET", f"/locations/{location_id}/tasks/{task_id}", token)
    if status in (200, 201) and isinstance(data, dict):
        task = data.get("task") or data
        return status, task if isinstance(task, dict) else None
    return status, None


def delete_location_task(token: str, location_id: str, task_id: str) -> int:
    """Delete a task at the location. This is the endpoint that actually removes it.

    DELETE /contacts/{id}/tasks/{taskId} may return 200 but leave the task in the
    location list with a null contactId after the contact is removed.
    """
    status, _ = ghl_request("DELETE", f"/locations/{location_id}/tasks/{task_id}", token)
    return status


def existing_tags(contact: dict[str, Any]) -> list[str]:
    return [str(t) for t in (contact.get("tags") or [])]


def handle_webhook(payload: dict[str, Any]) -> dict[str, Any]:
    settings = cfg()
    payload = unwrap_payload(payload)
    call_id = str(payload.get("call_id") or payload.get("c_id") or "").strip()

    if not is_completed(payload):
        return {"ok": True, "skipped": "call_not_complete", "call_id": call_id or None}

    # Enrich from Bland if the webhook is thin and a key is present (GET is not the paid analyze call).
    if call_id and settings["bland_api_key"] and not (
        payload.get("concatenated_transcript") or payload.get("summary") or payload.get("recording_url")
    ):
        fetched = bland_get_call(call_id, settings["bland_api_key"])
        if fetched:
            for k, v in fetched.items():
                if k not in payload or payload.get(k) in (None, "", [], {}):
                    payload[k] = v

    phone = seller_phone(payload, settings["noah_number"])
    if not phone:
        return {"ok": False, "error": "no_seller_phone", "call_id": call_id or None}

    test = is_test_payload(payload, phone)
    first, last = extract_name(payload)
    if test and not first:
        first, last = "TEST", "Delete"

    call_dt = call_datetime(payload)
    fields = extract_fields(payload, phone)
    email = extract_email(seller_text(payload)) or extract_email(payload.get("summary") or "")
    booked = parse_booked_time(payload, call_dt)
    due = booked or default_due(call_dt)
    tags_to_add = ["noah-intake", *outcome_tags(payload, booked)]
    if test:
        tags_to_add.append("TEST - delete")

    contact = None
    for attempt in range(3):
        contact = search_contact(settings["token"], settings["location_id"], phone)
        if contact:
            break
        if attempt < 2:
            time.sleep(0.7)
    created = False
    if contact is None:
        try:
            contact = create_contact(settings["token"], settings["location_id"], phone, first, last, email, test)
            created = True
        except DuplicateContact:
            contact = search_contact(settings["token"], settings["location_id"], phone)
            if contact is None:
                time.sleep(1.0)
                contact = search_contact(settings["token"], settings["location_id"], phone)
            if contact is None:
                raise
    contact_id = contact["id"]

    if call_id:
        marker = f"Bland call id: {call_id}"
        for note in list_notes(settings["token"], contact_id):
            body = (note.get("body") or note.get("text") or "") if isinstance(note, dict) else ""
            if marker in body:
                return {
                    "ok": True,
                    "deduped": True,
                    "call_id": call_id,
                    "contact_id": contact_id,
                    "note_id": note.get("id"),
                    "created_contact": False,
                    "test": test,
                }

    custom = [{"id": FIELD_IDS[k], "field_value": v} for k, v in fields.items() if k in FIELD_IDS and v]
    update_body: dict[str, Any] = {}
    if custom:
        update_body["customFields"] = custom
    merged_tags = existing_tags(contact)
    lower = {t.lower() for t in merged_tags}
    for t in tags_to_add:
        if t.lower() not in lower:
            merged_tags.append(t)
            lower.add(t.lower())
    update_body["tags"] = merged_tags
    if email and not contact.get("email") and not test:
        update_body["email"] = email
    if first:
        existing_first = (contact.get("firstName") or "").strip()
        existing_last = (contact.get("lastName") or "").strip()
        stale = existing_first.lower() in {"unknown", "inbound", "seller", "noah"} or existing_last.lower() in AGENT_NAME_BLOCKLIST
        if created is False and (not existing_first or stale or test):
            update_body["firstName"] = first
            if last:
                update_body["lastName"] = last
            update_body["name"] = " ".join(p for p in (first, last) if p)
    if test:
        update_body["dnd"] = True
    if update_body:
        updated = update_contact(settings["token"], contact_id, update_body)
        if updated:
            contact = updated

    display_name = (
        (" ".join(p for p in (first, last) if p).strip() if first else "")
        or contact.get("name")
        or " ".join(p for p in (contact.get("firstName"), contact.get("lastName")) if p)
        or "seller"
    )
    recording = payload.get("recording_url") or payload.get("recording") or ""
    transcript = payload.get("concatenated_transcript") or payload.get("transcript") or ""
    excerpt = transcript.strip()
    if len(excerpt) > TRANSCRIPT_EXCERPT_CHARS:
        excerpt = excerpt[:TRANSCRIPT_EXCERPT_CHARS].rstrip() + "\n…[truncated]"
    summary = (payload.get("summary") or fields.get("call_summary") or "(no summary)").strip()

    note_lines = []
    if test:
        note_lines.append("TEST - delete")
        note_lines.append("")
    note_lines.append("Noah intake (AcreVista)")
    note_lines.append(f"Bland call id: {call_id or 'unknown'}")
    if recording:
        note_lines.append(f"Recording: {recording}")
    note_lines.append("")
    note_lines.append("Summary:")
    note_lines.append(summary)
    if not booked:
        due_label_note = due.strftime("%a %b %-d, %Y %-I:%M %p ET")
        note_lines.append("")
        note_lines.append(f"No callback time was booked; task is due {due_label_note} (end-of-day fallback).")
    if excerpt:
        note_lines.append("")
        note_lines.append("Transcript excerpt:")
        note_lines.append(excerpt)
    note_id = add_note(settings["token"], contact_id, "\n".join(note_lines))

    due_label = due.strftime("%a %b %-d, %Y %-I:%M %p ET") if os.name != "nt" else due.strftime("%a %b %d, %Y %I:%M %p ET")
    if booked:
        task_why = f"Booked callback: {due_label}"
        title = f"Call back {display_name} (Noah intake)"
    else:
        task_why = f"No callback time booked — follow up by {due_label}"
        title = f"Follow up with {display_name} today (Noah intake)"
        # If we rolled to tomorrow after 5 PM, say so plainly.
        if due.date() != call_dt.date():
            title = f"Follow up with {display_name} (Noah intake)"
    if test:
        title = f"TEST - delete: {title}"
    task_body = "\n".join(
        [
            "TEST - delete" if test else "",
            task_why,
            f"Bland call id: {call_id or 'unknown'}",
            f"Assigned to Clint (head of acquisitions).",
            f"Recording: {recording}" if recording else "",
            "Do not change opportunity stages. Do not message the seller from this write-back.",
        ]
    ).strip()
    task_id = add_task(settings["token"], contact_id, title, task_body, due, settings["clint_user_id"])

    log(
        f"write-back call_id={call_id or '-'} contact={contact_id} created={created} "
        f"test={test} phone={mask_phone(phone)} note={note_id} task={task_id} due={due.isoformat()}"
    )
    return {
        "ok": True,
        "call_id": call_id or None,
        "contact_id": contact_id,
        "created_contact": created,
        "note_id": note_id,
        "task_id": task_id,
        "due": due.isoformat(),
        "booked": bool(booked),
        "test": test,
    }


def _header(handler: BaseHTTPRequestHandler, name: str) -> str:
    return handler.headers.get(name) or handler.headers.get(name.lower()) or ""


def secret_ok(handler: BaseHTTPRequestHandler) -> bool:
    secret = os.environ.get("BLAND_WEBHOOK_SECRET") or ""
    # A public host must not accept unauthenticated webhook posts.
    if not secret:
        return False
    candidates = [
        _header(handler, "X-Webhook-Secret"),
        _header(handler, "X-Bland-Secret"),
    ]
    auth = _header(handler, "Authorization")
    if auth.lower().startswith("bearer "):
        candidates.append(auth.split(" ", 1)[1].strip())
    parsed = urllib.parse.urlparse(handler.path)
    qs = urllib.parse.parse_qs(parsed.query)
    if "secret" in qs:
        candidates.append(qs["secret"][0])
    return any(c == secret for c in candidates if c)


class Handler(BaseHTTPRequestHandler):
    server_version = "noah-ghl-writeback/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Avoid logging query strings (may contain the webhook secret).
        path = urllib.parse.urlparse(self.path).path
        status = args[1] if len(args) > 1 else ""
        log(f"{self.command} {path} {status}".strip())

    def _send(self, code: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path in {"/health", "/healthz", "/"}:
            ready = configured()
            self._send(200, {"ok": True, "service": "noah-ghl-writeback", "configured": ready})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path not in {"/webhook/bland", "/bland/webhook", "/webhook"}:
            self._send(404, {"ok": False, "error": "not_found"})
            return
        if not secret_ok(self):
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        if not os.environ.get("GHL_PIT_TOKEN"):
            self._send(503, {"ok": False, "error": "not_configured"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._send(400, {"ok": False, "error": "invalid_json"})
            return
        try:
            result = handle_webhook(payload)
        except Exception as exc:  # noqa: BLE001 — always return a webhook response
            log(f"handler error: {type(exc).__name__}: {exc}")
            self._send(500, {"ok": False, "error": "internal"})
            return
        code = 200 if result.get("ok") else 422
        self._send(code, result)


def configured() -> bool:
    return bool(os.environ.get("GHL_PIT_TOKEN")) and bool(os.environ.get("BLAND_WEBHOOK_SECRET"))


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    # Bind and serve /health even if secrets are not yet set so the host can come up.
    # Do not print secret values. Webhook writes stay disabled until both are present.
    if not os.environ.get("GHL_PIT_TOKEN"):
        log("GHL_PIT_TOKEN is not set; /health will be up but write-back is disabled")
    if not os.environ.get("BLAND_WEBHOOK_SECRET"):
        log("BLAND_WEBHOOK_SECRET is not set; webhook posts will be rejected")
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    log(f"noah-ghl-writeback listening on :{port}")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
