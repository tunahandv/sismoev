"""SQLite log of events plus an outbox for messages that could not be sent yet."""
import json
import sqlite3
import threading
from datetime import datetime, timezone

import config

_lock = threading.Lock()
_conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row
_conn.executescript("""
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device      TEXT,
    device_seq  INTEGER,
    received_at TEXT,
    payload     TEXT,      -- event JSON exactly as the ESP32 sent it
    afad        TEXT,      -- matching AFAD event JSON, or NULL
    analysis    TEXT,      -- final validated analysis JSON
    source      TEXT       -- 'llm' or 'template'
);
CREATE TABLE IF NOT EXISTS outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT,
    channel    TEXT,       -- 'telegram'
    body       TEXT,       -- JSON of the message to send
    tries      INTEGER DEFAULT 0,
    sent_at    TEXT
);
""")
_conn.commit()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_event(device, payload):
    with _lock:
        cur = _conn.execute(
            "INSERT INTO events (device, device_seq, received_at, payload) VALUES (?,?,?,?)",
            (device, payload.get("id"), now_iso(), json.dumps(payload, ensure_ascii=False)))
        _conn.commit()
        return cur.lastrowid


def finish_event(row_id, afad, analysis, source):
    with _lock:
        _conn.execute(
            "UPDATE events SET afad=?, analysis=?, source=? WHERE id=?",
            (json.dumps(afad, ensure_ascii=False) if afad else None,
             json.dumps(analysis, ensure_ascii=False), source, row_id))
        _conn.commit()


def recent_events(limit=20):
    with _lock:
        rows = _conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def queue_message(channel, body):
    with _lock:
        _conn.execute("INSERT INTO outbox (created_at, channel, body) VALUES (?,?,?)",
                      (now_iso(), channel, json.dumps(body, ensure_ascii=False)))
        _conn.commit()


def pending_messages(channel):
    with _lock:
        rows = _conn.execute(
            "SELECT id, body, tries, created_at FROM outbox WHERE channel=? AND sent_at IS NULL ORDER BY id",
            (channel,)).fetchall()
    return [(r["id"], json.loads(r["body"]), r["tries"], r["created_at"]) for r in rows]


def mark_sent(msg_id):
    with _lock:
        _conn.execute("UPDATE outbox SET sent_at=? WHERE id=?", (now_iso(), msg_id))
        _conn.commit()


def mark_failed(msg_id):
    with _lock:
        _conn.execute("UPDATE outbox SET tries=tries+1 WHERE id=?", (msg_id,))
        _conn.commit()
