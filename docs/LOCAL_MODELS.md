# Local open-weight models on this workstation

Optional add-on to the core evaluation infrastructure. Assessment written on
2026-12-05 from desk research, read-only inspection of the installed Harbor
0.28.0 source, existing log files, and a handful of probes. An independent
fact-check went through it the same day, opening every source again; what it
changed is listed in [Appendix C](#appendix-c-fact-check-record).

The 2026-12-05 assessment used metadata probes, logs from earlier sessions,
and estimates. The 2026-12-07 [smoke check results](#smoke-check-results)
record the first inference calls made for this assessment.

The probes were: metadata requests to the model server (`/api/version`,
`/api/tags`, `/api/ps`, `/api/show`, `/v1/models`), none of which loads a
model; short-lived containers started with `--pull=never` from images that
were already on disk, to test network reachability and GPU visibility (the
first assessment reports six; the fact-check started two more); and
`harbor run … --print-config` and `--dry-run`, which stop before any trial.

## How to read the evidence markers

| Marker | Meaning |
| --- | --- |
| **[V]** | Verified on this machine on 2026-12-05 by a read-only command or a reachability probe. The fact-check repeated these; the two it did not repeat are named in section 8.2 |
| **[L]** | Read from a log file already on disk (written by earlier use of the machine, not by this assessment). The fact-check read the logs again |
| **[D:key]** | Stated by a source that was opened on 2026-12-05. The key names the source and is resolved in [Sources](#sources) |
| **[E]** | Estimate; the derivation is given next to it. The fact-check recomputed each one |
| **[U]** | Unverified: inferred, or not checked because checking would have meant loading a model or downloading something |

The first draft read web pages through an automated fetch-and-extract tool.
For the fact-check every page, model card, configuration file and release
record was fetched again as raw text or JSON and searched for the quoted
wording and figures. Text in quotation marks is verbatim from the source. The
fetched copies are in `.scratch/loccheck/web/`. Pages change; re-open the
linked page before quoting any of this in a paper.

`docs/harbor/agents.md` uses a different tag set. The correspondence is:
**[V]** here covers its **[C]** (read in the installed source) and **[R]**
(demonstrated by running something); **[D:key]** means the same as its
**[D]**; **[E]** and the inferred part of **[U]** correspond to its **[I]**;
**[L]** has no counterpart there.

---

## 0. Bottom line

1. **Everything needed for zero-API-cost agent experiments with the model
   already on disk is in place**, with no model, runtime or image download and
   no change to Windows, WSL or Docker settings. That is a statement about the
   route, not about a completed run: no completion was requested for this
   assessment. The GPU path works natively on Windows: Ollama's CUDA 13
   backend detected the RTX 5090 at four of the six logged server starts,
   including the 0.40.19 instance that is running now (started 2026-12-03
   21:07), and 287 chat requests completed on 2026-11-25 **[L]**. The card is
   visible inside WSL2 and inside a Docker container (`nvidia-smi` in both
   **[V]**). One qualification: a real Terminus-2 trial installs tmux and
   asciinema into the task container from the distribution's package mirrors,
   as it does with any model. Only the first experiment proposed in section 6
   (Stage 0 and a dry run) is free of downloads of every kind.
2. **The model on disk is a strong fit.** `qwen3.6:latest` is Qwen3.6-35B-A3B
   at GGUF Q4_K_M (Apache-2.0). A load on 2026-11-25 put 22,010 MiB of
   language-model buffers on the GPU at a 32,768-token context **[L]**. Its
   attention cache is unusually small (640 MiB per 32,768 tokens **[L]**), so a
   65,536 or 131,072-token context fits in 32 GB **[E]**.
3. **Routing has one asymmetry that decides the setup.** A container on
   Docker's default bridge network reaches the Windows-side model server at
   `http://host.docker.internal:11434` with no configuration **[V]**; a Harbor
   task container on a public-policy task is expected to behave the same
   **[U]**. The Harbor process inside WSL cannot reach the server at all
   **[V]**, and that is where Terminus-2 makes its model calls. A small relay
   container closes the gap without touching host networking **[V]** (section
   3.5). It needs a local image that contains Perl. The `debian:bookworm-slim`
   image used for the first draft's probe was listed at 16:47 and gone from the
   local image store at 17:03 (not removed by this assessment; what removed it
   is not known). The digest-pinned `ubuntu` image that the smoke task is built
   from works in its place **[V]**.
4. **Harbor needs to be told the context size.** Without `model_info`,
   Terminus-2 assumes a 1,000,000-token context for any model LiteLLM does not
   know **[V]**, so its summarization would never trigger before the local
   server's real limit. Ollama's defaults on this machine are a 32,768-token
   context and one request slot **[L]**.
5. **Local results are a separate experimental condition, not a cheaper copy of
   an API-served model.** Weights are 4-bit, the prompt renderer and tool-call
   parser are the runtime's own, the context is shorter than the vendor's test
   setup, and wall-clock limits interact with local speed (section 5).
6. **Three reproducibility hazards were found on this machine**: the runtime
   updates itself (0.40.16, 0.40.18 and 0.40.19 ran between 2026-11-19 and
   2026-12-03; the 0.40.21 installer, about 2 GB, is downloaded, and both
   earlier downloaded updates were installed at the next start of the app
   **[L]**); the registry's `qwen3.6:latest` tag has moved to a different
   build than the one on disk **[V][D:lib-qwen36]**; and two of six logged
   server starts selected Vulkan or CPU instead of CUDA **[L]**, both in
   instances that the self-update closed within about two seconds.

Open items that only a real run can settle, and the claims the fact-check
could not confirm, are collected in
[section 8](#8-what-is-still-unverified).

---

## 1. Compatibility

### 1.1 State of this machine

| Item | Value | Evidence |
| --- | --- | --- |
| GPU | NVIDIA GeForce RTX 5090, 32,607 MiB; compute capability 12.0 | **[V]** `nvidia-smi`; **[L]** Ollama log `compute=12.0`; **[D:nv-cc]** |
| VRAM in use with no model loaded | 1,947 to 1,961 MiB (desktop), leaving about 30,230 MiB free | **[V]** readings at 16:25, 16:47 and 17:11 (30,227, 30,237 and 30,241 MiB free) |
| Windows driver | 621.24, "CUDA UMD Version 13.5" | given; **[L]** Ollama log `driver=13.5` |
| GPU inside WSL2 | visible (`NVIDIA-SMI 620.73.02`); reports the same card, driver 621.24 and 32,607 MiB | given; **[V]** |
| GPU inside a Docker container | visible: a container started with `--pull=never --gpus all` printed `NVIDIA GeForce RTX 5090, 621.24, 32607 MiB` from `nvidia-smi` | **[V]** from `debian:bookworm-slim` for the first draft, repeated at 17:04 from the `ubuntu` image that is still on disk |
| Docker | Engine 29.9.2 (Docker Desktop, WSL2 backend), runtimes `io.containerd.runc.v2 nvidia runc`, default `runc` | **[V]** |
| Local Docker images at 17:18 | `ubuntu@sha256:168a88cc…c391` (the smoke task's pinned base image), an untagged `alpine`, and two unrelated development images. `debian:bookworm-slim` was listed at 16:47 and absent from 17:03 | **[V]** `docker images` |
| WSL2 | kernel 6.6.87.2-microsoft-standard-WSL2, NAT networking, 31,818 MiB RAM visible, no `.wslconfig` | **[V]** `wslinfo --networking-mode`, `free -m` |
| Model server | Ollama 0.40.19 on Windows, listening on `127.0.0.1:11434` only, no `OLLAMA_*` environment variables set | **[V]** `netstat`, user and machine environment; **[L]** "Listening on 127.0.0.1:11434 (version 0.40.19)" |
| Loaded models | none during this assessment or the fact-check | **[V]** `/api/ps` before and after every probe |
| Pending update | The 0.40.21 installer (2,027,628,024 bytes) was downloaded on 2026-12-04 01:08 and has been logged as "update already downloaded" at each hourly check since (`app.log`). At both earlier app starts with a downloaded update, the app ran the installer and came back on the new version within two minutes (`app-4.log`, `app-1.log`, `upgrade.log`). The next start of the app is therefore expected to install 0.40.21 **[U]** | **[L]**, **[U]** |
| Other runtimes | none installed | given |

Server defaults read from the startup line in the log **[L]**:
`OLLAMA_CONTEXT_LENGTH:0` (automatic), `OLLAMA_NUM_PARALLEL:0`,
`OLLAMA_KEEP_ALIVE:5m0s`, `OLLAMA_FLASH_ATTENTION:false`, `OLLAMA_KV_CACHE_TYPE:`
(empty), `OLLAMA_MAX_QUEUE:512`, `OLLAMA_NO_CLOUD:false`. The automatic context
resolved to `default_num_ctx=32768`, also for the instance that is running now,
and on 2026-11-25 the runner was started with
`-c 32768 -np 1 --flash-attn auto -b 512 -ub 512` **[L]**. This matches the
documented tiers: "< 24 GiB VRAM: 4k context", "24-48 GiB VRAM: 32k context",
">= 48 GiB VRAM: 256k context" **[D:ol-ctx]**.

### 1.2 What RTX 50-series cards need

- The RTX 5090, 5080, 5070 Ti, 5070, 5060 Ti, 5060 and 5050 are compute
  capability 12.0 **[D:nv-cc]**. The same table lists the data-centre
  Blackwell parts B200 and GB200 at 10.0 **[D:nv-cc]**.
- Software must be built with a CUDA toolkit that knows this architecture. The
  vLLM installation page states "NVIDIA Blackwell GPUs (B200, GB200) require a
  minimum of CUDA 12.8" **[D:vllm-gpu]**; that sentence names the data-centre
  parts, and applying it to RTX 50 cards is an inference **[U]**. Direct local
  evidence: the CUDA backend that Ollama loaded here reports
  `CUDA : ARCHS = 750,800,860,890,1000,1200` and `BLACKWELL_NATIVE_FP4 = 1`
  **[L]**.
- Under WSL2 only the Windows driver is installed. NVIDIA's CUDA on WSL guide
  (v13.5, "Last updated on Nov 02, 2026") says "This is the only driver you
  need to install. Do not install any Linux display driver in WSL."
  **[D:nv-wsl]**. Its listed limitations include: "With the NVIDIA Container
  Toolkit for Docker, only --gpus all is supported", limited pinned memory,
  and "NVML (nvidia-smi) does not support all the queries yet" **[D:nv-wsl]**.
- Docker Desktop passes the GPU to Linux containers through GPU
  paravirtualization, "only available on Windows with the WSL 2 backend"
  **[D:dk-gpu]**; confirmed here **[V]**.

### 1.3 Runtime matrix

| Runtime | Version checked | Windows native | WSL2 | Docker with GPU | State here |
| --- | --- | --- | --- | --- | --- |
| **Ollama** | 0.40.19 installed; 0.40.21 is the newest full release (published 2026-12-04); a pre-release 0.40.22-rc0 appeared on 2026-12-05 **[D:ol-rel]** | Yes. Requires "Windows 10 22H2 or newer" and "NVIDIA 551.61 or newer Drivers" **[D:ol-win]**; "compute capability 5.0+ and driver version 550 and newer", RTX 50xx listed at 12.0 **[D:ol-gpu]** | Linux install script exists **[D:ol-faq]**; not installed | `docker run -d --gpus=all -v ollama:/root/.ollama -p 11434:11434 --name ollama ollama/ollama` after installing the NVIDIA Container Toolkit **[D:ol-docker]**; image not present **[V]** | Installed. CUDA discovery succeeded at four of six logged server starts, including the running 0.40.19 instance (2026-12-03 21:07:23) **[L]**. No model has been loaded under 0.40.19 **[L]**, so every load and speed figure in this document comes from 0.40.16 or 0.40.18 |
| **llama.cpp server** | nightly `b12977`, published 2026-12-04; release `v1.1.1` carries only a 7-byte pointer file that names it **[D:lc-rel]**. Nightlies appear several times a day (`b13019` at 18:27 UTC on 2026-12-05) **[D:lc-rel]** | Prebuilt `llama-b12977-bin-win-cuda-13.5-x64.zip` (235 MB) plus `cudart-llama-bin-win-cuda-13.5-x64.zip` (426 MB) **[D:lc-rel]** | Prebuilt `llama-b12977-bin-ubuntu-cuda-13.5-x64.tar.gz` (234 MB) plus `cudart-llama-b12977-bin-ubuntu-cuda-13.5-x64.tar.gz` (444 MB); a CUDA 12.8 pair also exists **[D:lc-rel]** | `ghcr.io/ggml-org/llama.cpp:server-cuda` ("compiled with CUDA 12 support") and `:server-cuda13` ("compiled with CUDA 13 support") **[D:lc-docker]** | Not installed standalone. Ollama 0.40.x itself launches a bundled `llama-server.exe` **[L]** |
| **vLLM** | docs page dated October 8, 2026; its examples name 0.33.0 **[D:vllm-gpu]** | No: "vLLM does not support Windows natively" **[D:vllm-gpu]** | Documented route. Linux, Python 3.11 to 3.14, compute capability 7.5 or higher, release binaries "compiled with CUDA 13.0" **[D:vllm-gpu]** | `vllm/vllm-openai` with `--runtime nvidia --gpus all --ipc=host` **[D:vllm-gpu]** | Not installed. A multi-gigabyte GPU dependency; needs approval |
| SGLang | `sglang>=0.5.10` recommended by the Qwen3.6 cards **[D:q36-35]** | not assessed | Linux | not assessed | Not installed |
| Docker Model Runner | Docker Desktop feature; `docker model install-runner --backend vllm --gpu cuda` **[D:dk-dmr]** | via Docker Desktop | n/a | yes | Not assessed |
| LM Studio | requirements page only **[D:lms]** | x64 needs AVX2; at least 16 GB RAM and 4 GB of dedicated VRAM recommended | AppImage, Ubuntu 20.04 or newer | n/a | Not installed, not assessed |

Notes on the matrix:

- **"Ollama versus llama.cpp" is no longer a difference of inference engine on
  this machine.** The 0.40.18 log shows Ollama starting
  `…\lib\ollama\llama-server.exe … --no-jinja --chat-template chatml …` and then
  selecting its own prompt renderer and parser
  (`renderer=qwen3.5 parser=qwen3.5`) **[L]**; the release notes for 0.40.19,
  the installed version, list "bump llama-server" **[D:ol-rel]**. What differs
  from a stock llama.cpp server is the wrapper: prompt rendering, tool-call
  parsing, scheduling, defaults and updates.
- Among the llama.cpp Windows builds, take the CUDA 13.5 one. The other
  Windows build targets CUDA 12.4 **[D:lc-rel]**, which is older than the 12.8
  minimum quoted above; whether it runs on this card was not tested **[U]**.
- The published `server-cuda` container image is documented only as "compiled
  with CUDA 12 support". The same page gives `CUDA_VERSION` 12.8.1 as the
  default build argument for building the image locally **[D:lc-docker]**;
  that the published image uses exactly that version is an inference **[U]**.
- vLLM serves Hugging Face format weights. As an indication of size, the
  Ollama library lists Qwen3.6-35B-A3B at 72 GB in bf16 and 39 GB in an 8-bit
  GGUF **[D:lib-qwen36]**, so on a 32 GB card vLLM would need a 4-bit
  checkpoint in one of the formats it lists (AutoAWQ, GPTQModel, LLM
  Compressor INT4 W4A16, and others **[D:vllm-quant]**). No such checkpoint
  was opened or sized for this assessment **[U]**.
- A server on the Windows side does not consume the WSL2 VM's memory, which is
  capped at "50% of total memory on Windows" by default **[D:ms-cfg]** (31 GiB
  here). A server inside WSL or Docker would compete with the task containers
  for that cap **[U]**.

### 1.4 Hazards seen in this machine's own logs

- **Backend fallback during self-update.** Six server starts are logged
  (`server-5.log` through `server.log`). Four selected
  `library=CUDA … libdirs=ollama,cuda_v13`: 2026-11-19 18:35 under 0.40.16,
  2026-11-25 11:34 and 16:06 under 0.40.18, and 2026-12-03 21:07 under 0.40.19,
  which is the instance running now. One selected `library=Vulkan` (0.40.16,
  2026-11-25 11:32) and one selected `library=cpu` with `default_num_ctx=4096`
  (0.40.18, 2026-12-03 21:05) **[L]**. Both fallbacks logged "llama-server GPU
  discovery watchdog timed out" with `error="context canceled"` 1.0 and 1.5
  seconds after start **[L]**. In both cases the app log shows "starting
  upgrade" with the downloaded installer less than a second before that
  message, then "Installer started in background, exiting", and the next
  server start, 72 and 100 seconds later, is the new version **[L]**
  (`app-4.log`, `app-1.log`). The fallbacks therefore coincide with the
  self-update closing the application. That this is their cause remains an
  inference **[U]**, but no fallback is logged for an instance that stayed up.
  A run on CPU, or with an eight times smaller context, would presumably still
  answer with HTTP 200 **[U]**. Check `ollama ps` (the `PROCESSOR` column must
  read `100% GPU` **[D:ol-faq]**) at the start and end of every job.
- **Self-updating runtime.** Versions 0.40.16, 0.40.18 and 0.40.19 ran here
  between 2026-11-19 and 2026-12-03 **[L]**. The app checks for a release
  every hour (`interval=1h0m0s`) and downloads each new installer by itself:
  v0.40.17 on 2026-11-20, v0.40.18 on 2026-11-24, v0.40.19 on 2026-11-27,
  v0.40.20 on 2026-12-03 and v0.40.21 on 2026-12-04 **[L]** (`app*.log`). The
  installer now waiting in `updates_v2` is 2,027,628,024 bytes **[V]**. These
  are downloads of about 2 GB that happen without a prompt. They are behaviour
  of the installed app and independent of anything proposed here, but they
  matter under the rule about large downloads. The FAQ describes the same
  thing in general terms: "Ollama on macOS and Windows will automatically
  download updates", applied by "Restart to update" **[D:ol-faq]**. The
  Windows documentation page does not describe a way to pin a version
  **[D:ol-win]**; the only version pin in the documentation is
  `OLLAMA_VERSION=…` for the Linux install script **[D:ol-trouble]**. Record
  the version for every run, and do not quit and restart the app between the
  start and the end of a job.
- **No model load has been logged for the installed version.** The
  `server.log` of the instance started on 2026-12-03 21:07 contains its
  start-up lines, a successful CUDA discovery and metadata requests **[L]**.
  The last model load on this machine was on 2026-11-25 under 0.40.18 **[L]**,
  and 0.40.19 changed the bundled engine (above). Load-time memory and speed
  for the installed version are therefore unmeasured. (The first draft
  reported this log as empty and the GPU status of the running instance as
  unknown; neither was the case.)

---

## 2. Candidate models

### 2.1 Memory budget and how the estimates are made

- Budget: about 30,230 MiB is free when nothing is loaded **[V]**. On
  2026-11-25 the runner's fit check wanted at least 1,901 MiB left free ("will
  leave 8980 >= 1901 MiB of free device memory") **[L]**. That leaves about
  28,300 MiB, so **27.7 GiB** is used as the planning ceiling **[E]**. Anything
  else that takes VRAM on the Windows desktop lowers it.
- That ceiling is conservative. The engine adds its worst-case estimate for
  the vision projector to the margin before it runs the fit
  (`fit_params_target[i] += size`, `server-context.cpp` **[D:lc-src]**), and
  the log line just before the fit reads "estimated worst-case memory usage of
  mmproj is 1268.40 MiB" **[L]**. For the model on disk the 1,901 MiB margin
  therefore already contains the projector, and section 2.3 applies the
  runner's rule to the language-model allocation alone. For a text-only model
  the margin would be about 0.6 GiB **[E]** (1,901 - 1,268), so the 27.7 GiB
  ceiling understates the room for the other candidates by up to about
  1.2 GiB.
- Weights: the GGUF file size is used as the VRAM cost of the weights. Check:
  the model on disk reports a 21.45 GiB (21,965 MiB) language-model file and a
  21,171 MiB GPU model buffer plus 273 MiB on the host **[L]**, so the file
  size overstates the GPU cost by about 0.8 GiB in this one case.
- Attention (KV) cache at f16, the default **[D:ol-faq]**:

  ```
  bytes per token = 2 (K and V) x 2 bytes x sum over attention layers of (KV heads x head dimension)
  ```

  Check against the one measurement available: the model on disk has 10
  attention layers with 2 KV heads of dimension 256 **[V]** (`/api/show`; the
  vendor's `config.json` says the same **[D:q36-35-cfg]**), so the formula
  gives 20,480 bytes per token, or 640.0 MiB at 32,768 tokens. The log reports
  `size = 640.00 MiB (32768 cells, 10 layers …)` **[L]**.
- Other buffers: 136 MiB compute, 63 MiB recurrent state and 273 MiB host-side
  were logged for the model on disk **[L]**. For the other candidates a flat
  0.5 GiB is assumed **[E]**.
- Every "VRAM at context" figure for a model that is not on disk is therefore
  an estimate **[E]**, not a requirement stated by anyone.

### 2.2 Models that fit

Sizes are in decimal GB as the source lists them; VRAM is in GiB.

| Model | Parameters | Licence | Quantization and file size | KV cache per token (f16) | VRAM at 65,536 / 131,072 context **[E]** | Tool calling | Vendor-reported agentic results (not comparable to a local run) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Qwen3.6-35B-A3B** (on disk as `qwen3.6:latest`) | "35B in total and 3B activated", 40 layers **[D:q36-35]**; 35,951,822,704 in the file **[V]**, the count the Hub gives for the original weights **[D:hf-api]** | Apache-2.0 **[D:q36-35][V]** | Q4_K_M, 23.94 GB **[V]** (includes the vision tower). Alternatives if downloading: UD-Q5_K_M 26.46 GB, UD-Q6_K 29.31 GB, Q8_0 36.90 GB **[D:gguf-35]** | 20 KiB **[L]** | 23.2 to 23.4 / 24.4 to 24.6 (see 2.3) | Card: "Qwen3.6 excels in tool calling capabilities." **[D:q36-35]**; Ollama lists `tools`, `thinking`, `vision` **[V]** | Terminal-Bench 2.0 51.5; SWE-bench Verified 73.4 **[D:q36-35]** (conditions below) |
| **Qwen3.6-27B** | 27B dense, 64 layers **[D:q36-27]** | Apache-2.0 **[D:q36-27]** | Q4_K_M 16.82 GB; Q5_K_M 19.51 GB; Q6_K 22.52 GB; Q8_0 28.60 GB **[D:gguf-27]** | 64 KiB **[E]** from config: 16 full-attention layers, 4 KV heads, dimension 256 **[D:q36-27-cfg]** | Q4_K_M: 20.2 / 24.2. Q6_K: 25.5 / 29.5 (over budget) | Same statement and parser flags as the 35B card **[D:q36-27]** | Terminal-Bench 2.0 59.3; SWE-bench Verified 77.2; SWE-bench Pro 53.5 **[D:q36-27]** |
| **Gemma 4 31B** | 30.7B dense **[D:g4-31]** | Apache 2.0 **[D:g4-31]** | Google's own QAT Q4_0 GGUF, 17.65 GB **[D:g4-qat]**; Ollama `gemma4:31b-it-qat` 19 GB, `31b-it-q8_0` 34 GB **[D:lib-gemma4]** | 80 KiB for the 10 global layers (4 KV heads of dimension 512). The 50 sliding-window layers (window 1,024; 16 KV heads of dimension 256, so 16 KiB per cached token and layer) add a fixed 0.78 GiB if the runtime keeps 1,024 cells per layer and 1.56 GiB if it keeps 2,048 **[E]** from config **[D:g4-cfg]**. The config sets `attention_k_eq_v`; a runtime that stores the shared tensor once would need 40 KiB per token **[U]** | 22.7 to 23.5 / 27.7 to 28.5 (at or over the ceiling) | "native function-calling support" **[D:g4-31]** | None for SWE-bench or Terminal-Bench on Google's card; LiveCodeBench v6 80.0%, Tau2 76.9% **[D:g4-31]**. The Qwen3.6 cards list Gemma4-31B at SWE-bench Verified 52.0 and Terminal-Bench 2.0 42.9, a competitor's measurement under its own conditions **[D:q36-35]** |
| **Gemma 4 26B A4B** | 25.2B total, 3.8B active **[D:g4-31]** | Apache 2.0 **[D:hf-api]** | Ollama `gemma4:26b-a4b-it-qat` 16 GB; `26b-a4b-it-q4_K_M` 18 GB **[D:lib-gemma4]** | not derived (config not opened) | not derived | as above | LiveCodeBench v6 77.1%, Tau2 68.2% **[D:g4-31]** |
| **Devstral Small 2** (24B) | 24B **[D:dev2]** | Apache 2.0 **[D:dev2]** | Q4_K_M 15 GB; Q8_0 26 GB **[D:lib-devstral]**. The vendor's own release is in FP8 **[D:dev2]** | 160 KiB **[E]** from params: 40 layers, 8 KV heads, dimension 128 **[D:dev2-params]** | 24.5 / 34.5 (does not fit at f16) | "Devstral Small 2 supports tool calling"; the card says community GGUF builds need a specific llama.cpp change **[D:dev2]** | SWE Bench Verified 68.0%, Terminal Bench 2 22.5%; scaffold not stated **[D:dev2]** |
| **gpt-oss-20b** | "21B parameters with 3.6B active parameters" **[D:oss20]** | Apache 2.0 **[D:oss20]** | Released natively in MXFP4 **[D:oss20]**; Ollama `gpt-oss:20b` 14 GB **[D:lib-gptoss]** | 24 KiB **[E]** from config: 12 full-attention layers, 8 KV heads, dimension 64; 12 further layers use a 128-token window **[D:oss20-cfg]** | 15.0 / 16.5 (maximum context 131,072 **[D:oss20-cfg]**) | Function calling through the harmony format; the card says the models "should only be used with the harmony format" **[D:oss20]** | SWE-Bench Verified 53.2 at medium and 60.7 at high reasoning, on a 477-task subset **[D:oss-paper]**. These figures are in OpenAI's model card paper, not on the Hugging Face card |
| **DeepSeek-R1-Distill-Qwen-32B** | 32.8B **[D:hf-api]** | MIT **[D:r1]** | Ollama `deepseek-r1:32b` Q4_K_M 20 GB **[D:lib-r1]** | 256 KiB **[E]** from config: 64 layers, 8 KV heads, dimension 128 (hidden size 5,120 over 40 heads) **[D:r1-cfg]** | 35.1 at 65,536 (does not fit); 27.1 at 32,768 | No statement on the card; the card says to avoid a system prompt **[D:r1]**. Ollama's library page tags the family `tools` **[D:lib-r1]** | None; LiveCodeBench 57.2 **[D:r1]** |

Conditions attached to the Qwen numbers, as printed on both cards
**[D:q36-35]** **[D:q36-27]**:
"Terminal-Bench 2.0: Harbor/Terminus-2 harness; 3h timeout, 32 CPU/48 GB RAM;
temp=1.0, top_p=0.95, top_k=20, max_tokens=80K, 256K ctx; avg of 5 runs", and
"SWE-Bench Series: Internal agent scaffold (bash + file-edit tools); temp=1.0,
top_p=0.95, 200K context window". Neither card says which precision or serving
stack produced them. The same cards advise "maintaining a context length of at
least 128K tokens to preserve thinking capabilities" and recommend
`vllm>=0.19.0` with
`--reasoning-parser qwen3 --enable-auto-tool-choice --tool-call-parser qwen3_coder`.

Reading the table:

- The model on disk is the cheapest sensible start: no download, a context of
  131,072 tokens within budget, and only 3B parameters active per token, which
  is consistent with the roughly 155 tokens per second in the log (2.5).
- Qwen3.6-27B is the candidate the vendor reports as stronger on both agentic
  benchmarks. It is dense, so every token touches all 27B parameters; expect it
  to be several times slower than the on-disk model **[U]**.
- Gemma 4 has 4-bit builds that its vendor made with quantization-aware
  training. Google's card says QAT "allows preserving similar quality to
  bfloat16 while dramatically reducing the memory requirements" **[D:g4-qat]**.
  That is the vendor's claim for its own checkpoints. It was not tested here,
  and it does not make a local run of the QAT build interchangeable with a
  full-precision one: section 5 applies to it unchanged.
- gpt-oss-20b is the only candidate published with its expert weights already
  in a 4-bit format: "All evals were performed with the same MXFP4
  quantization." **[D:oss20]**. A local run of it would therefore match its
  reference condition in weight precision, which a GGUF Q4 build of the others
  does not. Every other difference listed in 5.1 would remain.

### 2.3 The model on disk in detail

| Property | Value | Evidence |
| --- | --- | --- |
| Name and manifest digest | `qwen3.6:latest`, `07d35212591fc27746f0a317c975a6d68754fb38e9053d82e25f06057af28522`, 23,938,333,577 bytes | **[V]** `/api/tags` |
| Weights blob | `sha256-f5ee307a2982106a6eb82b62b2c00b575c9072145a759ae4660378acda8dcf2d` | **[V]** `/api/show` Modelfile |
| Which registry build this is | The library shows the prefix `07d35212591f` for the tag `qwen3.6:35b-a3b-q4_K_M` (24GB) **[D:lib-qwen36]**, and the registry manifest for that tag hashes to the same full digest and names the same weights blob **[D:ol-reg]**. The library's `qwen3.6:latest` now shows `86b2d171ce90` (23GB) **[D:lib-qwen36]**; its manifest names a different weights layer (`sha256:d372de8e…`, 21,718,480,960 bytes) and a separate projector layer (902,821,728 bytes) **[D:ol-reg]**. That is a different build | **[V][D:lib-qwen36]** |
| Architecture | `qwen35moe`; 40 blocks; full attention every 4th block; 256 experts, 8 used per token; native context 262,144 | **[V]** `/api/show` |
| Quantization | file type 15, "Q4_K - Medium", 5.19 bits per weight for the language model | **[V][L]** |
| Default sampling in the model's Modelfile | temperature 1, top_k 20, top_p 0.95, min_p 0, presence_penalty 1.5, repeat_penalty 1 | **[V]** |
| Thinking | on by default; values `false`, `true` | **[V]** |
| Prompt handling | `RENDERER qwen3.5`, `PARSER qwen3.5`, `template_source: renderer_parser` | **[V]** |

Memory at load, 2026-11-25, Ollama 0.40.18, context 32,768, one slot **[L]**
(the breakdown's last column, "unaccounted", is omitted here; the load under
0.40.16 earlier that day logged the same figures):

```
| memory breakdown [MiB] | total    free     self   model   context   compute |
|   - CUDA0 (RTX 5090)   | 32579 = 30991 + (22010 = 21171 +     702 +     136) |
|   - Host               |                    320 =   272 +       0 +      48  |
load_tensors:        CUDA0 model buffer size = 21171.18 MiB
llama_kv_cache: size =  640.00 MiB ( 32768 cells,  10 layers,  1/1 seqs)
llama_memory_recurrent: size =   62.81 MiB (     1 cells,  40 layers,  1 seqs)
sched_reserve:      CUDA0 compute buffer size =   136.02 MiB
load_tensors: offloaded 42/42 layers to GPU
```

The vision tower is loaded from the same file at every load (the runner is
started with `--mmproj` pointing at the same blob **[L]**) and is not itemised
in that breakdown. Three figures bound it:

- The runner's own estimate, printed before the fit: "estimated worst-case
  memory usage of mmproj is 1268.40 MiB" **[L]**.
- Its compute buffer on the GPU, logged at 248 MiB **[L]**.
- Its weights, about 860 MiB. The blob is 22,829 MiB and its language-model
  part 21,965 MiB, a difference of 865 MiB **[V][L]**; the separate projector
  file in the community GGUF repository is 858 MiB (`mmproj-F16.gguf`,
  0.90 GB) **[D:gguf-35]**; the projector layer of the registry's current
  build is 861 MiB **[D:ol-reg]**.

Weights plus compute buffer give about 1,106 MiB (858 + 248) **[E]**; the
runner's worst case is 1,268 MiB. The table below uses the two as a range.
Neither is a measurement of what the projector occupied.

Projected VRAM for other settings **[E]**. Language-model allocation: the
22,010 MiB logged at 32,768 tokens, plus 640 MiB of KV cache for every further
32,768 tokens across all slots, plus 63 MiB of recurrent state for every
further slot. Expected total: that allocation plus 1,106 to 1,268 MiB for the
projector. Runner's rule: the allocation must leave 1,901 MiB of the free VRAM,
so with 30,230 MiB free it may be at most 28,329 MiB (2.1).

| Slots x context per slot | KV cache | Language-model allocation | Expected total with projector | Free VRAM left, worst case | Runner's rule |
| --- | --- | --- | --- | --- | --- |
| 1 x 32,768 | 640 MiB **[L]** | 22,010 MiB **[L]** | 23,116 to 23,278 MiB (22.57 to 22.73 GiB) | 6,952 MiB | met **[L]** ("no changes needed") |
| 1 x 65,536 | 1,280 MiB | 22,650 MiB | 23,756 to 23,918 MiB (23.20 to 23.36 GiB) | 6,312 MiB | met |
| 1 x 131,072 | 2,560 MiB | 23,930 MiB | 25,036 to 25,198 MiB (24.45 to 24.61 GiB) | 5,032 MiB | met |
| 1 x 262,144 | 5,120 MiB | 26,490 MiB | 27,596 to 27,758 MiB (26.95 to 27.11 GiB) | 2,472 MiB | met |
| 2 x 65,536 | 2,560 MiB | 23,993 MiB | 25,099 to 25,261 MiB (24.51 to 24.67 GiB) | 4,969 MiB | met |
| 4 x 65,536 | 5,120 MiB | 26,678 MiB | 27,784 to 27,946 MiB (27.13 to 27.29 GiB) | 2,284 MiB | met |
| 2 x 131,072 | 5,120 MiB | 26,553 MiB | 27,659 to 27,821 MiB (27.01 to 27.17 GiB) | 2,409 MiB | met |
| 4 x 131,072 | 10,240 MiB | 31,798 MiB | 32,904 to 33,066 MiB (32.13 to 32.29 GiB) | none | not met; does not fit |

Worked example for the second row: 22,010 + 640 = 22,650 MiB of
language-model allocation; with the projector, 22,650 + 1,106 = 23,756 MiB to
22,650 + 1,268 = 23,918 MiB. Compute buffers may grow with context or slot
count; that was not measured **[U]**. All of this rests on one logged load
under 0.40.18; the installed 0.40.19 has not loaded the model yet.

### 2.4 Models that do not fit

| Model | Why | Evidence |
| --- | --- | --- |
| Qwen4-35B-A3B (released this week: Hub repository created 2026-12-03) | `qwen4:35b-a3b-q4_K_M` is 37 GB; the card lists "35B with 3B activated, plus 20B n-gram embedding and 2B MTP" | **[D:lib-qwen4]** **[D:q4-35]** **[D:hf-api]** |
| Llama 3.3 70B (Llama 3.3 Community License, `tools`) | Q4_K_M 43 GB, Q3_K_M 34 GB; only Q2_K (26 GB) would fit. By file size that is about 3 bits per weight **[E]** (26 GB x 8 / 70B parameters), below the 4-bit settings the studies in 2.6 examined | **[D:lib-llama33]** |
| Llama 4 Scout (109B total, 17B active; Llama 4 Community License) and Maverick (400B) | 67 GB and 245 GB at Q4_K_M | **[D:lib-llama4]** |
| DeepSeek-V4-Flash-0731 (MIT) | 304B parameters per its weight files; no smaller open variant is described on the card | **[D:dsv4]** **[D:hf-api]** |

Consequence for the families named in the brief: **neither Llama 3.3, Llama 4
nor DeepSeek V4 fits this card at 4 bits or better.** What does fit from those
two families is older or much smaller: the R1 distillation in the table above
(based on Qwen2.5-32B **[D:r1]**), and small Llama models from earlier
generations (the 8B class and below), which were not assessed.

### 2.5 Speed observed in the existing log

From `server-3.log`, 2026-11-25, Ollama 0.40.18, one slot **[L]**. That log
holds 283 chat requests between 11:58 and 12:29: 281 completed with HTTP 200,
one returned HTTP 500 after 0.3 s, and the first was abandoned by the client
after 32 s while the model was still loading. All 282 prompts that reached the
model contained an image and were sampled at temperature 0.2 **[L]**. These
are short vision requests, not agent turns.

| Quantity | Median | 10th to 90th percentile |
| --- | --- | --- |
| Prompt size per request | 1,064 tokens | 957 to 1,220 |
| Generated tokens per request | 92 | 73 to 107 |
| Generation speed, excluding the first request | 155.6 tok/s | 145.5 to 166.1 |
| Prompt processing speed | 3,364 tok/s | 2,908 to 3,659 |
| Cold first request | 4.5 tok/s generation, 26.4 tok/s prompt | single observation |
| Server start to ready | 9.31 s (under 0.40.16), then 16.06 s, 6.78 s, 6.78 s | four loads on that day |

Six requests of the same kind earlier that day under 0.40.16 (`server-5.log`)
generated at a median of 238.9 tok/s, range 209.9 to 244.9 **[L]**. Six
requests are too few to say that 0.40.18 is slower, but the gap is one more
reason to record the runtime version next to every speed figure.

No request in either log held more than 1,437 tokens (1,389 in the 0.40.18
log). Speed at 30,000 to 60,000 tokens of context, which is where an agent
spends its time, is therefore **not known** **[U]**. The first attempt to load
was abandoned by the client after 32 s **[L]**, so a cold load from disk takes
longer than the figures above.

### 2.6 Known quality costs of quantization

What the opened literature says (abstracts, read through the arXiv API):

| Source | Scope | Finding as stated in the abstract |
| --- | --- | --- |
| Kurtic et al., arXiv:2411.02355 **[D:kurtic]** | Llama-3.1 family, over 500,000 evaluations; FP8, INT8, INT4 weight-only | FP8 "effectively lossless across all model scales"; well-tuned INT8 "(1-3%) accuracy degradation"; INT4 weight-only "more competitive than expected, rivaling 8-bit quantization" |
| Mekala et al., arXiv:2505.20276 **[D:mekala]** | Inputs over 64K tokens; Llama-3.1 8B/70B, Qwen-2.5 7B/32B/72B; FP8, GPTQ-int8, AWQ-int4, GPTQ-int4, BNB-nf4 | 8-bit about 0.8% drop; 4-bit losses "substantial", up to 59%; strongly model-dependent (Qwen-2.5 72B robust under BNB-nf4 where Llama-3.1 70B dropped 32%) |
| Dong et al., arXiv:2505.19433 (ICML 2025) **[D:dong]** | 15 models, GPTQ and AWQ (and two pruning methods), agentic tasks | 4-bit: workflow generation and tool use drop about 1 to 3%; real-world application accuracy drops about 10 to 15% |
| Jang et al., arXiv:2607.27275 **[D:jang]** | Multi-turn tool-calling agents on tau2-bench at 16, 8 and 4 bits | Task reward shows no change that survives correction, while tool-call error volume rises by up to 2.5x; the benchmark's error allowance hides it |
| Mehboob et al., arXiv:2611.02368 **[D:mehboob]** | Coding agents (Qwen2.5-Coder 7B/14B/32B, Devstral-Small-2507), bf16 versus 4-bit AWQ and GPTQ, three seeds | No statistically significant accuracy loss, but solution trajectories and failure modes change |
| llama.cpp function-calling notes **[D:lc-fc]** | KV cache quantization | "Beware of extreme KV quantizations (e.g. `-ctk q4_0`), they can substantially degrade the model's tool calling performance." |
| Ollama FAQ **[D:ol-faq]** | KV cache quantization | `q8_0` "uses approximately 1/2 the memory of `f16` with a very small loss in precision"; `q4_0` approximately 1/4 with "a small-medium loss in precision" |

What this does and does not establish:

- The average cost of 4-bit weights on short-context benchmarks is small, and
  the cost on long-context and multi-step agentic behaviour is larger, more
  variable across models, and partly invisible in the headline score.
- **None of these studies measured GGUF Q4_K_M of Qwen3.6, Gemma 4, Devstral
  Small 2 or gpt-oss.** The size of the effect for the model on disk, on this
  benchmark, is unknown. Measuring it needs two precisions of the same model
  on one runtime (option 3 in section 7).
- Keep the KV cache at f16. By the estimates in 2.2 this card has room for it
  at 65,536 tokens for every candidate except the R1 distillation. At 131,072
  tokens Devstral Small 2 and the R1 distillation do not fit, and Gemma 4 31B
  is at the planning ceiling **[E]**.

---

## 3. Routing into Harbor

Everything below is taken from the installed Harbor 0.28.0 source and from
Harbor's own `harbor agent schema`, `harbor agent auth`, `--print-config` and
`--dry-run` output. The fact-check re-ran the introspection for all 48 agents
(identical output) and the dry runs, and re-read every cited source line.

**Relation to `docs/harbor/agents.md`.** That file appeared at 16:36 on
2026-12-05, after this section had been drafted, and was still being edited
(the copy the fact-check read was modified at 16:46). Its sections 0, 1, 5, 6,
10.4 and 12 were read and this section was aligned with them:

- Same findings, reached independently: Terminus-2 runs the model client on
  the host, needs no native tool calling, sends no sampling parameters by
  default, and assumes a 1,000,000-token context for unknown models; a custom
  base URL may be keyless at preflight; `hosted_vllm/` names must match
  `[A-Za-z0-9._-]{1,64}` and need all four `model_info` fields.
- Adopted from it: select the key with `--api-key-name CB_LOCAL_DUMMY` and a
  placeholder value (its sections 5.3 and 5.4 show that otherwise a developer's
  real OpenAI or Anthropic key is sent to the local endpoint as the bearer
  token); pass the temperature explicitly; bound agent runs with
  `--n-concurrent-agents` rather than only `-n`.
- Added here, resolving items it lists as not verified (its section 12, item
  6): the server's actual address and port on this machine, reachability from
  a container through `host.docker.internal`, the fact that the Harbor process
  in WSL cannot reach that server, and a way around it (3.5).
- Still open in both documents: a keyless OpenAI-compatible call through
  LiteLLM, and any real completion against a local server.

No statement here is known to contradict that file. Where the two overlap on
Harbor behaviour, treat `docs/harbor/agents.md` as the reference.

### 3.1 Where the model call is made

Harbor has two kinds of agent, and they reach a model server by different
network paths:

- **Host-side agents** make the model call from the Harbor process. Terminus-2
  is one: it drives a tmux session in the container but calls the model through
  LiteLLM in the Harbor process (`harbor/agents/terminus_2/terminus_2.py`). The
  trial code states the distinction directly: "Host-side inference does not
  need sandbox egress permissions" (`harbor/trial/trial.py:316`). Here the
  Harbor process runs inside WSL.
- **Installed agents** (subclasses of `BaseInstalledAgent`, for example
  mini-swe-agent, OpenCode, Qwen Code, OpenHands) are installed into the task
  container and call the model from inside it.

### 3.2 Which agents can be pointed at a local endpoint

From `harbor agent auth <name> --json` for all 48 registered agents **[V]**.
This is what each adapter declares; whether each third-party agent then works
well with a local model was not tested **[U]**.

| Group | Agents |
| --- | --- |
| Base URL override, OpenAI Chat Completions format | `terminus-2`, `mini-swe-agent`, `opencode`, `opencode-v2`, `openhands`, `openhands-sdk`, `qwen-coder`, `aider`, `goose`, `swe-agent`, `pi`, `hermes`, `code-puppy`, `computer-1`, `copilot-cli`, `deerflow`, `dspy-rlm`, `fx`, `fx-dev`, `grok-build`, `kimi-cli`, `kimi-code`, `langgraph`, `mcode`, `mimo`, `nemo-agent`, `openclaw`, `strands`, `trae-agent`, `vibe` |
| Base URL override, OpenAI Responses format only | `codex`, `muse-code` |
| Base URL override, Anthropic Messages format only | `claude-code` |
| Base URL override, Google format only | `gemini-cli`, `antigravity-cli`, `antigravity-sdk` |
| No base URL override declared | `acp`, `cline-cli`, `cortex-code`, `cursor-cli`, `devin`, `eve`, `fabric`, `junie`, `kiro-cli`, `rovodev-cli`, `nop`, `oracle` |

Details for the agents most likely to be used. The tool-calling column says
what Harbor's source shows; for the third-party agents it shows nothing either
way, so their entries are unverified (8.2).

| Agent | Runs model calls from | Where the URL is delivered | Passes preflight with no API key? **[V]** | Needs native tool calling from the model? | Installed into the container at setup |
| --- | --- | --- | --- | --- | --- |
| `terminus-2` | Harbor process (WSL) | LiteLLM `api_base` | yes | **No.** It asks for a JSON object in plain text (`templates/terminus-json-plain.txt`) and parses it itself **[V]** | tmux, and asciinema unless `record_terminal_session=false`, through the container's package manager (`tmux_session.py:101-207`) |
| `mini-swe-agent` | container | `OPENAI_BASE_URL`, `OPENAI_API_BASE`, and `-c model.model_kwargs.api_base=…` | no, a key must be present (a dummy passes) | depends on its own config **[U]** | `uv`, a Python build, `mini-swe-agent` with `litellm[mcp]`, plus curl, git and build tools |
| `opencode` | container | generated provider config, `options.baseURL`, `@ai-sdk/openai-compatible` | yes | expected, not checked **[U]** | Node and `opencode-ai` from npm |
| `qwen-coder` | container | `OPENAI_BASE_URL`; run as `qwen --yolo --auth-type openai --model "$OPENAI_MODEL" …` | yes | expected, not checked **[U]** | Node through nvm and `@qwen-code/qwen-code` from npm |
| `openhands` | container | `LLM_BASE_URL` | no, a key must be present (a dummy passes) | not checked **[U]**; the adapter's trajectory code handles runs with and without native function calling (`openhands.py:649`) | `uv`, a Python build and `openhands-ai` |
| `claude-code` | container | `ANTHROPIC_BASE_URL` (Ollama serves `/v1/messages` **[D:ol-anthropic]**) | yes | expected, not checked **[U]** | Claude Code CLI |
| `codex` | container | `OPENAI_BASE_URL`, Responses API (Ollama's `/v1/responses` was "Added in Ollama v0.13.3" and is non-stateful **[D:ol-openai]**) | yes | expected, not checked **[U]** | Codex CLI |

### 3.3 Exact configuration for Terminus-2

Flags and options, all from `harbor agent schema terminus-2` and the source:

```bash
export LITELLM_LOCAL_MODEL_COST_MAP=True      # keep LiteLLM's model table at the bundled copy
export CB_LOCAL_DUMMY=dummy                   # placeholder; the local server ignores it
harbor run -p <task-or-dataset> \
  -a terminus-2 \
  -m openai/<model-id-as-the-server-names-it> \
  --base-url http://127.0.0.1:11435/v1 \
  --api-key-name CB_LOCAL_DUMMY \
  --ak 'model_info={"max_input_tokens":57344,"max_output_tokens":8192,"input_cost_per_token":0,"output_cost_per_token":0}' \
  --ak temperature=1.0 \
  --ak 'llm_call_kwargs={"max_tokens":8192,"seed":20261205}' \
  -n 1
```

This exact argument list, with the smoke task and the model name from section
6, passes `harbor run … --dry-run` ("Dry run OK — 1 trial(s); nothing was run")
with endpoint `http://127.0.0.1:11435/v1` and the key "selected" from
`--api-key-name CB_LOCAL_DUMMY` **[V]**.

Why each part is there:

| Setting | Reason | Evidence |
| --- | --- | --- |
| `-m openai/<id>` | LiteLLM's generic OpenAI-compatible route. Harbor resolves provider `openai`, model `<id>`, and the endpoint given by `--base-url` | **[V]** resolver output and the dry-run table |
| `--base-url …/v1` | Without it Harbor infers `https://api.openai.com/v1`, and with no key in the environment preflight stops with `MissingModelCredentialError` ("no nonempty model API key selected") **[V]**. With a real key in the environment the request, prompt included, would presumably go to that third party **[U]** | **[V]**, **[U]** |
| `--api-key-name CB_LOCAL_DUMMY` | Selects the key explicitly, ahead of every `--ae` and ambient candidate, and fails closed: with the variable unset the dry run stops with "Environment variable 'CB_LOCAL_DUMMY' selected by --api-key-name is not set" **[V]**. Without an explicit selection, an `OPENAI_API_KEY` in the environment is the key Harbor selects for the local endpoint **[V]** (dry run with a dummy ambient value; `docs/harbor/agents.md` 5.4). A forgotten `--base-url` should then fail with an authentication error at the public endpoint instead of spending money **[U]**. Preflight also passes with no key at all **[V]**, but whether the client underneath sends a keyless request is not verified **[U]**. `--ae OPENAI_API_KEY=<placeholder>` was checked as an alternative and is also selected ahead of ambient values **[V]** | **[V]**, **[U]** |
| `--ak temperature=1.0` | Nothing is sent unless it is given; stating it puts the value in the job configuration instead of leaving it to the server. 1.0 is both the vendor's setting for "Thinking mode for general tasks" **[D:q36-35]** and this build's server default **[V]**. The card lists a second setting for "precise coding tasks (e.g. WebDev)": temperature 0.6 with presence_penalty 0.0 **[D:q36-35]** | source; **[V]** |
| `model_info.max_input_tokens` | **Mandatory in practice.** For a model LiteLLM does not know, `get_model_context_limit()` returns `fallback_context_limit = 1000000` (`llms/lite_llm.py:174`). Terminus-2 summarizes when `limit - tokens < 8000`, which would never happen before the server's real limit | **[V]** fresh process: `context_limit=1000000` without, `57344` with |
| The value 57,344 | Server context 65,536 minus 8,192 reserved for the reply. Harbor counts tokens with LiteLLM's fallback tokenizer, which returned the same count for this model name as for `gpt-4o`, so the count is approximate and needs a margin | **[V]** for the tokenizer fallback; the margin is a judgement |
| `llm_call_kwargs.max_tokens` | Harbor sends no output limit on the Chat Completions path by default; a thinking model could then run to the end of the context. A reply cut at the limit raises `OutputLengthExceededError` (`lite_llm.py:451`), which Terminus-2 handles by asking the model to re-issue the request in smaller pieces | source; behaviour with this model **[U]** |
| `llm_call_kwargs.seed` | Forwarded by LiteLLM on this route together with `temperature`, `top_p`, `max_tokens`, `presence_penalty`, `reasoning_effort` and `extra_body` | **[V]** offline, `litellm.get_optional_params`, LiteLLM 1.112.2 |
| `-n 1` | One trial at a time unless the server has more than one slot (3.7) | **[D:ol-faq]** Ollama default is one slot on this backend |

Further facts worth knowing:

- The remaining sampling parameters (top_p 0.95, top_k 20, min_p 0,
  presence_penalty 1.5, repeat_penalty 1 **[V]**) are not sent and come from
  the model's entry on the server. `top_p` and `presence_penalty` can be sent
  through `llm_call_kwargs`; `top_k` is not among the request fields Ollama
  lists for its OpenAI-compatible API **[D:ol-openai]** and can only be set on
  the server.
- `--ak api_base=<url>` is an equivalent way to give the URL **[V]**.
- `hosted_vllm/<id>` cannot be used with an Ollama name that contains a colon:
  Harbor rejects `hosted_vllm/qwen3.6:latest` because the name must match
  `^[A-Za-z0-9._-]{1,64}$` (`llms/utils.py:93`) **[V]**. The rejection is a
  `ValueError` raised when the LLM client is constructed at trial start.
  `--dry-run` does not catch it: the same arguments end with "Dry run OK"
  **[V]**. A colon-free alias works, and `hosted_vllm/` additionally requires
  all four `model_info` fields, which is likewise checked only at construction
  **[V]**.
- `ollama_chat/<id>` with a base URL without `/v1` also resolves **[V]** and
  maps `reasoning_effort: none` to `think: false`, but it drops
  `presence_penalty` **[V]**. The OpenAI-compatible route is preferred because
  the same job configuration then works against llama.cpp or vLLM.
- Context overflow: Harbor raises its own `ContextLengthExceededError` when
  LiteLLM classifies the server's error as a context-window error, or when a
  bad-request message contains one of a fixed list of phrases
  (`lite_llm.py:648-707`). The installed LiteLLM's list includes llama.cpp's
  "exceeds the available context size" **[V]**. What Ollama 0.40.19
  returns when a prompt exceeds the context is not documented on its API
  pages **[D:ol-errors]** and was not tested **[U]**; the first experiment
  includes a probe.
- Do not enable `use_responses_api` against Ollama: Terminus-2 chains requests
  with a previous response ID, and for Ollama's Responses endpoint "Only the
  non-stateful flavor is supported" **[D:ol-openai]**.
- `collect_rollout_details` needs log-probabilities, which Ollama's
  Chat Completions endpoint does not list as supported **[D:ol-openai]**.
  Ollama's native `/api/chat` endpoint does document `logprobs`
  **[D:ol-chat]**, but the OpenAI-compatible route recommended here does not
  go through it.
- Terminus-2 caps every command wait at 60 seconds
  (`terminus_2.py:1400`); that is independent of model speed.

### 3.4 Exact configuration for agents that run inside the container

```bash
export LITELLM_LOCAL_MODEL_COST_MAP=True
export CB_LOCAL_DUMMY=dummy
harbor run -p <task-or-dataset> \
  -a mini-swe-agent \
  -m openai/<model-id-as-the-server-names-it> \
  --base-url http://host.docker.internal:11434/v1 \
  --api-key-name CB_LOCAL_DUMMY \
  -n 1
```

- This argument list passes `--dry-run` for `mini-swe-agent` **[V]**. For
  `opencode`, `qwen-coder` and `openhands` the same base URL and a placeholder
  key resolve and pass preflight in Harbor's resolver **[V]** (the first draft
  checked this with the placeholder supplied through `--ae OPENAI_API_KEY`,
  the fact-check with `--api-key-name`).
- For `claude-code` use `-m <model-id>` and
  `--base-url http://host.docker.internal:11434` (no `/v1`); the resolver then
  targets `ANTHROPIC_BASE_URL` **[V]**. Ollama's Anthropic-compatible endpoint
  does not support `tool_choice`, prompt caching or token counting
  **[D:ol-anthropic]**. `docs/harbor/agents.md` 5.5 has the full variable
  mapping.
- Ollama's Chat Completions endpoint does not support `tool_choice`,
  `logprobs`, `n`, `logit_bias` or `user` **[D:ol-openai]**. An agent that
  forces a tool with `tool_choice` will not get what it asked for.
- These agents rely on the server's tool-call parser. With Ollama that is its
  own `qwen3.5` parser **[V]**, not the `qwen3_coder` parser the vendor names
  for vLLM **[D:q36-35]**.
- The context size cannot be set through the OpenAI-compatible API ("The OpenAI
  API does not have a way of setting the context size for a model"
  **[D:ol-openai]**). Set it on the server (section 6, step 0.2).
- Each trial installs the agent into the container at setup, which downloads
  packages from the internet (for mini-swe-agent: the `uv` installer, a Python
  build, PyPI packages, and OS packages for git, curl and build tools,
  `mini_swe_agent.py:742`). Those are ordinary Harbor downloads, not model
  downloads, and they need the task's network policy to allow them.

### 3.5 Network paths

Probed on 2026-12-05 with `GET /api/version` only, which loads nothing **[V]**:

| From | To | Result |
| --- | --- | --- |
| Windows | `127.0.0.1:11434` | `{"version":"0.40.19"}` |
| WSL distro | `127.0.0.1:11434` | connection refused |
| WSL distro | WSL default gateway, port 11434 | timed out |
| WSL distro | `host.docker.internal:11434` | no connection. In the fact-check the name resolved there to a private address that is not one of the Windows host's current addresses, and the attempt ended with "No route to host" after about 3 s. The first draft recorded "connection refused" and described the address as the host's LAN address; neither detail could be reproduced |
| Container on the default bridge network | `host.docker.internal:11434` | `{"version":"0.40.19"}` (repeated at 17:04 from the `ubuntu` image) |
| Container | `gateway.docker.internal:11434` | no connection (first draft's probe; not repeated) |
| WSL distro | `127.0.0.1:11435`, published by a relay container that forwards to `host.docker.internal:11434` | `{"version":"0.40.19"}`, and `/v1/models` lists the model (version repeated at 17:04 and 17:11, model list at 17:11) |

So:

- **Installed agents need no network setup.** Use
  `http://host.docker.internal:11434/v1`. Docker documents the name as one
  that "Resolves to the internal IP address of your host" **[D:dk-net]**. The
  probe was made from a plain container; that the name also works inside a
  Harbor-managed task container was not tested **[U]**.
- **Terminus-2 needs a path from WSL to the Windows loopback.** The options:

| Option | Changes | Status |
| --- | --- | --- |
| **A. Relay container** (recommended) | None to Windows, WSL or Docker settings. One extra container from an image already on disk, running a 54-line Perl script that uses only modules in the base image, published on `127.0.0.1:11435`. Checked with `debian:bookworm-slim` (first draft; that image has since left the local store) and with `ubuntu@sha256:168a88cc…c391` (fact-check; Perl 5.38.2 with `IO::Socket::IP`, `IO::Select` and `POSIX`) | Reachability verified end to end **[V]**. Not yet exercised with a real completion, and behaviour for a single request lasting many minutes is untested **[U]** |
| B. Ollama on all interfaces | Windows user variable `OLLAMA_HOST=0.0.0.0:11434` and a restart of Ollama **[D:ol-faq]**, which is expected to install the pending update (1.4); then use the WSL default-gateway address, which can change across restarts. Exposes an unauthenticated API to the LAN unless the Windows firewall is scoped, and may need an inbound firewall rule, which needs administrator rights | Not tested **[U]** |
| C. Mirrored WSL networking | `networkingMode=mirrored` in `%UserProfile%\.wslconfig` and `wsl --shutdown`; then `127.0.0.1` reaches Windows servers **[D:ms-net]**. Changes networking for the whole evaluation stack and restarts WSL and Docker | Not tested **[U]**; conflicts with keeping local inference separate from the core infrastructure |
| D. Model server inside WSL | A runtime install (section 7) and, for stock llama.cpp, a standard GGUF download | Not tested **[U]** |

The relay script is in Appendix A. It currently lives in
`.scratch/loc/relay/relay.pl`, which is git-ignored scratch space; give it a
permanent home if this route is adopted. Local images are not stable state on
this shared machine, as the disappearance of `debian:bookworm-slim` during the
afternoon showed: check that the relay image is present immediately before
use. With `--pull=never` a missing image makes the start fail; it never causes
a download **[V]**.

### 3.6 Interaction with task network policies

- If a task restricts the agent phase (`no-network` or `allowlist`), Harbor
  adds the inference host to the allowlist automatically for installed agents
  (`trial/trial.py:307-363`, `trial/network_policy.py`, `add_inference_hosts`).
  For `host.docker.internal` that host is added as a name.
- "An explicit run-specific list replaces automatic inference additions"
  (`trial/trial.py:307`): if `--allow-agent-host` is used, include the model
  host in it.
- Host-side agents are unaffected by the container's network policy for their
  model calls.
- Whether the Docker egress-control sidecar forwards traffic to
  `host.docker.internal` when a task is restricted was not tested **[U]**. The
  smoke task used below has a public policy.
- A related limit, noted by another work stream in the smoke task's
  `task.toml`: Harbor's egress control cannot be enforced on this WSL2 kernel,
  and Harbor aborts a job that declares a restricted policy. Two facts are
  consistent with that: the sidecar's nftables rules use
  `fib daddr type local` in an `inet` table
  (`environments/docker/harbor-docker-egress-control-sidecar/bin/network-policy`),
  and this kernel's configuration has `CONFIG_NFT_FIB` and
  `CONFIG_NFT_FIB_IPV4` but no `CONFIG_NFT_FIB_INET` entry **[V]**. The abort
  itself was not observed for this document **[U]**. If it holds,
  restricted-policy tasks cannot run here with any model, local or not.

### 3.7 Concurrency

- **Server slots.** With `OLLAMA_NUM_PARALLEL` unset, this backend serves one
  request at a time ("other backends default to 1" **[D:ol-faq]**; `-np 1` in
  the log **[L]**). Further requests queue, up to 512 **[D:ol-faq]**.
- **Harbor default is four concurrent trials** (`-n/--n-concurrent`, default
  4), and a request waiting in the server's queue still consumes the trial's
  agent timeout. The knob that matches server slots is the agent-run cap:
  `--n-concurrent-agents K`, or `n_concurrent` on the agent entry in a job
  file, with `concurrency_group` to share one cap between several local-model
  agent entries. `-n` bounds whole trials including image builds and
  verification and may stay higher (`docs/harbor/agents.md` 10.4). **Set the
  agent-run cap to the number of server slots.** For a single smoke trial
  `-n 1` is enough.
- **Context per slot.** In Ollama "Parallel request processing for a given
  model results in increasing the context size by the number of parallel
  requests" **[D:ol-faq]**: each slot gets the configured context and memory
  grows with slots times context. For the model on disk the table in 2.3
  applies: two or four slots of 65,536 tokens fit **[E]**. For a dense model
  the same choice costs far more: at 64 KiB per token, Qwen3.6-27B needs 4 GiB
  of KV cache per 65,536-token slot **[E]**. In a stock llama.cpp server the
  slot count defaults to automatic and the KV buffer is shared across slots
  **[D:lc-server]**; set `-np` and `-c` explicitly and read the per-slot
  figure back from the server.
- **Interleaving conversations on one slot** can force the server to re-read a
  conversation's prompt each time it switches. The runner keeps a host-memory
  prompt cache ("size limit: 8192 MiB") that is meant to avoid this **[L]**;
  how well it works for this model was not measured **[U]**. Worst case, at the
  logged 3,364 tokens per second, a 50,000-token prompt costs about 15 s per
  switch **[E]** (50,000 / 3,364). One more reason to keep agent runs equal to
  slots.
- **Throughput with several slots** was not measured **[U]**. The 0.40.15
  release notes say "Recurrent and vision GGUF models can now serve more than
  one request at a time" **[D:ol-rel]**. The model on disk has both recurrent
  state and a vision tower **[L]**, so that note presumably covers it **[U]**.
- **Keep-alive.** "By default models are kept in memory for 5 minutes before
  being unloaded" **[D:ol-faq]**. A trial that spends longer than that in one
  command would trigger a reload (7 to 16 s **[L]**), but Terminus-2 never
  waits more than 60 s per command.

---

## 4. Reproducibility record

Write one record per job, next to the Harbor job directory. Capture the server
state both before the first trial and after the last one; a difference between
the two (version, digest, processor split) invalidates the job.

| Field | Example for the model on disk | Where it comes from |
| --- | --- | --- |
| Model name as requested | `cb-qwen36-35b-a3b-q4km-c64k` | job configuration |
| Upstream model | Qwen3.6-35B-A3B | model card |
| Manifest digest | `07d35212591f…28522` for the base entry; the derived entry has its own | `ollama list`, `/api/tags` |
| Weights blob hash | `sha256-f5ee307a…8dcf2d` | `ollama show --modelfile`, `FROM` line |
| Registry tag the digest corresponds to | `qwen3.6:35b-a3b-q4_K_M`, not the current `latest` | registry tags page and manifest |
| Quantization | Q4_K_M, GGUF file type 15, 5.19 bits per weight | `/api/show`, load log |
| Parameter count | 35,951,822,704 | `/api/show` |
| Licence | Apache-2.0 | `/api/show` |
| Runtime and version | Ollama 0.40.19, Windows | `/api/version` |
| Engine underneath | bundled `llama-server.exe` and its build line; backend library `cuda_v13` | server log |
| Context length per slot, slots | 65,536; 1 | `ollama ps` `CONTEXT`, `/api/ps` `context_length`, log `n_ctx_slot` |
| KV cache type, flash attention, batch | f16; auto (enabled); 512 | server configuration and load log |
| Processor split | `100% GPU` | `ollama ps` |
| VRAM used | `size_vram` from `/api/ps` **[D:ol-ps]**, plus `nvidia-smi` before and after load | `/api/ps`, `nvidia-smi` |
| Prompt renderer and tool parser | `qwen3.5` / `qwen3.5` | `/api/show` |
| Thinking | model default (on), or the `reasoning_effort` sent | `/api/show`, job configuration |
| Sampling actually in force | temperature, top_p, top_k, min_p, presence_penalty, repeat_penalty; say for each whether the client sent it or the server default applied | job configuration, `/api/show` parameters |
| Key selection | `--api-key-name CB_LOCAL_DUMMY` (placeholder), and confirmation that no provider key was in the environment | `--dry-run` auth table |
| Seed | `20261205` | job configuration |
| Output limit | `max_tokens` 8,192 | job configuration |
| Context told to Harbor | `model_info.max_input_tokens` 57,344 | job configuration |
| Agent and version | terminus-2 2.0.0, parser `json` | Harbor result |
| Harbor, LiteLLM | 0.28.0, 1.112.2, `LITELLM_LOCAL_MODEL_COST_MAP=True` | `importlib.metadata` |
| Network path | relay container, image digest, script hash | `docker inspect`, `sha256sum` |
| GPU, VRAM | NVIDIA GeForce RTX 5090, 32,607 MiB | `nvidia-smi` |
| Driver | 621.24 (Windows), CUDA UMD 13.5 | `nvidia-smi` on Windows |
| OS, WSL, Docker | Windows build, WSL kernel 6.6.87.2, Docker 29.9.2 | `wsl --version`, `docker version` |
| Server environment | every `OLLAMA_*` variable, or "none set" | Windows environment |
| Concurrency | Harbor `-n` and `--n-concurrent-agents`; server slots | job configuration, server |
| Per-trial measurements | prompt and completion tokens, model time, tokens per second, number of summarizations, any truncation or context error | Harbor trajectory, server log |
| Timeouts | task values and any multiplier | job configuration |

Commands that capture most of this from the WSL shell (all read-only; `ollama.exe`
is the Windows client reached through WSL interop **[V]**):

```bash
ollama.exe --version; ollama.exe list; ollama.exe ps
ollama.exe show --modelfile <model>
curl -s http://127.0.0.1:11435/api/ps          # through the relay
nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used --format=csv
python -c "import importlib.metadata as m; print(m.version('harbor'), m.version('litellm'))"
harbor run <same arguments as the job> --print-config
```

Three rules follow from sections 1.4 and 2.3:

- **Never identify a model by a tag alone.** `latest` has already moved. Use the
  digest.
- **Never run `ollama pull` on a model that results depend on.** It would
  replace the build on disk with whatever the tag points to now, and download
  about 23 GB.
- **Never quit and restart the Ollama app in the middle of a series of runs**
  unless a runtime upgrade is intended: a start with a downloaded update
  installs it **[L]**.

Seeds make a run repeatable in intent, not bit-identical in fact. Ollama says a
fixed seed "will make the model generate the same text for the same prompt"
**[D:ol-modelfile]**; llama.cpp notes that with prompt caching "the logits are
**not** guaranteed to be bit-for-bit identical for different batch sizes"
**[D:lc-server]**; vLLM "does not guarantee the reproducibility of the results
by default" and only "when it runs on the same hardware and the same vLLM
version" **[D:vllm-repro]**. Measure repeatability (section 6, step 0.4) and
report it; do not assume it.

---

## 5. Scientific caveats

### 5.1 Why a local quantized result is not the model's result

A local run differs from a full-precision or API-served run of the "same" model
in at least seven ways, each of which can move a score on its own:

1. **Weights.** The model on disk stores about 5.19 bits per weight instead of
   16 **[L]**. The literature in 2.6 shows effects that are small on average,
   larger for long inputs and multi-step tool use, model-dependent, and
   sometimes hidden behind an unchanged headline score.
2. **Prompt rendering and tool-call parsing.** Ollama renders prompts and
   parses tool calls with its own code for this model **[V]**, not with the
   chat template and parsers the vendor specifies for its reference stack
   **[D:q36-35]**.
3. **Context length.** The vendor's Terminal-Bench figure used a 256K context
   and the card advises at least 128K **[D:q36-35]**; this machine defaults to
   32,768 **[L]** and the experiment below proposes 65,536. A shorter context
   means earlier and more frequent summarization in Terminus-2, which changes
   what the agent knows.
4. **Sampling.** Server-side defaults (here temperature 1, top_k 20,
   presence_penalty 1.5 **[V]**) apply to every parameter the client does not
   send, and they differ between runtimes.
5. **Speed against wall-clock limits.** Task and agent timeouts are wall-clock.
   A slower or queued local model completes fewer steps before the limit. A
   score then partly measures the workstation.
6. **Non-determinism.** Even with a seed, results are not guaranteed to repeat
   across batch shapes, slot counts, hardware or runtime versions
   **[D:lc-server]** **[D:vllm-repro]**.
7. **Build drift.** The runtime updates itself and tags move (1.4, 2.3).

Two consequences specific to this study:

- The vendor's published Terminal-Bench 2.0 number for this model family was
  produced with the same harness family (Harbor, Terminus-2) **[D:q36-35]**.
  That makes it tempting to treat it as a reference value for a local run. It
  is not: precision, serving stack, context, timeout, machine size and the
  number of runs all differ or are unstated. A gap between a local score and
  the published one cannot be attributed to any single cause.
- A local model is still useful for things that do not depend on absolute
  capability: exercising the full pipeline with a real model at no cost,
  estimating run-to-run variance from many repeated samples, checking task
  timeouts and instructions, and (with one extra download) measuring how
  sensitive this benchmark is to quantization.

### 5.2 How to label local results

- **Name the full condition, every time.** Minimum label:
  `Qwen3.6-35B-A3B (Q4_K_M GGUF, Ollama 0.40.19, 64k context, local RTX 5090)`.
  Short form for narrow columns: `Qwen3.6-35B-A3B @Q4_K_M/local`, with the full
  form in the caption.
- **Never use the bare model name** for a quantized local run, in a table, a
  figure legend or running text.
- **Keep local rows apart.** Put them in their own block of a table, headed
  "Local, quantized: not comparable with the rows above", or in a separate
  table. Do not sort them into a ranking with API-served models.
- **Do not place vendor-reported numbers beside local ones** as if they
  measured the same thing. If a vendor number is cited, give its conditions
  and say that the local condition differs.
- **In text, say what was run**: "a 4-bit quantized build of Qwen3.6-35B-A3B
  served locally", not "Qwen3.6".
- **Report the things that differ**: quantization, runtime and version, context
  length, sampling and seed, tokens per second, the timeout values, and the
  number of repeated samples.
- **State the direction of the claim.** A local result supports statements
  about that configuration. It does not support "the model can" or "the model
  cannot".
- **Mark any run with an anomaly as invalid** (processor split other than
  100% GPU, version change during the job, truncation or context errors) and
  keep its score out of the results.
- **The same rules apply to builds whose vendor says quantization costs
  little** (Gemma 4 QAT) **or whose reference weights are already 4-bit**
  (gpt-oss): the runtime, parser, context and sampling still differ, so the
  result is still labelled as a local condition.

---

## 6. Local inference smoke check and Harbor dry run

Goal: confirm, with the model already on disk, that the server loads it on the
GPU at the requested context and that Harbor resolves the route to it, and
collect the first real numbers for VRAM, speed, repeatability and overflow
behaviour.

The first experiment is **Stage 0 plus the Harbor dry run**. Neither downloads
anything, of any kind; the reasons are given step by step below. **Stage 1**,
one real Harbor trial, is the follow-up. It downloads no model, no runtime and
no image, but it is not download-free: Terminus-2 installs tmux and asciinema
in the task container from Ubuntu's package mirrors. It is listed separately
so that it can be approved separately.

What has already been checked for these commands: the relay start block of
step 0.1 was run as written at 17:11 on 2026-12-05 (only its `mkdir` line was
left out), followed by `GET /api/version` and `GET /v1/models` through the
relay and by the relay's teardown line **[V]**; `ollama.exe --version`, `list`
and `ps` from the WSL shell **[V]**; both `harbor run` argument lists with
`--print-config` and with `--dry-run`, which runs preflight and ends with
"Dry run OK — 1 trial(s); nothing was run" **[V]** (the only difference from
the commands below was the output directory). Everything that touches the
model is untested by design: `/api/create`, every completion request and every
trial.

### Why the first experiment downloads nothing

| Step | What could be downloaded | Why it is not |
| --- | --- | --- |
| 0.1 relay | the container image | `--pull=never`: when the image is missing Docker stops with "No such image" instead of pulling. The fact-check ran exactly that case with `debian:bookworm-slim` after it had gone: exit code 125, nothing fetched **[V]**. The script uses only Perl modules that are in the image **[V]** |
| 0.2 derived model | the base model, about 23 GB | Ollama pulls the base of a `create` only when its manifest is missing locally: `parseFromModel` calls `PullModel` on `os.ErrNotExist` and otherwise reuses the local layers **[D:ol-src]** (source at the tag of the installed version). `qwen3.6:latest` is present **[V]**. The step checks the name first and streams the status lines, so a pull would show at once |
| 0.3 to 0.5 | nothing | plain requests to the local server; the cloud stub is never named |
| dry run | task or agent downloads | `--dry-run`: "Validate config, preflight, and task metadata without downloading tasks, cloning repositories, or running trials" (`harbor run --help`) **[V]**. It also creates no job directory **[V]** |

One download can still happen on this machine while the experiment runs, and
the experiment does not cause it: the Ollama app checks for a new release every
hour and fetches the installer, about 2 GB, on its own (1.4) **[L]**.

### What you would be approving

For the first experiment (Stage 0 and the dry run):

1. **Timing.** Run only after the team taking timing measurements has finished:
   this loads about 23 GiB onto the GPU and uses it for a few minutes.
2. **One new entry in the Ollama model store** (a small manifest under
   `%USERPROFILE%\.ollama\models`, outside the repository). It references the
   weights already on disk.
3. **One relay container** from an image that is already on disk.
4. **No money, no download, no installation, no settings change.** No prompt
   leaves the machine, provided the cloud stub `gpt-oss:120b-cloud` is never
   named; every command below names the local model explicitly.
5. **Leaving the Ollama app running.** The first draft offered a restart as an
   option, to obtain a fresh log. It is not needed: the log of the running
   instance already shows that CUDA discovery succeeded **[L]**. It would also
   change the runtime: at both earlier starts with a downloaded update the app
   installed it **[L]**, so a restart is expected to replace 0.40.19 with
   0.40.21 **[U]**.

For Stage 1, in addition:

6. **One Harbor trial** on `tasks/smoke/hello-smoke`. The trial builds the
   task image from `ubuntu:24.04` pinned by digest. That image is on disk with
   the pinned digest **[V]**, so no pull is expected; whether the build
   contacts the registry anyway was not tested **[U]**.
7. **A package download inside the task container.** The base image has no
   tmux. When tmux or asciinema is missing, Terminus-2 runs `apt-get update`
   and `apt-get install -y tmux asciinema` in the agent container
   (`agents/terminus_2/tmux_session.py:145-149`, `:289`) **[V]**, as it does in
   any trial on a bare image. `--ak record_terminal_session=false` limits this
   to tmux. The size of the download was not measured **[U]**. Nothing is
   installed on the host, and the container is discarded afterwards.

### Expected resource use

| Resource | Expectation | Basis |
| --- | --- | --- |
| VRAM | about 23.2 to 23.4 GiB at a 65,536 context, on top of about 1.9 GiB of desktop use | **[E]** table in 2.3 |
| Load time | 7 to 16 s in the four completed loads on 2026-11-25; the first attempt that day was still loading after 32 s | **[L]**, under 0.40.16 and 0.40.18 |
| Windows RAM | 320 MiB of host buffers were logged, plus file cache for a 24 GB file. The runner's prompt cache may grow to its limit of 8,192 MiB, and the log shows context checkpoints of 62.8 MiB each, up to 32 per slot, which are believed to be held in host memory **[U]** | **[L]**, **[U]** |
| WSL RAM | unaffected by the model; only the task containers (hello-smoke caps at 1 CPU, 1,024 MB) | task configuration |
| Disk | a few kilobytes for the new manifest; job output under `.scratch/jobs` | |
| Speed | about 150 tok/s generation at short context under 0.40.18; unknown at long context and under 0.40.19 | **[L]**, **[U]** |
| Duration | Stage 0: a few minutes. Stage 1: dominated by image build and tmux installation; the task itself should need two to four model turns | **[E]** |

### Stage 0: server-only probes (no Harbor)

Run from the repository root in the WSL shell after `source scripts/env.sh`.

```bash
# 0.1 Relay. The image must already be on disk; --pull=never makes the start
#     fail instead of fetching anything if it is not.
RELAY_IMAGE=ubuntu@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
docker image inspect "$RELAY_IMAGE" --format 'relay image on disk: {{.Id}}' || echo "STOP: relay image not on disk"
docker run -d --rm --pull=never --name cb-local-llm-relay \
  -p 127.0.0.1:11435:11435 \
  -e LISTEN_PORT=11435 -e TARGET_HOST=host.docker.internal -e TARGET_PORT=11434 \
  -v "$PWD/.scratch/loc/relay/relay.pl:/relay.pl:ro" \
  "$RELAY_IMAGE" perl /relay.pl
LLM=http://127.0.0.1:11435
M=cb-qwen36-35b-a3b-q4km-c64k
mkdir -p .scratch/local-models
sleep 2
curl -s $LLM/api/version; echo
ollama.exe ps                       # must list nothing
nvidia-smi --query-gpu=memory.used,memory.free --format=csv
```

The relay image is the base image the smoke task pins, so Stage 1 needs it on
disk as well. Any other local image that contains Perl with `IO::Select` and
`POSIX` would do.

```bash
# 0.2 Derived model with a 65,536-token context. Same weights blob, new manifest.
ollama.exe list | grep -F "qwen3.6:latest" || echo "STOP: base model not listed under this name"
curl -sN $LLM/api/create \
  -d "{\"model\":\"$M\",\"from\":\"qwen3.6:latest\",\"parameters\":{\"num_ctx\":65536}}"; echo
ollama.exe list                     # new entry, same 23 GB size, created just now
ollama.exe show $M                  # expect num_ctx 65536 and capabilities tools, thinking
```

The request uses the documented fields of the create API (`model`, `from`,
`parameters`; `stream` defaults to true) **[D:ol-create]**. It streams one
JSON status line per step and should finish with `{"status":"success"}` within
a second or two. If any line contains `pulling`, press Ctrl-C at once: it
would mean a download, which this experiment excludes. (The first draft sent
`"stream": false`, which returns one line at the end and would have hidden
such a status until the download was over.)

```bash
# 0.3 First request. This is the step that loads the model.
cat > .scratch/local-models/req.json <<EOF
{"model": "$M", "seed": 20261205, "temperature": 0, "max_tokens": 512,
 "messages": [{"role": "user", "content": "Reply with the single word: ready"}]}
EOF
curl -s $LLM/v1/chat/completions -H "Content-Type: application/json" \
  -d @.scratch/local-models/req.json | tee .scratch/local-models/probe1.json; echo
ollama.exe ps                       # PROCESSOR must be 100% GPU, CONTEXT 65536
nvidia-smi --query-gpu=memory.used,memory.free --format=csv
```

Pass criteria for 0.3: HTTP 200 with a `usage` block; `100% GPU`; context
65,536; a VRAM increase of roughly 22 to 24 GiB (the estimate is 23.2 to
23.4 GiB). Record the actual figure; it replaces the estimate. Thinking is on
by default, so if `content` comes back empty with `finish_reason` `length`,
the 512 tokens went into reasoning: raise `max_tokens` in `req.json` and send
the request again before going on to 0.4.

```bash
# 0.4 Repeatability: the same request twice more, then compare the three answers.
for i in 2 3; do
  curl -s $LLM/v1/chat/completions -H "Content-Type: application/json" \
    -d @.scratch/local-models/req.json > .scratch/local-models/probe$i.json
done
python - <<'PY'
import json
runs = [json.load(open(f".scratch/local-models/probe{i}.json")) for i in (1, 2, 3)]
texts = [r["choices"][0]["message"].get("content") for r in runs]
print("identical answers:", len(set(texts)) == 1)
for r in runs:
    print(r["usage"])
PY
```

Reading 0.4: identical answers are the hoped-for outcome at temperature 0 with
a fixed seed. Differing answers are not a failure of the setup, but they must
be reported, and they bound how far a seed can be relied on (section 4).

```bash
# 0.5 Overflow behaviour: a prompt well beyond 65,536 tokens (405,000 characters of
#     filler, on the order of 100,000 tokens; the exact count comes back in "usage").
python - <<'PY'
import json
body = {"model": "cb-qwen36-35b-a3b-q4km-c64k", "temperature": 0, "max_tokens": 64,
        "messages": [{"role": "user", "content":
            "The marker is ZEBRA-4417.\n" + "lorem ipsum dolor sit amet " * 15000
            + "\nWhat was the marker on the first line?"}]}
json.dump(body, open(".scratch/local-models/overflow.json", "w"))
PY
curl -s -o .scratch/local-models/overflow_out.json -w "http=%{http_code}\n" \
  $LLM/v1/chat/completions -H "Content-Type: application/json" \
  -d @.scratch/local-models/overflow.json
python -c "import json; d=json.load(open('.scratch/local-models/overflow_out.json')); print(d.get('error') or (d['usage'], d['choices'][0]['message'].get('content')))"
```

Reading 0.5: an HTTP 400 with a context-size message means Harbor's overflow
handling can fire. An HTTP 200 whose `usage.prompt_tokens` is at or below
65,536 and whose answer does not contain the marker means the server silently
dropped the start of the prompt; in that case the `model_info` margin in
Stage 1 is the only protection and must not be relaxed.

### Harbor dry run (part of the first experiment; nothing is executed)

```bash
export LITELLM_LOCAL_MODEL_COST_MAP=True
export CB_LOCAL_DUMMY=dummy
env | grep -c -E '^(OPENAI|ANTHROPIC)_(API_KEY|AUTH_TOKEN|BASE_URL|API_BASE)='   # expect 0
harbor run -p tasks/smoke/hello-smoke \
  -a terminus-2 -m openai/cb-qwen36-35b-a3b-q4km-c64k \
  --base-url http://127.0.0.1:11435/v1 \
  --api-key-name CB_LOCAL_DUMMY \
  --ak 'model_info={"max_input_tokens":57344,"max_output_tokens":8192,"input_cost_per_token":0,"output_cost_per_token":0}' \
  --ak temperature=1.0 \
  --ak 'llm_call_kwargs={"max_tokens":8192,"seed":20261205}' \
  -n 1 -k 1 -o .scratch/jobs --job-name local-smoke-terminus2-qwen36-q4km-c64k \
  --dry-run
```

Expected: the auth table with endpoint `http://127.0.0.1:11435/v1`, the key
"selected" from `--api-key-name CB_LOCAL_DUMMY`, and the line "Dry run OK — 1
trial(s); nothing was run" **[V]**.

### Smoke check results

On 2026-12-07, Ollama 0.40.19 loaded Qwen3.6 Q4_K_M using alias
`cb-qwen36-35b-a3b-q4km-c64k:latest` (`ca6a412929ae`). The alias references
the installed weights (`07d35212591f`). Ollama reported 100% GPU placement
and a configured context of 65,536 tokens. Total GPU memory in use rose from
2,817 MiB to 27,286 MiB.

All three short requests produced `ready` with seed 20261205, temperature 0,
and a 512-token output limit. The cold request took 21.744 s and the two warm
requests took 0.641 s and 0.633 s. Each reported 17 prompt tokens and 131
completion tokens.

The oversized prompt returned HTTP 200 with 32,770 reported prompt tokens
and exhausted its 64-token output limit with an empty answer. A follow-up
prompt recovered its first-line marker through both APIs, at 45,040 prompt
tokens through the OpenAI-compatible endpoint and 45,042 through native
Ollama chat. The Harbor configuration above specifies a 57,344-token input
limit and an 8,192-token output limit.

The loopback relay listed the local alias and Harbor passed Terminus-2
preflight for one dry-run trial. The relay was stopped and the model
was unloaded after verification.

### Stage 1 (follow-up; needs its own approval): one Harbor trial

The same command without `--dry-run`. This is the step that downloads tmux and
asciinema into the task container (items 6 and 7 above).

```bash
export LITELLM_LOCAL_MODEL_COST_MAP=True
export CB_LOCAL_DUMMY=dummy
env | grep -c -E '^(OPENAI|ANTHROPIC)_(API_KEY|AUTH_TOKEN|BASE_URL|API_BASE)='   # expect 0
harbor run -p tasks/smoke/hello-smoke \
  -a terminus-2 -m openai/cb-qwen36-35b-a3b-q4km-c64k \
  --base-url http://127.0.0.1:11435/v1 \
  --api-key-name CB_LOCAL_DUMMY \
  --ak 'model_info={"max_input_tokens":57344,"max_output_tokens":8192,"input_cost_per_token":0,"output_cost_per_token":0}' \
  --ak temperature=1.0 \
  --ak 'llm_call_kwargs={"max_tokens":8192,"seed":20261205}' \
  -n 1 -k 1 -o .scratch/jobs --job-name local-smoke-terminus2-qwen36-q4km-c64k
ollama.exe ps                       # still 100% GPU, same context
curl -s $LLM/api/version; echo      # same version as before the job
```

Pass criteria: the trial finishes with reward 1 (the task's oracle scores 1 and
its do-nothing agent scores 0, per the task's README); the trajectory shows the
model's replies were parsed as JSON without repeated parser errors; token
counts are non-zero; the server state after the job equals the state before it.
A reward of 0 with clean logs is also informative, but should be read against
5.1 before concluding anything about the model.

Temperature is sent explicitly as 1.0 and thinking stays on; both match the
vendor's general settings and this build's server defaults. At that
temperature a single trial is a noisy observation; it is a smoke test, not a
measurement.

### Stage 2 (optional): the same task through the in-container path

```bash
harbor run -p tasks/smoke/hello-smoke \
  -a mini-swe-agent -m openai/cb-qwen36-35b-a3b-q4km-c64k \
  --base-url http://host.docker.internal:11434/v1 \
  --api-key-name CB_LOCAL_DUMMY \
  -n 1 -k 1 -o .scratch/jobs --job-name local-smoke-mini-qwen36-q4km-c64k
```

Run it in a shell where the two `export` lines of Stage 1 are in effect. This
needs no relay, but the agent installation downloads its toolchain into the
container at setup (3.4): the `uv` installer, a Python build, PyPI packages
and OS packages. It is the least download-free of the three stages.

### Teardown

```bash
ollama.exe stop cb-qwen36-35b-a3b-q4km-c64k   # frees the VRAM now instead of after 5 minutes
docker stop cb-local-llm-relay
# optional: ollama.exe rm cb-qwen36-35b-a3b-q4km-c64k   (removes the derived entry; the weights stay)
```

`ollama stop` is the documented way to unload a model at once **[D:ol-cli]**
**[D:ol-faq]**. The `docker stop` line was run after the fact-check's execution
of step 0.1 and left no container behind **[V]**.

---

## 7. Options that need approval, by expected value

Sizes are download sizes as listed by the source unless marked.

| # | Option | Download or change | Why it is worth it | Main risk |
| --- | --- | --- | --- | --- |
| 1 | Run the first experiment (section 6: Stage 0 and the dry run) | None | Turns the **[E]** and **[U]** about the on-disk model's memory, speed, repeatability and overflow behaviour into measurements | Uses the GPU for a few minutes |
| 1b | Stage 1 of section 6: one Terminus-2 trial on the smoke task | No model, runtime or image download. `apt-get` fetches tmux and asciinema into the disposable task container (size not measured **[U]**) | Proves the whole route through Harbor | Same GPU use; a reward of 0 would say little about the model (5.1) |
| 2 | Longer context and more slots for the on-disk model: a second derived model at 131,072 tokens, and `OLLAMA_NUM_PARALLEL=2` | No download by this step itself; one Windows user variable and a restart of Ollama, which is expected to install the pending 0.40.21 update (1.4) | Matches the vendor's advice of at least 128K; may raise throughput if batching helps **[U]** | Global setting; the runtime version changes; VRAM about 27.0 to 27.2 GiB at 2 x 131,072 **[E]**, leaving about 2.4 GiB free |
| 3 | A quantization-sensitivity pair of the same model: Qwen3.6-35B-A3B UD-Q4_K_M and UD-Q5_K_M from one community repository, served by one runtime | 22.13 GB + 26.46 GB = 48.59 GB **[D:gguf-35]**, plus a standalone llama.cpp server (option 5). Both files are needed: in GGUF the Ollama library offers this model only at Q4_K_M, Q8_0 (39 GB) and bf16 (72 GB) **[D:lib-qwen36]**, and the build on disk is in Ollama's own GGUF layout **[L]**, so pairing it with a community file would also change the runtime. The library also lists MLX-format `nvfp4` (23 GB) and `mxfp8` (38 GB) builds, which were not assessed **[U]** | The only way to measure what quantization costs on this benchmark, and the most valuable scientific use of local inference | The higher point is still 5-bit, not full precision (Q8_0 is 36.90 GB and does not fit); about 26.4 GiB at 65,536 for the Q5 file without the vision projector **[E]** (24.6 + 1.3 + 0.5) |
| 4 | Qwen3.6-27B | Q4_K_M 16.82 GB, or Q6_K 22.52 GB for 65,536-token runs **[D:gguf-27]** | Vendor reports it ahead of the on-disk model on Terminal-Bench 2.0 (59.3 against 51.5) and SWE-bench Verified (77.2 against 73.4), under the vendor's conditions **[D:q36-27]** | Dense, so probably much slower **[U]**; at Q4_K_M room for one slot of 131,072 tokens or two of 65,536 **[E]** (15.7 + 8.0 + 0.5 = 24.2 GiB in both cases) |
| 5 | Standalone llama.cpp server, CUDA 13.5 build, in WSL or on Windows | 234 MB + 444 MB (Linux) or 235 MB + 426 MB (Windows) **[D:lc-rel]**; unpacked into a user directory | Explicit, pinned, non-updating runtime; the model's own chat template; `/props`, `/slots`, `/metrics` **[D:lc-server]**; an overflow error that LiteLLM recognises **[V]**. Inside WSL it also removes the need for the relay | Needs standard GGUF files, so it is useful only together with option 3, 4 or 6. Whether stock llama.cpp can read the blob on disk is unknown **[U]**. A server in WSL shares the 31 GiB memory cap |
| 6 | Gemma 4 31B, Google's QAT Q4_0 | 17.65 GB **[D:g4-qat]** | A second vendor and architecture; the 4-bit build is the vendor's own and trained for it | No agentic-benchmark figures from its own vendor to orient by; about 22.7 to 23.5 GiB at 65,536 **[E]** |
| 7 | gpt-oss-20b | 14 GB **[D:lib-gptoss]** | Small (3.6B active parameters), and released with 4-bit expert weights, so a local run matches its reference condition in weight precision; the other differences in 5.1 remain | Lower vendor-reported score than the others that report one: SWE-Bench Verified 53.2 at medium and 60.7 at high reasoning **[D:oss-paper]** |
| 8 | Devstral Small 2 | 15 GB **[D:lib-devstral]** | A coding-agent model from a third vendor | Large KV cache: 24.5 GiB at 65,536 and no room for 131,072 at f16 **[E]** |
| 9 | vLLM in a separate virtual environment in WSL2 | Several GB of Python and CUDA packages (size not checked **[U]**), plus Hugging Face format 4-bit weights of roughly 20 to 24 GB **[U]** | The serving stack the vendor names, with its tool-call parser; true batching for concurrency; log-probabilities for Harbor's rollout details | The heaviest option; a "substantial GPU dependency" in the sense of the standing rule; shares the WSL memory cap, which would probably have to be raised in `.wslconfig` |
| 10 | Host configuration: `.wslconfig` (`memory=`, `networkingMode=mirrored`), `OLLAMA_HOST`, `OLLAMA_NO_CLOUD=1`, removing the cloud stub | No download; system-level changes, some needing a WSL restart; any restart of Ollama is expected to install the pending update | Only if a later option requires it. `OLLAMA_NO_CLOUD=1` disables "Ollama's cloud models and web search" **[D:ol-faq]** | Affects the core evaluation infrastructure |

Not recommended: Qwen4-35B-A3B (37 GB at Q4_K_M), Llama 3.3 70B, Llama 4,
DeepSeek V4 (none fit, 2.4), and DeepSeek-R1-Distill-Qwen-32B (fits only at a
32,768 context at f16, and its card makes no statement about tool calling).

Standing rules that apply to every option: local inference stays optional and
separate from the core infrastructure; quantized results are never presented as
equivalent to full precision; validating the benchmark comes before tuning
local inference.

---

## 8. What is still unverified

### 8.1 Open items that only a run can settle

| Item | How it gets resolved |
| --- | --- |
| Whether a model load under the installed 0.40.19 behaves like the logged 0.40.18 loads (GPU placement, memory) | Stage 0.3, `ollama ps` and `nvidia-smi` |
| VRAM at 65,536 and 131,072 tokens, and with more than one slot | Stage 0.3 and option 2 |
| Generation speed at long context | first real trials; compute from Harbor's token counts and timings |
| What Ollama returns when a prompt exceeds the context | Stage 0.5 |
| Whether `ollama create` from a local model avoids any download in practice (the source of 0.40.19 says it does) | Stage 0.2 |
| Whether the model follows Terminus-2's JSON format reliably with thinking on | Stage 1 |
| Whether a fixed seed gives identical output on this stack | Stage 0.4 |
| Relay behaviour for a single request lasting many minutes | watch for connection resets in early trials |
| Whether each installed agent actually works with this model and Ollama's tool-call parser | Stage 2 and later trials |
| Whether the egress-control sidecar passes `host.docker.internal` for restricted tasks, and whether restricted tasks can run on this kernel at all (3.6) | one trial on a task with an `allowlist` policy |
| What changed between the registry's two `qwen3.6` builds | not needed unless a pull is ever considered |
| The quality cost of Q4_K_M for this model on this benchmark | option 3 |
| Whether a keyless OpenAI-compatible request works through LiteLLM (also open in `docs/harbor/agents.md` 12) | not needed while a placeholder key is always passed |
| Parts of `docs/harbor/agents.md` outside its sections 0, 1, 5, 6, 10.4 and 12 were not read for this document | cross-read both documents once before the first authorised run |

### 8.2 Unverified: claims the fact-check could not confirm

These were stated as fact or as verified in the first draft, or were added by
the fact-check without proof. None of them is relied on above without an
**[U]** next to it.

1. **Third-party agents need native tool calling from the model** (`opencode`,
   `qwen-coder`, `openhands`, `claude-code`, `codex`). Harbor's source does not
   say. For `openhands` the adapter handles both cases.
2. **A Harbor task container reaches `host.docker.internal:11434`.** Shown for
   a plain container on the default bridge network only.
3. **From WSL, `host.docker.internal` is the Windows host's LAN address and
   refuses the connection.** In the fact-check it resolved to a private
   address the host does not hold and the attempt ended with "No route to
   host". The conclusion (no path from WSL) is unaffected.
4. **`gateway.docker.internal:11434` gives no connection from a container.**
   Recorded by the first draft's probe; not repeated.
5. **VRAM in use was 1,934 MiB at 16:10.** No record of that reading was kept;
   the three later readings are 1,947 to 1,961 MiB.
6. **Six probe containers were started for the first draft.** No record of the
   count was kept.
7. **The published `ghcr.io/ggml-org/llama.cpp:server-cuda` image is built with
   CUDA 12.8.1.** The documentation gives that value as the default for a local
   build and says only "CUDA 12" for the published image.
8. **The vision projector occupies 1,106 MiB of VRAM.** That is weights by
   file size plus one logged compute buffer; the runner's own worst-case
   figure is 1,268 MiB. Neither is a measurement.
9. **Gemma 4 31B needs 80 KiB of cache per token for its global layers.** True
   if keys and values are stored separately; the model declares them equal,
   and a runtime could store them once.
10. **The runner's margin for a text-only model is about 0.6 GiB.** Derived by
    subtracting the projector estimate from the logged margin, assuming the
    whole estimate was assigned to the GPU.
11. **The smoke task's image builds without contacting a registry** because
    its pinned base is on disk.
12. **Context checkpoints (62.8 MiB each, up to 32 per slot) live in host
    memory**, not VRAM.
13. **The MLX-format library builds (`nvfp4`, `mxfp8`) are usable on this
    Windows installation.** Not assessed.
14. **Harbor aborts jobs with a restricted network policy on this kernel.**
    Stated in the smoke task's `task.toml`; only the kernel configuration and
    the sidecar's rule text were checked.
15. **The next start of the Ollama app installs 0.40.21.** Strongly suggested
    by two logged precedents; it has not happened yet.

---

## Appendix A: relay script

`.scratch/loc/relay/relay.pl` (scratch location; sha256 `2391f4b1…4967fb`,
54 lines). It listens inside a container and forwards each connection to the
Windows loopback through `host.docker.internal`. It uses only modules present
in `debian:bookworm-slim` and in the pinned `ubuntu:24.04` image **[V]**. The
listing below
omits the file's five-line header comment and is otherwise identical to the
file (checked with `diff`).

```perl
#!/usr/bin/perl
use strict;
use warnings;
use IO::Select;
use POSIX ":sys_wait_h";

my $listen_port = $ENV{LISTEN_PORT} || 11435;
my $target_host = $ENV{TARGET_HOST} || "host.docker.internal";
my $target_port = $ENV{TARGET_PORT} || 11434;

my $sock_class = "IO::Socket::INET";
if (eval { require IO::Socket::IP; 1 }) { $sock_class = "IO::Socket::IP"; }
else { require IO::Socket::INET; }

my $server = $sock_class->new(
    LocalAddr => "0.0.0.0", LocalPort => $listen_port, Proto => "tcp",
    Listen => 64, ReuseAddr => 1,
) or die "listen failed: $@ $!\n";
$| = 1;
print "relay ($sock_class) listening on :$listen_port -> $target_host:$target_port\n";
$SIG{CHLD} = sub { 1 while waitpid(-1, WNOHANG) > 0 };
$SIG{TERM} = sub { exit 0 };

while (1) {
    my $client = $server->accept or next;
    my $pid = fork();
    if (!defined $pid) { close $client; next; }
    if ($pid) { close $client; next; }
    close $server;
    my $up = $sock_class->new(PeerHost => $target_host, PeerPort => $target_port,
                              Proto => "tcp", Timeout => 10)
        or do { print "upstream connect failed: $@ $!\n"; exit 1 };
    binmode($_) for ($client, $up);
    my $sel = IO::Select->new($client, $up);
    PUMP: while (my @ready = $sel->can_read) {
        for my $fh (@ready) {
            my $n = sysread($fh, my $buf, 65536);
            last PUMP unless $n;
            my $out = ($fh == $client) ? $up : $client;
            my $off = 0;
            while ($off < $n) {
                my $w = syswrite($out, $buf, $n - $off, $off);
                last PUMP unless defined $w;
                $off += $w;
            }
        }
    }
    exit 0;
}
```

The published port is bound to `127.0.0.1` **[V]**, so the model server is not
exposed to the local network. The server itself stays bound to the Windows
loopback.

## Appendix B: evidence files

Scratch files behind the **[V]** and **[L]** markers of the first draft, under
`.scratch/loc/` (git-ignored; copy anything worth keeping):

| File | Content |
| --- | --- |
| `evidence/environment.txt` | versions, WSL networking mode, GPU memory, model list, reachability from WSL |
| `evidence/ollama_server_log_2026-11-25_excerpt.txt` | load, memory and configuration lines from the existing server log |
| `evidence/ollama_throughput_2026-11-25.txt` | the speed statistics in 2.5 |
| `evidence/ollama_gpu_discovery_history.txt` | backend selected at four of the six logged server starts (it leaves out `server-3.log` and the current `server.log`) |
| `evidence/ollama_show_qwen3.6_latest.json` | model metadata (licence text and tokenizer tables removed) |
| `evidence/harbor_agent_endpoint_support.txt` | endpoint support for all 48 agents |
| `evidence/harbor_routing_resolution.txt` | Harbor's resolution and preflight result for each agent and setting |
| `evidence/harbor_context_limit_fallback.txt` | the 1,000,000-token fallback |
| `evidence/harbor_dry_run_proposed_commands.txt` | `--print-config` and `--dry-run` output for the two commands in section 6, and the fail-closed check |
| `evidence/litellm_param_mapping.txt` | which request parameters LiteLLM forwards |
| `evidence/probe_container_to_host.txt`, `probe_relay_from_wsl.txt`, `probe_gpu_in_container.txt` | the three probes |
| `introspect/` | raw `harbor agent schema` and `harbor agent auth` output per agent |
| `*.py`, `*.sh`, `relay/` | the scripts that produced the above |

Files written by the fact-check, under `.scratch/loccheck/` (also git-ignored):

| File | Content |
| --- | --- |
| `orig/LOCAL_MODELS.orig.md` | the first draft as it stood before the fact-check (sha256 `5081cbd1…367ed9`) |
| `evidence/local_facts.txt` | machine facts re-read at 16:47: versions, model list, GPU memory, images, reachability |
| `evidence/log_reparse.txt` | independent re-parse of the two server logs that contain requests |
| `evidence/show_check.txt` | model metadata read again from `/api/show` |
| `evidence/reauth.txt`, `evidence/introspect/` | `harbor agent auth` for all 48 agents, compared with the first dump (identical) |
| `evidence/dryrun_checks.txt`, `evidence/dryrun_checks2.txt` | dry runs of the proposed commands and of each routing claim in section 3 |
| `evidence/harbor_py_checks.txt` | context-limit fallback, `hosted_vllm` validation, tokenizer fallback, LiteLLM parameter mapping, overflow phrases |
| `evidence/harbor_run_help.txt` | `harbor run --help` |
| `evidence/relay_recheck.txt`, `evidence/stage01_verbatim.txt`, `evidence/pull_never_check.txt` | the relay, container-to-host and GPU-in-container checks at 17:04, the run of step 0.1 at 17:11, and a `--pull=never` start with a missing image at 17:27 |
| `evidence/memory_recompute.txt` | every memory figure recomputed |
| `evidence/gh_summary.txt`, `evidence/ollama_library_tags.txt`, `evidence/hf_listing.txt`, `evidence/cfg_dump.txt` | release records, library tags and sizes, GGUF file sizes, Hub metadata, configuration fields |
| `web/`, `text/` | the fetched pages and records, and plain-text renderings of the HTML ones |
| `scripts/` | the scripts that produced the above |

## Appendix C: fact-check record

Done on 2026-12-05 between 16:45 and 17:30 by a second pass that did not write
the first draft. Scope: the 241 marked claims of the first draft (64 **[V]**,
42 **[L]**, 110 **[D]**, 25 **[E]**), its 9 references to Harbor source lines,
and the unmarked statements of section 3; about 265 claims in all. Method:
every **[D]** source was fetched again and searched for the quoted wording or
figure; every log was read again and the statistics recomputed with a separate
script; every Harbor statement was checked against the installed source or by
a dry run; every memory figure was recomputed; the **[V]** probes were
repeated, except the two named in 8.2 (items 4 and 5). No model was loaded, no
trial was run, and nothing was downloaded apart from web pages, metadata
records and three source files of the runtimes (about 7 MB in all).

Most claims held. The corrections:

| # | Where | First draft | What the check found | Evidence |
| --- | --- | --- | --- | --- |
| 1 | 1.1, 1.3, 1.4, 6, 8 | The running instance's `server.log` is 0 bytes, so whether it sees the GPU is unknown | The log is not empty (7,390 bytes at 16:42, growing with each request). It shows the running 0.40.19 instance selecting `library=CUDA` with `cuda_v13` at 2026-12-03 21:07:23 and `default_num_ctx=32768` | `server.log` lines 5 to 10 |
| 2 | 0, 1.4 | Five logged server starts, three on CUDA | Six: four CUDA, one Vulkan, one CPU. Both fallbacks happened in instances that the self-update closed within two seconds | `server-5.log` to `server.log`, `app-4.log`, `app-1.log` |
| 3 | 0, 2.5 | 282 requests "served" on 2026-11-25 | 283 chat requests logged under 0.40.18: 281 completed, one HTTP 500, one abandoned during load. Six more completed under 0.40.16. All were image prompts at temperature 0.2 | `server-3.log`, `server-5.log` |
| 4 | 0, 3.5, 6 | The relay image `debian:bookworm-slim` is already on disk | True at 16:47, false from 17:03: the image left the local store while the check was running. The relay was verified again from `ubuntu@sha256:168a88cc…c391` and section 6 now uses that image | `docker images`, `relay_recheck.txt`, `stage01_verbatim.txt` |
| 5 | 6, 7 | The first experiment is "zero download" | True for Stage 0 only. Stage 1 runs `apt-get install -y tmux asciinema` in the task container. Section 6 now separates a download-free first experiment from Stage 1 | `tmux_session.py:101-207`, `:289`; the task's `Dockerfile` |
| 6 | 6 | `/api/create` with `"stream": false`; "stop it if it reports pulling" | A non-streamed call shows no status until it ends. The call is now streamed, after a check that the base name is present. The source of the installed version pulls a base only when it is missing locally | `server/model.go` at v0.40.19 |
| 7 | 6 | Optional restart of Ollama to obtain a log | Not needed (row 1), and it would install 0.40.21: both earlier downloaded updates were installed at app start | `app-4.log`, `app-1.log`, `upgrade.log` |
| 8 | 2.1, 2.3 | Projector estimated at 1,106 MiB by analogy; totals including it compared with the 27.7 GiB ceiling | The log has the runner's own figure (1,268.40 MiB worst case), and the engine adds it to the fit margin, so the 1,901 MiB margin already contained it. The first draft's comparison counted the projector twice, on the safe side. The table in 2.3 was rebuilt | `server-3.log` lines 49 and 58; `server-context.cpp` at b12651 |
| 9 | 2.2, 7 | Gemma 4 31B: 22.8 to 23.6 / 27.8 to 28.6 GiB, file 17.7 GB | 22.7 to 23.5 / 27.7 to 28.5 GiB from the exact file size, 17.65 GB; the derivation and the `attention_k_eq_v` setting are now shown | file listing, `config.json` |
| 10 | 2.2, 7 | gpt-oss-20b SWE-bench Verified 53.2, cited to the Hugging Face card | That card has no SWE-bench figure. 53.2 (medium) and 60.7 (high) are in OpenAI's model card paper, Table 3 | arXiv:2508.10925 |
| 11 | 2.2 | DeepSeek-R1-Distill-Qwen-32B has 33B parameters | 32,763,876,352 (32.8B) | Hub metadata |
| 12 | 1.3, 3.7, 2.6, 2.2 | Four quotations that were paraphrases | Replaced by the source text: "bump llama-server"; "can now serve more than one request at a time"; "more competitive than expected, rivaling 8-bit quantization"; "All evals were performed with the same MXFP4 quantization." | release notes, arXiv abstract, model card |
| 13 | 1.3 | The `server-cuda` image is "built with `CUDA_VERSION` 12.8.1" | The page says "compiled with CUDA 12 support"; 12.8.1 is the default argument for building the image locally | llama.cpp `docs/docker.md` |
| 14 | 1.3 | Ollama's Docker command | The documented command also has `--name ollama` | Ollama Docker page |
| 15 | 7 | The Ollama library offers the model "only at Q4_K_M, Q8_0 and bf16" | Those are its GGUF precisions. The library also lists MLX-format `nvfp4` and `mxfp8` builds, and `mtp` and `coding` variants | library tags page |
| 16 | 3.3 | Harbor rejects `hosted_vllm/qwen3.6:latest` | It does, but only when the client is constructed; `--dry-run` passes the same arguments | `harbor_py_checks.txt`, `dryrun_checks.txt` |
| 17 | 3.5 | From WSL, `host.docker.internal` is the host's LAN address and refuses the connection | It resolved to a private address the host does not hold; "No route to host" | `curl -v`, `ipconfig` |
| 18 | 0 | "A task container reaches" the server | Shown for a plain container on the default bridge, not for a Harbor task container | probes |
| 19 | 3.2 | Third-party agents need native tool calling: "yes" | Not established by Harbor's source; moved to 8.2 | `agents/installed/*.py` |
| 20 | 2.2 | Gemma 4 31B is "the only candidate" with a vendor-made 4-bit build trained for quantization | Gemma 4 26B A4B has one too, and gpt-oss was post-trained in MXFP4 | model cards |
| 21 | Appendix A | A "50-line" script | 54 lines; the listing omits a five-line header comment | `diff` |
| 22 | 2.4 | Llama 3.3 70B at Q2_K is "about 2 bits per weight" | About 3 bits per weight by file size: 26 GB x 8 / 70B parameters | library tags page, arithmetic |
| 23 | 2.6 | The card has room for an f16 KV cache "for every candidate except Devstral Small 2 and the R1 distillation at long context" | By the document's own estimates Gemma 4 31B is also at the ceiling at 131,072 tokens; the sentence now gives the two context sizes separately | table in 2.2 |

Added by the check, not corrections: the size and dates of the automatic
installer downloads (1.4); the speed under 0.40.16 (2.5); the Gemma figures
printed on the Qwen cards and Devstral's FP8 release (2.2); the pre-release
0.40.22-rc0 and the newer llama.cpp nightlies (1.3); the kernel configuration
note (3.6); the host-memory items (6); the registry manifests (2.3).

On the two standing questions:

- **Equivalence.** No sentence in the first draft presented a quantized local
  model as equivalent to a full-precision or API-served one, and sections 5.1
  and 5.2 argue the opposite at length. Two passages could be read as
  softening that (Google's QAT statement in 2.2, and "close to its reference
  condition" for gpt-oss in 2.2 and option 7). Both now say what does and does
  not follow, and 5.2 has a rule for them.
- **Downloads.** The first experiment as redefined in section 6 (Stage 0 and
  the dry run) downloads nothing; each step's reason is in the table there.
  Stage 0.1 and the dry run were executed; steps 0.2 to 0.5 were not, because
  they change the model store or load the model. Stage 1 and Stage 2 are not
  download-free and are labelled so.

## Sources

All opened on 2026-12-05. The key in front of each entry is the one used in
the **[D:key]** markers.

Runtimes and platform:

- Ollama documentation: `ol-ctx` [context length](https://docs.ollama.com/context-length),
  `ol-faq` [FAQ](https://docs.ollama.com/faq), `ol-gpu` [GPU](https://docs.ollama.com/gpu),
  `ol-win` [Windows](https://docs.ollama.com/windows), `ol-docker` [Docker](https://docs.ollama.com/docker),
  `ol-openai` [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility),
  `ol-anthropic` [Anthropic compatibility](https://docs.ollama.com/api/anthropic-compatibility),
  `ol-chat` [chat API](https://docs.ollama.com/api/chat), `ol-ps` [ps API](https://docs.ollama.com/api/ps),
  `ol-create` [create API](https://docs.ollama.com/api/create), `ol-modelfile` [Modelfile](https://docs.ollama.com/modelfile),
  `ol-errors` [errors](https://docs.ollama.com/api/errors),
  `ol-trouble` [troubleshooting](https://docs.ollama.com/troubleshooting), `ol-cli` [CLI](https://docs.ollama.com/cli)
- `ol-rel` [Ollama releases](https://github.com/ollama/ollama/releases), read as JSON from the GitHub releases API
- `ol-src` Ollama source at the tag of the installed version:
  [`server/model.go`](https://github.com/ollama/ollama/blob/v0.40.19/server/model.go),
  [`server/create.go`](https://github.com/ollama/ollama/blob/v0.40.19/server/create.go)
- `ol-reg` Ollama registry manifests for the tags `latest` and `35b-a3b-q4_K_M` of
  `registry.ollama.ai/v2/library/qwen3.6/manifests/`
- llama.cpp: `lc-docker` [Docker notes](https://github.com/ggml-org/llama.cpp/blob/master/docs/docker.md),
  `lc-fc` [function calling](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md),
  `lc-server` [server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md),
  `lc-rel` [release b12977](https://github.com/ggml-org/llama.cpp/releases/tag/b12977) and
  [release v1.1.1](https://github.com/ggml-org/llama.cpp/releases/tag/v1.1.1), read through the GitHub releases API,
  `lc-src` [`tools/server/server-context.cpp` at b12651](https://github.com/ggml-org/llama.cpp/blob/b12651/tools/server/server-context.cpp),
  the engine version named in the Ollama 0.40.18 release notes
- vLLM: `vllm-gpu` [GPU installation](https://docs.vllm.ai/en/latest/getting_started/installation/gpu/),
  `vllm-repro` [reproducibility](https://docs.vllm.ai/en/latest/usage/reproducibility/),
  `vllm-quant` [quantization](https://docs.vllm.ai/en/latest/features/quantization/)
- NVIDIA: `nv-wsl` [CUDA on WSL user guide](https://docs.nvidia.com/cuda/wsl-user-guide/index.html),
  `nv-cc` [CUDA GPU compute capability](https://developer.nvidia.com/cuda/gpus)
- Docker: `dk-gpu` [GPU support in Docker Desktop](https://docs.docker.com/desktop/features/gpu/),
  `dk-net` [networking how-tos](https://docs.docker.com/desktop/features/networking/networking-how-tos/),
  `dk-dmr` [Model Runner inference engines](https://docs.docker.com/ai/model-runner/inference-engines/)
- Microsoft: `ms-net` [WSL networking](https://learn.microsoft.com/en-us/windows/wsl/networking),
  `ms-cfg` [WSL configuration](https://learn.microsoft.com/en-us/windows/wsl/wsl-config)
- `lms` [LM Studio system requirements](https://lmstudio.ai/docs/app/system-requirements)

Model cards, configurations and file listings:

- `q36-35` [Qwen/Qwen3.6-35B-A3B](https://huggingface.co/Qwen/Qwen3.6-35B-A3B), `q36-35-cfg` its `config.json`;
  `q36-27` [Qwen/Qwen3.6-27B](https://huggingface.co/Qwen/Qwen3.6-27B), `q36-27-cfg` its `config.json`;
  `q4-35` [Qwen/Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B)
- `g4-31` [google/gemma-4-31B-it](https://huggingface.co/google/gemma-4-31B-it), `g4-cfg` its `config.json`
  (the mirror `unsloth/gemma-4-31B-it` has the same attention fields),
  `g4-qat` [google/gemma-4-31B-it-qat-q4_0-gguf](https://huggingface.co/google/gemma-4-31B-it-qat-q4_0-gguf) and its file listing
- `dev2` [mistralai/Devstral-Small-2-24B-Instruct-2512](https://huggingface.co/mistralai/Devstral-Small-2-24B-Instruct-2512),
  `dev2-params` its `params.json`
- `oss20` [openai/gpt-oss-20b](https://huggingface.co/openai/gpt-oss-20b), `oss20-cfg` its `config.json`,
  `oss-paper` OpenAI, [gpt-oss-120b & gpt-oss-20b Model Card](https://arxiv.org/abs/2508.10925), Table 3
- `r1` [deepseek-ai/DeepSeek-R1-Distill-Qwen-32B](https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Qwen-32B),
  `r1-cfg` its `config.json`,
  `dsv4` [deepseek-ai/DeepSeek-V4-Flash-0731](https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash-0731)
- `gguf-35` [unsloth/Qwen3.6-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF) file listing,
  `gguf-27` [unsloth/Qwen3.6-27B-GGUF](https://huggingface.co/unsloth/Qwen3.6-27B-GGUF) file listing
- `hf-api` Hugging Face Hub metadata records (`huggingface.co/api/models/<repository>`) for the repositories above:
  licence, parameter counts by tensor type, creation dates
- Ollama library tag pages: `lib-qwen36` [qwen3.6](https://ollama.com/library/qwen3.6/tags),
  `lib-qwen4` [qwen4](https://ollama.com/library/qwen4/tags), `lib-gemma4` [gemma4](https://ollama.com/library/gemma4/tags),
  `lib-devstral` [devstral-small-2](https://ollama.com/library/devstral-small-2/tags),
  `lib-gptoss` [gpt-oss](https://ollama.com/library/gpt-oss/tags), `lib-r1` [deepseek-r1](https://ollama.com/library/deepseek-r1/tags),
  `lib-llama33` [llama3.3](https://ollama.com/library/llama3.3), `lib-llama4` [llama4](https://ollama.com/library/llama4)

Quantization studies (abstracts, read through the arXiv API):

- `kurtic` Kurtic et al., ["Give Me BF16 or Give Me Death"? Accuracy-Performance Trade-Offs in LLM Quantization](https://arxiv.org/abs/2411.02355)
- `mekala` Mekala et al., [Does quantization affect models' performance on long-context tasks?](https://arxiv.org/abs/2505.20276)
- `dong` Dong et al., [Can Compressed LLMs Truly Act? An Empirical Evaluation of Agentic Capabilities in LLM Compression](https://arxiv.org/abs/2505.19433)
- `jang` Jang et al., [Flat Score, Amplified Failures: How the Error Budget Masks Damage in Quantized LLM Agents](https://arxiv.org/abs/2607.27275)
- `mehboob` Mehboob et al., [Beyond Accuracy: How Quantization Affects Coding Agents](https://arxiv.org/abs/2611.02368)

Local sources: the installed Harbor 0.28.0 and LiteLLM 1.112.2 packages under
`.venv/lib/python3.13/site-packages/`, and the Ollama log files under
`%LOCALAPPDATA%\Ollama` (`server*.log`, `app*.log`, `upgrade.log`).
