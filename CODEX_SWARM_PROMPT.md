# GPT-6.3 Astra Extra High — local AI engineering handoff

Use Codex with GPT-6.3 Astra (`gpt-6.3-astra`, reasoning effort `xhigh`) to improve this existing local project. The target local inference model is Qwen3.5, not Astra. Work in the current project directory and preserve the existing installed model and user data.

## Mission
Build the strongest **measurably reliable and fast** local tool-using agent practical on this exact 8 GiB GPU. Start from the existing harness, model inventory, logs and benchmark report, rather than rewriting working components without evidence. Completion means a tested launch path, real inference, correct tool calls, documented metrics and an honest list of remaining gaps.

## Verified hardware and model
- ASUS TUF Gaming A18 FA808UP, Ryzen 7 260, 16 logical threads, RTX 5070 Laptop GPU (8,151 MiB, NVIDIA 591.91 / CUDA capability 12.0), 31.26 GiB system RAM, >740 GiB free C: disk, Windows 11. Recheck live VRAM, load, RAM, power and temperature.
- Existing original model: `%USERPROFILE%\.lmstudio\models\novelaide\Qwen3.5-9B-Q4_K_M-GGUF\Qwen3.5-9B-Q4_K_M.gguf` (5.24 GiB). The project now contains its imported Ollama model, `local-qwen3.5-9b:latest`, under `models/`. Do not redownload it. The import uses Qwen3.5 native renderer/parser. Initial live inference correctly returned 391 for 17×23 and the runner logged 33/33 GPU layers offloaded.
- Private Ollama endpoint: `127.0.0.1:11437`; one active request / loaded model; 4,096 context; Flash Attention; q8 KV cache; local-only configuration. Check `ollama ps` and server logs for actual residency. Keep an 8 GiB laptop's GPU and thermal limits in mind.

## Independently delegate and reconcile
1. Hardware/runtime agent: inventory live machine, measure safe context, GPU residence, cold/warm latency, and thermal/power behavior. Recommend reversible steps only.
2. Model agent: use official sources to compare feasible alternatives (Qwen3.5 4B, MiniCPM5 2B, Spark-X2.6 4B, LFM2.5 8B-A1B, Gemma4 QAT). Treat LookAtMyQuant CUDA/Inkling/Qwen4 splits as an isolated experimental backend, not a dependency. Compare actual local success and latency; don't guess from external benchmark hardware.
3. Harness agent: inspect the router, adapters and tools, enforce workspace confinement, read-only review roles, output/tool/time budgets, failure recovery and local privacy. Keep one resident model to avoid contention; only run parallel independent CPU/read-only research agents.
4. Verification agent: use deterministic structured-output, reasoning, coding, and multi-turn tool tasks; inspect actual file results and verify no secrets or unintended paths are exposed. Record cold vs warm metrics and actual VRAM. Fix identified regressions.

## Completion constraints
Use the existing `agent_harness.py`, `local_ai_agent.py`, `local_ai_runtime.py`, `local_ai_tools.py`, `local_ai_benchmark.py`, `models.json`, `setup.ps1`, and `start_local_ai.ps1`. Reuse the private model store. Prefer benchmark-based task selection after measured data exists. Keep effective context and tool output within memory; make model selection inspectable. Default to safe workspace tools; enable existing-file edits or trusted project checks only with user authorization. No arbitrary shell/network or cloud forwarding. Do not alter BIOS, voltages, registry security settings, or kill unidentified processes. OEM Turbo is optional on AC and must be reversible. No need to spend money or send personal data. Report exact failures and local commands when network/OS restrictions prevent a step.

## Deliverables
A reproducible local launcher, verified artifact and tool workflows, measured report, setup and rollback instructions, model routing explanation, and limitations. Review the final result independently. Do not claim a model or backend was tested when it was merely configured. Do not claim universal capability from a 9B model.

## Last completed verification (17 December 2026)
- Thinking off: 5/7 deterministic checks; median 39.0 tokens/s and 0.884 s request wall latency. Thinking on: 6/7; median 50.5 tokens/s and 9.411 s request wall latency. Peak GPU memory approximately 7,001 MiB. See both benchmark JSON reports; score/latency are from this modest suite, not a general-purpose leaderboard.
- Real normal agent created/read exact `readiness_probe.txt`. Fixed swarm role handoff and verified planner -> worker write/read -> independent reviewer read -> external exact-content check of `swarm_probe_v2.txt`. All three offline regression tests passed.
- Optional 4B download was blocked by DNS. The existing 9B is the only verified installed model; Windows denied switching the OEM power plan, so Balanced remains active. Do not assume a faster alternative or power setting has been tested.
