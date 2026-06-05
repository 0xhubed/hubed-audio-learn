"""Single-consumer background worker that runs the pipeline for queued jobs."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from hubed_audio_learn.config import Config
from hubed_audio_learn.pipeline.runner import (PipelineCancelled, run_pipeline)
from hubed_audio_learn.web.store import JobStore

_LENGTH_MAP = {"s": "short", "m": "medium", "l": "long",
               "short": "short", "medium": "medium", "long": "long"}


class Worker:
    def __init__(self, *, cfg: Config, store: JobStore):
        self.cfg = cfg
        self.store = store
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._task: asyncio.Task | None = None

    def enqueue(self, job_id: str) -> None:
        self._queue.put_nowait(job_id)

    def process_one(self, job_id: str) -> None:
        """Run one job synchronously. Used by run_forever and by tests."""
        job = self.store.get_job(job_id)
        if job is None:
            return

        def on_event(stage: str, phase: str, **data: object) -> None:
            if phase == "start":
                self.store.set_running(job_id, stage=stage)
            self.store.append_event(job_id, stage=stage, phase=phase)

        try:
            result = run_pipeline(
                cfg=self.cfg,
                topic=job["topic"],
                prompt=job["prompt"],
                docs=[Path(p) for p in json.loads(job["doc_paths"] or "[]")],
                length=_LENGTH_MAP.get(job["length"], "medium"),
                on_event=on_event,
                should_cancel=lambda: self.store.is_cancel_requested(job_id),
            )
        except PipelineCancelled:
            self.store.set_cancelled(job_id)
            return
        except Exception as exc:  # noqa: BLE001 - record any stage failure
            self.store.set_failed(job_id, error=f"{type(exc).__name__}: {exc}")
            return

        manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
        self.store.set_done(job_id, base=result.base, manifest=manifest,
                            stage_durations=result.stage_durations)

    async def run_forever(self) -> None:
        while True:
            job_id = await self._queue.get()
            try:
                await asyncio.to_thread(self.process_one, job_id)
            finally:
                self._queue.task_done()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
