# F5-TTS voice server on Modal — free tier

Alternative to [docs/deploy-runpod.md](deploy-runpod.md) using the same
`server.py` and the same `Dockerfile`. Modal's Starter plan includes **$30
of free credits every month**, and the estimated usage of one voice is
~$3–9/month → effectively $0. No credit card needed to start (if signup ever
asks for a card beyond the free credits, stop and double-check what for).

## Why deployment is simpler than RunPod

- **No temporary pods or `runpodctl`**: `modal volume put` uploads files to
  the volume straight from your machine.
- **No Docker Hub push**: Modal builds the image in its cloud from the local
  `Dockerfile` (`Image.from_dockerfile`).
- **A stable HTTPS URL** out of the box — no ngrok, no tunnels.

## Steps

**0. Account**: [modal.com](https://modal.com) → sign up with GitHub or
Google.

**1. Install the CLI** (if `pip install modal` fails on your system Python,
use a private venv — it only affects the CLI, not the app):

```bash
pip install modal
modal setup   # opens the browser to authenticate
```

**2. Volume and models** (the `.safetensors` + `vocab.txt` from your
training output — never the 5 GB `model_last.pt` files):

```bash
modal volume create anima-tts
modal volume put anima-tts ~/your-voices-folder/models /models
modal volume put anima-tts ~/your-voices-folder/refs /refs
modal volume put anima-tts ~/your-voices-folder/kana_overrides.json /
```

(If the exact `put` syntax differs in your CLI version, `modal volume put
--help` prints it.)

**3. Secret** — the bearer your client will send. **A new, long one**; never
reuse a token that was ever pasted into a notebook in plain text:

```bash
modal secret create tts-token TOKEN=<new-long-random-token>
```

**4. Deploy** (the first run builds the image in their cloud, ~5-10 min):

```bash
modal deploy modal_app.py
```

When it finishes it prints the public URL (`https://…-serve.modal.run`).

**5. Animama** — in your stack's `.env`:

```
ANIMAMA_CUSTOM_TTS_URL=https://…-serve.modal.run
ANIMAMA_CUSTOM_TTS_TOKEN=<the same TOKEN from the secret>
ANIMAMA_CUSTOM_TTS_VOICES=voice1,voice2
```

**6. Test**:

```bash
curl -sS -X POST 'https://…-serve.modal.run/v1/tts' \
  -H 'Authorization: Bearer <TOKEN>' \
  -H 'Content-Type: application/json' \
  -d '{"text":"今日はいい天気ですね。","voice":"voice1","language_code":"ja"}' \
  --output test.wav && file test.wav
```

The first call after a period of inactivity takes ~30-60 s (boot + voice
into VRAM); the following ones ~1-2 s. `GET /health` (no auth) returns the
voice list.

## Fine-tuning (modal_app.py)

- `gpu="T4"` → `"L4"` to keep 5 voices hot at once (and set
  `HOT_VOICES=5` in the function env).
- `scaledown_window=300` → `120` to spend fewer credits on post-chat idle
  (at the cost of more cold starts).
- The volume mounts at `/data` via `VOLUME_DIR`; `server.py` needs no
  changes.

## Cost and limits

Starter plan: $30/month of credits included; a T4 is ≈ $0.59/h billed by the
active second (each 5-min idle window ≈ $0.05). Daily speaking fits easily.
If it ever falls short, the next step is a dedicated box at home (a tower
with a used 3060) running the same container: change the URL and done.

## Security notes

- Never commit or paste tokens into notebooks in plain text; if you used the
  Colab notebook before this server, rotate any token that lived in it.
- `modal secret list` shows which secrets exist; values are write-only.
