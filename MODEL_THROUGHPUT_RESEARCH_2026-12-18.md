# Throughput research for the RTX 5070 Laptop

Research date: 18 December 2026. Target hardware: ASUS TUF A18, RTX 5070 Laptop GPU with 8 GiB GDDR7, advertised maximum graphics power 115 W; Ryzen 7 260; Windows 11; Ollama 0.40.23; Qwen3.5-4B and Qwen3.5-9B Q4_K_M.

## Decision and best next steps

The first suspects (GPU throttling, model batch size, CPU thread count and NVIDIA maximum-performance preference) do not explain the gap. The investigation measured 4B at 88 tok/s after a sustained warm-up and 9B at 55 tok/s; the power-profile change and batch 1024 had negligible, inconsistent gains, with unchanged exact-check quality (4/7 and 5/7). NVIDIA reported no active thermal slowdown, hardware power brake or software power cap during the measured decode windows. The GPU was already at Turbo and its full 115 W laptop limit.

The highest-value follow-up is to benchmark a current, optimized Qwen3.5-aware inference runtime on this exact laptop. Independent 8 GB RTX 5070 Laptop reports put 9B Q4 around 85–97 tok/s at 32K; one reports 4B about 89.9 tok/s on a different RTX 3060 Laptop. Those results suggest the 9B target is plausible but not assured; 4B at 120 tok/s is more ambitious for this 8 GB laptop. Results on desktop RTX 5070 12 GB cards must not be treated as laptop evidence.

## Ranked experiments

| Rank | Experiment | Why it may help | Quality and risk | Recommendation |
|---:|---|---|---|---|
| 1 | Compare current Ollama against current standalone llama.cpp CUDA build, same GGUF, chat template, context and greedy decode | Independent reports on 8 GB 5070 laptops show 85–97 tok/s for 9B in llama.cpp-derived setups; the checked Ollama install is 0.40.23 and may not include the newest Windows CUDA kernels / Qwen-specific path | Can preserve model weights and greedy output; chat-template and kernel correctness must be verified. Keep Ollama intact and run standalone on a separate localhost port | Do this first; most likely practical route toward 9B target |
| 2 | Test Qwen3.5 MTP sidecar / native speculative decoding for 9B | A Q8 MTP head exists for 9B; successful speculation can emit several target tokens per forward pass, keeping exact greedy output when acceptance/verification is correct | Extra draft memory is substantial (~2.43 GB sidecar listing) on a laptop already using ~6.9 GB VRAM for 9B; may cause offload, OOM, or slower output. Tool-call exactness needs testing | Try only in an isolated runtime after measuring VRAM and matching output token-for-token |
| 3 | Test Qwen3.5 MTP-aware Kinetic runtime on 4B | Independent Kinetic report shows Qwen3.5-4B Q4_K_M at 89.9 tok/s versus llama.cpp 76.4 on an RTX 3060 Laptop; the report attributes part of the gain to MTP/warm-start/runtime-specific work | Early-stage runtime with smaller independent sample; benchmark's exactness checks need to be passed on this machine | High-priority 4B experiment, with exact-logit/token validation and fallback |
| 4 | Test lower-precision kernels/weight quant for the existing model: Q4_0, Q4_K_S, IQ4_XS, IQ3_M | Smaller effective weights lower per-token memory traffic; 4B and 9B decode are largely weight-bandwidth limited | Lower quant can reduce quality. Quantization family alone does not determine speed; GPU kernels and tensor mix matter. Run the same accuracy suite plus perplexity/top-token comparison | Controlled sweep after runtime comparison; reject any quality regression |
| 5 | Compare 4B alternatives such as Gemma 4 E4B or a newer Qwen 3.5 4B GGUF | A public desktop 12 GB RTX 5070 Ollama comparison reports Gemma 4 E4B at 142.6 tok/s and Qwen3.5 9B at 104.6, but is different hardware and does not prove laptop results | Model behavior and quality differ; 4B target could be reached by a faster architecture without preserving Qwen behavior | Benchmark as a model substitution, not a Qwen optimization; require task-quality parity |
| 6 | Tune sustained laptop cooling/AC only through ASUS supported controls | Turbo selected, but clocks still vary as the embedded controller manages shared CPU/GPU thermals and laptop power | More fan noise; manual curves and GPU offsets are not warranted by observed telemetry. No thermal throttle was recorded | Keep Turbo/AC. Ensure unobstructed vents; optionally compare Armoury Crate Performance/Turbo fan behavior only if actual temperature limits appear |

