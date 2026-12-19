# Project G.W.E.N — Local AI for ASUS TUF A18 / RTX 5070 Laptop

## Launch now

Double-click `launch_local_ai.cmd` for the interactive agent. It starts an isolated local Ollama server, reuses your existing model, and opens a terminal chat with workspace tools. In the terminal, enter `/exit` to quit or `/clear` to forget chat history. Nothing is downloaded by the launcher.

Alternatively, open PowerShell in this directory:

```powershell
.\start_local_ai.ps1 --status
.\start_local_ai.ps1 --interactive --agent
.\start_local_ai.ps1 --task fast "Summarize this concept in three bullets"
.\start_local_ai.ps1 --task reasoning --think on "Solve and check this problem"
.\start_local_ai.ps1 --agent "Create hello.txt with the text Hello, then read it back"
.\start_local_ai.ps1 --agent --swarm "Inspect and test a small coding task in the workspace"
.\start_local_ai.ps1 --route-only --task coding "Fix a Python bug"
```

If PowerShell policy blocks the scripts, use the supplied `.cmd` launcher, which requests a process-only execution-policy bypass for that launch. The project is dependency-free beyond Python 3.10+, Ollama and NVIDIA's existing driver.

## Verified hardware and model

| Component | Observed |
|---|---|
| Laptop | ASUS TUF Gaming A18 FA808UP; BIOS FA808UP.316 |
| CPU | AMD Ryzen 7 260, 16 logical threads; Radeon 780M iGPU |
| RAM | 31.26 GiB usable; ~17 GiB available before the latest test |
| GPU | NVIDIA RTX 5070 Laptop, 8,151 MiB VRAM; driver 591.91; CUDA compute 12.0 |
| Disk | More than 740 GiB free on C: at inspection |
| OS / runtime | Windows 11; Ollama 0.40.23; Python 3.12 |
| Power | AC attached, Windows Balanced; OEM Turbo plan exists |

Your existing 5.24 GiB Qwen3.5-9B Q4_K_M GGUF was found under LM Studio's model directory and imported locally as `local-qwen3.5-9b:latest` using Qwen3.5's native renderer and parser. No model redownload was needed. Ollama confirmed completion, tools and thinking support; the actual inference runner offloaded **33/33 layers** and `ollama ps` reported **100% GPU** with a 4,096-token context.

The launcher uses a dedicated private server `127.0.0.1:11438`, a project-local model store (`models/`), one request and one loaded Ollama model, Flash Attention, Q8 KV cache, 16K default context, 10-minute keepalive, and a persistent project-local CUDA JIT cache. Settings are applied to a new server process, not globally to Windows. If a server already occupies the port, setup warns that its settings cannot be guaranteed. It never kills unrelated processes.

## Real benchmark, 17 December 2026

| Qwen3.5-9B mode | Exact checks | Median generation | Median request wall time | Peak total GPU memory |
|---|---:|---:|---:|---:|
| Thinking off | 5/7 | 39.0 tok/s | 0.884 s | 7,001 MiB |
| Thinking on | 6/7 | 50.5 tok/s | 9.411 s | 6,954 MiB |

The seven checks cover arithmetic, structured extraction, dependency planning, Python trace, bug diagnosis, and two native tool workflows. Thinking off failed arithmetic and Python trace; thinking on fixed those but failed exact JSON formatting in the bug-diagnosis case. These are small synthetic checks, not a broad coding/agent benchmark. First cold startup was much slower (25.5 s model load and 75.9 s cold prefill in the first benchmark); warm latency varies substantially with prompt and answer length. `outputs/benchmark.json` and `outputs/benchmark-thinking.json` include complete results. A separate real agent run created and read back an 18-byte `readiness_probe.txt` with the requested exact content, using two native file tool calls.

## Task routing and swarm

