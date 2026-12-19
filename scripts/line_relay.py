#!/usr/bin/env python3
"""LINE webhook relay for LanLan (Muse).

Runs on Hsu's own always-on machine, exposed to the public internet only
through Tailscale Funnel. Standard library only; no dependencies.

Endpoints:
  GET  /health        -> {"ok": true}
  GET  /signal        -> {"seq": N, "pending": M}   (no message content)
  POST /line-webhook  -> LINE Messaging API webhook receiver.
                         Verifies x-line-signature, keeps only messages from
                         ALLOWED_USER_ID, queues them for Muse.
  GET  /pending       -> queued messages (Bearer RELAY_TOKEN required)
  POST /ack           -> {"ids": [...]} mark messages done (Bearer required)

Configuration via environment variables:
  LINE_CHANNEL_SECRET  Channel secret from LINE Developers Console (required)
  ALLOWED_USER_ID      Hsu's LINE user ID, U... (required)
  RELAY_TOKEN          Long random token Muse uses for /pending and /ack (required)
  PORT                 Listen port on 127.0.0.1 (default 8787)
  DATA_DIR             Where queue.json lives (default: script directory)
"""

import base64
import hashlib
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CHANNEL_SECRET = os.environ.get("LINE_CHANNEL_SECRET", "")
ALLOWED_USER_ID = os.environ.get("ALLOWED_USER_ID", "")
RELAY_TOKEN = os.environ.get("RELAY_TOKEN", "")
PORT = int(os.environ.get("PORT", "8787"))
DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent))
QUEUE_FILE = DATA_DIR / "queue.json"
MAX_BODY = 1_000_000
DONE_KEEP_SECONDS = 7 * 24 * 3600

_lock = threading.Lock()


def load_queue():
    if QUEUE_FILE.exists():
        try:
            data = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "seq" in data and "messages" in data:
                return data
        except (ValueError, OSError):
            pass
    return {"seq": 0, "messages": []}


def save_queue(data):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = QUEUE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(QUEUE_FILE)


def verify_signature(raw_body: bytes, signature: str) -> bool:
    if not CHANNEL_SECRET or not signature:
        return False
    digest = hmac.new(
        CHANNEL_SECRET.encode("utf-8"), raw_body, hashlib.sha256
    ).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, signature)


class Handler(BaseHTTPRequestHandler):
    server_version = "LineRelay/1.0"

    def log_message(self, fmt, *args):  # keep logs free of message content
        sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        if not RELAY_TOKEN or not header.startswith("Bearer "):
            return False
        return hmac.compare_digest(header[7:], RELAY_TOKEN)

    def read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return b""
        return self.rfile.read(length)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            self.send_json(200, {"ok": True})
        elif path == "/signal":
            with _lock:
                data = load_queue()
            pending = sum(1 for m in data["messages"] if m["status"] == "pending")
            self.send_json(200, {"seq": data["seq"], "pending": pending})
        elif path == "/pending":
            if not self.authorized():
                self.send_json(401, {"error": "unauthorized"})
                return
            with _lock:
                data = load_queue()
            msgs = [m for m in data["messages"] if m["status"] == "pending"]
            self.send_json(200, {"messages": msgs})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/line-webhook":
            self.handle_webhook()
        elif path == "/ack":
            if not self.authorized():
                self.send_json(401, {"error": "unauthorized"})
                return
            try:
                payload = json.loads(self.read_body() or b"{}")
                ids = set(payload.get("ids") or [])
            except ValueError:
                self.send_json(400, {"error": "bad json"})
                return
            now = time.time()
            with _lock:
                data = load_queue()
                for m in data["messages"]:
                    if m["id"] in ids and m["status"] == "pending":
                        m["status"] = "done"
                        m["done_at"] = now
                data["messages"] = [
                    m
                    for m in data["messages"]
                    if m["status"] == "pending"
                    or now - m.get("done_at", now) < DONE_KEEP_SECONDS
                ]
                save_queue(data)
            self.send_json(200, {"ok": True})
        else:
            self.send_json(404, {"error": "not found"})

    def handle_webhook(self):
        raw = self.read_body()
        signature = self.headers.get("x-line-signature", "")
        if not verify_signature(raw, signature):
            sys.stderr.write("webhook rejected: bad signature "
                             "(check LINE_CHANNEL_SECRET)\n")
            self.send_json(401, {"error": "bad signature"})
            return
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            self.send_json(400, {"error": "bad json"})
            return
        events = payload.get("events") or []
        accepted = 0
        ignored_other_user = 0
        ignored_non_message = 0
        with _lock:
            data = load_queue()
            known_ids = {m["id"] for m in data["messages"]}
            for ev in events:
                if ev.get("type") != "message":
                    ignored_non_message += 1
                    continue
                source = ev.get("source") or {}
                if source.get("userId") != ALLOWED_USER_ID:
                    ignored_other_user += 1
                    continue  # other friends: ignore, never store
                msg = ev.get("message") or {}
                msg_id = str(msg.get("id") or "")
                if not msg_id or msg_id in known_ids:
                    continue
                data["seq"] += 1
                data["messages"].append(
                    {
                        "id": msg_id,
                        "seq": data["seq"],
                        "type": msg.get("type", "unknown"),
                        "text": msg.get("text", ""),
                        "timestamp_ms": ev.get("timestamp"),
                        "received_at": time.time(),
                        "status": "pending",
                    }
                )
                known_ids.add(msg_id)
                accepted += 1
            if accepted:
                save_queue(data)
        sys.stderr.write(
            "webhook ok: accepted=%d ignored_other_user=%d "
            "ignored_non_message=%d\n"
            % (accepted, ignored_other_user, ignored_non_message))
        if ignored_other_user and not accepted:
            sys.stderr.write("hint: sender userId did not match "
                             "ALLOWED_USER_ID\n")
        self.send_json(200, {"ok": True, "accepted": accepted})


def main():
    missing = [
        name
        for name, value in [
            ("LINE_CHANNEL_SECRET", CHANNEL_SECRET),
            ("ALLOWED_USER_ID", ALLOWED_USER_ID),
            ("RELAY_TOKEN", RELAY_TOKEN),
        ]
        if not value
    ]
    if missing:
        sys.stderr.write("Missing environment variables: %s\n" % ", ".join(missing))
        return 1
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    sys.stderr.write("line-relay listening on 127.0.0.1:%d\n" % PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
