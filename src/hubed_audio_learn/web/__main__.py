"""Run the web UI: `python -m hubed_audio_learn.web`."""
from __future__ import annotations

import os
import sys

import uvicorn

from hubed_audio_learn.config import load_config
from hubed_audio_learn.web.app import create_app


def main() -> int:
    cfg = load_config()
    # Refuse to start exposed without a password (Funnel safety).
    exposed = os.environ.get("UI_HOST", cfg.ui_host) not in ("127.0.0.1", "localhost")
    if exposed and not cfg.ui_password:
        print("error: UI_PASSWORD must be set when UI_HOST is not localhost "
              "(you are exposing the app).", file=sys.stderr)
        return 2
    secret = os.environ.get("UI_SECRET")  # stable cookie secret across restarts
    app = create_app(cfg, secret=secret)
    uvicorn.run(app, host=cfg.ui_host, port=cfg.ui_port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
