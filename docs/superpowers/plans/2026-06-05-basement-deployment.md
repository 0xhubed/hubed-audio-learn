# Basement Deployment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Combine the web-UI and VibeVoice branches, fix the web pipeline so it actually drives VibeVoice on the Spark, and validate end-to-end locally on the Mac before any server deploy.

**Architecture:** Merge `feat/web-ui` into `feat/vibevoice-tts` (disjoint feature files, two additive conflicts). Patch `pipeline/runner.py` to pass the VibeVoice connection kwargs and stamp engine-aware voice IDs (mirroring the already-correct `_cmd_retts`). Then run the web app locally against the Spark over Tailscale and smoke-test one episode.

**Tech Stack:** Python 3.13, argparse CLI, Starlette web app, VibeVoice render/ASR HTTP servers on the Spark (`100.104.221.46:8100/:8200`), pytest.

**Reference spec:** `docs/superpowers/specs/2026-06-05-basement-deployment-design.md`

---

## File map

- `src/hubed_audio_learn/pipeline/runner.py` — **modify**: pass VibeVoice kwargs to `load_tts_provider`; engine-aware voice stamping.
- `tests/test_runner.py` — **modify**: add a test asserting the VibeVoice wiring.
- `src/hubed_audio_learn/cli.py` — **merge-resolve**: keep both `web` and `retts` subcommands.
- `README.md` — **merge-resolve**: union of both feature sections.
- `docs/deploy-basement.md` — **create**: phase-2 (Ubuntu) runbook.

---

## Task 1: Combine the branches

Merge `feat/web-ui` into the current `feat/vibevoice-tts`. This is a git task, not TDD; the verification is the full test suite going green.

**Files:**
- Merge-resolve: `src/hubed_audio_learn/cli.py`, `README.md`

- [ ] **Step 1: Confirm clean starting state**

Run: `git status --short && git rev-parse --abbrev-ref HEAD`
Expected: branch `feat/vibevoice-tts`, working tree clean except untracked `out-vibevoice/`, `out-vibevoice-tune/`, `render-vibevoice.log`.

- [ ] **Step 2: Start the merge**

```bash
git merge --no-ff feat/web-ui -m "merge: combine web UI + VibeVoice TTS for basement deploy"
```
Expected: `CONFLICT (content): Merge conflict in README.md` and `... in src/hubed_audio_learn/cli.py`. `config.py` and `.env.example` merge cleanly.

- [ ] **Step 3: Resolve `cli.py` — keep BOTH subcommands**

The two sides add non-overlapping features at the same regions. Take the **union**:
- Keep both import groups: `import tempfile`, `from hubed_audio_learn.schemas import Script` (vibevoice side) AND `from hubed_audio_learn.config import load_config`, `from hubed_audio_learn.pipeline.runner import run_pipeline` (web-ui side).
- Keep both command functions: `_cmd_retts(...)` and the web-ui `_cmd_web(...)` (and any `_cmd_podcast` already present — unchanged).
- Keep both subparser registrations: the `p_retts = sub.add_parser("retts", ...)` block with its four `add_argument` calls and `p_retts.set_defaults(func=_cmd_retts)`, AND the web-ui `p_web = sub.add_parser("web", ...)` block with its `set_defaults`.

Remove all `<<<<<<<`, `=======`, `>>>>>>>` markers. The file must end with every subcommand (`podcast`, `version`, `doctor`, `retts`, `web`) registered exactly once.

- [ ] **Step 4: Resolve `README.md` — union of sections**

Keep both the web-UI usage section and the VibeVoice/`retts` section. Remove conflict markers; no content from either side should be dropped.

- [ ] **Step 5: Verify no markers remain**

Run: `git diff --check && grep -rn '<<<<<<<\|>>>>>>>\|=======' src/ README.md || echo "clean"`
Expected: `clean` (no conflict markers).

- [ ] **Step 6: Syntax-check the merged CLI**

Run: `.venv/bin/python -c "import hubed_audio_learn.cli"` then `.venv/bin/audio-learn --help`
Expected: import succeeds; help lists `podcast`, `version`, `doctor`, `retts`, `web`.

- [ ] **Step 7: Run the full test suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all tests pass (the ~68 VibeVoice + ~72 web-UI tests). If a CLI test that asserts the exact subcommand set fails, reconcile it to expect all five subcommands — do not drop a subcommand to satisfy a stale assertion.

- [ ] **Step 8: Complete the merge commit**

```bash
git add -A
git commit --no-edit
git log --oneline -1
```
Expected: the merge commit is recorded.

---

## Task 2: Fix `runner.py` VibeVoice wiring (TDD)

The web pipeline drops the VibeVoice connection kwargs and hardcodes `gemini:` voice IDs, so a VibeVoice job hits localhost and sends a voice name the Spark has no clip for (HTTP 422). Fix it to mirror `_cmd_retts`.

