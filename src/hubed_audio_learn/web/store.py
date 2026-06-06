"""SQLite-backed job store. Pure data layer (no web framework imports)."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id              TEXT PRIMARY KEY,
  created_at      REAL NOT NULL,
  updated_at      REAL NOT NULL,
  status          TEXT NOT NULL,
  current_stage   TEXT,
  error           TEXT,
  topic           TEXT,
  prompt          TEXT,
  length          TEXT NOT NULL,
  mode            TEXT NOT NULL DEFAULT 'podcast',
  provider_llm    TEXT,
  provider_tts    TEXT,
  doc_paths       TEXT,
  base            TEXT,
  manifest        TEXT,
  stage_durations TEXT,
  log             TEXT NOT NULL DEFAULT '[]',
  cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jobs_base ON jobs(base);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at);
CREATE TABLE IF NOT EXISTS drafts (
  id          TEXT PRIMARY KEY,
  created_at  REAL NOT NULL,
  updated_at  REAL NOT NULL,
  topic       TEXT,
  length      TEXT NOT NULL,
  doc_paths   TEXT NOT NULL DEFAULT '[]',
  urls        TEXT NOT NULL DEFAULT '[]',
  transcript  TEXT NOT NULL DEFAULT '[]',
  brief       TEXT,
  status      TEXT NOT NULL DEFAULT 'open'
);
"""


class JobStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def create_job(self, *, topic: str, prompt: Optional[str], length: str,
                   mode: str, provider_llm: str, provider_tts: str,
                   doc_paths: Optional[list[str]] = None) -> str:
        job_id = uuid.uuid4().hex
        now = time.time()
        with self._conn() as c:
            c.execute(
                """INSERT INTO jobs (id, created_at, updated_at, status, topic,
                       prompt, length, mode, provider_llm, provider_tts, doc_paths)
                   VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, now, now, topic, prompt, length, mode, provider_llm,
                 provider_tts, json.dumps(doc_paths or [])),
            )
        return job_id

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list_jobs(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def _touch(self, c: sqlite3.Connection, job_id: str, **fields: Any) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        c.execute(f"UPDATE jobs SET {cols} WHERE id = ?",
                  (*fields.values(), job_id))

    def set_running(self, job_id: str, *, stage: str) -> None:
        with self._conn() as c:
            self._touch(c, job_id, status="running", current_stage=stage)

    def set_stage(self, job_id: str, *, stage: str) -> None:
        with self._conn() as c:
            self._touch(c, job_id, current_stage=stage)

    def append_event(self, job_id: str, *, stage: str, phase: str) -> None:
        with self._conn() as c:
            row = c.execute("SELECT log FROM jobs WHERE id = ?", (job_id,)).fetchone()
            log = json.loads(row["log"]) if row else []
            log.append({"ts": time.time(), "stage": stage, "phase": phase})
            self._touch(c, job_id, log=json.dumps(log), current_stage=stage)

    def set_done(self, job_id: str, *, base: str, manifest: dict,
                 stage_durations: dict) -> None:
        with self._conn() as c:
            self._touch(c, job_id, status="done", current_stage=None, base=base,
                        manifest=json.dumps(manifest),
                        stage_durations=json.dumps(stage_durations))

    def set_failed(self, job_id: str, *, error: str) -> None:
        with self._conn() as c:
            self._touch(c, job_id, status="failed", error=error)

    def mark_running_as_interrupted(self) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE jobs SET status='interrupted', updated_at=? WHERE status='running'",
                (time.time(),),
            )

    def request_cancel(self, job_id: str) -> None:
        with self._conn() as c:
            self._touch(c, job_id, cancel_requested=1)

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT cancel_requested FROM jobs WHERE id = ?",
                            (job_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def set_cancelled(self, job_id: str) -> None:
        with self._conn() as c:
            self._touch(c, job_id, status="cancelled", current_stage=None)

    def create_draft(self, *, topic: str, length: str,
                     doc_paths: Optional[list[str]] = None,
                     urls: Optional[list[str]] = None) -> str:
        draft_id = uuid.uuid4().hex
        now = time.time()
        with self._conn() as c:
            c.execute(
                """INSERT INTO drafts (id, created_at, updated_at, topic, length,
                       doc_paths, urls, transcript, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, '[]', 'open')""",
                (draft_id, now, now, topic, length,
                 json.dumps(doc_paths or []), json.dumps(urls or [])),
            )
        return draft_id

    def get_draft(self, draft_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM drafts WHERE id = ?",
                            (draft_id,)).fetchone()
        return dict(row) if row else None

    def append_message(self, draft_id: str, *, role: str, content: str) -> None:
        with self._conn() as c:
            row = c.execute("SELECT transcript FROM drafts WHERE id = ?",
                            (draft_id,)).fetchone()
            transcript = json.loads(row["transcript"]) if row else []
            transcript.append({"ts": time.time(), "role": role, "content": content})
            c.execute("UPDATE drafts SET transcript = ?, updated_at = ? WHERE id = ?",
                      (json.dumps(transcript), time.time(), draft_id))

    def set_doc_paths(self, draft_id: str, paths: list[str]) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE drafts SET doc_paths = ?, updated_at = ? WHERE id = ?",
                (json.dumps(paths), time.time(), draft_id))

    def delete_draft(self, draft_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))

    def set_brief(self, draft_id: str, *, brief: dict) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE drafts SET brief = ?, status = 'briefed', updated_at = ? WHERE id = ?",
                (json.dumps(brief), time.time(), draft_id))

    def mark_submitted(self, draft_id: str) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE drafts SET status = 'submitted', updated_at = ? WHERE id = ?",
                (time.time(), draft_id))

    def backfill_from_output_dir(self, output_dir: Path) -> int:
        """Insert a 'done' job for every manifest not already present. Returns count."""
        output_dir = Path(output_dir)
        if not output_dir.exists():
            return 0
        with self._conn() as c:
            existing = {r["base"] for r in
                        c.execute("SELECT base FROM jobs WHERE base IS NOT NULL")}
            inserted = 0
            for manifest_path in sorted(output_dir.glob("*.manifest.json")):
                base = manifest_path.name[: -len(".manifest.json")]
                if base in existing:
                    continue
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                now = time.time()
                c.execute(
                    """INSERT INTO jobs (id, created_at, updated_at, status, topic,
                           length, mode, provider_llm, provider_tts, base, manifest,
                           stage_durations, log)
                       VALUES (?, ?, ?, 'done', ?, ?, 'podcast', ?, ?, ?, ?, ?, '[]')""",
                    (uuid.uuid4().hex, now, now,
                     manifest.get("topic", base),
                     manifest.get("target_length", "medium"),
                     manifest.get("providers", {}).get("llm"),
                     manifest.get("providers", {}).get("tts"),
                     base, json.dumps(manifest),
                     json.dumps(manifest.get("stage_durations_seconds", {}))),
                )
                inserted += 1
            return inserted
