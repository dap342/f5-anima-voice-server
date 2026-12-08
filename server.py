"""F5-TTS voice server for Animama (`custom_tts`) — serverless edition.

Adapted from the original Colab notebook (cells 3 and 4): the same FastAPI app
and the same contract the Animama `custom_tts` provider expects
(see README.md → "HTTP contract"):

- `POST /v1/tts` — `Authorization: Bearer <TOKEN>`; body `{"text", "voice",
  "language_code"}` → `200 audio/wav` (mono, 16-bit, 24 kHz). Errors: 401,
  404, 422, 503.
- `GET /health` — `{"ok": true, "voices": [...]}`.

Differences from the notebook:
- No Google Drive and no ngrok: models live on a persistent platform volume
  and the public URL is provided by the platform (serverless HTTP endpoint).
- All configuration comes from environment variables:

    TOKEN           bearer Animama will send (required)
    MODELS_DIR      <voice>/vocab.txt + f5_<voice>_*.safetensors
                    (default <VOLUME_DIR>/models)
    REFS_DIR        <voice>.wav + refs.json (default <VOLUME_DIR>/refs)
    KANA_OVERRIDES  optional kana_overrides.json (default <VOLUME_DIR>/...)
    HOT_VOICES      voices kept in VRAM simultaneously (default 2)
    MAX_CHARS       contract limit (default 2000)
    F5_BASE_MODEL   architecture of the finetunes (default F5TTS_Base, v0)
    PORT            server port (default 8000 = the template's port)
"""

import io
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path

# ── Environment configuration ────────────────────────────────────────────────
VOLUME = Path(os.environ.get("VOLUME_DIR", "/runpod-volume"))
MODELS = Path(os.environ.get("MODELS_DIR", VOLUME / "models"))
REFS = Path(os.environ.get("REFS_DIR", VOLUME / "refs"))
OV_PATH = Path(os.environ.get("KANA_OVERRIDES", VOLUME / "kana_overrides.json"))
PORT = int(os.environ.get("PORT", "8000"))

TOKEN = os.environ.get("TOKEN", "")
if not TOKEN:
    raise RuntimeError("Set TOKEN in the template (the bearer Animama will send).")
HOT_VOICES = int(os.environ.get("HOT_VOICES", "2"))
MAX_CHARS = int(os.environ.get("MAX_CHARS", "2000"))
BASE_MODEL = os.environ.get("F5_BASE_MODEL", "F5TTS_Base")

# Keep the HuggingFace cache (vocoder vocos, configs) on the volume: otherwise
# every cold start would download it again to /root/.cache.
os.environ.setdefault("HF_HOME", str(VOLUME / "hf-cache"))

# ── On-demand voice loading (VRAM LRU) + GPU lock ────────────────────────────
# Each voice is an F5TTS (~1.3 GB of the EMA safetensors). Only HOT_VOICES
# stay live at once; the least recently used one is evicted. A lock serializes
# the GPU: one sentence at a time (Animama keeps 2 requests in flight; the
# second waits here).
import torch
from f5_tts.api import F5TTS


def _safetensors_for(voice: str) -> tuple[Path, Path]:
    """Local (ckpt, vocab) for a voice, extracting the EMA when needed."""
    folder = MODELS / voice
    found = sorted(folder.glob("*.safetensors"))
    vocab = folder / "vocab.txt"
    if not vocab.is_file():  # compat: training layout
        vocab = VOLUME / "vocab.txt"
    assert vocab.is_file(), f"missing vocab for {voice} ({vocab})"
    if found:
        return found[0], vocab
    # Only the training checkpoint exists → extract the EMA (one time only)
    ckpt_pt = folder / "model_last.pt"
    assert ckpt_pt.is_file(), f"{voice}: no .safetensors nor model_last.pt in {folder}"
    print(f"→ {voice}: extracting EMA from {ckpt_pt.name} (~5 GB, one time only)...")
    state = torch.load(ckpt_pt, map_location="cpu", weights_only=False)
    weights = state.get("ema_model_state_dict") or state["model_state_dict"]
    from safetensors.torch import save_file

    dest = folder / f"f5_{voice}_model_last.safetensors"
    save_file(weights, str(dest))
    print(f"  saved to the volume: {dest.name} ({dest.stat().st_size / 1024**3:.2f} GB)")
    return dest, vocab


