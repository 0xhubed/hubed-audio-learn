"""Upload and URL validation helpers."""
from __future__ import annotations

import pytest

from hubed_audio_learn.web.uploads import (UploadError, sanitize_filename,
                                           save_upload, split_urls)


def test_split_urls_keeps_valid_flags_invalid():
    valid, invalid = split_urls("https://a.com\nhttp://b.org\nnot a url\nftp://x")
    assert valid == ["https://a.com", "http://b.org"]
    assert invalid == ["not a url", "ftp://x"]


def test_split_urls_blank_input():
    assert split_urls("") == ([], [])
    assert split_urls("   \n  ") == ([], [])


def test_sanitize_filename_strips_paths():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\etc\\passwd") == "passwd"
    assert sanitize_filename("my notes.pdf") == "my notes.pdf"


def test_save_upload_writes_allowed_file(tmp_path):
    path = save_upload(filename="notes.md", data=b"# hi", dest_dir=tmp_path)
    assert path.endswith("notes.md")
    assert (tmp_path / "notes.md").read_bytes() == b"# hi"


def test_save_upload_rejects_bad_extension(tmp_path):
    with pytest.raises(UploadError):
        save_upload(filename="evil.exe", data=b"x", dest_dir=tmp_path)


def test_save_upload_rejects_oversize(tmp_path):
    from hubed_audio_learn.web.uploads import MAX_UPLOAD_BYTES
    with pytest.raises(UploadError):
        save_upload(filename="big.pdf", data=b"x" * (MAX_UPLOAD_BYTES + 1),
                    dest_dir=tmp_path)
