"""In-app player and media serving (range-enabled audio + downloads)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse

from hubed_audio_learn.pipeline.html_render import build_player_html
from hubed_audio_learn.schemas import Outline, Script, Timing
from hubed_audio_learn.web.routes.pages import _guard

router = APIRouter()

# artifact key -> filename suffix and content type
_ARTIFACTS = {
    "audio": (".mp3", "audio/mpeg"),
    "html": (".html", "text/html"),
    "transcript": (".transcript.md", "text/markdown"),
}


def _base_for(request: Request, job_id: str):
    job = request.app.state.store.get_job(job_id)
    if job is None or not job["base"]:
        return None
    return job["base"]


@router.get("/episode/{job_id}", response_class=HTMLResponse)
def player(request: Request, job_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    base = _base_for(request, job_id)
    if base is None:
        return HTMLResponse("Not found", status_code=404)
    out = Path(request.app.state.cfg.output_dir)
    try:
        outline = Outline.model_validate_json((out / f"{base}.outline.json").read_text(encoding="utf-8"))
        script = Script.model_validate_json((out / f"{base}.script.json").read_text(encoding="utf-8"))
        timing = Timing.model_validate_json((out / f"{base}.timing.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return HTMLResponse("Episode artifacts missing", status_code=404)
    html = build_player_html(outline=outline, script=script, timing=timing,
                             audio_src=f"/media/{job_id}/audio")
    return HTMLResponse(html)


@router.get("/media/{job_id}/audio")
def audio(request: Request, job_id: str):
    base = _base_for(request, job_id)
    if base is None:
        return Response("Not found", status_code=404)
    path = Path(request.app.state.cfg.output_dir) / f"{base}.mp3"
    if not path.exists():
        return Response("Not found", status_code=404)
    return _range_response(request, path, "audio/mpeg")


@router.get("/media/{job_id}/download/{artifact}")
def download(request: Request, job_id: str, artifact: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    base = _base_for(request, job_id)
    if base is None or artifact not in _ARTIFACTS:
        return Response("Not found", status_code=404)
    suffix, ctype = _ARTIFACTS[artifact]
    path = Path(request.app.state.cfg.output_dir) / f"{base}{suffix}"
    if not path.exists():
        return Response("Not found", status_code=404)
    return FileResponse(path, media_type=ctype, filename=path.name)


def _range_response(request: Request, path: Path, content_type: str) -> Response:
    file_size = path.stat().st_size
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(path, media_type=content_type)

    units, _, rng = range_header.partition("=")
    if units.strip() != "bytes":
        return FileResponse(path, media_type=content_type)
    start_s, _, end_s = rng.partition("-")
    start = int(start_s) if start_s else 0
    end = int(end_s) if end_s else file_size - 1
    end = min(end, file_size - 1)
    length = end - start + 1

    def _iter():
        with open(path, "rb") as f:
            f.seek(start)
            yield f.read(length)

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
    }
    return StreamingResponse(_iter(), status_code=206, media_type=content_type,
                             headers=headers)
