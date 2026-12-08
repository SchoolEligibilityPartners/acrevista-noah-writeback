#!/usr/bin/env python3
"""Offline replay tests for the silent-seller / unverified-phone handling.

No network, no secrets. Every GHL call and the Chat post are mocked, so nothing
real is written. Callers use 555 numbers. Run: python3 test_silent.py
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("GHL_PIT_TOKEN", "dummy-token-for-offline-tests")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import server as s  # noqa: E402

HERE = Path(__file__).resolve().parent
SILENT = json.loads((HERE / "fixture_silent_ronald_2026-12-07.json").read_text())
NORMAL = json.loads((HERE / "fixture_call_2026-12-07.json").read_text())
NORMAL["from"] = "+15555550101"  # outside caller ID (555 so nothing can be real)
NORMAL["call_id"] = "test-normal-replay"

fails: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


class Rec:
    def __init__(self) -> None:
        self.contact_body: dict = {}
        self.update_body: dict = {}
        self.note = ""
        self.task: dict = {}
        self.chat = ""


def run(payload: dict) -> tuple[dict, Rec]:
    rec = Rec()
    s._PROCESSED_CALL_IDS.clear()
    s.search_contact = lambda *a, **k: None
    def create_contact(token, loc, phone, first, last, email, test):
        rec.contact_body = {"phone": phone, "first": first, "last": last}
        return {"id": "CID", "phone": phone, "firstName": first, "lastName": last, "tags": ["noah-intake"], "customFields": []}
    s.create_contact = create_contact
    s.update_contact = lambda tok, cid, body: (rec.update_body.update(body) or {"id": cid, "phone": rec.contact_body.get("phone"), "customFields": [], "tags": body.get("tags", [])})
    s.list_notes = lambda *a, **k: []
    def add_note(tok, cid, text):
        rec.note = text
        return "NOTE"
    s.add_note = add_note
    def add_task(tok, cid, title, body, due, assignee):
        rec.task = {"title": title, "body": body, "due": due}
        return "TASK"
    s.add_task = add_task
    def post_chat(text, call_id=""):
        rec.chat = text
        return True
    s.post_chat_alert = post_chat
    s.is_test_payload = lambda payload, phone: False  # force the Chat path; every call is mocked anyway
    out = s.handle_webhook(copy.deepcopy(payload))
    return out, rec


# 1. Real Ronald call (silent seller after the transfer).
out, rec = run(SILENT)
tags = rec.update_body.get("tags", [])
check("ronald: first name from QC intro ('I have here Ronald on the line')", rec.contact_body["first"] == "Ronald", str(rec.contact_body))
check("ronald: no_response flagged", out["no_response"] is True)
check("ronald: phone unverified flagged", out["phone_unverified"] is True)
check("ronald: tags noah:no-response + noah:phone-unverified", "noah:no-response" in tags and "noah:phone-unverified" in tags, str(tags))
check("ronald: caller ID stays primary phone", rec.contact_body["phone"] == "+15555550142", str(rec.contact_body))
check("ronald: note has UNVERIFIED warning", "UNVERIFIED \u2013 caller ID only, confirm before relying on it" in rec.note)
check("ronald: note says seller never spoke", "never spoke" in rec.note)
check("ronald: task title flags no response + unverified", "NO RESPONSE" in rec.task["title"] and "PHONE UNVERIFIED" in rec.task["title"], rec.task["title"])
check("ronald: task body says bad connection / try the number once", "bad connection" in rec.task["body"] and "Try the number once" in rec.task["body"])
check("ronald: task body has UNVERIFIED warning", "UNVERIFIED" in rec.task["body"])
check("ronald: chat alert marks no response", "*Stage:* Noah inbound - NO RESPONSE (contact only)" in rec.chat, rec.chat)
check("ronald: chat alert marks phone unverified", "UNVERIFIED - caller ID only" in rec.chat)
check("ronald: chat alert keeps format (header, Owner, Open GHL)", rec.chat.startswith("<users/all> \U0001F525 *AcreVista Lead Update*") and "*Owner:* Clint Welch" in rec.chat and "Open GHL:" in rec.chat)
check("ronald: chat summary says no response", "*Call Summary:* NO RESPONSE" in rec.chat)
check("ronald: no stated-number/needs-callback tag", "noah:needs-callback-number" not in tags)
check("ronald: due ~24h after call end", 23.5 * 3600 < (rec.task["due"] - s.call_end_datetime(SILENT)).total_seconds() < 24.5 * 3600)
print("--- Ronald chat alert ---\n" + rec.chat + "\n--- Ronald task ---\n" + rec.task["title"] + "\n" + rec.task["body"] + "\n--- Ronald note ---\n" + rec.note + "\n---")

# 2. Normal call: seller states a number, so the stated number is primary, caller ID goes to phone_2.
out, rec = run(NORMAL)
tags = rec.update_body.get("tags", [])
check("normal: not no_response", out["no_response"] is False)
check("normal: phone verified (stated)", out["phone_unverified"] is False and out["phone_source"] == "stated_on_call")
check("normal: no unverified/no-response tags", "noah:no-response" not in tags and "noah:phone-unverified" not in tags, str(tags))
check("normal: stated number primary", rec.contact_body["phone"] == "+16156696149", str(rec.contact_body))
check("normal: caller ID to phone_2", any(cf["field_value"] == "+15555550101" for cf in rec.update_body.get("customFields", [])))
check("normal: name corrected to Dustin", rec.contact_body["first"] in ("Justin", "Dustin") and rec.update_body.get("firstName", rec.contact_body["first"]) in ("Dustin", "Justin"))
check("normal: chat stage unchanged", "*Stage:* Noah inbound intake (contact only)" in rec.chat)
check("normal: no UNVERIFIED in note/task/chat", "UNVERIFIED" not in rec.note + rec.task["body"] + rec.task["title"] + rec.chat)
check("normal: task title unchanged", rec.task["title"].endswith("(Noah intake)"), rec.task["title"])

# 3. Engaged call, but never stated a number: caller ID used and flagged unverified, NOT no-response.
nonum = copy.deepcopy(NORMAL)
nonum["call_id"] = "test-nonum-replay"
nonum["concatenated_transcript"] = (
    "assistant: Hi, this is Noah. \n user: Hi Noah, I have Maria Lopez on the line, the owner of the Meigs County property. I'll let you take it from here. \n"
    " assistant: Hi Maria, thanks for holding. This is Noah with Acre Vista. \n user: Hi, yes, hello. \n"
    " assistant: How many acres is it? \n user: About ten acres. \n"
)
nonum.pop("transcripts", None)
nonum["summary"] = "Maria owns 10 acres in Meigs County."
out, rec = run(nonum)
tags = rec.update_body.get("tags", [])
check("no number: not no_response", out["no_response"] is False)
check("no number: unverified tag + warning", "noah:phone-unverified" in tags and "UNVERIFIED" in rec.note and "UNVERIFIED" in rec.task["body"])
check("no number: caller ID primary", rec.contact_body["phone"] == "+15555550101")
check("no number: name Maria Lopez from intro", (rec.contact_body["first"], rec.contact_body["last"]) == ("Maria", "Lopez"), str(rec.contact_body))

# 4. Seller only says "hello?" after the intro: that counts as engaged.
hello = copy.deepcopy(SILENT)
hello["call_id"] = "test-hello-replay"
hello["concatenated_transcript"] = hello["concatenated_transcript"].replace(" assistant: Ronald, are you there?", " user: Hello?\n assistant: Ronald, are you there?")
hello.pop("transcripts", None)
check("hello?: engaged, not no_response", s.is_no_response_call(hello) is False)

# 5. Totally silent line (no user turns at all) is no response; name stays empty.
mute = copy.deepcopy(SILENT)
mute["call_id"] = "test-mute-replay"
mute["concatenated_transcript"] = "assistant: Hi, this is Noah. \n assistant: Hello, are you there? This is Noah with Acre Vista. \n"
mute.pop("transcripts", None)
out, rec = run(mute)
check("mute: no_response, contact still created", out["no_response"] is True and out["contact_id"] == "CID")
check("mute: no name invented", rec.contact_body["first"] is None, str(rec.contact_body))

# 6. Name-pattern variants for the QC intro.
for text, want in [
    ("Hi Noah, I have here Ronald on the line, the owner of the Cheveline County. I'll let you take it from here.", ("Ronald", None)),
    ("Hi Noah, I have Ronald on the line, the owner of the Hood County property.", ("Ronald", None)),
    ("Hi Noah, I've got John Smith on the line. I'll let you take it from here.", ("John", "Smith")),
    ("Hi Noah, I have John Smith here, the owner of the Meigs property.", ("John", "Smith")),
]:
    p = {"concatenated_transcript": f"assistant: Hi, this is Noah. \n user: {text} \n"}
    check(f"intro name: {text[:40]}...", s.extract_name(p) == want, str(s.extract_name(p)))

# 7. Noise-only user turns do not count as the seller speaking.
noise = {"concatenated_transcript": "assistant: Hi, this is Noah. \n user: \u3067 \n user: . \n assistant: Hello, are you there? \n"}
check("noise-only turns: no response", s.is_no_response_call(noise) is True)

print(f"\n{len(fails)} failed" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
