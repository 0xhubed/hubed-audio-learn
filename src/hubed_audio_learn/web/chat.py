"""Open-ended scoping chat: transcript replay over the single-shot LLM provider."""
from __future__ import annotations

import json
from importlib import resources

from pydantic import ValidationError

from hubed_audio_learn.providers.llm.base import LLMProvider
from hubed_audio_learn.schemas import ScopeBrief

_CHAT_TOOLS = ["WebFetch", "WebSearch", "Read"]


def _load_prompt(name: str) -> str:
    return (resources.files("hubed_audio_learn.prompts")
            .joinpath(name).read_text(encoding="utf-8"))


def _context_block(doc_paths: list[str], urls: list[str]) -> list[str]:
    parts: list[str] = []
    if doc_paths:
        parts.append("Uploaded documents (read with the Read tool):")
        parts.extend(f"  - {p}" for p in doc_paths)
    if urls:
        parts.append("Referenced URLs (fetch with WebFetch as needed):")
        parts.extend(f"  - {u}" for u in urls)
    return parts


def _render_transcript(transcript: list[dict]) -> list[str]:
    lines: list[str] = []
    for msg in transcript:
        speaker = "User" if msg["role"] == "user" else "Assistant"
        lines.append(f"{speaker}: {msg['content']}")
    return lines


def render_brief(brief: ScopeBrief) -> str:
    """Render a ScopeBrief into the markdown prompt fed to the pipeline."""
    lines = [
        f"# {brief.topic}",
        "",
        f"**Angle:** {brief.angle}",
        f"**Audience:** {brief.audience}",
        f"**Depth:** {brief.depth}",
        f"**Target length:** {brief.length}",
    ]
    if brief.must_cover:
        lines.append("\n## Must cover")
        lines.extend(f"- {item}" for item in brief.must_cover)
    if brief.exclude:
        lines.append("\n## Out of scope")
        lines.extend(f"- {item}" for item in brief.exclude)
    if brief.sources:
        lines.append("\n## Sources to lean on")
        lines.extend(f"- {item}" for item in brief.sources)
    return "\n".join(lines)


class ScopingChat:
    """Drives one chat turn and the final brief summary."""

    def __init__(self, llm: LLMProvider, *, timeout_seconds: int = 600):
        self._llm = llm
        self._timeout = timeout_seconds

    def reply(self, *, transcript: list[dict], doc_paths: list[str],
              urls: list[str], user_message: str) -> str:
        parts = [_load_prompt("scoping_system.txt"), ""]
        parts.extend(_context_block(doc_paths, urls))
        parts.append("")
        parts.append("--- Conversation so far ---")
        parts.extend(_render_transcript(transcript))
        parts.append(f"User: {user_message}")
        parts.append("Assistant:")
        prompt = "\n".join(parts)
        return self._llm.generate(prompt, allowed_tools=_CHAT_TOOLS,
                                  timeout_seconds=self._timeout)

    def summarize_to_brief(self, *, transcript: list[dict],
                           doc_paths: list[str], urls: list[str]) -> ScopeBrief:
        base = ["--- Conversation so far ---"]
        base.extend(_render_transcript(transcript))
        base.append("")
        base.extend(_context_block(doc_paths, urls))
        base.append("")
        base.append(_load_prompt("brief_extract.txt"))
        prompt = "\n".join(base)

        last_error = ""
        for attempt in range(2):
            text = prompt if attempt == 0 else (
                prompt + "\n\nYour previous reply was not valid JSON:\n"
                + last_error + "\nReturn ONLY the corrected JSON object.")
            raw = self._llm.generate(text, timeout_seconds=self._timeout)
            try:
                return ScopeBrief.model_validate(json.loads(raw))
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = str(exc)
        raise RuntimeError(f"brief extraction failed after 2 attempts: {last_error}")
