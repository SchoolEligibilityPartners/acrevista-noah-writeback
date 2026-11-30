#!/usr/bin/env python3
"""Unit tests for seller-turn extraction (no network, no secrets)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import server as s

# Minimal payload matching Dustin's 2026-11-30 inbound test call.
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


def main() -> None:
    first, last = s.extract_name(CALL)
    assert (first, last) == ("Dave", "Roberts"), (first, last)
    fields = s.extract_fields(CALL, "+19313344702")
    assert fields.get("county") == "Union", fields
    assert fields.get("property_state") == "FL", fields
    assert fields.get("acres") == "10", fields
    assert fields.get("apn") == "061004714343", fields
    assert fields.get("asking_price") == "179900", fields
    assert fields.get("phone_2") == "+16156696149", fields
    booked = s.parse_booked_time(CALL, s.call_datetime(CALL))
    assert booked is not None and booked.isoformat() == "2026-12-04T13:00:00-05:00", booked
    email = s.extract_email(s.seller_text(CALL)) or s.extract_email(CALL["summary"])
    assert email == "authors@landdev.com", email
    tags = s.outcome_tags(CALL, booked)
    assert "noah:callback-booked" in tags, tags
    assert "noah:written-offer" not in tags, tags
    print("PASS")


if __name__ == "__main__":
    # Also run against a saved full call payload when present (local only).
    saved = Path("/tmp/dustin-noah-test-call.json")
    if saved.exists():
        payload = json.loads(saved.read_text())
        first, last = s.extract_name(payload)
        assert (first, last) == ("Dave", "Roberts"), (first, last)
    main()
