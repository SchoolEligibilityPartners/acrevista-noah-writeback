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
