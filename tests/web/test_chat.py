"""ScopingChat service tests (fake LLM, no real claude calls)."""
from __future__ import annotations

import json

import pytest

from hubed_audio_learn.schemas import ScopeBrief
from hubed_audio_learn.web.chat import ScopingChat, render_brief


class FakeLLM:
    """Records the last prompt/tools and returns scripted replies in order."""
    name = "fake"

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def generate(self, prompt, *, allowed_tools=None, timeout_seconds=600):
        self.calls.append({"prompt": prompt, "tools": list(allowed_tools or [])})
        return self._replies.pop(0)


def test_reply_assembles_prompt_with_context():
    llm = FakeLLM(["Sure, who's the audience?"])
    chat = ScopingChat(llm)
    out = chat.reply(
        transcript=[{"role": "user", "content": "Kalman filters"},
                    {"role": "assistant", "content": "Got it."}],
        doc_paths=["/data/uploads/x/paper.pdf"],
        urls=["https://example.com"],
        user_message="focus on intuition",
    )
    assert out == "Sure, who's the audience?"
    prompt = llm.calls[0]["prompt"]
    assert "/data/uploads/x/paper.pdf" in prompt
    assert "https://example.com" in prompt
    assert "Kalman filters" in prompt
    assert "focus on intuition" in prompt
    assert llm.calls[0]["tools"] == ["WebFetch", "WebSearch", "Read"]


def test_summarize_to_brief_parses_json():
    brief_json = json.dumps({
        "topic": "Kalman filters", "angle": "intuition first",
        "audience": "ML engineers", "depth": "intermediate",
        "must_cover": ["predict/update"], "exclude": ["derivation"],
        "sources": ["paper.pdf"], "length": "medium"})
    llm = FakeLLM([brief_json])
    chat = ScopingChat(llm)
    brief = chat.summarize_to_brief(
        transcript=[{"role": "user", "content": "Kalman filters"}],
        doc_paths=[], urls=[])
    assert isinstance(brief, ScopeBrief)
    assert brief.length == "medium"
    assert brief.must_cover == ["predict/update"]


def test_summarize_retries_once_on_bad_json():
    good = json.dumps({"topic": "t", "angle": "a", "audience": "x", "depth": "d",
                       "must_cover": [], "exclude": [], "sources": [],
                       "length": "short"})
    llm = FakeLLM(["not json at all", good])
    chat = ScopingChat(llm)
    brief = chat.summarize_to_brief(transcript=[{"role": "user", "content": "t"}],
                                    doc_paths=[], urls=[])
    assert brief.topic == "t"
    assert len(llm.calls) == 2
    # the retry must feed the parse error back so the model can correct itself
    assert "not valid JSON" in llm.calls[1]["prompt"]


def test_summarize_raises_after_two_failures():
    llm = FakeLLM(["nope", "still nope"])
    chat = ScopingChat(llm)
    with pytest.raises(RuntimeError):
        chat.summarize_to_brief(transcript=[{"role": "user", "content": "t"}],
                                doc_paths=[], urls=[])


def test_render_brief_produces_markdown():
    brief = ScopeBrief(topic="Kalman filters", angle="intuition first",
                       audience="ML engineers", depth="intermediate",
                       must_cover=["predict/update"], exclude=["derivation"],
                       sources=["paper.pdf"], length="medium")
    text = render_brief(brief)
    assert "Kalman filters" in text
    assert "predict/update" in text
    assert "derivation" in text
    assert "ML engineers" in text
