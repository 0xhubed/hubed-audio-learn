# hubed-audio-learn

Generate a two-host conversational podcast (MP3 + interactive HTML player) from a topic.

Phase 1 MVP: Claude for research and scripting, Gemini 2.5 multi-speaker TTS for audio.

## Install

System prerequisites: Python 3.11+, `ffmpeg` on PATH, the [Claude Code](https://docs.anthropic.com/claude/docs/claude-code) CLI on PATH.

```bash
git clone <repo-url>
cd hubed-audio-learn
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# edit .env: set GEMINI_API_KEY at minimum
```

Verify your setup:

```bash
audio-learn doctor
```

## Generate a podcast

```bash
audio-learn podcast "Kalman filters" --length medium
```

The pipeline writes intermediate JSON into `./.work/<episode_id>/` and finished artifacts into `$OUTPUT_DIR` (default `./output/`):

```
2026-05-23-kalman-filters.mp3
2026-05-23-kalman-filters.html              # open in any browser; auto-syncs slides
2026-05-23-kalman-filters.transcript.md
2026-05-23-kalman-filters.outline.json
2026-05-23-kalman-filters.manifest.json
```

To pick the file up on your phone, set `OUTPUT_DIR` to a Syncthing/Obsidian-Sync folder.

## Inputs

`audio-learn podcast` takes one or more positional inputs. Each is auto-classified:

- A path to a `.pdf`, `.md`, `.txt`, or `.rst` file → treated as a user-supplied source document.
- Anything else → concatenated to form the topic.

Examples:

```bash
audio-learn podcast "Diffusion models" --length short
audio-learn podcast "Kalman filters" ./kalman-paper.pdf --prompt "Focus on intuition over math."
```

## Subcommands

- `audio-learn podcast <inputs...> [--length s|m|l] [--prompt TEXT]`
- `audio-learn retts <script.json> --tts <provider> [--out DIR] [--topic STR]`
- `audio-learn version`
- `audio-learn doctor`

### OSS TTS via VibeVoice (A/B against Gemini)

With the VibeVoice services running on the Spark (see `docs/spark-vibevoice-setup.md`),
re-render any existing episode through the OSS engine and compare side by side:

```bash
# Gemini baseline (or reuse the original artifacts)
audio-learn retts .work/<id>/script.json --tts gemini    --out ./out-gemini --topic "Kalman filters"
# VibeVoice (HOST_A_VOICE/HOST_B_VOICE are Spark clip names; retts stamps them into the script)
HOST_A_VOICE=alex HOST_B_VOICE=sam TTS_PROVIDER=vibevoice \
    audio-learn retts .work/<id>/script.json --tts vibevoice --out ./out-vibevoice --topic "Kalman filters"
```

Both produce a synced MP3 + self-contained HTML; same words and slides, only the
voice (and timing method) differ. VibeVoice timing is measured by the Spark ASR
service and aligned to the script; if ASR is unavailable it falls back to
silence-detection timing. `retts` requires `outline.json` to sit beside the
`script.json` it re-renders.

## Web UI

Browse past episodes and create new ones from a phone or laptop.

```bash
pip install -e ".[web]"
export UI_PASSWORD=your-password
python -m hubed_audio_learn.web      # serves on http://127.0.0.1:8080
```

### Expose over Tailscale

Tailnet-only (recommended — only your own devices):

```bash
tailscale serve 8080
```

Public link (anyone with the URL + password):

```bash
export UI_HOST=0.0.0.0
python -m hubed_audio_learn.web
tailscale funnel 8080
```

`UI_PASSWORD` is required whenever `UI_HOST` is not localhost.

### Run as a service (systemd)

```ini
# /etc/systemd/system/audio-learn-web.service
[Unit]
Description=audio-learn web UI
After=network-online.target

[Service]
WorkingDirectory=/home/youruser/hubed-audio-learn
EnvironmentFile=/home/youruser/hubed-audio-learn/.env
ExecStart=/home/youruser/hubed-audio-learn/.venv/bin/python -m hubed_audio_learn.web
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

## Development

```bash
pytest               # unit tests only
pytest -m provider   # real-provider contract tests (Phase 2)
pytest -m e2e        # end-to-end smoke (Phase 2)
```

See `docs/superpowers/specs/2026-05-23-hubed-audio-learn-design.md` for the full design.

## License

MIT.
