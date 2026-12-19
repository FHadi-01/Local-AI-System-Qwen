# RTX 5070 Laptop performance comparison — 18 December 2026

Decision: retain current settings. No candidate demonstrated a repeatable improvement free of the observed power/clock variation. Neither requested target (>120 tok/s for 4B, >100 tok/s for 9B) was reached.

Both Q4_K_M models used the same local Ollama 0.40.23 CUDA server, 4096 context, temperature 0, seed 42, thinking off, one sequential request at a time, a fixed 256-token hash-table explanation workload, and seven exact-answer/tool checks with a 320-token cap. All speed workloads emitted exactly 256 tokens. Speed is backend eval_count / (eval_duration / 1e9), excluding prompt processing and model load. JSON reports also retain prompt timing, load time, request wall time, quality responses and GPU snapshots.

The active server log confirmed Flash Attention, Q8 KV cache, 33/33 layers offloaded, baseline batch size 512, and baseline eight CPU threads. Turbo remained the observed Windows power plan; AC/charged battery was observed. No power, clock, quantization, server-environment, model or routing defaults were changed.

Each profile was requested three times in reordered passes, with an unload/reload and identical warmup for each run. The initial sweep used a 16-token warmup. The separate confirmation used a full 256-token warmup with the same prompt as its measured request; its results should be compared within that phase. One final initial-sweep 9B batch128 run was excluded after a briefly overlapping confirmation process was stopped. Its raw measurements remain labeled in the report; two uncontaminated repetitions remain for that cell.

## Initial sweep

| Model | Profile | Decode median tok/s | Range | Exact checks |
|---|---|---:|---:|---:|
| qwen3.5:4b | baseline | 78.59 | 78.19–86.24 | 12/21 |
| qwen3.5:4b | batch128 | 79.14 | 77.35–79.41 | 12/21 |
| qwen3.5:4b | batch1024 | 78.09 | 78.05–78.46 | 12/21 |
| qwen3.5:4b | threads4 | 78.67 | 77.80–79.50 | 12/21 |
| local-qwen3.5-9b:latest | baseline | 52.01 | 51.40–52.92 | 15/21 |
| local-qwen3.5-9b:latest | batch128 | 53.99 | 52.06–55.92 | 10/14 |
| local-qwen3.5-9b:latest | batch1024 | 57.50 | 52.53–58.06 | 15/21 |
| local-qwen3.5-9b:latest | threads4 | 53.45 | 49.61–61.45 | 15/21 |

Raw report: [JSON](outputs/performance-compare-20261218-143922.json).

## Longer-warmup confirmation

| Model | Profile | Decode median tok/s | Range | Exact checks |
|---|---|---:|---:|---:|
| qwen3.5:4b | baseline | 69.46 | 69.23–69.89 | 12/21 |
| qwen3.5:4b | batch1024 | 68.84 | 67.56–69.69 | 12/21 |
| local-qwen3.5-9b:latest | baseline | 50.43 | 47.05–53.19 | 15/21 |
| local-qwen3.5-9b:latest | batch1024 | 61.39 | 50.12–61.84 | 15/21 |

Raw report: [JSON](outputs/performance-compare-20261218-144519.json).

## Interpretation

4B: the initial medians differed by about 1%. In confirmation, batch1024 was slightly slower than baseline (68.84 versus 69.46 tok/s). Keep baseline.

9B: batch1024 had a higher confirmation median, but the paired changes were approximately +31%, -1%, and +15%. The GPU also moved between about 42 W / 9001 MHz memory and 100–109 W / 12101 MHz memory during the experiment. These changing operating conditions prevent attributing the apparent gain confidently to batch size. Keep baseline until a stable-power comparison establishes an improvement.

Quality was unchanged across profiles: 4B passed 4/7 and 9B 5/7 in every run. Both failed arithmetic and Python trace; 4B also failed bug diagnosis. This comparison uses thinking off; it does not replace the earlier thinking-on results or establish broad coding quality. The speed workload is a fixed-length throughput probe, not an accuracy score.

GPU snapshots reached at most 73 C. Snapshots before/after requests are not continuous peak telemetry, and other desktop GPU activity was not controlled. The workload and request options were controlled; laptop boost behavior was not fixed. No hardware overclock, voltage change, weight quantization change, or server restart was performed.

Reproduce from this directory: `python performance_compare.py` and, after it exits, `python performance_compare.py --confirm`. A process lock now prevents concurrent invocations. Reports receive unique timestamps.