**Files:**
- Modify: `src/hubed_audio_learn/pipeline/runner.py` (the `load_tts_provider(...)` call and the `run_script` `host_*_voice=` args)
- Test: `tests/test_runner.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_runner.py`:

```python
def test_run_pipeline_wires_vibevoice_url_and_stamps_engine_voices(tmp_path, monkeypatch):
    cfg = Config(
        output_dir=tmp_path / "out", work_dir=tmp_path / "work",
        tts_provider="vibevoice",
        host_a_voice="alex", host_b_voice="sam",
        vibevoice_url="http://spark:8100",
        vibevoice_asr_url="http://spark:8200",
        vibevoice_timeout_seconds=1234,
    )
    tts_kwargs: dict = {}
    script_kwargs: dict = {}

    def fake_load_tts(name, **kwargs):
        tts_kwargs["name"] = name
        tts_kwargs.update(kwargs)
        return object()

    monkeypatch.setattr(runner_mod, "load_llm_provider", lambda *a, **k: object())
    monkeypatch.setattr(runner_mod, "load_tts_provider", fake_load_tts)
    monkeypatch.setattr(runner_mod, "run_research", lambda *a, **k: None)
    monkeypatch.setattr(runner_mod, "run_outline", lambda *a, **k: None)
    monkeypatch.setattr(runner_mod, "run_script",
                        lambda *a, **k: script_kwargs.update(k))
    monkeypatch.setattr(runner_mod, "run_tts", lambda *a, **k: None)
    monkeypatch.setattr(runner_mod, "run_html_render", lambda *a, **k: None)

    def fake_package(**kwargs):
        p = kwargs["output_dir"] / "2026-06-05-t.manifest.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8")
        return p

    monkeypatch.setattr(runner_mod, "run_package", fake_package)

    run_pipeline(cfg=cfg, topic="t", prompt=None, docs=[], length="medium",
                 date_str="2026-06-05")

    assert tts_kwargs["name"] == "vibevoice"
    assert tts_kwargs["vibevoice_url"] == "http://spark:8100"
    assert tts_kwargs["vibevoice_asr_url"] == "http://spark:8200"
    assert tts_kwargs["vibevoice_timeout"] == 1234
    assert script_kwargs["host_a_voice"] == "vibevoice:alex"
    assert script_kwargs["host_b_voice"] == "vibevoice:sam"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_runner.py::test_run_pipeline_wires_vibevoice_url_and_stamps_engine_voices -v`
Expected: FAIL — `KeyError: 'vibevoice_url'` (kwargs not passed) or the voice assertions fail with `gemini:alex`.

- [ ] **Step 3: Fix the `load_tts_provider` call**

In `src/hubed_audio_learn/pipeline/runner.py`, replace:

```python
    tts = load_tts_provider(cfg.tts_provider, api_key=cfg.gemini_api_key,
                            model=cfg.gemini_tts_model)
```
with:
```python
    tts = load_tts_provider(cfg.tts_provider, api_key=cfg.gemini_api_key,
                            model=cfg.gemini_tts_model,
                            vibevoice_url=cfg.vibevoice_url,
                            vibevoice_asr_url=cfg.vibevoice_asr_url,
                            vibevoice_timeout=cfg.vibevoice_timeout_seconds)
```

- [ ] **Step 4: Fix the voice stamping**

In the same file, in the `run_script` call, replace:

```python
           host_a_name=cfg.host_a_name, host_a_voice=f"gemini:{cfg.host_a_voice}",
           host_b_name=cfg.host_b_name, host_b_voice=f"gemini:{cfg.host_b_voice}",
```
with:
```python
           host_a_name=cfg.host_a_name, host_a_voice=f"{cfg.tts_provider}:{cfg.host_a_voice}",
           host_b_name=cfg.host_b_name, host_b_voice=f"{cfg.tts_provider}:{cfg.host_b_voice}",
```