## Findings that change the interpretation

- **GPU clocks are dynamic by design.** NVIDIA P-state and memory-clock changes are expected with workload intensity, idle gaps, and the laptop's embedded power/thermal controller. P0/P2/P4 observations are not the same thing as a throttle. The logged clock-reason flags were clear during measured runs. The laptop remained on AC, Armoury Crate Turbo, 115 W max TGP.
- **The benchmark metric is backend decode throughput.** It excludes prompt evaluation and load time. Requests emitted 256 tokens, used 4K context, temperature 0 / seed 42, one sequential request, and 20 seconds of sustained warm-up. This is appropriate for target decode TPS but does not equal streamed end-to-end conversation speed.
- **Prior 9B speed claims around 100 tok/s come mostly from desktop 12 GB RTX 5070s.** A public 12 GB desktop study reports 9B Q4_K_M 97–105 tok/s. Another quantization table reports 101 tok/s for Q4_K_M and 133 tok/s for UD-Q2_K_XL on a 12 GB desktop RTX 5070. Neither is an apples-to-apples result for this 8 GB laptop. Its own TGP, cooling, GPU memory bandwidth and shared CPU/GPU thermal envelope matter.
- **Reducing quality can raise raw speed but is not the first answer.** A reported 133 tok/s 9B result uses a very low-bit UD-Q2_K_XL; its reported mean KL divergence (0.207) and 4-bit/3-bit top-token figures indicate a materially different quality/performance point than Q4_K_M. Do not adopt it without passing the local quality checks.
- **Do not overvalue `num_batch` for decode.** It mostly controls prompt ingestion/batching. Our tests found no consistent decode advantage at 128 or 1024. Prompt batch, context, GPU offload, and decode rate are separate metrics.
- **Speculative decoding is promising but support is moving.** llama.cpp Qwen3.5 draft support has had architecture/context compatibility issues; later fixes report hardware-dependent speedups. A 9B MTP file is available, but its size is significant for 8 GB VRAM. The MTP path is the strongest candidate for a quality-preserving leap, provided the chosen runtime supports the exact model and the draft fits without layer offload.

## Proposed acceptance gates

Use the same 3-repeat 256-token decode workload and seven exact checks, plus a representative local coding/reasoning set. Record eval_count / eval_duration, prefill, load, wall time, GPU utilization, temperature, P-state, SM/memory clocks, power, active limiting reasons, process VRAM, and model GPU/CPU placement. Compare medians only within a single runtime, power mode, model file, and repeated measurement session.

Accept an inference setting only if the TPS improvement repeats and quality is unchanged. Accept a new model/runtime only if quality is at least the current model on the user's actual task set, outputs/tools/template are correct, and the model remains fully GPU-resident (or any partial offload is shown to help). Run separate tests for thinking-on quality; do not mix reasoning tokens into a thinking-off speed result. Roll back any candidate that misses quality or causes OOM/offload.

## Sources

