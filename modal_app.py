"""Modal deployment of the F5-TTS voice server for Animama (`custom_tts`).

The SAME app from server.py with the SAME Dockerfile as the RunPod path —
one single source of truth. Modal provides what Colab/RunPod did not for
free: GPU containers that start when a request arrives and shut down after a
while (scale to zero), a persistent volume and a stable public HTTPS URL.

Usage (from this directory):
    pip install modal
    modal setup                                        # browser auth
    modal volume create anima-tts
    modal volume put anima-tts <path>/models /models   # + refs and overrides
    modal secret create tts-token TOKEN=<a-new-long-one>
    modal deploy modal_app.py                          # prints the public URL

In your Animama .env:
    ANIMAMA_CUSTOM_TTS_URL=<the URL printed by modal deploy>
    ANIMAMA_CUSTOM_TTS_TOKEN=<the TOKEN from the secret>
    ANIMAMA_CUSTOM_TTS_VOICES=voice1,voice2
"""

from pathlib import Path

import modal

# Persistent disk: models/, refs/, kana_overrides.json and the HF cache
# survive cold starts (the RunPod equivalent is a Network Volume).
vol = modal.Volume.from_name("anima-tts", create_if_missing=True)

# Same image as RunPod's: the torch/torchaudio/torchcodec pins and the
# pre-warmed pyopenjtalk dictionary live in the Dockerfile.
image = modal.Image.from_dockerfile(Path(__file__).parent / "Dockerfile")

app = modal.App("anima-tts")


@app.function(
    image=image,
    gpu="T4",  # 16 GB — the same GPU class as free Colab ("2 hot voices fit easily").
    # For 5 hot voices: gpu="L4" (24 GB).
    volumes={"/data": vol},
    secrets=[modal.Secret.from_name("tts-token")],  # provides TOKEN to the container
    env={"VOLUME_DIR": "/data", "PORT": "8000"},
    max_containers=1,  # server.py's GPU lock already serializes requests
    scaledown_window=300,  # ~5 min of paid idle after the last sentence (cost/latency)
)
@modal.web_server(8000, startup_timeout=300)
def serve():
    # The body runs when the container starts: it launches server.py (which
    # brings up uvicorn on $PORT) and returns — Modal routes HTTPS there.
    import subprocess

    subprocess.Popen(["python", "server.py"])
