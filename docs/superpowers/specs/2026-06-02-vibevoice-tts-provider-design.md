# VibeVoice OSS TTS provider — design

**Date:** 2026-06-02 (API reconciled 2026-06-03 against the as-built Spark)
**Status:** Approved (brainstorming complete; ready for implementation plan)
**Scope:** CLI / library only. No web-UI changes. New work branches off `main`.

> **2026-06-03 reconciliation.** The Spark services are now built and verified
> end to end. The as-built API differs from the original draft in concrete ways;
> this spec has been updated to match reality. Notable changes: TTS render is on
> port **8100** (`POST /render` → `audio/wav`); ASR is **not** vLLM/OpenAI — it is
> a custom `POST /transcribe` on port **8200** (multipart `audio=@file.wav`) that
> returns `{"segments":[{"start_time","end_time","speaker_id","text"}],"raw_text"}`;
> the `/render` request uses the **voice clip name directly as the `speaker` field**
> (no separate `voices` map). The reference server (deliverable #4) already lives
> on the Spark (`vibevoice_server.py` + `Dockerfile.vibevoice` + `docker-compose.yml`),
> so the repo only **documents the contract** rather than vendoring server code.

## Background and motivation

The validated Kalman-filters episode was produced with **Claude (LLM) + Gemini
(TTS)**. The longer-term goal is to run `hubed-audio-learn` entirely on the
user's own hardware with open-source models. This is **step one** of that
migration: swap the TTS engine to an open-source model and compare audio quality
against the Gemini baseline, holding everything else constant.

The chosen OSS model is **VibeVoice-Large (~7B)**, Microsoft's multi-speaker
podcast-style TTS. It runs on the user's **DGX Spark** (GB10 Blackwell, aarch64,
CUDA 13). The `hubed-audio-learn` repo runs on a **separate Ubuntu server** on the
same LAN. (A later, separate sub-project swaps the LLM to an OSS model such as
Gemma; it is out of scope here.)

Spark model setup is documented separately in
[docs/spark-vibevoice-setup.md](../../spark-vibevoice-setup.md).

## Goal and success criterion

Produce an **apples-to-apples** A/B: render the *exact same* saved Kalman
`script.json` through VibeVoice and through Gemini, changing only the TTS engine.

Success: from the Ubuntu server, with the Spark servers running,
`audio-learn retts <kalman-script.json> --tts vibevoice` produces a parallel
MP3 + self-contained synced-slide HTML whose words and slides match the Gemini
version, with **accurate per-turn slide-sync** and differing only in voice. The
user can play both side by side and judge.

## Timing decision (key design choice)

