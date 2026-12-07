#!/usr/bin/env python3
"""Unit tests for seller-turn extraction (no network, no secrets)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import server as s

# Minimal payload matching Dustin's first 2026-11-30 inbound test call (Dave Roberts).
CALL = {
    "started_at": "2026-11-30T17:31:50.000Z",
    "from": "+19313344702",
    "to": "+19314633018",
    "inbound": True,
    "summary": (
        "Spoke with Dave Roberts, sole owner of a 10-acre land property in Union County, Florida "
        "(APN 061004714343). Contact information is 615-669-6149 and authors@landdev.com. "
        "A callback with head of acquisitions Clint is booked for next Friday at 1:00 PM Eastern."
    ),
    "concatenated_transcript": (
        "assistant: Hi, this is Noah with Acre Vista. Our caller just passed you over so I can ask "
        "a few quick questions about the property. Who am I speaking with? \n"
        " user: で \n"
        " assistant: Hi, this is Noah with Acre Vista. Our caller just passed you over so I can ask "
        "a few quick questions about the property. Who am I speaking with? \n"
        " user: Dave Roberts. \n"
        " assistant: Hi Dave. We buy land, and we're interested in your property. "
        "Is now an okay time for a couple of quick questions? It'll just take a few minutes. \n"
        " user: yes \n"
        " assistant: Great. What's the best number for a callback? \n"
        " user: Six one five. six six nine. six one four nine. \n"
        " assistant: Got it. And what's the best email if we send a written offer? \n"
        " user: Authors. at. landdev.com. \n"
        " assistant: Okay. Are you the owner on the title, and is anyone else on the deed we'd need to include? \n"
        " user: Yes, I'm the owner. Nobody else on the deed. \n"
        " assistant: Sounds good. What county is the property in, and do you have the address or the APN, the parcel number? \n"
        " user: Union County, Florida, APN zero 0610047143 four three. \n"
        " assistant: Got it. How many acres is it? \n"
        " user: Ten. \n"
        " assistant: Understood. Do you have a ballpark asking price in mind? \n"
        " user: One seventy-nine nine. \n"
        " assistant: Alright, Dave. Thanks for all that info. Our head of acquisitions, Clint, will be in touch. "
        "Would you like to schedule a specific day and time for him to call you back? \n"
        " user: Yeah, let's do next. next Friday at one o'clock p.m Eastern. \n"
    ),
}

# Second test call: David, Modoc County CA. Seller never said the county/state; they are in the summary.
CALL2 = {
    "started_at": "2026-11-30T21:38:44.000Z",
    "from": "+19313344702",
    "to": "+19314633018",
    "inbound": True,
    "summary": (
        "Spoke with David, the sole owner and decision-maker for a 10-acre property in Modoc County "
        "(APN 0011634784). The land features 300 feet of road frontage, electric utility access at the street, "
        "no structures, no HOA, and no back taxes. David is ready to sell within a month with a ballpark ask "
        "of $149,900. Best contact info is 615-669-6149 and blue rose seven three at Yahoo.com. "
        "A callback with Clint, the head of acquisitions, was scheduled for this Friday at 12:00 PM."
    ),
    "concatenated_transcript": (
        "assistant: Hi, this is Noah with Acre Vista. Our caller just passed you over. Who am I speaking with? \n"
        " user: David. \n"
        " assistant: Alright David, nice to meet you. We buy land, and we're interested in your property on "
        "County Road Twelve in Modoc County. Is now an okay time for a couple of quick questions? "
        "It'll just take a few minutes. \n"
        " user: Yeah, let's go. \n"
        " assistant: Great. What's the best number for a callback? \n"
        " user: Six one five six six nine six one four nine. \n"
        " assistant: Got it. And what's the best email if we send a written offer? \n"
        " user: Blue Rose Seven Three at Yahoo.com. \n"
        " assistant: Sounds good. I have the county as Modoc, but do you happen to have the address or the APN, "
        "the parcel number? \n"
        " user: Yes, it's going to be the APN is zero zero one one six three four seven eight four. \n"
        " assistant: Thanks. How many acres is it? \n"
        " user: ten \n"
        " assistant: Understood. Do you have a ballpark asking price in mind? \n"
        " user: Yeah, one forty nine nine. \n"
        " assistant: Alright, David. Our head of acquisitions, Clint, will be in touch. "
        "What day and time works best for him to reach out? \n"
        " user: Friday. This coming Friday at twelve o'clock. \n"
        " assistant: Friday at twelve works. Just to confirm, that's P.M., right? \n"
        " user: Correct. \n"
    ),
}


def check(call, expect):
    first, last = s.extract_name(call)
    assert (first, last) == expect["name"], (first, last)
    fields = s.extract_fields(call, expect["ani"])
    for key, want in expect["fields"].items():
        assert fields.get(key) == want, f"{key}: {fields.get(key)!r} != {want!r}"
    booked = s.parse_booked_time(call, s.call_datetime(call))
    assert booked is not None and booked.isoformat() == expect["booked"], booked
    email = s.extract_email(s.seller_text(call)) or s.extract_email(call.get("summary") or "")
    assert email == expect["email"], email
    tags = s.outcome_tags(call, booked)
    assert "noah:callback-booked" in tags, tags
    assert "noah:written-offer" not in tags, tags
    assert "status:dnc" not in tags, tags
    assert not s.is_company_phone(fields.get("phone_2")), fields.get("phone_2")


def main() -> None:
    assert s.parse_asking_price("Blue Rose Seven Three at Yahoo.com.") is None
    assert s.parse_asking_price("Yeah, one forty nine nine.", require_context=True) == "149900"
    assert s.parse_asking_price("One seventy-nine nine.", require_context=True) == "179900"
    assert s.is_company_phone("+16156696149")
    assert s.is_company_phone("931-463-3018")
    assert s.normalize_phone("0011634784") is None

    check(
        CALL,
        {
            "name": ("Dave", "Roberts"),
            "ani": "+19313344702",
            "fields": {
                "county": "Union",
                "property_state": "FL",
                "acres": "10",
                "apn": "061004714343",
                "asking_price": "179900",
                "phone_2": "+19313344702",  # 615-669-6149 is an AcreVista line
            },
            "booked": "2026-12-04T13:00:00-05:00",
            "email": "authors@landdev.com",
        },
    )
    check(
        CALL2,
        {
            "name": ("David", None),
            "ani": "+19313344702",
            "fields": {
                "county": "Modoc",
                "property_state": "CA",
                "acres": "10",
                "apn": "0011634784",
                "asking_price": "149900",
                "phone_2": "+19313344702",
            },
            "booked": "2026-12-04T12:00:00-05:00",
            "email": "blueroseseventhree@yahoo.com",
        },
    )
    print("PASS")


# ---------------------------------------------------------------------------
# Dec 7 2026 rules: stated callback number is always the primary phone.
# ---------------------------------------------------------------------------
HERE = Path(__file__).resolve().parent
REAL_DEC7 = json.loads((HERE / "fixture_call_2026-12-07.json").read_text())


def synth(ani: str, turns: list[tuple[str, str]], **extra) -> dict:
    payload = {
        "call_id": extra.pop("call_id", "synthetic-unit"),
        "started_at": "2026-12-07T15:00:00.000Z",
        "call_length": 3.0,
        "from": ani,
        "to": "+19314633018",
        "inbound": True,
        "status": "completed",
        "completed": True,
        "summary": extra.pop("summary", ""),
        "transcripts": [{"user": who, "text": text} for who, text in turns],
    }
    payload.update(extra)
    return payload


READBACK = "Before we wrap up, let me confirm. I have {name}, and the best number to reach you is {digits}. Is that right?"


class FakeGHL:
    """Stands in for the GHL calls in handle_webhook. No network."""

    def __init__(self, existing: dict | None = None):
        self.contacts = dict(existing or {})
        self.created = []
        self.updates = []
        self.notes = []
        self.tasks = []

    def install(self):
        s.cfg = lambda: {
            "token": "x", "location_id": "loc", "noah_number": "+19314633018",
            "clint_user_id": "JOVWPRsX1YFDGdYaxYAb", "bland_api_key": "",
        }
        s.search_contact = self.search
        s.create_contact = self.create
        s.update_contact = self.update
        s.list_notes = lambda token, cid: []
        s.add_note = lambda token, cid, body: (self.notes.append((cid, body)) or "note1")
        s.add_task = lambda token, cid, title, body, due, who: (self.tasks.append((cid, title, body, due, who)) or "task1")
        s._PROCESSED_CALL_IDS.clear()
        return self

    def search(self, token, loc, phone):
        for c in self.contacts.values():
            if s.last10(c.get("phone")) == s.last10(phone):
                return c
        return None

    def create(self, token, loc, phone, first, last, email, test):
        c = {"id": f"c{len(self.contacts) + 1}", "phone": phone, "firstName": first, "lastName": last, "tags": []}
        self.contacts[c["id"]] = c
        self.created.append(c)
        return c

    def update(self, token, cid, body):
        self.updates.append((cid, body))
        self.contacts[cid].update({k: v for k, v in body.items() if k in ("phone", "firstName", "lastName", "tags")})
        return self.contacts[cid]


def field(updates, key):
    fid = s.FIELD_IDS[key]
    for _, body in updates:
        for f in body.get("customFields") or []:
            if f["id"] == fid:
                return f["field_value"]
    return None


def test_dec7_real_call():
    p = REAL_DEC7
    phone, src = s.choose_ghl_contact_phone(p, "+19314633018")
    assert phone == "+16156696149" and src == "stated_on_call", (phone, src)
    assert s.extract_name(p) == ("Dustin", None), s.extract_name(p)
    fields = s.extract_fields(p, p["from"])
    assert fields.get("asking_price") == "700000", fields
    assert fields.get("acres") == "100", fields
    assert fields.get("apn") == "00116754321", fields
    assert "phone_2" not in fields, fields
    due = s.default_due(s.call_datetime(p), p)
    assert due.isoformat() == "2026-12-08T09:58:00-05:00", due
    g = FakeGHL().install()
    r = s.handle_webhook(json.loads(json.dumps(p)))
    assert r["ok"] and r["phone_source"] == "stated_on_call", r
    assert g.created[0]["phone"] == "+16156696149"
    assert g.created[0]["firstName"] == "Dustin", g.created[0]
    assert field(g.updates, "asking_price") == "700000"
    note = g.notes[0][1]
    assert "CALLBACK NUMBER (stated on call): (615) 669-6149" in note, note
    assert "Transcript excerpt" not in note and "assistant:" not in note
    assert "Asking: $700,000" in note
    assert g.tasks[0][3].isoformat() == "2026-12-08T09:58:00-05:00"
    assert g.tasks[0][4] == "JOVWPRsX1YFDGdYaxYAb"


def test_batchdialer_ani_and_stated():
    p = synth("+18652041256", [
        ("user", "Hi Noah, I have Mary Jones on the line, the owner of the Meigs County property."),
        ("assistant", "Hi Mary, thanks for holding. This is Noah with Acre Vista."),
        ("user", "Hi."),
        ("assistant", "What's a good callback number so our team can reach you with an offer?"),
        ("user", "Nine three one, two four six, zero one four eight."),
        ("assistant", READBACK.format(name="Mary Jones", digits="nine, three, one, two, four, six, zero, one, four, eight")),
        ("user", "Yes, that's right."),
    ])
    assert s.choose_ghl_contact_phone(p, "+19314633018") == ("+19312460148", "stated_on_call")
    assert s.extract_name(p) == ("Mary", "Jones"), s.extract_name(p)
    assert "phone_2" not in s.extract_fields(p, p["from"])
    g = FakeGHL().install()
    s.handle_webhook(p)
    assert g.created[0]["phone"] == "+19312460148"
    assert field(g.updates, "phone_2") is None


def test_outside_ani_different_stated():
    p = synth("+14235551234".replace("555", "777"), [
        ("assistant", "Hi, this is Noah with Acre Vista. Who am I speaking with?"),
        ("user", "Bob Smith."),
        ("assistant", "What's a good callback number so our team can reach you with an offer?"),
        ("user", "Call my cell, eight six five, two zero four, one two nine nine."),
        ("assistant", READBACK.format(name="Bob Smith", digits="eight, six, five, two, zero, four, one, two, nine, nine")),
        ("user", "Correct."),
    ])
    phone, src = s.choose_ghl_contact_phone(p, "+19314633018")
    assert (phone, src) == ("+18652041299", "stated_on_call"), (phone, src)
    assert s.extract_name(p) == ("Bob", "Smith")
    assert s.extract_fields(p, p["from"]).get("phone_2") == "+14237771234"
    # Existing contact under the caller ID: match it, make stated number primary, ANI to phone_2.
    g = FakeGHL({"old": {"id": "old", "phone": "+14237771234", "firstName": "Bob", "tags": []}}).install()
    r = s.handle_webhook(p)
    assert r["contact_id"] == "old" and not g.created, r
    assert g.contacts["old"]["phone"] == "+18652041299"
    assert field(g.updates, "phone_2") == "+14237771234"


def test_correction_after_readback():
    p = synth("+19044091921", [
        ("user", "Hi Noah, I have Justin on the line, the owner of the Putnam County property."),
        ("assistant", "Hi Justin, thanks for holding. This is Noah with Acre Vista."),
        ("user", "I go."),
        ("user", "bless it."),
        ("assistant", "What's a good callback number so our team can reach you with an offer?"),
        ("user", "Nine three one two four six zero one four eight."),
        ("assistant", READBACK.format(name="Justin", digits="nine, three, one, two, four, six, zero, one, four, eight")),
        ("user", "Yeah, it's actually Dustin, and the number is nine three one, two four six, zero one four nine."),
    ])
    assert s.extract_name(p) == ("Dustin", None), s.extract_name(p)
    assert s.choose_ghl_contact_phone(p, "+19314633018")[0] == "+19312460149"
    p2 = synth("+19044091921", [
        ("assistant", READBACK.format(name="Justin", digits="nine, three, one, two, four, six, zero, one, four, eight")),
        ("user", "No, it's Dustin Chatman."),
    ])
    assert s.extract_name(p2) == ("Dustin", "Chatman"), s.extract_name(p2)
    p3 = synth("+19044091921", [
        ("assistant", READBACK.format(name="Justin", digits="nine, three, one, two, four, six, zero, one, four, eight")),
        ("user", "No, it's nine three one two four six zero one four seven."),
    ])
    assert s.extract_name(p3) == ("Justin", None), s.extract_name(p3)
    assert s.choose_ghl_contact_phone(p3, "+19314633018")[0] == "+19312460147"


def test_no_stated_number_dialer_ani():
    p = synth("+13525501564", [
        ("user", "Hi Noah, I have Carl on the line, the owner of the Marion County property."),
        ("assistant", "Hi Carl, thanks for holding. This is Noah with Acre Vista."),
        ("user", "Yeah, I gotta run, just have Clint call me."),
    ])
    assert s.choose_ghl_contact_phone(p, "+19314633018") == (None, "needs_callback_number")
    g = FakeGHL().install()
    r = s.handle_webhook(p)
    assert r["ok"] and r["needs_callback_number"], r
    assert g.created and g.created[0]["phone"] is None and g.created[0]["firstName"] == "Carl"
    tags = [t for _, b in g.updates for t in b.get("tags", [])]
    assert "noah:needs-callback-number" in tags, tags
    assert "NOT CAPTURED" in g.notes[0][1]
    # Our own lines are never accepted as a stated callback.
    p2 = synth("+13525501564", [("user", "Call nine three one, three four five, four four nine three.")])
    assert s.choose_ghl_contact_phone(p2, "+19314633018")[0] is None


def test_grouped_digits_and_acreage():
    p = synth("+18438696163", [
        ("assistant", "What's a good callback number so our team can reach you with an offer?"),
        ("user", "Nine thirty-one, two forty-six, oh one forty-eight."),
    ])
    assert s.choose_ghl_contact_phone(p, "+19314633018")[0] == "+19312460148"
    p2 = synth("+18438696163", [
        ("user", "It's twenty acres. My number is nine three one two four six zero one four eight."),
    ])
    assert s.choose_ghl_contact_phone(p2, "+19314633018")[0] == "+19312460148"
    assert s.parse_spoken_phone("twenty acres") is None


def test_county_from_intro():
    assert s.parse_county_name("I have Mary on the line, the owner of the Meigs County property.") == "Meigs"
    assert s.parse_county_name("It's in the Van Buren County area") == "Van Buren"
    assert s.parse_county_name("Yeah, it's in Fort Worth County, parcel") == "Fort Worth"


def test_price_filler():
    for txt, want in [
        ("About seven hundred thousand.", "700000"),
        ("Somewhere around two fifty.", "250000"),
        ("Roughly one forty nine nine.", "149900"),
        ("Probably around 150k", "150000"),
    ]:
        got = s.parse_asking_price(txt, require_context=True)
        assert got == want, (txt, got)
    assert s.parse_asking_price("Probably one to two months.", require_context=True) is None


def _capture_chat(fail_first=0, raise_exc=False):
    import os
    os.environ["GOOGLE_CHAT_WEBHOOK_URL"] = "https://chat.example.invalid/hook?key=SECRET"
    calls = []
    state = {"n": 0}

    def fake(url, text):
        state["n"] += 1
        calls.append((url, text))
        if raise_exc:
            raise OSError("boom")
        return 500 if state["n"] <= fail_first else 200

    s._chat_post = fake
    s.time.sleep = lambda *_: None
    return calls


def test_chat_alert_format_and_dedupe():
    import os
    calls = _capture_chat()
    g = FakeGHL().install()
    r = s.handle_webhook(json.loads(json.dumps(REAL_DEC7)))
    assert r["chat_alert"] is True and len(calls) == 1, (r, calls)
    text = calls[0][1]
    labels = ["Name", "Phone", "Stage", "Owner", "APN", "State", "County", "Acreage", "Est. Price", "Asked Price",
              "Purchase Price", "Purchase Date", "Address", "Campaign", "Motivation", "Call Summary", "Email"]
    assert text.startswith("<users/all> \U0001F525 *AcreVista Lead Update*\n\n"), text[:60]
    got = [l.split(":*")[0].lstrip("*") for l in text.split("\n") if l.startswith("*")]
    assert got == labels, got
    assert "*Name:* Dustin\n" in text and "*Phone:* +16156696149\n" in text
    assert "*Acreage:* 100\n" in text and "*Asked Price:* $700,000\n" in text
    assert "*Campaign:* AcreVista\n" in text
    assert text.rstrip().endswith("Open GHL: https://app.gohighlevel.com/v2/location/loc/contacts/detail/c1") or "/contacts/detail/c1" in text
    # resend of the same Bland webhook: no second post
    r2 = s.handle_webhook(json.loads(json.dumps(REAL_DEC7)))
    assert r2.get("deduped") and len(calls) == 1, (r2, calls)
    os.environ.pop("GOOGLE_CHAT_WEBHOOK_URL")


def test_chat_alert_needs_number_and_retry():
    import os
    calls = _capture_chat(fail_first=1)
    p = synth("+13525501564", [
        ("user", "Hi Noah, I have Carl on the line, the owner of the Marion County property."),
        ("assistant", "Hi Carl, thanks for holding. This is Noah with Acre Vista."),
        ("user", "Yeah, I gotta run, just have Clint call me."),
    ])
    p["call_id"] = "t-needs-number"
    FakeGHL().install()
    r = s.handle_webhook(p)
    assert r["needs_callback_number"] and r["chat_alert"] is True, r
    assert len(calls) == 2  # one retry after the 500
    assert "*Phone:* Not captured" in calls[-1][1], calls[-1][1]
    os.environ.pop("GOOGLE_CHAT_WEBHOOK_URL")


def test_chat_failure_never_breaks_write():
    import os
    calls = _capture_chat(raise_exc=True)
    g = FakeGHL().install()
    r = s.handle_webhook(json.loads(json.dumps(REAL_DEC7)))
    assert r["ok"] and r["chat_alert"] is False and r["note_id"] and r["task_id"], r
    assert len(calls) == 2 and len(g.notes) == 1 and len(g.tasks) == 1
    os.environ.pop("GOOGLE_CHAT_WEBHOOK_URL")


def test_chat_skipped_without_url_or_for_test_calls():
    import os
    os.environ.pop("GOOGLE_CHAT_WEBHOOK_URL", None)
    calls = _capture_chat()
    os.environ.pop("GOOGLE_CHAT_WEBHOOK_URL")
    FakeGHL().install()
    r = s.handle_webhook(json.loads(json.dumps(REAL_DEC7)))
    assert r["chat_alert"] is False and not calls
    calls = _capture_chat()
    p = json.loads(json.dumps(REAL_DEC7))
    p["call_id"] = "test-123"
    FakeGHL().install()
    r = s.handle_webhook(p)
    assert r["test"] and r["chat_alert"] is False and not calls
    os.environ.pop("GOOGLE_CHAT_WEBHOOK_URL")


def run_dec7():
    import importlib
    for fn in (test_dec7_real_call, test_batchdialer_ani_and_stated, test_outside_ani_different_stated,
               test_correction_after_readback, test_no_stated_number_dialer_ani,
               test_grouped_digits_and_acreage, test_county_from_intro, test_price_filler,
               test_chat_alert_format_and_dedupe, test_chat_alert_needs_number_and_retry,
               test_chat_failure_never_breaks_write, test_chat_skipped_without_url_or_for_test_calls):
        importlib.reload(s)
        globals()["s"] = s
        fn()
        print("ok", fn.__name__)


if __name__ == "__main__":
    saved = Path("/tmp/dustin-noah-test-call.json")
    if saved.exists():
        payload = json.loads(saved.read_text())
        first, last = s.extract_name(payload)
        assert (first, last) == ("Dave", "Roberts"), (first, last)
        fields = s.extract_fields(payload, "+19313344702")
        assert fields.get("asking_price") == "179900", fields
        assert fields.get("phone_2") == "+19313344702", fields
    saved2 = Path("/tmp/dustin-noah-test-call-2.json")
    if saved2.exists():
        payload = json.loads(saved2.read_text())
        first, last = s.extract_name(payload)
        assert (first, last) == ("David", None), (first, last)
        fields = s.extract_fields(payload, "+19313344702")
        assert fields.get("county") == "Modoc", fields
        assert fields.get("property_state") == "CA", fields
        assert fields.get("acres") == "10", fields
        assert fields.get("apn") == "0011634784", fields
        assert fields.get("asking_price") == "149900", fields
        assert fields.get("phone_2") == "+19313344702", fields
        booked = s.parse_booked_time(payload, s.call_datetime(payload))
        assert booked and booked.isoformat() == "2026-12-04T12:00:00-05:00", booked
    main()
    run_dec7()
    print("PASS ALL")
