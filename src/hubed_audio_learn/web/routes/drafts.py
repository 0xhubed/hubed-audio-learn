"""New-episode inputs, the scoping chat, and the brief → job handoff."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from hubed_audio_learn.schemas import ScopeBrief
from hubed_audio_learn.web.chat import ScopingChat, render_brief
from hubed_audio_learn.web.routes.pages import _guard
from hubed_audio_learn.web.uploads import (MAX_FILES, UploadError, save_upload,
                                           split_urls)

router = APIRouter()

_VALID_LENGTHS = {"s", "m", "l"}


def _chat(request: Request) -> ScopingChat:
    cfg = request.app.state.cfg
    return ScopingChat(request.app.state.llm,
                       timeout_seconds=cfg.claude_timeout_seconds)


@router.get("/new", response_class=HTMLResponse)
def new_form(request: Request):
    redirect = _guard(request)
    if redirect:
        return redirect
    return request.app.state.templates.TemplateResponse(request, "new.html",
                                                        {"error": None})


@router.post("/drafts")
async def create_draft(request: Request, topic: str = Form(""),
                       length: str = Form("m"), urls: str = Form(""),
                       files: list[UploadFile] = File(default=[])):
    redirect = _guard(request)
    if redirect:
        return redirect
    topic = topic.strip()
    templates = request.app.state.templates
    if not topic:
        return templates.TemplateResponse(
            request, "new.html", {"error": "Topic is required."}, status_code=400)
    if length not in _VALID_LENGTHS:
        length = "m"

    real_files = [f for f in files if f.filename]
    if len(real_files) > MAX_FILES:
        return templates.TemplateResponse(
            request, "new.html",
            {"error": f"Too many files (max {MAX_FILES})."}, status_code=400)

    store = request.app.state.store
    cfg = request.app.state.cfg
    # Create the draft first so uploads land in its directory.
    valid_urls, invalid_urls = split_urls(urls)
    if invalid_urls:
        return templates.TemplateResponse(
            request, "new.html",
            {"error": "These URLs must start with http:// or https:// — "
                      + ", ".join(invalid_urls)}, status_code=400)

    draft_id = store.create_draft(topic=topic, length=length, urls=valid_urls)
    dest = Path(cfg.ui_data_dir) / "uploads" / draft_id
    saved: list[str] = []
    try:
        for f in real_files:
            data = await f.read()
            saved.append(save_upload(filename=f.filename, data=data, dest_dir=dest))
    except UploadError as exc:
        # Don't leave an orphaned draft behind when an upload is rejected.
        store.delete_draft(draft_id)
        return templates.TemplateResponse(
            request, "new.html", {"error": str(exc)}, status_code=400)
    if saved:
        store.set_doc_paths(draft_id, saved)
    return RedirectResponse(f"/drafts/{draft_id}", status_code=302)


@router.get("/drafts/{draft_id}", response_class=HTMLResponse)
def chat_page(request: Request, draft_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    draft = request.app.state.store.get_draft(draft_id)
    if draft is None:
        return HTMLResponse("Not found", status_code=404)
    transcript = json.loads(draft["transcript"])
    brief = json.loads(draft["brief"]) if draft["brief"] else None
    return request.app.state.templates.TemplateResponse(
        request, "chat.html",
        {"draft": draft, "transcript": transcript, "brief": brief})


@router.post("/drafts/{draft_id}/messages", response_class=HTMLResponse)
def post_message(request: Request, draft_id: str, message: str = Form(...)):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store
    draft = store.get_draft(draft_id)
    if draft is None:
        return HTMLResponse("Not found", status_code=404)
    message = message.strip()
    if not message:
        return HTMLResponse("", status_code=204)
    transcript = json.loads(draft["transcript"])
    doc_paths = json.loads(draft["doc_paths"])
    urls = json.loads(draft["urls"])
    try:
        reply = _chat(request).reply(transcript=transcript, doc_paths=doc_paths,
                                     urls=urls, user_message=message)
        error = None
    except Exception as exc:  # noqa: BLE001 - surface any turn failure inline
        reply = None
        error = f"{type(exc).__name__}: {exc}"
    store.append_message(draft_id, role="user", content=message)
    if reply is not None:
        store.append_message(draft_id, role="assistant", content=reply)
    return request.app.state.templates.TemplateResponse(
        request, "_message.html",
        {"user_message": message, "assistant_message": reply, "error": error})


@router.post("/drafts/{draft_id}/brief", response_class=HTMLResponse)
def make_brief(request: Request, draft_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store
    draft = store.get_draft(draft_id)
    if draft is None:
        return HTMLResponse("Not found", status_code=404)
    transcript = json.loads(draft["transcript"])
    doc_paths = json.loads(draft["doc_paths"])
    urls = json.loads(draft["urls"])
    try:
        brief = _chat(request).summarize_to_brief(
            transcript=transcript, doc_paths=doc_paths, urls=urls)
    except Exception as exc:  # noqa: BLE001
        return request.app.state.templates.TemplateResponse(
            request, "_brief.html",
            {"draft_id": draft_id, "brief": None,
             "error": f"Could not build a brief: {exc}"})
    store.set_brief(draft_id, brief=brief.model_dump())
    return request.app.state.templates.TemplateResponse(
        request, "_brief.html",
        {"draft_id": draft_id, "brief": brief.model_dump(), "error": None})


@router.post("/drafts/{draft_id}/generate")
def generate(request: Request, draft_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store
    cfg = request.app.state.cfg
    draft = store.get_draft(draft_id)
    if draft is None or not draft["brief"]:
        return HTMLResponse("No brief to generate from", status_code=400)
    if draft["status"] == "submitted":
        return HTMLResponse("This draft has already been generated", status_code=409)
    brief = ScopeBrief.model_validate(json.loads(draft["brief"]))
    job_id = store.create_job(
        topic=brief.topic, prompt=render_brief(brief), length=draft["length"],
        mode="podcast", provider_llm=cfg.llm_provider, provider_tts=cfg.tts_provider,
        doc_paths=json.loads(draft["doc_paths"]))
    store.mark_submitted(draft_id)
    request.app.state.worker.enqueue(job_id)
    return RedirectResponse(f"/jobs/{job_id}", status_code=302)