Gemini returns one continuous stream and we *guess* per-turn offsets via
silence-detection. For VibeVoice we instead **measure** the offsets with a second
model: render the audio with VibeVoice-Large, then run **VibeVoice-ASR** over that
audio to get timestamped (and diarized) segments, then align those segments back
to the known script turns. This was chosen over silence-detection because
silence-split is fragile (review item #6) and synced slides are the product's core
differentiator — accurate sync matters. The alignment step is **TTS-agnostic**, so
it is reusable for any future OSS TTS (Dia, Higgs, …). Silence/char-proportional
timing is retained only as a graceful fallback when ASR is unavailable.

## Architecture

```
Ubuntu server (this repo)                 DGX Spark (GPU)
┌──────────────────────────────┐          ┌─────────────────────────────────┐
│ CLI pipeline                 │  :8100   │ [A] vibevoice-tts server        │
│  └ VibeVoiceTTSProvider      │          │     loads VibeVoice-Large       │
│     1. POST /render ─────────┼── HTTP ─▶│     speaker name→voices/<n>.wav │
│                              │◀─ WAV ───┤     POST /render → audio/wav    │
│     2. POST /transcribe ─────┼─ HTTP ──▶│ [B] vibevoice-asr server  :8200 │
│        (multipart wav)       │          │     custom HTTP (NOT vLLM)      │
│                              │◀─ segs ──┤     POST /transcribe → {segments│
│     3. align segs→turns      │          │      :[{start_time,end_time,    │
│        (in-repo, tested)     │          │        speaker_id,text}],raw...}│
│     4. _audio.py: wav→mp3    │          └─────────────────────────────────┘
│        + fallback timing     │
└──────────────────────────────┘
```

The Spark hosts two model endpoints. The repo orchestrates: render, transcribe,
**align in-repo**, encode. Putting alignment in the repo (not on the Spark) keeps
the trickiest new logic unit-testable in CI with canned ASR output.

## Components

### 1. Shared audio module — `providers/tts/_audio.py` (new)

Pure refactor (DRY) plus one small addition. Move `_recover_turn_timings` and
`_pcm_to_mp3` out of `gemini.py` into `_audio.py`, unchanged. Both providers
import them. Existing Gemini behavior and tests are unaffected.

- `_recover_turn_timings(audio, sample_rate, num_turns, fallback_char_counts)` —
  silence-detection split with character-proportional fallback. Used by Gemini,
  and by VibeVoice **only as a fallback** when ASR is unavailable.
- `_pcm_to_mp3(pcm_int16, sample_rate)` — pydub/ffmpeg MP3 encode at 96k.
- `_wav_to_mp3(wav_bytes)` (new) — the Spark `/render` returns a WAV container,
  not raw PCM, so decode it (`AudioSegment.from_file(..., format="wav")`) and
  re-encode to 96k MP3. Also exposes the decoded PCM samples + sample rate so the
  fallback timing path can run `_recover_turn_timings` on VibeVoice audio.

### 2. Alignment module — `providers/tts/_align.py` (new)

`align_segments_to_turns(segments, turns) -> Timing`. Inputs: ordered ASR
segments and the ordered script `turns` (known text). Output: a `Timing` with one
`start_seconds` per turn.

The Spark ASR returns `{"segments": [{"start_time", "end_time", "speaker_id",
"text"}], "raw_text": ...}`. A thin adapter (in the provider, not `_align`) maps
each segment to the internal `{start, end, text, speaker}` shape so `_align`
stays transport-agnostic and its fixtures stay clean.

Algorithm: both sequences are ordered and the turn texts are known ground truth,
so walk them in parallel, matching each turn to the ASR segment(s) covering its
text (normalize whitespace/case; accumulate ASR segments until the turn's text is
covered). Assign the turn's `start_seconds` from the first covering segment.
Handles ASR splitting one turn into several segments or merging short turns.
Returns a confidence signal; on low confidence the caller falls back to
`_recover_turn_timings`. This is the most error-prone new logic → covered by
unit tests with hand-written ASR fixtures.

### 3. VibeVoice provider — `providers/tts/vibevoice.py` (new)

`VibeVoiceTTSProvider(TTSProvider)`, `name = "vibevoice"`, implementing
`render(script) -> (mp3_bytes, Timing)`:

1. Resolve voice clip names from `script.host_a.voice_id` / `host_b.voice_id`
   (`"vibevoice:alex"` → `"alex"`), then build `/render` turns where each turn's
   **`speaker` field is the resolved voice name itself** (host A's turns →
   `"alex"`, host B's → `"sam"`) — the server resolves that name to
   `voices/<name>.wav`. Request body:
   `{"turns": [{"speaker": "alex", "text": "..."}], "cfg_scale": 1.3,
   "ddpm_steps": 10, "seed": null}`.
2. `POST {VIBEVOICE_URL}/render` → WAV bytes (whole dialogue, one pass).
3. `POST {VIBEVOICE_ASR_URL}/transcribe` with those same WAV bytes as multipart
   (`audio=@episode.wav`) → `{"segments": [...], "raw_text": ...}`; map segments
   to the internal shape (see `_align`).
4. `timing = align_segments_to_turns(segments, script.turns)`; if ASR/alignment
   fails or confidence is low, fall back to `_recover_turn_timings` on the decoded
   PCM.
5. `mp3 = _wav_to_mp3(wav_bytes)`.
6. Return `(mp3, timing)`.

On any non-200 / connection error, raise a clear `RuntimeError` naming the URL
and cause. Multipart upload of the WAV is simplest with `requests`; whether to
add it as a dependency vs. hand-roll a stdlib `urllib` multipart body is decided
at implementation time (the repo currently has no `requests` dependency).

### 4. Reference Spark TTS server — already built on the Spark (doc only)

**Decision (2026-06-03): the repo does NOT vendor server code.** The TTS server
already exists and runs on the Spark (`vibevoice_server.py`, `Dockerfile.vibevoice`,
`docker-compose.yml`, role selected via `VV_MODE`). It is the source of truth; a
vendored in-repo copy would only drift from it. Instead, `docs/spark-vibevoice-setup.md`
**documents the contract** so the client and server stay in sync by spec, not by
shared code.

Contract as built (`vibevoice-tts`, port 8100):

- `POST /render` (JSON), preferred form:
  ```json
  {"turns": [{"speaker": "alex", "text": "..."},
             {"speaker": "sam",  "text": "..."}],
   "cfg_scale": 1.3, "ddpm_steps": 10, "seed": null}
  ```
  The `speaker` value is the voice clip name, resolved to `voices/<name>.wav`
  (falling back to the fork's preset voices). Responds `audio/wav` (24 kHz mono).
  (Also accepts a raw `{"script": "Speaker 1: ...", "speakers": ["alex","sam"]}`
  form, which the client does not use.)
- A health endpoint is exposed; the client may probe it in `doctor` but does not
  depend on its exact body.

### 5. VibeVoice-ASR endpoint — already built on the Spark (custom HTTP, NOT vLLM)

ASR runs as its **own custom HTTP service** (`vibevoice-asr`, port 8200) — not via
vLLM/OpenAI as the draft assumed. The provider is a client only.

Contract as built:

- `POST /transcribe` — multipart `audio=@episode.wav` (or form field `audio_path=`
  for a Spark-mounted path; the client uses multipart upload since the repo runs
  on a different host). Responds:
  ```json
  {"segments": [{"start_time": 0, "end_time": 6.67, "speaker_id": 0, "text": "..."}],
   "raw_text": "..."}
  ```

> Open quality risk (from the Spark builder): multi-turn diarization granularity on
> full-length episodes is untested — short smoke clips merged into one segment. The
> alignment algorithm must therefore tolerate **coarse segmentation** (one ASR
> segment spanning multiple turns) and drop to the silence/char-proportional
> fallback when segments are too few to cover the turns. This is exactly the
> low-confidence path `_align` already specifies; verify it on the first real
> episode.

### 6. Config — `config.py` (modified)

| Env var | Default | Meaning |
|---|---|---|
| `TTS_PROVIDER` | `gemini` | set to `vibevoice` for the OSS path |
| `VIBEVOICE_URL` | `http://localhost:8100` | Spark TTS render server (`/render`) |
| `VIBEVOICE_ASR_URL` | `http://localhost:8200` | Spark ASR server (`/transcribe`, custom HTTP) |
| `VIBEVOICE_TIMEOUT_SECONDS` | `2400` | per-call; full episode ≈ 19 min render + ~5 min ASR on the Spark |
| `HOST_A_VOICE` | (existing) | now a clip name (e.g. `alex`), not `Charon` |
| `HOST_B_VOICE` | (existing) | now a clip name (e.g. `sam`) |

Defaults are `localhost` for convenience, but the repo runs on a **separate Ubuntu
server**, so both URLs must point at the Spark in practice
(`http://192.168.1.42:8100` / `:8200` on the LAN, or the Tailscale
`http://100.104.221.46:…`). `.env.example` documents this.

`load_tts_provider` gains a `vibevoice` case constructing the provider from the
two URLs + timeout.

### 7. CLI — `retts` subcommand (new)

```bash
audio-learn retts <script.json> --tts <provider> [--out DIR]
```

Runs **tts → html_render → package** against an existing `script.json` (skipping
research/outline/script), producing a parallel MP3 + self-contained HTML in
`--out` (default: alongside the input). Reuses `run_tts`, `run_html_render`,
`run_package`. No web server involved — output files are opened/played directly.
Also generally useful for re-rendering any past episode with a different
voice/engine.

## Data flow (the A/B run)

1. `audio-learn retts .work/f613a38bd8/script.json --tts gemini --out ./out-gemini`
   (or reuse the existing validated artifacts).
2. `audio-learn retts .work/f613a38bd8/script.json --tts vibevoice --out ./out-vibevoice`
   → render (Spark TTS) → transcribe (Spark ASR) → align (in-repo) → mp3 →
   `html_render` builds the synced player → `package` writes self-contained HTML.
3. User plays `out-gemini/*.html` and `out-vibevoice/*.html` side by side: same
   words, same slides, only the voice (and timing method) differ.

## Error handling

- TTS server unreachable / timeout → `RuntimeError` naming `VIBEVOICE_URL`; CLI
  exits non-zero, no partial artifacts.
- ASR endpoint unreachable, errors, or returns unusable segments → log a warning
  and **fall back** to `_recover_turn_timings` so an episode still renders with
  approximate sync rather than failing.
- Alignment low-confidence (ASR text diverges from script) → same fallback.
- Unknown voice name → TTS server returns 4xx; provider raises naming the voice.
- `retts` with malformed / missing `script.json` → clear validation error.

## Testing

- **`_audio.py`:** existing Gemini timing/MP3 unit tests move here unchanged and
  stay green (proves the refactor is behavior-preserving).
- **`_align.py`:** unit tests with hand-written ASR-segment fixtures — clean
  1:1 case, ASR-splits-a-turn case, ASR-merges-turns case, and a divergent case
  that triggers the low-confidence fallback signal. No models needed.
- **`vibevoice.py`:** unit test with **mocked HTTP** for both `/render` (canned
  WAV) and the ASR endpoint (canned segments). Asserts request shapes, alignment
  wiring, MP3 output, and the ASR-down → fallback path. No Spark required.
- **`retts`:** unit test with a fake TTS provider, asserting the three stages run
  and expected files appear in `--out`.
- **Live (`provider`-marked, skipped by default):** hits real `VIBEVOICE_URL` +
  `VIBEVOICE_ASR_URL`; asserts non-empty MP3 + measured per-turn timing. Manual.

## Out of scope

- OSS LLM swap (Gemma etc.) — separate sub-project.
- Web-UI integration of provider selection — `feat/web-ui` untouched; provider
  choice here is via CLI/env only.
- Voice-library management UI, multilingual support, streaming responses.

## Deliverables summary

| Deliverable | Location | Runs on |
|---|---|---|
| Shared audio helpers | `providers/tts/_audio.py` | Ubuntu |
| Alignment (ASR→turns) | `providers/tts/_align.py` | Ubuntu |
| VibeVoice provider | `providers/tts/vibevoice.py` | Ubuntu |
| Config fields + wiring | `config.py` | Ubuntu |
| `retts` subcommand | `cli.py` | Ubuntu |
| Reference TTS server | already on Spark — doc only, not vendored | Spark |
| VibeVoice-ASR (custom HTTP) | already on Spark — doc only | Spark |
| Spark setup guide | `docs/spark-vibevoice-setup.md` (update to as-built contract) | Spark |