- `--task auto` classifies requests by content. Fast, reasoning, coding, vision and agent routes have model preferences configured in `models.json`. The router checks installed models, capabilities, free GPU/RAM, temperature and context headroom, and can try a different eligible model if a retryable initial call fails. It incorporates matching recent benchmark results for models actually measured. Fit estimates are conservative and not guarantees.
- `--think auto` defaults to fast direct generation for simple/tool tasks and thinking for direct reasoning or coding; explicit `--think on/off` overrides this. For more difficult tasks, enable thinking and permit a higher time/output budget. The calculation tool handles exact bounded numeric arithmetic in agent mode.
- `--swarm` runs a planner, read-only researcher, worker, read-only tester and reviewer, then one repair/re-review if needed. This is a sequential same-model workflow, **not parallel copies of a bigger model**; it adds inference time to improve evidence gathering and independent checks. One model stays resident to limit GPU contention. Simple tasks should use ordinary agent mode.
- `--agent` enables workspace-scoped file tools. Default workspace is `work/`. `--workspace 'C:\path\to\project'` explicitly selects an existing project. `--overwrite` permits existing-file replacement and edits. `--allow-commands` enables only predefined Python/Node/npm test/build checks; use it only in trusted projects because those checks execute project code. There is no arbitrary shell, browser, network, external publishing, credential access, or unrestricted filesystem tool. Path protections are defense-in-depth, not an operating-system sandbox. Quality is bounded by the model; verify consequential output.
- `--max-rounds`, `--max-tools`, `--time-budget`, `--max-tokens` and `--context` control practical resource limits. The original benchmark used 4K; live single-request checks now confirmed 16K for both Ollama models. Larger contexts consume VRAM and long-prompt quality was not benchmarked. The router can reduce a requested context to fit; `--force` bypasses memory estimation and should not be used routinely. The CLI caps tool outputs and avoids forwarding prompts/file contents into persistent run logs.

## System monitor and token speed

The WebUI launcher starts a hidden read-only hardware sampler with 5-second samples retained for 7 days in `outputs/resource_history.sqlite3`. The monitor charts support 1-hour, 6-hour, 24-hour and 7-day ranges, with yellow caution lines for GPU utilization (95%), GPU temperature (85 C), VRAM, CPU, RAM and disk usage. Current readings refresh every 1.5 seconds; charts load persisted history even after the monitor tab was closed. Completed chat generation speeds are recorded locally for the inference history chart. The token tracker handles OpenAI-style SSE, NDJSON and JSON responses without reading the prompt body; it uses backend token/timing counts when available and marks estimates with `~`. GPU readings use `nvidia-smi`; CPU, memory and battery use Windows APIs; network and disk activity use `psutil` when installed; active model allocation comes from Ollama's local `/api/ps`. Some laptop sensors, disk I/O and FPS may be unavailable. Rerun `start_webui.ps1` after asset changes, then hard-refresh Open WebUI.

## Optional alternative models

The single G.W.E.N. WebUI at `http://127.0.0.1:3000` connects to the two local Ollama models and `qwen4-fable` from llama.cpp. The **Models** menu in the lower-right of the chat starts and stops each model and refreshes its live state every five seconds. **Running** means loaded and ready, **Idle** means installed but unloaded, and **Offline** means its server or model is unavailable. WebUI startup leaves Fable off until you press Start; use `start_webui.ps1 -StartFable` to launch it immediately. Fable allocates one 16K-token slot with Q8 KV cache and four GPU layers; the remaining work runs on CPU. Fable may be slower on long prompts. The llama.cpp UI on port 8091 is the inference endpoint; use G.W.E.N. WebUI for chat.

## Memory and local self-repair

`start_webui.ps1` now enables the project workspace tools by default. In a new chat, select the Project G.W.E.N MCP server under **+ > Tools**, then ask the selected local model to inspect a file, fix it, and run `run_project_check`. Its tools can read, create and edit files inside this harness, inspect exact byte counts and trailing newlines, and run only predefined Python/Node/npm checks. To launch with read-only workspace access, use `start_webui.ps1 -SelfRepair:$false`. The local tools are bounded, but project tests can execute code from this workspace, so review consequential changes.

For a dedicated local repair run, use `self_repair.ps1 -Task 'Describe the issue and desired result'`. It uses the 9B model by default, with a planner, worker, tester, reviewer and one repair pass. Pass `-Workspace 'C:\path\to\project'` for another trusted project or `-Model qwen4-fable/qwen4-fable` to try Fable. The repair path was smoke-tested with a real file change, exact byte inspection and an independent review; that does not make model output infallible.

Open WebUI's saved memory background review and context compaction are enabled on this installation. Review or delete memories under **Settings > Personalization**. Reviews run every ten turns; compaction starts when a conversation is estimated at 12,000 tokens and keeps approximately 25% of recent messages. These features summarize prior chat; they do not alter model weights or guarantee recall. A long single message can still exceed 16K tokens.

