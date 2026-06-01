"""Create, monitor, and cancel generation jobs."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Form, Request
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse,
                               StreamingResponse)

from hubed_audio_learn.web.routes.pages import _guard

router = APIRouter()

_VALID_LENGTHS = {"s", "m", "l"}


@router.post("/jobs")
async def create_job(request: Request, topic: str = Form(""),
                     length: str = Form("m")):
    redirect = _guard(request)
    if redirect:
        return redirect
    topic = topic.strip()
    if not topic:
        return JSONResponse({"error": "topic is required"}, status_code=400)
    if length not in _VALID_LENGTHS:
        length = "m"

    store = request.app.state.store
    job_id = store.create_job(topic=topic, prompt=None, length=length,
                              mode="podcast", provider_llm="claude",
                              provider_tts="gemini")
    request.app.state.worker.enqueue(job_id)
    return RedirectResponse(f"/jobs/{job_id}", status_code=302)


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
async def job_status(request: Request, job_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    job = request.app.state.store.get_job(job_id)
    if job is None:
        return HTMLResponse("Not found", status_code=404)
    events = json.loads(job["log"] or "[]")
    return request.app.state.templates.TemplateResponse(
        request, "job_status.html", {"job": job, "events": events})


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(request: Request, job_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    request.app.state.store.request_cancel(job_id)
    return RedirectResponse(f"/jobs/{job_id}", status_code=302)


@router.get("/jobs/{job_id}/events")
async def job_events(request: Request, job_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store

    async def event_stream():
        last = 0
        while True:
            if await request.is_disconnected():
                break
            job = store.get_job(job_id)
            if job is None:
                break
            events = json.loads(job["log"] or "[]")
            if len(events) != last:
                items = "".join(
                    f"<li>{e['stage']} — {e['phase']}</li>" for e in events)
                last = len(events)
                yield f"event: message\ndata: {items}\n\n"
            if job["status"] in ("done", "failed", "interrupted", "cancelled"):
                yield (f"event: message\ndata: <li><strong>{job['status']}"
                       f"</strong></li>\n\n")
                break
            await asyncio.sleep(1)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