- Independent same-size **8 GB RTX 5070 laptop** Qwen3.5 report: [llama.cpp RTX 5070 / 32 GB setup](https://github.com/clementpickel/llama.cpp_rtx-5070_32G-RAM), listing Qwen3.5-9B 85–97 tok/s, 32K context, dense in VRAM. Community result; record conditions and repeat locally before relying on it.
- Independent 4B runtime comparison on an **RTX 3060 Laptop**: [Kinetic technical report](https://veloresearch.com/reports/kinetic-technical-report.pdf), reports Qwen3.5-4B Q4_K_M at 89.9 tok/s in Kinetic vs 76.4 in llama.cpp on that different GPU.
- Kinetic project: [runtime and features](https://github.com/dmore/kinetic-rust-ai-local-inference-engine). Claims an Ollama-compatible API and exact-output speculative/warm-start checks; early runtime, verify locally.
- Qwen3.5-9B sidecar and invocation: [Vultr Qwen3.5-9B GGUF](https://huggingface.co/vultr/Qwen3.5-9B-GGUF), listing an MTP Q8_0 head and `--spec-type draft-mtp` for llama-server.
- Draft decoding status: [llama.cpp Qwen3.5 speculative decoding issue](https://github.com/ggml-org/llama.cpp/issues/20039). History documents initial incompatibility and later hardware-specific results; branch/build support must be checked before an experiment.
- GPU version caveat, 12 GB desktop RTX 5070: [RTX 5070 Qwen3.5 local benchmark](https://github.com/Pyghast/local-llm-benchmarks), 9B Q4_K_M at 104.58 tok/s; not laptop-class evidence.
- Quantization speed/quality caveat, also **12 GB desktop RTX 5070**: [QuantDiff Qwen3.5-9B comparison](https://www.quantdiff.com/models/qwen3.5-9b/), comparing KLD, top-token agreement and tool-call quality alongside tok/s.
- 4B model substitution lead, **12 GB desktop RTX 5070**: [Qwen3.5-4B evaluation](https://wumbolabs.dev/evaluations/qwen35-4b/) and [Ollama RTX 5070 model comparison](https://github.com/Pyghast/local-llm-benchmarks); tests differ from this harness and require local quality validation.
- Laptop RTX 5070 spec range: [NVIDIA GeForce laptop GPU specifications](https://www.nvidia.com/en-us/geforce/laptops/compare/), RTX 5070 Laptop subsystem power varies by OEM configuration; this machine reports 115 W maximum.
- NVIDIA documents application power preference: [NVIDIA support](https://nvidia.custhelp.com/app/answers/detail/a_id/3130/kw/application%20filter). It is not a fixed clock lock.
- Ollama 0.40.23 changes include updated llama.cpp: [Ollama releases](https://github.com/ollama/ollama/releases). This current install is already recent; test a newer standalone engine before assuming upgrading Ollama alone will deliver the gains.


## Follow-up attempt in this session

The leading runtime trial was Kinetic 0.1.1 CUDA from its official release (release assets include `kinetic-0.1.1-20261215-windows-x86_64-cuda.zip`). The browser release page verifies that the release is beta and that it supports Qwen3.5 and CUDA; it also explicitly lists known exactness issues for GPU/CPU split placement in Beta 1. Terminal access to GitHub failed DNS resolution, the browser blocked the guessed asset URL, then blocked navigation to the verified asset URL. The local benchmark server at 11438 was also no longer responding. A separate Ollama start on 11439 reported success from setup but did not expose a reachable HTTP listener in this session, so the context-size test did not run; that temporary interactive session was stopped. No runtime was installed, no model/server defaults were changed, and no new speed claims were made.

Next concrete trial once downloads and the local server are available: obtain that official Kinetic CUDA ZIP and verify its SHA256SUMS; run the existing Q4_K_M 9B GGUF with CUDA and all layers resident, 4K context, thinking off and the same 256-token/7-check workload. Compare plain decoding and Kinetic's exact RAD-1/MTP path separately. Reject Kinetic Beta 1 if the model splits between CPU and GPU or any token/tool/quality check differs. Kinetic is third-party beta software and unsigned on Windows; the project's installation guidance warns SmartScreen may prompt. Do not replace the production Ollama server during the trial.

## Kinetic trial update (18 December 2026)

Installed the official Kinetic 0.1.1 CUDA release under `%LOCALAPPDATA%\Programs\kinetic` using its official installer, which verifies the release archive against `SHA256SUMS`. No Ollama configuration or server defaults were changed. Downloaded `unsloth/Qwen3.5-4B-GGUF` Q4_K_M (2.55 GiB) into Kinetic's separate model directory.

| Model / runtime | Decode | Placement | Additional result |
|---|---:|---|---|
| Qwen3.5-4B Q4_K_M, Kinetic 0.1.1 CUDA, 3 repetitions | 107.5 tok/s | RTX 5070 Laptop GPU | RAD-1 edit: 228.0 tok/s first run, 601.7 tok/s repeated; both reported identical to plain output |
| Existing Qwen3.5-9B Q4_K_M GGUF, Kinetic 0.1.1 CUDA, 3 repetitions | 40.7 tok/s | 31/32 layers GPU, remainder CPU | RAD-1 edit: 98.2 tok/s first run and 483.7 repeated; both reported identical |

The 4B decode result clears the 90 tok/s goal in Kinetic's own repeated benchmark. It is a different GGUF distribution from the Ollama model, so quality parity and token-for-token equivalence with the current Ollama setup have not been established. The 9B figure is not a valid all-GPU comparison: Kinetic doctor showed 6.8 GiB free before the run, with roughly 1.5 GiB occupied by other desktop GPU processes, and Kinetic placed one layer on CPU. Do not switch defaults based on that 9B result. Re-run 9B with enough GPU memory for all 32 layers, then run the exact local quality suite and compare against Ollama before integrating either model into the harness. The older follow-up paragraph above describes the state before this update.