Ollama references: [API options](https://github.com/ollama/ollama/blob/main/api/types.go), [Flash Attention and KV cache](https://github.com/ollama/ollama/blob/main/docs/faq.mdx).


# Power and clock investigation — 18 December 2026

## Finding

The large clock and power swings came from comparing runs at different operating phases and boost states. The earlier test's short 16-token warm-up did not reliably reach a steady sustained decode state. Laptop GPU clocks are dynamically boosted and then reduced under the GPU's power-management policy; movement between observed NVIDIA P-states P0/P2/P4 was not by itself evidence of a fault. During the measured before/after runs, NVIDIA reported no active power-cap, thermal-slowdown, hardware thermal, or external power-brake flags. Counter values were cumulative, so their historical nonzero totals do not show an active throttle during this test.

The laptop was on AC, fully charged, with Armoury Crate Turbo active and a reported maximum TGP of 115 W. NVIDIA also reported an enforced 115 W power limit. The 9B model reached roughly 103–110 W; the 4B model used roughly 90–96 W during decode. This shows normal GPU boost/power-state variation under a shared laptop thermal and power budget, rather than hitting a low configured GPU limit. Armoury Crate fan control stayed automatic.

NVIDIA Control Panel initially had the Ollama `llama-server.exe` profile set to inherit Normal power management. A reversible per-program trial selected Prefer maximum performance, then restored the inherited Normal value because measured gains were negligible. No global GPU setting, manual fan curve, clock offset, voltage, power limit, or BIOS setting was changed. Turbo remained active.

## Warm sustained baseline versus preference trial

Same local server, 4096 context, fixed sampling seed/temperature, 256-token speed prompt, 20 seconds of sustained warm-up, and the same seven exact quality/tool checks; three repetitions for each row. GPU telemetry was sampled every 200 ms throughout.

| Model | Inherited policy, default batch | Prefer max performance, default batch | Prefer max performance, batch 1024 | Quality per run |
|---|---:|---:|---:|---:|
| 4B | 88.00 tok/s | 88.61 tok/s | 88.47 tok/s | 4/7 for every setting
| 9B | 55.16 tok/s | 55.25 tok/s | 55.71 tok/s | 5/7 for every setting

Individual rates varied: 4B preference runs were 88.86, 87.73, and 88.61 tok/s; 9B preference runs were 55.08, 55.25, and 63.33 tok/s. Batch 1024 yielded 55.28, 55.71, and 61.41 tok/s for 9B. The changes do not support keeping the preference or changing batch size. The requested targets remain unmet: 4B reached 74% of 120 tok/s and 9B reached 56% of 100 tok/s on these decode measurements.

The 9B results are similar before and after the power-preference trial. Its 63.33 tok/s run coincided with 12,101 MHz memory clocks, while several other samples showed 11,101 MHz. This is a normal boost state transition within the laptop's power/thermal controls; forcing a driver preference did not eliminate it or materially raise the median.

Both speed profiles preserved the same quality score, but the benchmark's synthetic checks remain limited: 4B fails arithmetic, trace, and bug diagnosis; 9B fails arithmetic and trace. Changing sampling or quantization to chase tok/s would alter output quality and was not attempted.

## Artifacts and current settings

- Before setting trial and 20-second warm-up baseline: [JSON](outputs/performance-compare-20261218-145218.json), [200 ms GPU telemetry](outputs/performance-compare-20261218-145218.gpu.csv).
- Prefer-maximum-performance trial: [JSON](outputs/performance-compare-20261218-145635.json), [200 ms GPU telemetry](outputs/performance-compare-20261218-145635.gpu.csv).
- Current NVIDIA power-management profile for Ollama is restored to inherited Normal. Windows/Armoury Crate remains on Turbo.

NVIDIA describes maximum-performance mode as an application power preference, not a fixed clock lock: [NVIDIA support](https://nvidia.custhelp.com/app/answers/detail/a_id/3130/kw/application%20filter). Laptop OEM performance modes jointly manage temperature, wattage, and acoustics: [ASUS Armoury Crate modes](https://rog.asus.com/us/articles/guides/armoury-crate-performance-modes-explained/). Fixed clock/voltage overclocking is not a safe way to stabilize this laptop; the comparisons show that the measured gap needs a different inference/runtime or model path, not a power-profile override.