_models = OrderedDict()  # voice -> loaded F5TTS
_lock = threading.Lock()  # one inference at a time (there is a single GPU)


def _model(voice: str) -> F5TTS:
    with _lock:
        if voice in _models:
            _models.move_to_end(voice)
            return _models[voice]
        ck, vocab = _safetensors_for(voice)
        print(f"→ loading {voice} into VRAM (~20 s the first time)...")
        f5tts = F5TTS(model=BASE_MODEL, ckpt_file=str(ck), vocab_file=str(vocab))
        _models[voice] = f5tts
        while len(_models) > HOT_VOICES:
            evicted, _ = _models.popitem(last=False)
            print(f"  ✓ {evicted} evicted from VRAM ({len(_models)} hot)")
        return f5tts


# Reading overrides (proper names): optional, loaded from the volume
import pyopenjtalk


def _kana2hira(s):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def to_hiragana(text, overrides=None):
    for surface, reading in (overrides or {}).items():
        text = text.replace(surface, reading)
    return _kana2hira(pyopenjtalk.g2p(text, kana=True))


OVERRIDES = json.loads(OV_PATH.read_text(encoding="utf-8")) if OV_PATH.is_file() else {}

# Discover the voices available on the volume
assert MODELS.is_dir(), f"cannot find {MODELS} — upload your models to the volume"
assert (REFS / "refs.json").is_file(), f"cannot find {REFS / 'refs.json'} — upload refs.json"
REFS_TEXT = json.loads((REFS / "refs.json").read_text(encoding="utf-8"))
VOICES = sorted(
    p.name
    for p in MODELS.iterdir()
    if p.is_dir() and any(p.glob("*.safetensors")) or p.is_dir() and (p / "model_last.pt").is_file()
)

# ── The app: /v1/tts and /health ─────────────────────────────────────────────
# Synthesizes the requested Animama text in the chosen voice: text → hiragana
# (the same converter as training) → infer with the reference sample and its
# exact transcript → in-memory mono 16-bit 24 kHz WAV. A failure answers 503;
# Animama shows it as a notice and the chat reply stays intact.
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request, Response

app = FastAPI()


def _bearer(request: Request):
    if request.headers.get("Authorization") != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401)


@app.get("/health")
def health():
    return {"ok": True, "voices": VOICES}


@app.post("/v1/tts")
def tts(request: Request, body: dict):
    _bearer(request)
    voice = body.get("voice")
    if voice not in VOICES:
        raise HTTPException(status_code=404)
    text = str(body.get("text") or "").strip()
    if not text or len(text) > MAX_CHARS:
        raise HTTPException(status_code=422)
    ref = REFS_TEXT.get(voice)
    if not ref:
        raise HTTPException(status_code=404)
    try:
        f5tts = _model(voice)  # LRU + lock: waits its turn
        gen = to_hiragana(text, OVERRIDES)
        wav, sr, _ = f5tts.infer(
            ref_file=str(REFS / (ref["wav"].split("/")[-1])),
            ref_text=ref["texto"],
            gen_text=gen,
        )
    except HTTPException:
        raise
    except Exception as exc:
        print("✗ synthesis failed for", voice, repr(exc))
        raise HTTPException(status_code=503)
    buf = io.BytesIO()
    sf.write(buf, wav, sr, subtype="PCM_16", format="WAV")
    return Response(content=buf.getvalue(), media_type="audio/wav")


if __name__ == "__main__":
    import uvicorn

    print("App ready. Voices:", VOICES, "| overrides:", len(OVERRIDES))
    # 0.0.0.0: the platform routes the endpoint's public traffic to the
    # template's port (configure that same port in the template).
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")
