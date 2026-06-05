"""Reusable pipeline orchestrator shared by the CLI and the web worker."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from hubed_audio_learn.config import Config
from hubed_audio_learn.logging_utils import StageLogger
from hubed_audio_learn.pipeline.html_render import run_html_render
from hubed_audio_learn.pipeline.outline import run_outline
from hubed_audio_learn.pipeline.package import run_package
from hubed_audio_learn.pipeline.research import run_research
from hubed_audio_learn.pipeline.script import run_script
from hubed_audio_learn.pipeline.tts import run_tts
from hubed_audio_learn.providers.llm import load_llm_provider
from hubed_audio_learn.providers.tts import load_tts_provider

# on_event(stage, phase, **data); phase is "start" or "done".
EventHook = Callable[..., None]

STAGES = ("research", "outline", "script", "tts", "html_render", "package")


@dataclass
class PipelineResult:
    base: str
    manifest_path: Path
    stage_durations: dict[str, float] = field(default_factory=dict)


def run_pipeline(
    *,
    cfg: Config,
    topic: str,
    prompt: Optional[str],
    docs: list[Path],
    length: str,
    date_str: Optional[str] = None,
    on_event: Optional[EventHook] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> PipelineResult:
    """Run the full podcast pipeline. Calls on_event(stage, phase) around each stage.

    should_cancel() is checked at stage boundaries; if it returns True a
    PipelineCancelled is raised before the next stage starts.
    """
    from datetime import date as _date

    date_str = date_str or _date.today().isoformat()
    episode_id = uuid.uuid4().hex[:10]
    work_dir = cfg.work_dir / episode_id
    work_dir.mkdir(parents=True, exist_ok=True)

    llm = load_llm_provider(cfg.llm_provider, claude_bin=cfg.claude_bin)
    tts = load_tts_provider(cfg.tts_provider, api_key=cfg.gemini_api_key,
                            model=cfg.gemini_tts_model,
                            vibevoice_url=cfg.vibevoice_url,
                            vibevoice_asr_url=cfg.vibevoice_asr_url,
                            vibevoice_timeout=cfg.vibevoice_timeout_seconds)

    durations: dict[str, float] = {}

    def _emit(stage: str, phase: str, **data: object) -> None:
        if on_event is not None:
            on_event(stage, phase, **data)

    def _timed(stage: str, fn, *args, **kwargs):
        if should_cancel is not None and should_cancel():
            raise PipelineCancelled(stage)
        t0 = time.monotonic()
        logger = StageLogger(stage, episode_id)
        logger.event("start")
        _emit(stage, "start")
        result = fn(*args, **kwargs)
        durations[stage] = round(time.monotonic() - t0, 3)
        logger.event("done", elapsed_seconds=durations[stage])
        _emit(stage, "done", elapsed_seconds=durations[stage])
        return result

    _timed("research", run_research,
           topic=topic, user_prompt=prompt, user_doc_paths=docs,
           work_dir=work_dir, llm=llm, timeout_seconds=cfg.claude_timeout_seconds)
    _timed("outline", run_outline,
           work_dir=work_dir, target_length=length, user_prompt=prompt, llm=llm,
           timeout_seconds=cfg.claude_timeout_seconds)
    _timed("script", run_script,
           work_dir=work_dir, target_length=length,
           host_a_name=cfg.host_a_name, host_a_voice=f"{cfg.tts_provider}:{cfg.host_a_voice}",
           host_b_name=cfg.host_b_name, host_b_voice=f"{cfg.tts_provider}:{cfg.host_b_voice}",
           llm=llm, timeout_seconds=cfg.claude_timeout_seconds)
    _timed("tts", run_tts, work_dir=work_dir, tts=tts)
    _timed("html_render", run_html_render, work_dir=work_dir, mp3_filename="episode.mp3")

    manifest_path = _timed("package", run_package,
                           work_dir=work_dir, output_dir=cfg.output_dir,
                           topic=topic, date_str=date_str,
                           providers={"llm": cfg.llm_provider, "tts": cfg.tts_provider},
                           stage_durations=durations)

    base = manifest_path.name[: -len(".manifest.json")]
    return PipelineResult(base=base, manifest_path=manifest_path,
                          stage_durations=durations)


class PipelineCancelled(Exception):
    """Raised when should_cancel() returns True at a stage boundary."""

    def __init__(self, stage: str):
        super().__init__(f"cancelled before stage {stage!r}")
        self.stage = stage
