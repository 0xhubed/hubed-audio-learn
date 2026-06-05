# Basement-server deployment: Claude + VibeVoice, web-UI-only

**Date:** 2026-06-05
**Status:** Approved design; ready for implementation plan.
**Depends on:** [web UI](2026-06-01-web-ui-design.md), [VibeVoice TTS provider](2026-06-02-vibevoice-tts-provider-design.md).

## Goal

Run the existing web UI as a personal episode generator that produces
two-host podcasts with **Claude (text) + VibeVoice (audio)**, reachable
**tailnet-only** via Tailscale. The Spark (`zgx-40dd`, `100.104.221.46`)
already serves VibeVoice render (`:8100`) and ASR (`:8200`) — unchanged here.

### Decisions (locked)

- **Hybrid:** Claude CLI for text, VibeVoice on the Spark for audio. OSS-LLM round 2 deferred.
- **Delivery:** web-UI-only. Episodes are played/downloaded through the served UI;
  no Syncthing, no offline phone mirror in v1.
- **Engine selection:** server default, **VibeVoice only**. No per-job selector in the
  UI; `TTS_PROVIDER=vibevoice` is set in the server env. Gemini remains reachable only
  by changing env, not from the UI.
- **Access:** Tailscale serve, tailnet-only (phone + laptop). No public exposure.

## Rollout: two phases

| Phase | Where | Purpose |
| --- | --- | --- |
| **1 — local dry run (today)** | this Mac | Validate the combined branch end-to-end: launch the web UI locally, generate one episode against the Spark over Tailscale, confirm playback + slide sync. The Mac stands in for the server. |
| **2 — Ubuntu deploy (after phase 1 passes)** | basement Ubuntu box | Push the combined branch, set up env + tmux + `tailscale serve` on the Ubuntu host. |

Phase 2 starts only once phase 1 looks good.

## Work items

### 1. Combine the branches (merge approach A)

`feat/web-ui` and `feat/vibevoice-tts` are disjoint in their feature files (web UI under
`src/.../web/` vs. the VibeVoice provider under `src/.../providers/tts/vibevoice.py`).
Merge `feat/web-ui` **into** `feat/vibevoice-tts` (the current branch, which carries the
TTS work + tuning). A `merge-tree` preview shows only **two conflicts**, both additive:

- `src/hubed_audio_learn/cli.py` — keep **both** subcommands (`web` from web-ui, `retts` from vibevoice).
- `README.md` — union of both feature sections.

`.env.example` and `config.py` auto-merge cleanly. Rejected alternatives: a fresh
`feat/basement-deploy` branch (two merges, same conflicts twice) and rebasing
(rewrites 13–19 commits, no benefit).

### 2. Fix `pipeline/runner.py` (the real glue)

The web pipeline's `runner.py` predates the engine-aware voice-stamping fix that
`_cmd_retts` already has (`9acdcea`). Two bugs make VibeVoice fail with HTTP 422:

1. `load_tts_provider(...)` is called **without** the VibeVoice kwargs, so it falls back
   to `localhost` instead of the Spark.
2. Host voices are hardcoded `f"gemini:{cfg.host_a_voice}"` regardless of engine, so the
   Spark receives a Gemini voice name it has no clip for.

Fix — mirror `_cmd_retts`:

```python
tts = load_tts_provider(cfg.tts_provider, api_key=cfg.gemini_api_key,
                        model=cfg.gemini_tts_model,
                        vibevoice_url=cfg.vibevoice_url,
                        vibevoice_asr_url=cfg.vibevoice_asr_url,
                        vibevoice_timeout=cfg.vibevoice_timeout_seconds)
...
host_a_voice=f"{cfg.tts_provider}:{cfg.host_a_voice}",
host_b_voice=f"{cfg.tts_provider}:{cfg.host_b_voice}",
```

No web-form or worker changes — engine is a server default, so the existing job flow is
untouched.

### 3. Server env

The deployed (and local-dry-run) env must set:

```
LLM_PROVIDER=claude
TTS_PROVIDER=vibevoice
VIBEVOICE_URL=http://100.104.221.46:8100
VIBEVOICE_ASR_URL=http://100.104.221.46:8200
HOST_A_VOICE=alex      # Spark clip name — NOT a Gemini voice
HOST_B_VOICE=sam       # Spark clip name
OUTPUT_DIR=./output
```

The `alex`/`sam` requirement is the non-obvious footgun (Gemini voice names → 422) and
must be documented prominently. `GEMINI_API_KEY` is not required for the VibeVoice path.

### 4. Deployment mechanics

- **Phase 1 (Mac):** run `python -m hubed_audio_learn.web` locally with the env above;
  test in the browser. No Tailscale serve needed (localhost).
- **Phase 2 (Ubuntu):** run `python -m hubed_audio_learn.web` in **tmux**; expose with
  `tailscale serve` (HTTPS, tailnet-only). Prereqs: venv, Claude CLI authenticated,
  ffmpeg. Captured in a short `docs/deploy-basement.md` runbook.
- The existing web `auth.py` login stays **as-is** — redundant behind the tailnet but
  harmless; not in scope to change.
- *Later hardening (out of scope):* a systemd unit for auto-restart / boot persistence.

## Testing

- Extend `tests/test_runner.py` for the VibeVoice path: assert `load_tts_provider`
  receives the vibevoice kwargs and that host voices stamp `vibevoice:alex` /
  `vibevoice:sam`.
- Full suite green after the merge (the ~68 VibeVoice + ~72 web-UI tests reconciled).
- **Live smoke (phase 1 exit criterion):** from the local web UI, generate one short
  episode end-to-end against the Spark; confirm MP3 + HTML land in `OUTPUT_DIR` and play
  with audio↔slide sync working.

## Out of scope

Syncthing / offline mirror, per-job engine selection, OSS-LLM round 2, systemd, public
exposure, any change to the Spark-side VibeVoice servers or the auth model.
