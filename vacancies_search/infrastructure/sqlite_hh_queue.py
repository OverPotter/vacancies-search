import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4


class HhQueue:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS hh_queue (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    state TEXT NOT NULL, updated TEXT NOT NULL,
                    sent INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0,
                    processed INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
                )
            """)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def _expire(self, db, now):
        db.execute("""
            UPDATE hh_queue SET state = 'failed', error = 'Связь с браузером прервалась. Проверьте уже отправленные отклики.'
            WHERE state IN ('queued', 'running', 'verification') AND updated < ?
        """, ((now - timedelta(minutes=7)).isoformat(),))

    def start(self, kind, payload, identifier=None):
        now = datetime.now(timezone.utc)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._expire(db, now)
            if identifier:
                row = db.execute("SELECT id FROM hh_queue WHERE id = ?", (identifier,)).fetchone()
                if row:
                    return row["id"]
            if db.execute("SELECT 1 FROM hh_queue WHERE state IN ('queued', 'running', 'verification')").fetchone():
                raise ValueError("Дождитесь завершения текущего действия HH.")
            identifier = identifier or uuid4().hex
            db.execute("INSERT INTO hh_queue (id,kind,payload,state,updated) VALUES (?, ?, ?, 'queued', ?)",
                       (identifier, kind, json.dumps(payload), now.isoformat()))
            return identifier

    def claim(self):
        now = datetime.now(timezone.utc)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._expire(db, now)
            row = db.execute("SELECT id,kind,payload FROM hh_queue WHERE state = 'queued' LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE hh_queue SET state = 'running', updated = ? WHERE id = ?", (now.isoformat(), row["id"]))
            return {"id": row["id"], "kind": row["kind"], **json.loads(row["payload"])}

    def status(self, identifier=None):
        with closing(self.connect()) as db, db:
            self._expire(db, datetime.now(timezone.utc))
            sql = "SELECT * FROM hh_queue"
            row = db.execute(sql + " WHERE id = ?", (identifier,)).fetchone() if identifier else db.execute(
                sql + " ORDER BY rowid DESC LIMIT 1",
            ).fetchone()
            if not row:
                return None
            data = dict(row)
            payload = json.loads(data.pop("payload"))
            data["total"] = len(payload.get("urls", [])) + payload.get("skipped", 0)
            return data

    def update(self, identifier, state, sent, skipped, processed, error):
        with closing(self.connect()) as db, db:
            result = db.execute("""
                UPDATE hh_queue SET state = ?, sent = ?, skipped = ?, processed = ?, error = ?, updated = ?
                WHERE id = ? AND state IN ('running', 'verification') AND processed <= ?
            """, (state, sent, skipped, processed, error, datetime.now(timezone.utc).isoformat(), identifier, processed))
            return bool(result.rowcount)
