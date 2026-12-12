# Fabled Curator GPU agent

A desktop-GPU worker that embeds characters (CCIP) + figure crops for
Fabled Curator. It talks to FC **only over HTTP** — it leases jobs, fetches image
pixels, runs the models on your GPU, and posts results back. Your FC database and
Redis stay private; the agent never touches them.

You run it when you want a burst and stop it to reclaim the card.

## 0. Host prerequisite — NVIDIA Container Toolkit
Docker needs the toolkit to hand the GPU to a container (else: *"could not select
device driver nvidia with capabilities [[gpu]]"*). On Arch/CachyOS:
```sh
sudo pacman -S nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
# verify:
docker run --rm --gpus all nvidia/cuda:13.0.3-base-ubuntu24.04 nvidia-smi
# the header's CUDA version must be 13.0 or later (driver 580+)
```

### After a driver update: regenerate the CDI spec
If the agent's first log lines say `accel: torch is NOT on the GPU` or report
`cudaGetDeviceCount: unknown error (999)` while `nvidia-smi` still works, the
toolkit's saved device list (`/etc/cdi/nvidia.yaml`) is out of date. The
`nvidia-uvm` device number changes between driver versions, and a spec
generated before the update hands the container a device node that no longer
exists (2026-09-24: host `511,0`, container `235,0`). Compare
`ls -l /dev/nvidia-uvm` on the host with the same inside the container, then:
```sh
sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
# if your toolkit ships it, this keeps it current on every driver update:
sudo systemctl enable --now nvidia-cdi-refresh.path
```

## 1. Get a token
In FC: **Settings → Tagging → GPU agent → Generate token** (or Rotate). Copy it.

## 2. Pull (CI publishes it alongside the web image)
```sh
docker pull ghcr.io/fabled-sword/curator-agent:latest
```
> Local build for development instead: `docker build -t fc-gpu-agent agent/`

## 3. Run (on the machine with the GPU)
```sh
docker run --rm --gpus all -p 8770:8770 \
  -e FC_URL=http://curator.example.lan \
  -e FC_TOKEN=<paste-the-token> \
  -v fc-agent-models:/models \
  ghcr.io/fabled-sword/curator-agent:latest
```
Then open <http://localhost:8770> — the control page. Click **Start** to begin
draining the queue; **Pause**/**Stop** to yield the GPU. The `-v fc-agent-models`
volume caches the downloaded ONNX models so restarts are fast.

Kick off a backfill from FC (**GPU agent card → Queue character embedding**), then
watch the queue counts on the control page (or FC's card) drain.

## Config (env)
| var | default | meaning |
|---|---|---|
| `FC_URL` | `http://localhost:8000` | FC base URL |
| `FC_TOKEN` | — | the bearer token (required) |
| `AGENT_ID` | `desktop-agent` | identifies this agent's leases |
| `BATCH_SIZE` | `4` | jobs leased per round (still processed one at a time) |
| `CCIP_MODEL` | imgutils default | CCIP model name |
| `DETECTOR_LEVEL` | `m` | person-detector size: `n` < `s` < `m` < `x` |
| `POLL_IDLE_SECONDS` | `10` | wait between empty leases |

## ⚠️ Verify on first run
This part can't be CI-tested (no GPU/models in CI), so confirm against your
installed `dghs-imgutils` (`pip show dghs-imgutils`) — see `fc_agent/models.py`:
- `imgutils.detect.detect_person(image, level=...)` returns
  `[((x0,y0,x1,y1), label, score), ...]`.
- `imgutils.metrics.ccip_extract_feature(image, model=...)` returns a vector
  (768-d for caformer). If you want the F1-0.94 variant, set
  `CCIP_MODEL=ccip-caformer_b36-24` (verify the exact string in imgutils).

- Name guesses (`fc_agent/namers.py`, the `names` job):
  `imgutils.tagging.get_wd14_tags(image, model_name="EVA02_Large", fmt="character")`
  and `imgutils.tagging.get_pixai_tags(image, model_name="v0.9", fmt=("character", "ips_mapping"))`
  each return character names with scores. Both models download into the
  model cache on first use. They run only when FC queues name guessing.

- Head crops: the region pass also embeds each head box the anatomy detector
  finds (human and animal heads), with a little padding around it, using the
  same CCIP model. FC matches a character by its head as well as its figure.
  The `heads` job does the same for pictures whose region pass ran before
  heads were embedded.

- Reading the text in pictures (`fc_agent/ocr.py`, the `text` job): PP-OCRv5's
  server models through RapidOCR 3.x, which downloads them from ModelScope into
  `/models/rapidocr` the first time a text job runs. They take about 6 GB of
  GPU memory, so the agent unloads its other models before text jobs and back
  again after. The job fails with "text reader not on the GPU" if onnxruntime
  could not start its CUDA provider; the agent's page and FC's System view show
  it as `ocr` beside `torch` and `onnx`. Text jobs exist only after you turn on
  "Read the text in pictures" in FC's Settings → GPU & models.

- Re-reading Japanese pages (`fc_agent/manga.py`, the `text_ja` job): manga-ocr
  (`kha-white/manga-ocr-base`) reads each line PP-OCRv5 found on a page the
  translation service named Japanese, from the boxes FC sends with the job.
  The model (about 450 MB) downloads from Hugging Face into `/models` the
  first time a `text_ja` job runs and takes about 0.8 GB of GPU memory, in the
  same family as the text reader. It shows as `manga` in the accel report.
  These jobs exist only after you also turn on "Re-read Japanese pages with
  manga-ocr" under the text reading switch.

- The agent's lease lists the jobs it runs beyond the standard passes (`names`,
  `heads`, `text`, `text_ja`). FC sends those jobs only to an agent that lists them, so an
  older agent keeps working on everything else.

If FC's matcher under/over-fires, tune the cosine threshold in
`backend/app/services/ml/ccip.py` (`DEFAULT_SIM_THRESHOLD`) and use
`GET /api/ccip/overview` + `/api/ccip/images/<id>` to spot-check.

## CPU fallback
Swap `onnxruntime-gpu` → `onnxruntime` in `requirements.txt` and drop `--gpus all`
to grind it slowly on the server instead. Same agent, no card.
