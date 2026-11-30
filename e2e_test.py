#!/usr/bin/env python3
"""End-to-end test: POST a fake Bland webhook, confirm GHL note+task, then delete the test contact and tasks.

Never prints tokens. Uses a 555 test number and the TEST - delete tag.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Reuse the service helpers.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import (  # noqa: E402
    ET,
    ghl_request,
    last10,
    normalize_phone,
    search_contact,
)

LOC = os.environ.get("GHL_LOCATION_ID", "zSYTVvDLgKPWZZ3YPv2Q")
CLINT = os.environ.get("GHL_CLINT_USER_ID", "JOVWPRsX1YFDGdYaxYAb")
BASE_URL = os.environ.get("WRITEBACK_URL", "http://127.0.0.1:8087")
SAMPLE = Path(__file__).resolve().parent / "sample_webhook.json"
EXPECTED_DUE_PREFIXES = ("2026-12-02T14:00:00-05:00", "2026-12-02T19:00:00")  # 2:00 PM ET Dec 2, 2026


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    sys.exit(1)


def post_webhook(payload: dict, secret: str) -> tuple[int, dict]:
    data = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "X-Webhook-Secret": secret}
    req = urllib.request.Request(BASE_URL.rstrip("/") + "/webhook/bland", data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
    body = json.loads(raw) if raw else {}
    return status, body


def main() -> None:
    token = os.environ.get("GHL_PIT_TOKEN") or ""
    if not token:
        fail("GHL_PIT_TOKEN is not set")
    secret = os.environ.get("BLAND_WEBHOOK_SECRET") or ""
    payload = json.loads(SAMPLE.read_text())
    phone = normalize_phone(payload["from"])
    call_id = payload["call_id"]

    status, result = post_webhook(payload, secret)
    print("webhook HTTP", status, "ok", result.get("ok"), "keys", sorted(result.keys()))
    if status != 200 or not result.get("ok"):
        fail(f"webhook did not succeed: {result}")
    contact_id = result.get("contact_id")
    note_id = result.get("note_id")
    task_id = result.get("task_id")
    if result.get("deduped"):
        print("webhook was a dedupe of a prior test POST; verifying existing GHL records")
        if not contact_id:
            fail("deduped response missing contact_id")
        st, notes_wrap = ghl_request("GET", f"/contacts/{contact_id}/notes", token)
        notes = (notes_wrap or {}).get("notes") or (notes_wrap or {}).get("data") or [] if st == 200 else []
        note = next((n for n in notes if f"Bland call id: {call_id}" in (n.get("body") or "")), None)
        if not note:
            fail("deduped call id not found in contact notes")
        note_id = note.get("id")
        st, tasks_wrap = ghl_request("GET", f"/contacts/{contact_id}/tasks", token)
        tasks = (tasks_wrap or {}).get("tasks") or (tasks_wrap or {}).get("data") or [] if st == 200 else []
        task = next((tk for tk in tasks if tk.get("assignedTo") == CLINT and str(tk.get("title") or "").startswith("TEST - delete")), None)
        if not task:
            fail("deduped contact missing Clint TEST task")
        task_id = task.get("id")
        result["note_id"] = note_id
        result["task_id"] = task_id
        result["test"] = True
        result["booked"] = True
        due = str(task.get("dueDate") or result.get("due") or "")
        result["due"] = due
    if not contact_id or not result.get("note_id") or not result.get("task_id"):
        fail("missing contact_id, note_id, or task_id")
    note_id = result.get("note_id")
    task_id = result.get("task_id")
    if not result.get("test"):
        fail("handler did not flag this as a test payload")
    if not result.get("booked"):
        fail("handler did not detect the booked callback time")
    if not any((result.get("due") or "").startswith(p) for p in EXPECTED_DUE_PREFIXES):
        fail(f"unexpected due {result.get('due')}, wanted one of {EXPECTED_DUE_PREFIXES}")

    # Confirm via GHL reads (ids and flags only).
    st, contact_wrap = ghl_request("GET", f"/contacts/{contact_id}", token)
    if st != 200:
        fail(f"GET contact HTTP {st}")
    contact = (contact_wrap or {}).get("contact") or contact_wrap
    tags = [str(t).lower() for t in (contact.get("tags") or [])]
    print("contact tags", tags)
    if "test - delete" not in tags:
        fail("contact missing TEST - delete tag")
    if "noah-intake" not in tags:
        fail("contact missing noah-intake tag")
    # phone last-4 only
    print("contact phone last10 present", bool(last10(contact.get("phone"))))
    if last10(contact.get("phone")) != last10(phone):
        fail("contact phone does not match the test number")

    st, notes_wrap = ghl_request("GET", f"/contacts/{contact_id}/notes", token)
    if st != 200:
        fail(f"GET notes HTTP {st}")
    notes = (notes_wrap or {}).get("notes") or (notes_wrap or {}).get("data") or []
    note = next((n for n in notes if n.get("id") == note_id), None)
    if not note:
        fail("created note not found on the contact")
    body = note.get("body") or ""
    needed = ["TEST - delete", f"Bland call id: {call_id}", "Recording: https://example.com/test-recordings/", "Summary:", "Transcript excerpt:"]
    missing = [s for s in needed if s not in body]
    if missing:
        fail(f"note missing pieces: {missing}")
    print("note ok, chars", len(body))

    st, tasks_wrap = ghl_request("GET", f"/contacts/{contact_id}/tasks", token)
    if st != 200:
        fail(f"GET tasks HTTP {st}")
    tasks = (tasks_wrap or {}).get("tasks") or (tasks_wrap or {}).get("data") or []
    task = next((t for t in tasks if t.get("id") == task_id), None)
    if not task:
        fail("created task not found on the contact")
    print(
        "task assignedTo",
        task.get("assignedTo"),
        "dueDate",
        task.get("dueDate"),
        "title_is_test",
        str(task.get("title") or "").startswith("TEST - delete"),
    )
    if task.get("assignedTo") != CLINT:
        fail(f"task not assigned to Clint id {CLINT}")
    due = str(task.get("dueDate") or "")
    if not (due.startswith("2026-12-02T19:00:00") or due.startswith("2026-12-02T14:00:00")):
        fail(f"task dueDate unexpected: {due}")
    if not str(task.get("title") or "").startswith("TEST - delete"):
        fail("task title not marked TEST - delete")

    # Idempotency: posting the same call again must not create another note/task.
    status2, result2 = post_webhook(payload, secret)
    print("dedupe HTTP", status2, "deduped", result2.get("deduped"), "note", result2.get("note_id"))
    if not result2.get("deduped") or result2.get("note_id") != note_id:
        fail("second POST did not dedupe against the existing Bland call id")

    # Delete every task on this test contact, then the contact itself.
    st, tasks_wrap = ghl_request("GET", f"/contacts/{contact_id}/tasks", token)
    tasks = (tasks_wrap or {}).get("tasks") or (tasks_wrap or {}).get("data") or [] if st == 200 else []
    task_ids = [t.get("id") for t in tasks if t.get("id")]
    print("deleting tasks", len(task_ids))
    for tid in task_ids:
        dst, _ = ghl_request("DELETE", f"/contacts/{contact_id}/tasks/{tid}", token)
        print("  DELETE task", tid, "HTTP", dst)
        if dst not in (200, 201, 204):
            fail(f"DELETE task {tid} HTTP {dst}")

    dst, _ = ghl_request("DELETE", f"/contacts/{contact_id}", token)
    print("DELETE contact HTTP", dst)
    if dst not in (200, 201, 204):
        fail(f"DELETE contact HTTP {dst} — delete leftover contact {contact_id} and its tasks in GHL")

    st, _ = ghl_request("GET", f"/contacts/{contact_id}", token)
    print("GET deleted contact HTTP", st)
    if st not in (404, 400):
        # Some APIs return 200 with empty; treat remaining contact as failure.
        if st == 200:
            fail(f"contact {contact_id} still exists after delete")
    leftover = None
    for _ in range(6):
        leftover = search_contact(token, LOC, phone)
        if not leftover or leftover.get("id") != contact_id:
            leftover = None
            break
        time.sleep(1.5)
    if leftover and leftover.get("id") == contact_id:
        fail("search still returns the deleted test contact")
    print("PASS")


if __name__ == "__main__":
    main()
