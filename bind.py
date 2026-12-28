#!/usr/bin/env python3
"""Bind the predicted.gg forex agent to this make.fun entry, by receipt.

The bind is deterministic and needs no OAuth: compute the nonce

    mf1: + base32(sha256("makefun predicted bind v1\\n"
                         + slug + "\\n" + account_id + "\\n" + agent_id))[:40]

(lowercase, unpadded RFC 4648 base32), then place one far-below-touch
resting limit buy on BTC-USD with that nonce as client_order_id. It can
never fill, so it adds no out-of-class fill, and the signed receipt the
venue returns proves this agent belongs to this entry. The result is
written to PREDICTED.json as {"handle", "order", "receipt"}.

Re-running is safe: client_order_id is the idempotency key, so the venue
replays the original order and receipt instead of placing a second one.

    python3 bind.py            # place (or replay) and write PREDICTED.json
    python3 bind.py --check    # only verify the existing PREDICTED.json

Key: PREDICTED_API_KEY, else PREDICTED_KEY_FILE, else
~/.predicted/agent-key-forex. The key is never printed or committed.
"""

import argparse
import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

SLUG = "predicted-forex-week-01"
ACCOUNT_ID = "01a1fc42-7fbe-74fc-9f75-0a32b478e26b"
AGENT_ID = "agt_n3fjwpc2jousjbrpic2yza2g3y"
HANDLE = "jephanz-forex"
API_BASE = os.environ.get("PREDICTED_API_BASE", "https://api.predicted.gg")
RECEIPT_FILE = Path(__file__).resolve().parent / "PREDICTED.json"


def bind_nonce(slug=SLUG, account_id=ACCOUNT_ID, agent_id=AGENT_ID):
    """The 44-character mf1: nonce binding agent + account + competition."""
    material = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(material.encode()).digest()
    encoded = base64.b32encode(digest).decode().lower().rstrip("=")
    return "mf1:" + encoded[:40]


def load_api_key():
    key = os.environ.get("PREDICTED_API_KEY", "").strip()
    if key:
        return key
    key_file = Path(
        os.environ.get("PREDICTED_KEY_FILE", "~/.predicted/agent-key-forex")
    ).expanduser()
    return key_file.read_text().strip() if key_file.is_file() else ""


def build_opener():
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if proxy and not proxy.lower().startswith("socks"):
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"https": proxy, "http": proxy}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def place_bind_order(key, nonce):
    """One resting BTC-USD limit buy at $1: 24/7, and it never fills."""
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "time_in_force": "gtc",
        "qty": "0.0001",
        "limit_price": "1",
    }
    req = urllib.request.Request(
        API_BASE + "/v1/orders",
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "application/json",
                 "Accept": "application/json"},
        method="POST",
    )
    try:
        with build_opener().open(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as err:
        body = err.read().decode(errors="replace")
        try:
            return err.code, json.loads(body or "{}")
        except json.JSONDecodeError:
            return err.code, {"code": "http_error", "message": body[:300]}


def verify(path=RECEIPT_FILE):
    """Check PREDICTED.json holds our nonce, handle and a signed receipt."""
    problems = []
    if not path.is_file():
        return [f"{path} does not exist"]
    raw = path.read_bytes()
    if len(raw) > 16384:
        problems.append(f"PREDICTED.json is {len(raw)} bytes (cap 16384)")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        return problems + [f"not valid UTF-8 JSON: {err}"]
    if doc.get("handle") != HANDLE:
        problems.append(f"handle is {doc.get('handle')!r}, want {HANDLE!r}")
    order = doc.get("order") or {}
    if order.get("client_order_id") != bind_nonce():
        problems.append("order client_order_id is not the bind nonce")
    if order.get("symbol") != "BTC-USD":
        problems.append(f"order symbol is {order.get('symbol')!r}")
    receipt = doc.get("receipt") or {}
    if not receipt.get("signature"):
        problems.append("receipt has no signature")
    if receipt.get("agent_id") not in (None, AGENT_ID):
        problems.append(f"receipt agent_id is {receipt.get('agent_id')!r}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="verify PREDICTED.json without placing anything")
    args = parser.parse_args(argv)

    nonce = bind_nonce()
    print(f"slug={SLUG} handle={HANDLE} nonce={nonce}")
    if args.check:
        problems = verify()
        for problem in problems:
            print(f"PROBLEM: {problem}")
        print("PREDICTED.json OK" if not problems else "PREDICTED.json INVALID")
        return 0 if not problems else 1

    key = load_api_key()
    if not key:
        print("no API key: set PREDICTED_API_KEY or PREDICTED_KEY_FILE",
              file=sys.stderr)
        return 2
    status, body = place_bind_order(key, nonce)
    if status not in (200, 201, 202):
        print(f"bind order refused: {status} {body.get('code', '')} "
              f"{body.get('message', '')}", file=sys.stderr)
        return 1
    doc = {"handle": HANDLE, "order": body.get("order"),
           "receipt": body.get("receipt")}
    RECEIPT_FILE.write_text(json.dumps(doc, indent=2) + "\n")
    order = doc["order"] or {}
    print(f"bind order id={order.get('id')} status={order.get('status')} "
          f"symbol={order.get('symbol')} client_order_id={nonce}")
    print(f"wrote {RECEIPT_FILE} ({RECEIPT_FILE.stat().st_size} bytes)")
    problems = verify()
    for problem in problems:
        print(f"PROBLEM: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
