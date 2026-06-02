# DGX Spark — VibeVoice TTS setup

Setup guide for running **VibeVoice-Large** (open-source multi-speaker TTS) on an
**NVIDIA DGX Spark**, to serve as the OSS TTS backend for `hubed-audio-learn`.

> **Scope:** this gets **two models** running and smoke-tested on the Spark:
> **VibeVoice-Large** (TTS — generates the audio) and **VibeVoice-ASR**
> (transcription — measures per-turn timestamps for slide-sync). The
> `POST /render` HTTP server and the ASR endpoint that `hubed-audio-learn` calls
> over the LAN are wired up in the VibeVoice provider build plan. Do this first.
>
> Both models coexist on the one Spark. They run **sequentially** per episode
> (TTS then ASR), so it is a memory-coexistence question, not compute contention
> — but if you also run an OSS LLM (Gemma via vLLM) here later, cap vLLM's
> `--gpu-memory-utilization` (~0.5) so the TTS process has room.

---

## 0. Important facts before you start

- **The "9B" VibeVoice model is *speech-to-text* (VibeVoice-ASR), not TTS.** For
  generating podcast audio you want **VibeVoice-Large (~7B)**, the text-to-speech
  model. Do not download the 9B ASR model for this.
- **Microsoft pulled the official repo/weights.** Use the community mirror and the
  community-hosted weights (links below). Pin/clone them locally so they can't
  vanish out from under you.
- **The Spark is unusual hardware:** GB10 Grace-Blackwell, GPU compute capability
  **sm_121**, **aarch64** CPU, **CUDA 13.0**. Most pip wheels target x86 + CUDA
  12.x and will *not* work. PyTorch must come from the cu130 index, and
  **flash-attention should be skipped** — use PyTorch SDPA instead.

---

## 1. Verify the base system

```bash
nvidia-smi                 # confirm GPU visible, CUDA 13.x driver
uname -m                   # expect: aarch64
python3 --version          # DGX OS ships Python 3.12
```

## 2. Create a virtualenv

```bash
python3 -m venv ~/vibevoice-venv
source ~/vibevoice-venv/bin/activate
pip install --upgrade pip setuptools wheel
```

## 3. Install PyTorch — MUST use the cu130 aarch64 wheel

```bash
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu130

# Sanity check — must print True and the GB10 device name:
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

If `torch.cuda.is_available()` is `False`, stop and fix this first — nothing
downstream works without it.

## 4. Clone the community VibeVoice repo (official is gone)

```bash
git clone https://github.com/vibevoice-community/VibeVoice ~/VibeVoice
cd ~/VibeVoice
pip install -e .
```

## 5. Do NOT install flash-attention

FlashAttention 3 does not support sm_121, and the build fails on aarch64. Run
VibeVoice with PyTorch's native **SDPA** attention instead. When you load the
model or invoke a demo script, pass the attention implementation explicitly, e.g.
`--attn_implementation sdpa` (or `attn_implementation="sdpa"` in code) so it does
not try to import `flash_attn`.

(If a script *hard*-requires FlashAttention 2, prebuilt aarch64 wheels exist —
but try SDPA first; it is fine on Blackwell.)

## 6. Download the Large (7B) TTS weights

```bash
pip install -U "huggingface_hub[cli]"
huggingface-cli download aoi-ot/VibeVoice-Large --local-dir ~/models/VibeVoice-Large
```

~18–19 GB. The Spark's 128 GB unified memory holds it comfortably. For a faster
first smoke test you can grab the smaller `microsoft/VibeVoice-1.5B` instead.

## 7. Prepare the two host voice reference clips

VibeVoice clones voices from a short reference clip — there are no named presets.
`hubed-audio-learn` will reference these **by name**, so place two clips where the
server can find them:

```bash
mkdir -p ~/voices
# Copy in two short (~10–30s), clean, single-speaker WAV clips:
#   ~/voices/alex.wav   # host A
#   ~/voices/sam.wav    # host B
```

Use clear, mono, low-noise recordings. These names (`alex`, `sam`) are what the
app's `HOST_A_VOICE` / `HOST_B_VOICE` config will point at.

## 8. Smoke test (standalone, before wiring the server)

Use the repo's demo/inference script against a short two-speaker transcript,
forcing SDPA:

```bash
cd ~/VibeVoice
python demo/inference_from_file.py \
  --model_path ~/models/VibeVoice-Large \
  --attn_implementation sdpa \
  --txt_path demo/example/short_dialogue.txt   # or your own 2-speaker sample
```

**Success =** an output `.wav` with two distinct, natural-sounding voices.
(Exact script name/flags may differ slightly in the community fork — check its
README; the key is `--model_path` + `--attn_implementation sdpa`.)

## 9. VibeVoice-ASR — for measured slide-sync timing

The app recovers exact per-turn slide-sync by running **VibeVoice-ASR** (the 9B
transcription model) over the generated audio and aligning the timestamped
segments back to the script. VibeVoice-ASR serves cleanly via **vLLM** with an
OpenAI-compatible API.

```bash
# Download the ASR weights (~18 GB):
huggingface-cli download microsoft/VibeVoice-ASR --local-dir ~/models/VibeVoice-ASR

# Install vLLM (use the aarch64 / CUDA 13 build appropriate for the Spark — see
# the DGX Spark setup reference; a plain `pip install vllm` x86 wheel will NOT work):
#   (consult ~/dgx-spark-setup notes for the current working vLLM install on GB10)

# Serve it (OpenAI-compatible). Cap GPU memory if other models share the Spark:
vllm serve ~/models/VibeVoice-ASR \
  --gpu-memory-utilization 0.5 \
  --port 8201
```

The app reaches this at `VIBEVOICE_ASR_URL` (default `http://localhost:8201/v1`).
Confirm it answers:

```bash
curl -s http://localhost:8201/v1/models | head
```

> **Note:** the exact transcription request/response shape is pinned during the
> provider build against this running endpoint. The key prerequisites here are:
> the ASR weights are downloaded and vLLM serves them on a known port.

---

## Checklist

- [ ] `nvidia-smi` shows CUDA 13.x; `uname -m` is `aarch64`
- [ ] PyTorch from cu130 index; `torch.cuda.is_available()` is `True`
- [ ] VibeVoice community repo cloned and `pip install -e .` succeeded
- [ ] flash-attn **not** installed; using SDPA
- [ ] `aoi-ot/VibeVoice-Large` (TTS) weights downloaded
- [ ] two reference clips in `~/voices/` (`alex.wav`, `sam.wav`)
- [ ] standalone TTS smoke test produced a two-voice `.wav`
- [ ] `microsoft/VibeVoice-ASR` (timing) weights downloaded
- [ ] vLLM serves VibeVoice-ASR; `/v1/models` responds

Once all boxes are checked, the Spark is ready for the `POST /render` server
wrapper + ASR wiring (next deliverable).

---

## References

- VibeVoice community mirror: https://github.com/vibevoice-community/VibeVoice
- VibeVoice archive (7B & 1.5B backup): https://github.com/shijincai/VibeVoice
- VibeVoice-Large (TTS) weights: https://huggingface.co/aoi-ot/VibeVoice-Large
- VibeVoice-ASR (9B, timing) weights: https://huggingface.co/microsoft/VibeVoice-ASR
- DGX Spark ML setup (GB10 / CUDA 13 / aarch64): https://github.com/natolambert/dgx-spark-setup
- flash-attention sm_121 / GB10 status: https://github.com/Dao-AILab/flash-attention/issues/1969
