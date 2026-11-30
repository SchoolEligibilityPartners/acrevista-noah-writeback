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
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    if s.startswith("+") and len(digits) >= 8:
        return "+" + digits
    return None


def last10(phone: str | None) -> str | None:
    if not phone:
        return None
    d = re.sub(r"\D", "", phone)
    return d[-10:] if len(d) >= 10 else None


def is_555_test_phone(phone: str | None) -> bool:
    d = last10(phone)
    return bool(d and d.startswith("555"))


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
    if call_id.lower().startswith("test-") or "test-delete" in call_id.lower():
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


def text_blob(payload: dict[str, Any]) -> str:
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
    for cand in (payload.get("analysis"), payload.get("variables"), payload.get("metadata"), payload.get("extracted_data")):
        if isinstance(cand, dict):
            sources.append(cand)
            inner = cand.get("answers") or cand.get("extracted") or cand.get("data")
            if isinstance(inner, dict):
                sources.append(inner)
    wanted = {k.lower().replace(" ", "_") for k in keys}
    for src in sources:
        for k, v in src.items():
            nk = str(k).lower().replace(" ", "_")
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


def extract_email(text: str) -> str | None:
    m = re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)
    if not m:
        return None
    email = m.group(0).rstrip(".")
    if email.lower().endswith(("@example.com", "@test.local")):
        return email
    return email


def extract_fields(payload: dict[str, Any], phone: str | None) -> dict[str, str]:
    text = text_blob(payload)
    out: dict[str, str] = {}

    def take(key: str, *aliases: str, pattern: str | None = None) -> None:
        val = analysis_value(payload, key, *aliases)
        if not val and pattern:
            val = first_match(pattern, text)
        if val:
            out[key] = val

    take("county", "property_county", pattern=r"(?:county(?:\s+is|\s*[:=])\s+|in\s+)([A-Za-z][A-Za-z .'-]{1,40}?)\s+county")
    if "county" not in out:
        take("county", pattern=r"([A-Za-z][A-Za-z .'-]{1,40}?)\s+County")

    take(
        "property_address",
        "address",
        "property_address",
        pattern=r"(?:property(?:'s)? address|address(?:\s+is|\s*[:=]))\s+(.+?)(?:[\n]|$)",
    )
    take("apn", "parcel", "parcel_number", pattern=r"(?:APN|parcel(?:\s+number)?)\s*(?:is\s*|[:=]\s*)([A-Za-z0-9][A-Za-z0-9\-./]{2,40})")
    take("acres", "acreage", pattern=r"(\d+(?:\.\d+)?)\s*(?:acres|acre)\b")

    state = analysis_value(payload, "property_state", "state")
    if not state:
        for name, abbr in US_STATES.items():
            if re.search(rf"\b{re.escape(name)}\b", text, re.I):
                state = abbr
                break
        if not state:
            m = re.search(r"\b([A-Z]{2})\b(?:\s+\d{5}(?:-\d{4})?)?(?:[\s,.]|$)", text)
            if m and m.group(1) in set(US_STATES.values()):
                state = m.group(1)
    if state:
        st = state.strip()
        out["property_state"] = US_STATES.get(st.lower(), st.upper() if len(st) == 2 else st)

    take("motivation", "selling_reason", "reason", pattern=r"(?:selling because|motivation(?:\s+is|\s*[:=])|reason(?:\s+is|\s*[:=]))\s+(.+?)(?:[\n]|$)")
    take(
        "asking_price",
        "asking",
        "ballpark_ask",
        "seller_ask",
        pattern=r"(?:asking(?:\s+price)?|ballpark ask|wants)\s*(?:is\s*)?\$?\s*([\d,]+(?:\.\d{2})?)\s*(?:k\b|thousand)?",
    )
    if "asking_price" in out:
        raw = out["asking_price"].lower().replace(",", "").replace("$", "").strip()
        m = re.match(r"([\d.]+)\s*(k|thousand)?", raw)
        if m:
            num = float(m.group(1))
            if m.group(2):
                num *= 1000
            out["asking_price"] = str(int(num) if num == int(num) else num)

    take("phone_2", "callback_phone", "best_callback", "best_number")
    if "phone_2" not in out:
        # A second number stated as a callback, not the caller ANI itself.
        for m in re.finditer(
            r"(?:call(?:\s+me)?\s+(?:back\s+)?(?:at|on)|best(?:\s+callback)?(?:\s+number)?(?:\s+is)?|other number(?:\s+is)?)\s*:?\s*(\+?1?[\s.\-.(]*\d{3}[)\s.\-]*\d{3}[\s.\-]*\d{4})",
            text,
            re.I,
        ):
            cand = normalize_phone(m.group(1))
            if cand and cand != normalize_phone(phone):
                out["phone_2"] = cand
                break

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
    variables = payload.get("variables") if isinstance(payload.get("variables"), dict) else {}
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    first = (
        payload.get("first_name")
        or variables.get("first_name")
        or meta.get("first_name")
        or analysis_value(payload, "first_name", "name")
    )
    last = payload.get("last_name") or variables.get("last_name") or meta.get("last_name") or analysis_value(payload, "last_name")
    if first and " " in str(first) and not last:
        parts = str(first).split(None, 1)
        first, last = parts[0], parts[1]
    if not first:
        text = text_blob(payload)
        m = re.search(
            r"(?:my name is|this is|i'm|i am|speaking with)\s+([A-Z][a-zA-Z'-]{1,30}(?:\s+[A-Z][a-zA-Z'-]{1,30})?)",
            text,
            re.I,
        )
        if m:
            parts = m.group(1).split(None, 1)
            first = parts[0]
            last = parts[1] if len(parts) > 1 else None
    first = str(first).strip().title() if first else None
    last = str(last).strip().title() if last else None
    if first and first.lower() in {"yeah", "yes", "hi", "hello", "this", "it's", "its"}:
        first = None
    return first, last


