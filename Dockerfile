# Docker image of the F5-TTS voice server for serverless HTTP platforms
# (RunPod endpoints, Modal).
#
# Pinned, reproducible stack: torch/torchaudio come with the 2.8.0 base
# (+cu126, friendly to somewhat older NVIDIA drivers) and torchcodec==0.7.0
# is the official pairing for torch 2.8. Without the constraints file pip
# upgrades torch to the latest release and pulls in a whole second CUDA
# stack (the first attempt weighed 7 GB compressed).
#
# Models do NOT go into the image (~1.3 GB per voice): they live on a
# persistent volume mounted at /runpod-volume (RunPod) or /data (Modal), so
# the image stays light and cold starts fast.
FROM pytorch/pytorch:2.8.0-cuda12.6-cudnn9-runtime

# pyopenjtalk compiles open_jtalk from source: it needs cmake and a compiler.
# ffmpeg provides the libav libraries torchcodec loads at runtime (the base
# image does not include them).
RUN apt-get update && apt-get install -y --no-install-recommends \
        cmake build-essential git ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# F5-TTS at the commit verified with the finetunes (the same one as the
# training notebook), installed under the constraints file's restrictions
# (see constraints.txt).
COPY constraints.txt /tmp/constraints.txt
RUN git clone -q https://github.com/SWivid/F5-TTS.git /opt/F5-TTS \
 && git -C /opt/F5-TTS checkout -q e37d1844d5f9d0aa3e8f83bdea4ca84728afe3ac \
 && pip install --no-cache-dir -c /tmp/constraints.txt \
        /opt/F5-TTS pyopenjtalk fastapi "uvicorn[standard]" soundfile \
 && rm /tmp/constraints.txt

# Pre-warm the open_jtalk dictionary (~23 MB): pyopenjtalk stores it inside
# its own package, so it gets baked into the image; if it were missing it
# would be downloaded from GitHub on first use — that is, on every cold start.
RUN python -c "import pyopenjtalk; pyopenjtalk.g2p('テスト', kana=True)" > /dev/null

# vocos does not support bf16 complexes on CUDA → cast complexes to fp32 (the
# same patch as the training notebook and the Colab server), applied at build.
RUN python -c "import pathlib, vocos.heads as h; p = pathlib.Path(h.__file__); s = p.read_text(); old = 'S = mag * (x + 1j * y)'; new = 'S = mag.float() * (x.float() + 1j * y.float())'; p.write_text(s.replace(old, new)) if old in s else None; print('vocos/heads.py patched:', p)"

WORKDIR /app
COPY server.py .

EXPOSE 8000
CMD ["python", "server.py"]
