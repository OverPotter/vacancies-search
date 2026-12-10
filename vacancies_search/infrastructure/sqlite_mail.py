from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from vacancies_search.domain.mail import DEFAULT_BODY, DEFAULT_SUBJECT, DEFAULT_TELEGRAM_BODY, MailDraft, QueuedMail, Resume
from vacancies_search.domain.applications import ApplicationChannel
from vacancies_search.domain.models import Job
from .sqlite_applications import record_application


class MissingResumeError(Exception):
    pass


class SqliteMail:
    def __init__(self, path: Path, channel: ApplicationChannel = "email"):
        self.path = path
        self.channel = channel
        self.template_table = "telegram_template" if channel == "telegram" else "email_template"
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS email_template (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS telegram_template (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS outgoing_mail (
                    id TEXT PRIMARY KEY,
                    vacancy_key TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    source TEXT NOT NULL,
                    recipient TEXT NOT NULL COLLATE NOCASE,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    send_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error TEXT NOT NULL DEFAULT ''
                );
                CREATE UNIQUE INDEX IF NOT EXISTS outgoing_mail_active
                    ON outgoing_mail (vacancy_key, recipient)
                    WHERE status IN ('queued', 'sending', 'sent', 'uncertain');
                CREATE INDEX IF NOT EXISTS outgoing_mail_active_recipient
                    ON outgoing_mail (recipient)
                    WHERE status IN ('queued', 'sending', 'sent', 'uncertain');
                CREATE TABLE IF NOT EXISTS mail_resumes (
                    id INTEGER PRIMARY KEY,
                    filename TEXT NOT NULL,
                    content BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS outgoing_mail_resumes (
                    mail_id TEXT PRIMARY KEY,
                    resume_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mail_batch_previews (
                    id TEXT PRIMARY KEY,
                    resume_id INTEGER NOT NULL,
                    expires_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            for table, field, definition in (
                ("outgoing_mail", "channel", "TEXT NOT NULL DEFAULT 'email'"),
                ("outgoing_mail", "recipient_id", "INTEGER"),
                ("mail_batch_previews", "channel", "TEXT NOT NULL DEFAULT 'email'"),
            ):
                if field not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {field} {definition}")
            db.execute("""
                CREATE INDEX IF NOT EXISTS outgoing_mail_telegram_recipient_id
                ON outgoing_mail (recipient_id)
                WHERE channel = 'telegram' AND recipient_id IS NOT NULL
            """)

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def template(self) -> dict[str, str]:
        with closing(self._connect()) as db:
            row = db.execute(f"SELECT subject, body FROM {self.template_table} WHERE id = 1").fetchone()
        default_body = DEFAULT_TELEGRAM_BODY if self.channel == "telegram" else DEFAULT_BODY
        return {
            "subject": (row["subject"] if row else "") or DEFAULT_SUBJECT,
            "body": (row["body"] if row else "") or default_body,
        }

    def save_template(self, subject: str, body: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(f"""
                INSERT INTO {self.template_table} VALUES (1, ?, ?)
                ON CONFLICT (id) DO UPDATE SET subject = excluded.subject, body = excluded.body
            """, (subject, body))

    def list(self) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT id, url, title, recipient, subject, send_at, status, updated_at, error
                FROM outgoing_mail WHERE channel = ? ORDER BY updated_at DESC
            """, (self.channel,)).fetchall()
        return [dict(row) for row in rows]

    def resume_info(self) -> Optional[dict]:
        with closing(self._connect()) as db:
            row = self._resume_info(db)
        return dict(row) if row else None

    @staticmethod
    def _resume_info(db: sqlite3.Connection):
        return db.execute("""
            SELECT id, filename, length(content) AS size FROM mail_resumes ORDER BY id DESC LIMIT 1
        """).fetchone()

    def save_resume(self, name: str, content: bytes) -> dict:
        with closing(self._connect()) as db, db:
            cursor = db.execute("INSERT INTO mail_resumes (filename, content) VALUES (?, ?)", (name, content))
            return {"id": cursor.lastrowid, "filename": name, "size": len(content)}

    @staticmethod
    def _blocked_keys(db: sqlite3.Connection) -> set[str]:
        rows = db.execute("""
            SELECT vacancy_key FROM vacancy_applications
            UNION SELECT vacancy_key FROM outgoing_mail WHERE status IN ('queued', 'sending', 'sent', 'uncertain')
        """)
        return {row[0] for row in rows}

    def blocked_keys(self) -> set[str]:
        with closing(self._connect()) as db:
            return self._blocked_keys(db)

    def blocked_recipients(self) -> set[str]:
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT DISTINCT recipient FROM outgoing_mail
                WHERE channel = ? AND status IN ('queued', 'sending', 'sent', 'uncertain')
            """, (self.channel,))
            return {row[0].casefold() for row in rows}

    def save_preview(self, drafts: list[MailDraft], resume_id: int, now: datetime, *, auto: bool = False) -> str:
        identifier = uuid4().hex
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM mail_batch_previews WHERE expires_at <= ?", (now.isoformat(),))
            db.execute(
                "INSERT INTO mail_batch_previews (id, resume_id, expires_at, payload, channel) VALUES (?, ?, ?, ?, ?)",
                (identifier, resume_id, (now + timedelta(minutes=15)).isoformat(),
                 json.dumps([asdict(draft) for draft in drafts], ensure_ascii=False), "auto" if auto else self.channel),
            )
        return identifier

    def enqueue_preview(
        self, identifier: str, now: datetime, *, available_channels: Optional[set[str]] = None,
    ) -> tuple[int, int]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM mail_batch_previews WHERE id = ? AND channel = ?",
                             (identifier, "auto" if available_channels is not None else self.channel)).fetchone()
            resume = self._resume_info(db)
            if not row or row["expires_at"] <= now.isoformat():
                raise ValueError("Предпросмотр устарел. Сформируйте список заново.")
            if not resume or resume["id"] != row["resume_id"]:
                raise ValueError("Резюме изменилось. Сформируйте список заново.")
            blocked = self._blocked_keys(db)
            drafts = json.loads(row["payload"])
            if available_channels is not None and any(fields.get("channel") not in available_channels for fields in drafts):
                raise ValueError("Канал отправки отключился. Сформируйте список заново.")
            queued = 0
            for fields in drafts:
                job = Job(**fields.pop("job"))
                draft = MailDraft(job=job, **fields)
                if job.key not in blocked and self._enqueue(db, draft, now, resume["id"]):
                    blocked.add(job.key)
                    queued += 1
            db.execute("DELETE FROM mail_batch_previews WHERE id = ?", (identifier,))
            return queued, len(drafts) - queued

    def enqueue(self, job: Job, recipient: str, subject: str, body: str, when: datetime) -> Optional[str]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            resume = self._resume_info(db)
            if not resume:
                raise MissingResumeError("Сначала загрузите резюме в PDF.")
            if self.channel == "telegram" and job.key in self._blocked_keys(db):
                return None
            return self._enqueue(db, MailDraft(job, recipient, subject, body), when, resume["id"])

    def _enqueue(
        self, db: sqlite3.Connection, draft: MailDraft, when: datetime, resume_id: int,
    ) -> Optional[str]:
        identifier = uuid4().hex
        job = draft.job
        channel = draft.channel or self.channel
        cursor = db.execute("""
                INSERT INTO outgoing_mail (
                    id, vacancy_key, url, title, company, source, recipient,
                    subject, body, send_at, status, updated_at, channel
                )
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?
                WHERE NOT EXISTS (
                    SELECT 1 FROM outgoing_mail
                    WHERE channel = ? AND recipient = ? AND status IN ('queued', 'sending', 'sent', 'uncertain')
                ) AND NOT EXISTS (
                    SELECT 1 FROM outgoing_mail
                    WHERE channel != ? AND vacancy_key = ? AND status IN ('queued', 'sending', 'sent', 'uncertain')
                )
            """, (
                identifier, job.key, job.url, job.title, job.company, job.source, draft.recipient,
                draft.subject, draft.body, when.isoformat(), datetime.now(timezone.utc).isoformat(),
                channel, channel, draft.recipient, channel, job.key,
            ))
        if not cursor.rowcount:
            return None
        db.execute("INSERT INTO outgoing_mail_resumes VALUES (?, ?)", (identifier, resume_id))
        return identifier

    def cancel(self, identifier: str) -> bool:
        with closing(self._connect()) as db, db:
            cursor = db.execute("""
                UPDATE outgoing_mail SET status = 'cancelled', updated_at = ?
                WHERE id = ? AND channel = ? AND status = 'queued'
            """, (datetime.now(timezone.utc).isoformat(), identifier, self.channel))
            return bool(cursor.rowcount)

    def claim(self, now: datetime) -> Optional[QueuedMail]:
        timestamp = now.isoformat()
        with closing(self._connect()) as db, db:
            db.execute("""
                UPDATE outgoing_mail SET status = 'uncertain', updated_at = ?, error = ?
                WHERE status = 'sending' AND updated_at < ? AND channel = ?
            """, (timestamp, "Отправка прервалась. Проверьте историю отправителя.",
                  (now - timedelta(minutes=10)).isoformat(), self.channel))
            db.execute("""
                UPDATE outgoing_mail AS queued SET status = 'cancelled', updated_at = ?, error = ?
                WHERE queued.status = 'queued' AND queued.channel = ? AND EXISTS (
                    SELECT 1 FROM vacancy_applications AS applied
                    WHERE applied.vacancy_key = queued.vacancy_key AND applied.channel = 'hh'
                )
            """, (timestamp, "На вакансию уже есть отклик через HeadHunter.", self.channel))
            db.execute("""
                UPDATE outgoing_mail AS queued SET status = 'cancelled', updated_at = ?, error = ?
                WHERE queued.status = 'queued' AND queued.channel = ? AND EXISTS (
                    SELECT 1 FROM outgoing_mail AS prior
                    WHERE prior.channel = queued.channel AND prior.recipient = queued.recipient AND (
                        prior.status IN ('sending', 'sent', 'uncertain')
                        OR (prior.status = 'queued' AND (prior.send_at, prior.id) < (queued.send_at, queued.id))
                    )
                )
            """, (timestamp, "Повторный отклик тому же получателю.", self.channel))
            row = db.execute("""
                SELECT * FROM outgoing_mail WHERE status = 'queued' AND send_at <= ? AND channel = ?
                ORDER BY send_at, id LIMIT 1
            """, (timestamp, self.channel)).fetchone()
            if not row:
                return None
            db.execute(
                "UPDATE outgoing_mail SET status = 'sending', updated_at = ? WHERE id = ?",
                (timestamp, row["id"]),
            )
            pdf = db.execute("""
                SELECT filename, content FROM outgoing_mail_resumes AS attachment
                JOIN mail_resumes AS resume ON resume.id = attachment.resume_id
                WHERE attachment.mail_id = ?
            """, (row["id"],)).fetchone()
            return QueuedMail(**{**row, "status": "sending", "updated_at": timestamp},
                              resume=Resume(pdf["filename"], pdf["content"]) if pdf else None)

    def finish(self, mail: QueuedMail, status: str, error: str = "") -> None:
        with closing(self._connect()) as db, db:
            db.execute("""
                UPDATE outgoing_mail SET status = ?, updated_at = ?, error = ? WHERE id = ?
            """, (status, datetime.now(timezone.utc).isoformat(), error, mail.id))
            if status == "sent":
                record_application(db, Job(mail.source, mail.title, mail.company, mail.url), self.channel, automatic=True)

    def bind_telegram_recipient(self, mail: QueuedMail, user_id: int) -> bool:
        with closing(self._connect()) as db, db:
            result = db.execute("""
                UPDATE outgoing_mail SET recipient_id = ?
                WHERE id = ? AND channel = 'telegram' AND status = 'sending' AND NOT EXISTS (
                    SELECT 1 FROM outgoing_mail AS prior WHERE prior.id != ?
                      AND prior.channel = 'telegram' AND prior.recipient_id = ?
                      AND prior.status IN ('sending', 'sent', 'uncertain')
                )
            """, (user_id, mail.id, mail.id, user_id))
            return bool(result.rowcount)