def parse_booked_time(payload: dict[str, Any]) -> datetime | None:
    raw = analysis_value(
        payload,
        "callback_time",
        "callback_at",
        "booked_time",
        "scheduled_callback",
        "callback",
        "appointment_time",
    )
    text_sources = [raw or "", payload.get("summary") or "", payload.get("concatenated_transcript") or ""]
    blob = "\n".join(text_sources)
    # ISO first
    if raw:
        try:
            iso = raw.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ET)
            return dt.astimezone(ET)
        except ValueError:
            pass
    # "December 2, 2026 at 2:00 PM ET" / "tomorrow at 3pm" / "today at 4:30 p.m."
    m = re.search(
        r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
        r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
        r"\s+\d{1,2}(?:,?\s+\d{4})?\s+(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)",
        blob,
        re.I,
    )
    if m:
        dt = _parse_when(m.group(0))
        if dt:
            return dt
    m = re.search(
        r"\b(today|tomorrow)\b(?:[^\n]{0,40})?\b(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm))",
        blob,
        re.I,
    )
    if m:
        return _parse_relative(m.group(1), m.group(2))
    m = re.search(
        r"(?:callback|call(?:\s+you)?\s+back|booked|scheduled)\s+(?:for\s+|at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm))",
        blob,
        re.I,
    )
    if m:
        return _parse_relative("today", m.group(1))
    return None


def _parse_when(phrase: str) -> datetime | None:
    phrase = re.sub(r"[,\s]+", " ", phrase.strip(), flags=re.I)
    phrase = re.sub(r"\s+at\s+", " ", phrase, flags=re.I)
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
                now = datetime.now(ET)
                dt = dt.replace(year=now.year)
            return dt.replace(tzinfo=ET)
        except ValueError:
            continue
    return None


def _parse_relative(day_word: str, time_str: str) -> datetime | None:
    now = datetime.now(ET)
    t = _parse_clock(time_str)
    if not t:
        return None
    hour, minute = t
    base = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day_word.lower() == "tomorrow" or (day_word.lower() == "today" and base <= now):
        if day_word.lower() == "tomorrow":
            base = base + timedelta(days=1)
        elif base <= now:
            base = base + timedelta(days=1)
    return base


def _parse_clock(time_str: str) -> tuple[int, int] | None:
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", time_str, re.I)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ap = m.group(3).lower()
    if hour == 12:
        hour = 0 if ap == "am" else 12
    elif ap == "pm":
        hour += 12
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def default_due() -> datetime:
    now = datetime.now(ET)
    due = now.replace(hour=17, minute=0, second=0, microsecond=0)
    if due <= now:
        due = due + timedelta(days=1)
    return due


def outcome_tags(payload: dict[str, Any], booked: datetime | None) -> list[str]:
    text = text_blob(payload).lower()
    tags: list[str] = []
    if re.search(r"\b(do not call|don't call|dnc|remove me|take me off)\b", text):
        tags.append("status:dnc")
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

    fields = extract_fields(payload, phone)
    email = extract_email(text_blob(payload))
    booked = parse_booked_time(payload)
    due = booked or default_due()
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
    if created is False:
        # Fill name only when missing / placeholder.
        existing_first = (contact.get("firstName") or "").strip()
        if first and (not existing_first or existing_first.lower() in {"unknown", "inbound", "seller"}):
            update_body["firstName"] = first
            if last:
                update_body["lastName"] = last
    if test:
        update_body["dnd"] = True
    if update_body:
        updated = update_contact(settings["token"], contact_id, update_body)
        if updated:
            contact = updated

    display_name = (
        contact.get("name")
        or " ".join(p for p in (contact.get("firstName"), contact.get("lastName")) if p)
        or (f"{first} {last or ''}".strip() if first else "seller")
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
        if due.date() != datetime.now(ET).date():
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