- [ ] **Step 5: Run the new test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_runner.py::test_run_pipeline_wires_vibevoice_url_and_stamps_engine_voices -v`
Expected: PASS.

- [ ] **Step 6: Run the full suite (no regressions)**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass. The existing `test_run_pipeline_runs_stages_in_order_and_reports_events` still passes (it uses the default `tts_provider`, stamping `gemini:...`, which run_script mocks ignore).

- [ ] **Step 7: Commit**

```bash
git add tests/test_runner.py src/hubed_audio_learn/pipeline/runner.py
git commit -m "fix: wire VibeVoice URLs + engine-aware voice stamping in web pipeline runner"
```

---

## Task 3: Local dry run on the Mac (phase 1 smoke)

Validate the combined branch end-to-end: web UI on the Mac, audio rendered on the Spark over Tailscale. This is a manual operational task; its "test" is a real episode that plays.

**Files:** none (uses a local env file; do not commit secrets).

- [ ] **Step 1: Confirm the Spark is reachable**

Run:
```bash
curl -s -o /dev/null -w "%{http_code}\n" --connect-timeout 8 http://100.104.221.46:8100/render
curl -s -o /dev/null -w "%{http_code}\n" --connect-timeout 8 http://100.104.221.46:8200/transcribe
```
Expected: `405` from each (servers up, expecting POST). If `000`/timeout, bring the Spark / Tailscale up before continuing.

- [ ] **Step 2: Prepare the local env**

Ensure the process env (or `.env`) for the web app has:
```
LLM_PROVIDER=claude
TTS_PROVIDER=vibevoice
VIBEVOICE_URL=http://100.104.221.46:8100
VIBEVOICE_ASR_URL=http://100.104.221.46:8200
HOST_A_VOICE=alex
HOST_B_VOICE=sam
```
The `alex`/`sam` values are mandatory — Gemini voice names cause HTTP 422 on the Spark.

- [ ] **Step 3: Launch the web app**

Run (foreground, watch the logs):
```bash
TTS_PROVIDER=vibevoice VIBEVOICE_URL=http://100.104.221.46:8100 \
VIBEVOICE_ASR_URL=http://100.104.221.46:8200 \
HOST_A_VOICE=alex HOST_B_VOICE=sam \
.venv/bin/python -m hubed_audio_learn.web
```
Expected: server starts and prints its listen URL (host from `UI_HOST`, default `127.0.0.1`).

- [ ] **Step 4: Generate one short episode from the browser**

Open the printed URL, log in (existing web auth), submit a new episode: topic e.g. `Bayes' theorem`, length `short`. Watch the job progress through `research → outline → script → tts → html_render → package`.
Expected: the `tts` stage completes without a 422 (confirms the runner fix); the job reaches `package`.

- [ ] **Step 5: Verify the output**

Run: `ls -la output/ && ffprobe -v error -show_entries format=duration -of default=nk=1:nw=1 output/*.mp3 | tail -1`
Expected: an MP3 + HTML + manifest for the new episode; non-zero duration.

- [ ] **Step 6: Confirm playback + slide sync**

Open the episode's HTML player in the browser; play it. Confirm audio plays cleanly (no background music artifact) and slides advance in sync with the narration.
Expected: synced playback. This is the phase-1 exit criterion.

> No commit in this task — it is validation. If anything fails, debug with `superpowers:systematic-debugging` before proceeding to Task 4.

---

## Task 4: Phase-2 runbook (Ubuntu deploy notes)

Capture the server setup so phase 2 is repeatable. Docs only.

**Files:**
- Create: `docs/deploy-basement.md`

- [ ] **Step 1: Write the runbook**

Create `docs/deploy-basement.md` with:
```markdown
# Basement Ubuntu deploy (phase 2)

Runs the web UI as a personal, tailnet-only episode generator.
Text by Claude CLI on this host; audio by VibeVoice on the Spark (zgx-40dd).

## Prerequisites (on the Ubuntu box)
- Python venv with the package installed (`pip install -e .`)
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

## Run (v1: manual/tmux)
    tmux new -s audiolearn
    .venv/bin/python -m hubed_audio_learn.web
    # detach: Ctrl-b d

## Expose tailnet-only
    tailscale serve --bg <local-port>
    # reachable at https://<this-host>.<tailnet>.ts.net/ from phone + laptop only

## Smoke check
Generate one short episode from the UI; confirm it reaches `package` with no
422 at the `tts` stage and the HTML player plays with synced slides.

## Later hardening (out of scope for v1)
A systemd unit for auto-restart on crash and start-on-boot.
```

- [ ] **Step 2: Commit**

```bash
git add docs/deploy-basement.md
git commit -m "docs: basement Ubuntu deploy runbook (tmux + tailscale serve)"
```

---

## Self-review notes

- **Spec coverage:** merge (Task 1) ✓, runner fix (Task 2) ✓, server env + alex/sam footgun (Tasks 2–3, runbook) ✓, manual/tmux + tailscale serve (Task 4) ✓, web-UI-only / VibeVoice-only / auth-unchanged (no code change needed; respected) ✓, runner test (Task 2) ✓, live smoke (Task 3) ✓.
- **Type/name consistency:** `load_tts_provider` param is `vibevoice_timeout` (maps to `cfg.vibevoice_timeout_seconds`), matching the loader signature and `_cmd_retts`. Voice stamp format `f"{cfg.tts_provider}:{cfg.host_a_voice}"` matches the provider's `voice_id.split(":")[-1]` extraction.
- **No placeholders:** every code/command step shows concrete content.
