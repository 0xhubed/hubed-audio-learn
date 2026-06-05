"""Browse, new, login, logout pages plus the auth guard."""
from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from hubed_audio_learn.web.auth import COOKIE_NAME, MAX_AGE_SECONDS

router = APIRouter()

# Path prefixes reachable without a session cookie.
_PUBLIC = ("/login", "/static")


def is_authenticated(request: Request) -> bool:
    auth = request.app.state.auth
    token = request.cookies.get(COOKIE_NAME, "")
    return bool(token) and auth.verify_token(token)


def _guard(request: Request):
    if request.url.path.startswith(_PUBLIC) or is_authenticated(request):
        return None
    return RedirectResponse("/login", status_code=302)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return request.app.state.templates.TemplateResponse(
        request, "login.html", {"error": None})


@router.post("/login")
def login_submit(request: Request, password: str = Form(...)):
    auth = request.app.state.auth
    if not auth.check_password(password):
        return request.app.state.templates.TemplateResponse(
            request, "login.html", {"error": "Incorrect password."},
            status_code=401)
    resp = RedirectResponse("/", status_code=302)
    resp.set_cookie(COOKIE_NAME, auth.make_token(), max_age=MAX_AGE_SECONDS,
                    httponly=True, samesite="lax")
    return resp


@router.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME)
    return resp


@router.get("/", response_class=HTMLResponse)
def browse(request: Request):
    redirect = _guard(request)
    if redirect:
        return redirect
    jobs = request.app.state.store.list_jobs()
    return request.app.state.templates.TemplateResponse(
        request, "browse.html", {"jobs": jobs})


@router.get("/new", response_class=HTMLResponse)
def new_form(request: Request):
    redirect = _guard(request)
    if redirect:
        return redirect
    return request.app.state.templates.TemplateResponse(
        request, "new.html")
