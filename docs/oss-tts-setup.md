# OSS TTS setup — VibeVoice on the DGX Spark

Setup guide for running the fully-open audio path (`hubed-audio-learn`) on the user's
**NVIDIA DGX Spark** (GB10 Grace Blackwell, aarch64, CUDA 13, 128 GB unified memory).

Goal: run the **large** models for best quality —
**VibeVoice-7B / "Large"** for podcast generation and **VibeVoice-ASR (9B)** for slide-sync timing —
alongside the **Gemma 4 31B** LLM already served by vLLM on the same box.

> Status: planning/setup doc written before the OSS TTS provider exists in code. Exact
> entrypoints and Python API come from the community-fork README — verify against the
> version you install. Nothing here has been run on the Spark yet.

---

## 1. Topology — what runs where

The three models do **not** all share one runtime. The pipeline stages are **sequential**
(LLM writes the script → TTS renders audio → ASR recovers per-segment timing), so this is a
**memory-coexistence** question, not GPU-compute contention.

| Component | Role | Runtime | Endpoint |
|---|---|---|---|
| **Gemma 4 31B** | LLM (research/outline/script) | **vLLM** (already running) | OpenAI-compatible `/v1` |
| **VibeVoice-7B / Large** | TTS generation | **Own process** (community-fork runtime: transformers/torch + diffusion head) | invoked by `providers/tts/vibevoice.py` |
| **VibeVoice-ASR (9B)** | Timing extractor (diarization + timestamps) | **vLLM** (official support) or own process | OpenAI-compatible `/v1` |

**Why VibeVoice-TTS is a sidecar, not on vLLM:** VibeVoice-TTS is not a vLLM-served
architecture, and `vLLM-Omni`'s TTS support covers Qwen3-TTS / Fish Speech / Voxtral /
CosyVoice3 — *not* VibeVoice. So generation runs as its own process. VibeVoice-**ASR**, by
contrast, *is* officially vLLM-servable (see `docs/vibevoice-vllm-asr.md` in the fork).

```
            ┌──────────────── DGX Spark (128 GB unified) ────────────────┐
            │                                                            │
 script ───▶│  vLLM server ──[Gemma 4 31B]    (LLM_PROVIDER=openai_*)    │
            │       │                                                    │
            │       ▼                                                    │
            │  episode.mp3 ◀── VibeVoice-7B  (sidecar process)           │
            │       │                                                    │
            │       ▼                                                    │
            │  timing.json ◀── VibeVoice-ASR (vLLM or sidecar)           │
            └────────────────────────────────────────────────────────────┘
```

---

## 2. Memory budget (running the big models)

128 GB unified is comfortable for the large tier. Approximate footprints:

| Model | Approx. memory |
|---|---|
| Gemma 4 31B — BF16 | ~62 GB |
| Gemma 4 31B — **FP8** (recommended) | ~31 GB |
| VibeVoice-7B / Large (BF16) | ~20 GB |
| VibeVoice-ASR 9B | ~18 GB |

Peak concurrent residency is never all three at full:

- During **TTS**:  Gemma (vLLM, persistent) + VibeVoice-7B ≈ **31 + 20 = ~51 GB** (FP8 Gemma).
- During **timing**: Gemma + ASR-9B ≈ **31 + 18 = ~49 GB**.

Both well under 128 GB — you can run the 7B and 9B comfortably.

> **The one real gotcha:** vLLM's `--gpu-memory-utilization` defaults to ~0.9, so it
> preallocates almost the whole unified pool for weights + KV cache and **starves the
> VibeVoice sidecar**. You must cap it (see §4).

---

## 3. Install — weights + code

Microsoft pulled the original repo and the official 7B weights, so use the community
mirrors. **You need two pieces: the inference code AND the weights.**

### 3a. Inference code (community fork)

```bash
git clone https://github.com/vibevoice-community/VibeVoice.git
cd VibeVoice
pip install -e .
```

(Straight archive of the deleted official repo, if you prefer it untouched:
`https://github.com/shijincai/VibeVoice`.)

### 3b. Weights — VibeVoice-7B / Large (MIT-licensed mirror)

```bash
# ~18.7 GB. "VibeVoice-7B" and "VibeVoice-Large" are the same large model lineage.
huggingface-cli download aoi-ot/VibeVoice-7B --local-dir ./models/vibevoice-7b
```

Mirror fallbacks if `aoi-ot` is unavailable:
- `huggingface.co/aoi-ot/VibeVoice-Large` (same lineage)
- `huggingface.co/vibevoice/VibeVoice-7B`
- `huggingface.co/bezzam/VibeVoice-7B`
- Collection bundling 1.5B + 7B + code: `huggingface.co/collections/aoi-ot/vibevoice-mirror`

### 3c. Weights — VibeVoice-ASR 9B (for timing)

```bash
huggingface-cli download <vibevoice-asr-repo> --local-dir ./models/vibevoice-asr
```

> Confirm the exact ASR repo id from the fork's `docs/vibevoice-vllm-asr.md`; the ASR model
> shipped Jan 2026 and its canonical HF id should be taken from there.

### 3d. aarch64 note

Audio ML wheels on aarch64/GB10 can be fragile (torch / torchaudio CUDA kernels, missing
ARM64 wheels; `transformers` may need GB10 patches). If the Python/transformers path fights
you, the **`vibevoice.cpp` GGUF** build is the escape hatch — a llama.cpp-style C++ runtime
that sidesteps the wheel problems and shrinks the footprint:
`huggingface.co/mudler/vibevoice.cpp-models`.

