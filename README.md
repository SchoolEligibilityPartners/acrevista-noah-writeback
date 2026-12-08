# Noah GHL write-back

Small always-on HTTP service. When a Noah (Bland) call ends, the post-call webhook hits `POST /webhook/bland`. The service looks up the GHL contact by caller phone, or creates one tagged `noah-intake`, writes intake answers onto existing custom fields, adds a note (summary, recording link, transcript excerpt, Bland call id), and creates a callback task assigned to Clint (head of acquisitions).

Rules baked in:

- Do not move opportunity stages.
- Do not send any message to the seller.
- Write only existing custom fields. Never write offer-pipeline money fields (Est Retail, Std Offer 45%, Max 55%, Resale 85%, Clint Verbal Cap, Offer Approval, Comp Status). Purchase Date is written only when an exact calendar date is present.
- Primary phone = the callback number the seller states on the call (last stated: Noah's single end read-back, or a correction after it), whatever the caller ID is. An outside caller ID that differs goes to Phone 2. Contacts are matched by the stated number first, then the outside caller ID.
- No stated number: an outside caller ID is used; if the caller ID is ours or a BatchDialer line, the contact is still created without a phone and tagged `noah:needs-callback-number`. Noah, GHL, and BatchDialer numbers are never accepted as a callback number (Dustin's cell is accepted).
- Clint task due 24 hours after the call ends (Noah says Clint will call within 24 hours; no seller-chosen time).
- Every non-test intake posts a lead alert to the AcreVista Deals Google Chat space right after the GHL contact, note and task are saved (same text as the GHL "Lead Update" workflow). Needs host env `GOOGLE_CHAT_WEBHOOK_URL`; failure is logged, retried once, and never blocks the GHL write. Resent Bland webhooks (same call id) do not re-post.
- Seller never states a name: the first/last name the calling team announced in the transfer intro ("I have Ronald on the line") is used.
- Caller ID is the only phone (no number stated on the call): contact is tagged `noah:phone-unverified`; the note, Clint's task (title and body) and the Chat alert say "UNVERIFIED - caller ID only, confirm before relying on it".
- Silent seller (no words after the calling team's intro, no stated number): contact is still created and tagged `noah:no-response`; the task says the seller never spoke, likely a bad connection, try the number once; the Chat alert Stage reads "Noah inbound - NO RESPONSE". Offline replay tests: `python3 test_silent.py`.
- Note is short: seller, labeled callback number, property fields, asking price, summary, recording, call id.
- If `BLAND_WEBHOOK_SECRET` is set, requests must present it as `X-Webhook-Secret`, `Authorization: Bearer`, or `?secret=`.
- Payloads/contacts clearly marked as tests (metadata.test, `test-` call ids, or 555 numbers) also get the `TEST - delete` tag and DND.

## Run locally

```bash
export GHL_PIT_TOKEN=...   # never echo
export BLAND_WEBHOOK_SECRET=dev-secret
python3 server.py
# in another shell
curl -sS -X POST http://127.0.0.1:8080/webhook/bland \
  -H 'Content-Type: application/json' \
  -H 'X-Webhook-Secret: dev-secret' \
  --data @sample_webhook.json
```

Health check: `GET /health`.

## Hosting

This needs a public URL that stays on. Render's free web service plan spins down after 15 minutes idle (~1 minute cold start), which can miss a Bland webhook. Render's cheapest always-on plan is **$7/month** (0.5 CPU / 512 MB). Do not create a paid service without Dustin's OK.

The connected Render workspace is the School Eligibility Partners account, not a dedicated AcreVista workspace. Do not deploy AcreVista secrets onto that workspace without an explicit OK.

Start command: `python3 server.py`. Runtime: Python 3. Store secrets as host env vars only.

## Point Bland at it

Once hosted, set the inbound number `+19314633018` webhook to `https://<host>/webhook/bland`. Do not put the secret in the repo or in chat logs.
