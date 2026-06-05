# Basement Ubuntu deploy (phase 2)

Runs the web UI as a personal, tailnet-only episode generator.
Text by Claude CLI on this host; audio by VibeVoice on the Spark (zgx-40dd).

## Prerequisites (on the Ubuntu box)
- Python venv with the package installed (`pip install -e ".[web]"`)
- `claude` CLI installed and authenticated (the LLM provider shells out to it)
- `ffmpeg` on PATH (MP3 encode / duration probe)
- Tailscale up; the Spark (`100.104.221.46`) reachable on `:8100` and `:8200`

## Env (`.env` beside the app)
    LLM_PROVIDER=claude
    TTS_PROVIDER=vibevoice
    VIBEVOICE_URL=http://100.104.221.46:8100
    VIBEVOICE_ASR_URL=http://100.104.221.46:8200
    HOST_A_VOICE=alex        # Spark clip name — NOT a Gemini voice (else HTTP 422)
    HOST_B_VOICE=sam
    OUTPUT_DIR=./output
    UI_HOST=127.0.0.1        # keep loopback; Tailscale serve fronts it
    UI_PASSWORD=<choose-one> # required to log in to the UI

## Run (v1: manual/tmux)
    tmux new -s audiolearn
    .venv/bin/python -m hubed_audio_learn.web
    # detach: Ctrl-b d ; reattach: tmux attach -t audiolearn

## Expose tailnet-only
    tailscale serve --bg 8080
    # reachable at https://<this-host>.<tailnet>.ts.net/ from phone + laptop only
    # (do NOT use `tailscale funnel` — that exposes it publicly)

## Smoke check
Generate one short episode from the UI; confirm it reaches `package` with no
422 at the `tts` stage and the HTML player plays with synced slides.

## Later hardening (out of scope for v1)
A systemd unit for auto-restart on crash and start-on-boot. A unit template
already lives in the README under "Run as a service (systemd)".