---

## 4. Make Gemma (vLLM) coexist — cap its memory

Restart your existing vLLM server with a **memory cap** so the VibeVoice sidecar has room.
FP8 quantization roughly halves Gemma's footprint and is recommended.

```bash
vllm serve <your-gemma4-31b-model> \
  --quantization fp8 \
  --gpu-memory-utilization 0.5 \
  --max-model-len 16384 \
  --port 8000
# Leaves ~40+ GB of the 128 GB pool free for VibeVoice.
```

This is the endpoint the tool's OSS LLM path points at:

```bash
# .env  (Round 2: all-OSS)
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://localhost:8000/v1
LLM_MODEL=<your-gemma4-31b-model>
```

> If memory still gets tight: drop to VibeVoice-1.5B (~4 GB), use the `vibevoice.cpp` GGUF,
> or stop/restart vLLM around the TTS stage.

---

## 5. Smoke-test VibeVoice in isolation FIRST

Before wiring VibeVoice into the pipeline, confirm the box can generate one two-speaker clip.
Debug the model here, not the pipeline. (Exact API per the fork README — this is the shape.)

```python
# scratch_vibevoice.py — standalone two-speaker sanity check
from vibevoice import VibeVoiceModel   # name per community-fork README

model = VibeVoiceModel.from_pretrained("./models/vibevoice-7b", device="cuda")

script = (
    "Speaker 1: Welcome back to the show. Today we're talking about Kalman filters.\n"
    "Speaker 2: Right — the trick is they fuse a noisy measurement with a prediction.\n"
)
audio = model.generate(script)          # returns waveform / writes wav
model.save_wav(audio, "scratch_out.wav")
print("ok — wrote scratch_out.wav")
```

```bash
python scratch_vibevoice.py && (ffprobe -hide_banner scratch_out.wav 2>&1 | head)
```

Pass criteria: a wav comes out, plays, and the two speakers sound distinct. Only then build
the provider.

---

## 6. Timing for slide-sync — use VibeVoice-ASR, not silence-splitting

The whole differentiator of this tool is audio↔slide sync. Gemini handed us exact per-turn
offsets; an OSS TTS emits one continuous stream. Rather than the fragile silence-split
heuristic (review finding #6), run the generated audio back through **VibeVoice-ASR**, which
returns **diarization + timestamps in one pass**, then align segments to script turns:

```
episode.mp3 ──VibeVoice-ASR──▶ [{speaker, start, end, text}, ...]
                                        │ align to script turns (speaker + text match)
                                        ▼
                                   timing.json  →  HTML slide cues
```

This turns "guessed boundaries" into "measured timestamps" and works for **any** OSS TTS, not
just VibeVoice. Cost: one extra inference pass + the ASR model resident during that pass
(memory already budgeted in §2).

Serve ASR via vLLM (per the fork's `vibevoice-vllm-asr.md`) for an OpenAI-compatible endpoint,
or invoke it as a sidecar — it runs *after* TTS, so memory is free by then either way.

---

## 7. The two comparison rounds (config)

| Round | LLM | TTS | `.env` |
|---|---|---|---|
| Baseline (validated) | Claude | Gemini | `LLM_PROVIDER=claude` `TTS_PROVIDER=gemini` |
| **Round 1** | Claude | VibeVoice-7B | `LLM_PROVIDER=claude` `TTS_PROVIDER=vibevoice` |
| **Round 2** | Gemma 4 31B (vLLM) | VibeVoice-7B | `LLM_PROVIDER=openai_compatible` `TTS_PROVIDER=vibevoice` |

Each round re-runs the same topic (`"Kalman filters" --length medium`) so the three audio
outputs can be A/B/C'd directly. `TTS_PROVIDER=vibevoice` requires the new
`providers/tts/vibevoice.py` (to build).

---

## 8. Build checklist (next)

- [ ] `providers/tts/vibevoice.py` implementing `TTSProvider.render(script) -> (mp3_bytes, TimingJson)`
      — sidecar process call to the fork runtime; MP3 via pydub/ffmpeg (already a dep).
- [ ] Shared `timing_from_asr()` helper — run VibeVoice-ASR, align segments → `TimingJson`.
      Reusable by any OSS TTS provider.
- [ ] `openai_compatible` LLM path (research/outline/script) pointed at the vLLM endpoint (Round 2).
- [ ] Wire `TTS_PROVIDER=vibevoice` into the `tts.py` dispatcher + `doctor` checks
      (CUDA present, model dir exists, ASR reachable).
- [ ] Run Round 1, then Round 2; compare against the Gemini baseline.

---

### Source links

- VibeVoice project page — https://microsoft.github.io/VibeVoice/
- Community fork (code) — https://github.com/vibevoice-community/VibeVoice
- Deleted-repo archive — https://github.com/shijincai/VibeVoice
- 7B / Large weights (MIT mirror) — https://huggingface.co/aoi-ot/VibeVoice-7B · https://huggingface.co/aoi-ot/VibeVoice-Large
- Mirror collection — https://huggingface.co/collections/aoi-ot/vibevoice-mirror
- GGUF for aarch64 (`vibevoice.cpp`) — https://huggingface.co/mudler/vibevoice.cpp-models
- VibeVoice-ASR on vLLM — https://github.com/microsoft/VibeVoice/blob/main/docs/vibevoice-vllm-asr.md
