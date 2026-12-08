# f5-anima-voice-server

Self-hostable HTTP server that turns text into **your finetuned character or
Anima voice** (your own F5-TTS models), with a minimal API and serverless GPU
deployment: you only pay for the seconds of inference. It was born as the
voice server for my desktop companion (Animama), but it serves any client
that speaks the same contract.

> **Status:** personal code published **as is**. Written and reviewed ~80%
> with AI — read [Status and warranty](#status-and-warranty) first.

## HTTP contract

| Route | Auth | Body | Response |
| --- | --- | --- | --- |
| `POST /v1/tts` | `Authorization: Bearer <TOKEN>` | `{"text", "voice", "language_code"}` | `200 audio/wav` — mono, 16-bit, 24 kHz |
| `GET /health` | — | — | `{"ok": true, "voices": [...]}` |

Errors: `401` (bad token), `404` (unknown voice), `422` (empty text or over
2000 characters), `503` (synthesis failure).

## Features

- **VRAM voice LRU** — only `HOT_VOICES` models stay loaded; the least
  recently used one is evicted automatically.
- **GPU lock** — serializes inference: concurrent requests wait their turn
  instead of breaking.
- **Japanese ready to speak** — text → hiragana via `pyopenjtalk`, plus
  reading overrides for proper names.
- **Models out of the image** — they live on a persistent volume; the image
  stays light and cold starts fast.
- **vocos bf16→fp32 patch** applied at build time (bf16 complexes break on
  CUDA).
- **Automatic EMA extraction** — if a voice only has its ~5 GB training
  `model_last.pt`, the EMA weights are extracted to `.safetensors` on first
  use and saved back to the volume.

## Deployment

| Guide | Platform | Notes |
| --- | --- | --- |
| [docs/deploy-modal.md](docs/deploy-modal.md) | **Modal (recommended)** | $30/month of free credits; scale-to-zero |
| [docs/deploy-runpod.md](docs/deploy-runpod.md) | RunPod serverless HTTP | ~$1–4/month on community GPUs |
| [notebook/f5_tts_server_colab.ipynb](notebook/f5_tts_server_colab.ipynb) | Google Colab + ngrok | free, but ~12 h sessions |

The same `server.py` + `Dockerfile` run on all three; only the launcher
changes. Quick start with Modal:

```bash
pip install modal
modal setup
modal volume create anima-tts
modal volume put anima-tts ~/your-voices-folder/models /models
modal volume put anima-tts ~/your-voices-folder/refs /refs
modal secret create tts-token TOKEN=$(openssl rand -hex 32)
modal deploy modal_app.py
```

## Observed performance (Modal, T4 GPU)

- Cold start after idle: ~30–60 s · warm response: ~1–2 s per sentence ·
  paid idle after the last sentence (`scaledown_window`): 300 s.

## Environment variables

See [`env.example`](env.example). The essential one is `TOKEN` (the server
bearer; the same value goes into the Modal secret or RunPod template, and
into your client). Notable: `HOT_VOICES` (default 2; each voice ≈ 1.3 GB of
VRAM) and `VOLUME_DIR` (root of the volume holding your models).

## Volume layout

```
models/<voice>/f5_<voice>_*.safetensors   EMA weights (model_last.pt also accepted)
models/<voice>/vocab.txt                  or one shared vocab at the volume root
refs/refs.json + <voice>.wav              reference sample and its exact transcript
kana_overrides.json                       optional: proper-name readings
```

`refs.json` maps each voice to its reference: `{"<voice>": {"wav": "<file>",
"texto": "<exact transcript>"}}`.

**Privacy:** this repository publishes only the server software. Your
finetuned models, refs and overrides are your own work and are not included.

## Status and warranty

This project is personal code **published as is (AS IS)**:

- It was **written and reviewed ~80% with AI**; the remaining review is mine:
  I use it daily and it works in my setup. It has not gone through
  professional human review or independent CI.
- **No warranty whatsoever.** The [LICENSE](LICENSE) (GPL-3.0, sections 15
  and 16) expressly disclaims all warranties and — to the extent permitted
  by applicable law — all author liability for damages arising from use,
  modification or redistribution of the program.
- **Anyone who clones, runs or adapts this code assumes the verification and
  the consequences of using it in their own environment.** If it is going
  anywhere important (data, production, someone else's infrastructure):
  review and test it first.
- This is not legal advice: GPL-3.0 is the FSF's standard mechanism for
  distributing software without warranties.

## Licenses

| Component | License |
| --- | --- |
| This project | **GPL-3.0** — [LICENSE](LICENSE) |
| [F5-TTS](https://github.com/SWivid/F5-TTS) | MIT |
| [vocos](https://github.com/charactr-platform/vocos) | MIT |
| [pyopenjtalk](https://github.com/r9y9/pyopenjtalk) | MIT |
| PyTorch | BSD |
| FastAPI · uvicorn · soundfile · modal | MIT · BSD · BSD · Apache-2.0 |

All permissive → compatible with GPL-3.0.
