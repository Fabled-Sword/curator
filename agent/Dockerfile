# Fabled Curator GPU agent — runs on the desktop with the GPU.
#
# The `base` flavour, not `cudnn-runtime`: CUDA and cuDNN arrive as the
# `nvidia-*` pip packages torch and onnxruntime-gpu depend on, so the base only
# has to hand the container the driver (it sets NVIDIA_VISIBLE_DEVICES /
# NVIDIA_DRIVER_CAPABILITIES for the Container Toolkit). This used to be
# `12.9.2-cudnn-runtime` under a `torch==2.6.0+cu124` — and requirements.txt then
# REPLACED that torch with PyPI's CUDA-13 build (ultralytics pulls torchvision,
# which pulls its matching torch), beside a CUDA-13 onnxruntime-gpu. The image
# ran CUDA 13 on a CUDA-12 base, carrying ~3 GB of base libraries and a ~3 GB
# torch nothing loaded: 10 GB compressed.
#
# 13.0 because that is the line both wheels are built for (torch's cu130 index,
# onnxruntime-gpu's `nvidia-cuda-runtime~=13.0`). Needs an NVIDIA driver that
# supports CUDA 13 (580+); fc_agent/accel.py logs at startup whether torch and
# onnxruntime actually got the GPU, since both fall back to the CPU silently.
# ffmpeg for video frames. Ubuntu 24.04 → Python 3.12.
FROM nvidia/cuda:13.0.3-base-ubuntu24.04

# PIP_BREAK_SYSTEM_PACKAGES: Ubuntu 24.04 marks its system Python as externally
# managed (PEP 668), so a global `pip install` errors without this. It's a
# single-purpose container — we own the whole environment, so installing into
# the system site-packages is fine (and simplest — no venv on PATH to manage).
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PIP_BREAK_SYSTEM_PACKAGES=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pip ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# torch AND torchvision from the cu130 index, together and first. Installing
# torch alone is what let the next step swap it out: ultralytics needs
# torchvision, PyPI's torchvision pins its own torch, and pip replaced ours to
# match. With both present, requirements.txt finds them satisfied.
#
# Installed as four layers, not one. torch with its CUDA libraries is ~3 GB
# compressed, and a single layer that size has to upload in one piece: pushed
# from a home connection it runs past half an hour, and registries cut it off.
# The first step only resolves the set (`--dry-run --report`) and sorts the
# exact wheel URLs into groups: cuDNN, cuBLAS, the other nvidia-* libraries, and
# torch, torchvision and the rest. Each group then installs with --no-deps from
# those URLs, so the four layers together hold exactly what one install would.
RUN pip3 install --no-cache-dir --quiet --dry-run --ignore-installed \
        --report /tmp/torch.json \
        --index-url https://download.pytorch.org/whl/cu130 torch torchvision \
    && python3 -c "import json; [open('/tmp/torch-' + g + '.txt', 'a').write(i['download_info']['url'] + '\n') for i in json.load(open('/tmp/torch.json'))['install'] for n in [i['metadata']['name'].lower().replace('_', '-')] for g in ['cudnn' if n.startswith('nvidia-cudnn') else 'cublas' if n.startswith('nvidia-cublas') else 'nvidia' if n.startswith('nvidia-') else 'torch']]" \
    && touch /tmp/torch-cudnn.txt /tmp/torch-cublas.txt /tmp/torch-nvidia.txt /tmp/torch-torch.txt \
    && wc -l /tmp/torch-*.txt
RUN [ ! -s /tmp/torch-cudnn.txt ] || pip3 install --no-cache-dir --no-deps -r /tmp/torch-cudnn.txt
RUN [ ! -s /tmp/torch-cublas.txt ] || pip3 install --no-cache-dir --no-deps -r /tmp/torch-cublas.txt
RUN [ ! -s /tmp/torch-nvidia.txt ] || pip3 install --no-cache-dir --no-deps -r /tmp/torch-nvidia.txt
RUN pip3 install --no-cache-dir --no-deps -r /tmp/torch-torch.txt \
    && rm /tmp/torch.json /tmp/torch-*.txt \
    && python3 -c "import torch, torchvision"
COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt
COPY fc_agent ./fc_agent

# imgutils ONNX models + the transformers SigLIP weights both cache here; mount
# a volume to persist them across restarts (the SigLIP download is ~3.5 GB once).
ENV HF_HOME=/models

# Two glibc heap arenas instead of one per thread. The agent runs a dozen
# threads that each decode large images; per-thread arenas each keep their own
# freed pages, which the process holds long after the work that used them.
ENV MALLOC_ARENA_MAX=2

# Declared LAST on purpose, exactly as the web Dockerfile does: an ARG/ENV
# invalidates every layer below it, and these are the only values that differ
# between builds of otherwise identical source. Any earlier and the ~6.3 GB
# CUDA + torch layers could never be shared between the dev and main builds of
# one commit — which cost 9m26s per cold build.
#
# Three values, never folded together — the NAME a person reads, the
# CHANNEL it came from, and the REVISION that identifies the content. See
# fc_agent/build_info.py; CI derives all three from scripts/artifacts.sh.
ARG FC_CHANNEL=""
ENV FC_CHANNEL=${FC_CHANNEL}
ARG FC_VERSION=""
ENV FC_VERSION=${FC_VERSION}
ARG FC_REVISION=""
ENV FC_REVISION=${FC_REVISION}

EXPOSE 8770

# The control UI; the worker is started from it (or POST /start).
CMD ["uvicorn", "fc_agent.app:app", "--host", "0.0.0.0", "--port", "8770"]
