# F5-TTS voice server on RunPod Serverless

The serverless replacement for the old Colab + ngrok workflow: same FastAPI
app, same `custom_tts` contract, but **no Colab, no Drive and no ngrok** — the
public URL is fixed and the worker boots only when a request arrives (scale
to zero).

## Architecture (what each piece is)

```
Client ──HTTPS──▶ RunPod HTTP endpoint ──▶ worker (your Docker image + GPU)
                                              │ POST /v1/tts → audio/wav
                                              └ models on a Network Volume
```

- **Docker image** (this directory): F5-TTS at commit `e37d1844` + the vocos
  bf16 patch + `server.py` (cells 3 and 4 of the notebook). Models do NOT go
  inside (~1.3 GB per voice): they live on the volume.
- **Network Volume**: persistent disk with `models/`, `refs/`,
  `kana_overrides.json` and the HuggingFace cache. Survives cold starts.
- **Serverless endpoint (HTTP type)**: queues requests, boots workers and
  exposes your FastAPI untouched — that is why the contract does not change.
- **Autoscaling**: min 0, max 1 worker (the GPU lock already serializes) +
  ~300 s idle timeout = you pay only the seconds of speech plus ~5 min of
  idle tail.

## 0. In the RunPod wizard

At "Use a public API or deploy your own?": **Deploy your own production API
→ Custom code → Continue**. If the wizard does not let you pick everything
else right away, that is fine: the pieces can be created from the console in
this order.

## 1. Build and push the image

From this directory (`docker` installed, Docker Hub account):

```bash
docker login
docker build -t YOUR_DOCKER_USER/f5-tts-animama:v2 .
docker push YOUR_DOCKER_USER/f5-tts-animama:v2
```

## 2. Network Volume and model upload

1. Console → **Storage → Network Volumes** → create a volume (~10 GB) in the
   **same region** where the workers will run (write it down; a GPU and a
   volume in different regions cannot see each other).
2. Upload the files with `runpodctl` through a cheap temporary pod:
   - Create a **CPU pod** (the cheapest) with that volume mounted at
     `/runpod-volume`, open its web terminal and run `runpodctl receive`.
   - From your PC, in your training output folder:

     ```bash
     runpodctl send models   # prints a code; on the pod: runpodctl receive <code>
     runpodctl send refs
     runpodctl send kana_overrides.json   # if present
     ```

3. Final layout expected on `/runpod-volume`:

   ```
   models/<voice>/f5_<voice>_*.safetensors   ← extracted EMA weights, NOT the 5 GB model_last.pt
   models/<voice>/vocab.txt
   refs/refs.json + <voice>.wav
   kana_overrides.json                       (optional)
   ```

4. Delete the temporary pod (the volume and its data stay).

## 3. Template

Console → **Serverless → Templates → New Template**:

- **Image**: `YOUR_DOCKER_USER/f5-tts-animama:v2`
- **Container port**: `8000` (HTTP)
- **Volume mount path**: `/runpod-volume`
- **Environment variables**:
  - `TOKEN=<a-new-long-random-one>` — ⚠️ **never reuse tokens that were
    pasted in plain text somewhere: generate a new one.** The same value
    goes into your client's configuration.
  - `HOT_VOICES=4` (a 16 GB GPU fits 4-5 voices of ~1.3 GB)
  - `MAX_CHARS=2000`, `F5_BASE_MODEL=F5TTS_Base`, `PORT=8000`

## 4. Serverless endpoint

Console → **Serverless → Endpoints → New Endpoint**:

- **Template**: the one from step 3
- **Endpoint type**: **HTTP** (not Queue — the client speaks direct HTTP
  expecting `audio/wav`; Queue would return `/runsync` JSON and break the
  contract)
- **GPU**: the cheapest with ≥16 GB (e.g. **RTX A4000 16 GB**); with 24 GB
  you can set `HOT_VOICES=5`
- **Workers**: min `0`, max `1`
- **Idle timeout / termination delay**: `300` s (~5 min of paid idle after
  the last sentence; the biggest lever on your bill — 60 s to tighten it)
- **Region**: the volume's region (step 2)

Activate the endpoint and copy its **public HTTP URL** from the console. Two
console details worth knowing:

- If the console offers a RunPod **gateway auth** toggle and you enable it,
  it can clash with the `Authorization: Bearer <TOKEN>` header the client
  sends. If you get unexpected 401s, check there first.
- If your console **only** offers Queue-type endpoints, an adapter
  (`/runsync` handler + base64) is needed — or move to Modal, which exposes
  FastAPI natively with $30/month of free credits.

## 5. Animama

In your stack's `.env`:

```
ANIMAMA_CUSTOM_TTS_URL=<endpoint-public-url>
ANIMAMA_CUSTOM_TTS_TOKEN=<the same TOKEN from the template>
ANIMAMA_CUSTOM_TTS_VOICES=voice1,voice2
```

`ANIMAMA_CUSTOM_TTS_URL` is stable forever: **there is nothing to re-run
when "the session dies"** — that was Colab, and it is over.

## 6. Test

```bash
curl -sS -X POST '<URL>/v1/tts' \
  -H 'Authorization: Bearer <TOKEN>' \
  -H 'Content-Type: application/json' \
  -d '{"text":"今日はいい天気ですね。","voice":"voice1","language_code":"ja"}' \
  --output test.wav && file test.wav
```

`file` should say `WAV audio, mono, 24000 Hz, 16 bits`. The first call after
a period of inactivity takes ~30-60 s (worker boot + voice into VRAM); the
following ones ~1-2 s. `<URL>/health` without auth returns the voice list.

## Expected cost

With a 16 GB community GPU (~$0.3/h, billed by the active second) and
bursty speech usage: **~$1-3/month** (each 5-min idle tail after a chat is
~$0.03). If usage ever grows, the same container runs on a dedicated pod or
at home on your own GPU — migrating means changing one URL.

## Security notes

Never commit tokens or paste them into notebooks in plain text; rotate any
token that was ever pasted somewhere in plain text.