The installed and verified models are your local Qwen3.5 9B and Qwen3.5 4B. Both appear in the same Open WebUI model selector; use 4B for faster everyday requests and 9B for more demanding reasoning and coding. The 2B alternative is configured in the router but is not installed. When the Ollama registry is reachable, download additional profiles with:

```powershell
.\setup.ps1 -Profile Fast
```

For the lighter 2B option too, use `-Profile All`. The current environment cannot resolve `registry.ollama.ai`, so those downloads have not completed; retry when DNS/network access is restored. The router already lists 4B and 2B candidates but will use only installed models.

The router can use Qwen3.5 4B for simple tasks and vision when its API capability is confirmed. Other candidate configurations include Qwen3.5 2B, MiniCPM 5 2B, Spark-X2.6 4B, LFM2.5 8B-A1B and Gemma 4 QAT variants. These are candidates, not verified comparative winners. Compare each installed model on the same benchmark before promoting it. The text-only imported 9B GGUF does not support images; use 4B for image requests. Qwen4 via LookAtMyQuant is not the production default: its larger model and experimental streaming backend have not been verified on this laptop.

Once the local server is started:

```powershell
python local_ai_benchmark.py --model ollama/local-qwen3.5-9b:latest --context 4096 --output outputs/benchmark.json
python local_ai_benchmark.py --model ollama/local-qwen3.5-9b:latest --context 4096 --thinking --max-tokens 1024 --output outputs/benchmark-thinking.json
```

## Power and cooling

The GPU initially had only 367 MiB free. Later idle checks showed ~6.1 GiB free and ~50°C; the live benchmark then ran fully on GPU. Close unrelated heavy GPU workloads before starting and keep the laptop plugged in and well ventilated. The optional `tune_power.ps1 -Mode Status` reports available power plans; an attempted switch to OEM Turbo was denied by Windows and **Balanced was not changed**. Choose ASUS Armoury Crate Turbo or Performance manually on AC if desired. A successful script-managed change can be reversed with `tune_power.ps1 -Mode Restore`. No BIOS, voltage, registry, overclock, or global security settings were changed.

## Codex Astra handoff

`CODEX_SWARM_PROMPT.md` is a ready-to-use engineering prompt for a supported GPT-6.3 Astra Extra High Codex session. Astra is a separate hosted engineering model, not the local inference model. This laptop harness runs Qwen locally without a cloud API key. Choose Astra and Extra High in Codex if your account exposes them and paste the prompt.

## Files

- `launch_local_ai.cmd`, `start_local_ai.ps1`, `setup.ps1`: launch and import/download workflows.
- `agent_harness.py`, `local_ai_agent.py`: CLI and agent orchestration.
- `local_ai_runtime.py`, `models.json`: hardware discovery, routing, local API adapters and model profiles.
- `local_ai_tools.py`: bounded workspace tools; `SYSTEM_PROMPT.md`: model instruction.
- `local_ai_benchmark.py`, `outputs/benchmark*.json`: reproducible benchmark and measured results.
- `tune_power.ps1`: optional reversible plan selection; `CODEX_SWARM_PROMPT.md`: next engineering pass.

## Final readiness verification

- Python bytecode compilation and PowerShell script parsing passed. The three offline regression tests (`python -m unittest test_local_ai -v`) passed, covering bounded calculator operations, traversal/credential/device/overwrite restrictions, local endpoint restriction, routing classification and distinct swarm role permissions.
- `start_local_ai.ps1 --status` launched the real local server and found the imported 9B model.
- The first swarm smoke test failed because the initial worker inherited the planner's read-only framing. The handoff was corrected. A fresh run (`swarm_probe_v2.txt`) used the real model, generated a plan, invoked `write_file` then `read_file`, and used `read_file` independently in the reviewer. PowerShell confirmed exactly `SWARM_READY` plus LF (12 bytes). The run exited 0; six measured inference requests totaled about 11.7 s, including about 2.75 s model load in the first request. This is limited smoke-test evidence, not a guarantee that every swarm task succeeds.
- Actual last GPU snapshot after testing: 6,208/8,151 MiB free, 53°C, 8% utilization. Windows remained on Balanced.
- The portable source archive excludes the installed multi-gigabyte weights, CUDA cache, private work files and raw server logs. The local working directory already contains the imported model and does not need to be extracted from the archive.
