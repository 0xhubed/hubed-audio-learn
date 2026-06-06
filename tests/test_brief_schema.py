"""ScopeBrief schema tests."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from hubed_audio_learn.schemas import ScopeBrief


def test_valid_brief_parses():
    b = ScopeBrief(
        topic="Kalman filters",
        angle="intuition before math",
        audience="ML engineers",
        depth="intermediate",
        must_cover=["predict/update cycle"],
        exclude=["full derivation"],
        sources=["paper.pdf", "https://example.com"],
        length="medium",
    )
    assert b.topic == "Kalman filters"
    assert b.length == "medium"
    assert b.must_cover == ["predict/update cycle"]
    assert b.sources == ["paper.pdf", "https://example.com"]


def test_list_fields_default_empty():
    b = ScopeBrief(topic="t", angle="a", audience="x", depth="d", length="short")
    assert b.must_cover == []
    assert b.exclude == []
    assert b.sources == []


def test_bad_length_rejected():
    with pytest.raises(ValidationError):
        ScopeBrief(topic="t", angle="a", audience="x", depth="d", length="enormous")


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        ScopeBrief(topic="t", angle="a", audience="x", depth="d",
                   length="short", surprise="no")
