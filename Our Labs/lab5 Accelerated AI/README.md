# Lab 5 · High-Load ML Pipeline Testbed

### Purpose of the Laboratory

This laboratory is a **hands-on load-testing and performance-engineering testbed** for an event-driven, AI-assisted cybersecurity pipeline.

In this lab, we will:

* Focus on **stress-testing an ML detection pipeline under realistic and adversarial traffic**, rather than training complex deep-learning models.
* Gradually introduce **varying loads** and observe **where and why the pipeline breaks**.
* Observe **the behaviour of the Security Operations Centre (SOC)** as the pipeline is pushed.

The testbed mirrors a real-world **Security Operations Centre (SOC) / Security Information and Event Management (SIEM)** streaming analytics environment composed of four core layers:

1. **Load & Telemetry Generator** (`Locust`) — simulates corporate workstations and compromised hosts streaming security events at controllable rates and burst shapes.
2. **Event Streaming Broker** (`Redpanda`) — decouples event ingestion from ML analysis, buffers traffic spikes, and partitions streams for parallel consumption.
3. **ML Analyzer & Model Serving Layer** (`AI Worker` + optional `Dynamic Batching Server`) — encodes features, scores anomalies with `IsolationForest` (`sklearn` or compiled `Treelite`), and enriches detections with **MITRE ATT&CK** tactics and techniques.
4. **Observability & Benchmarking Stack** (`ClickStack` + thin `Streamlit` companion) — collects real-time **Metrics, Distributed Traces, and SIEM Alert Logs** via OpenTelemetry into ClickHouse, visualises pipeline health live, and exports quantitative run comparisons for your lab report.

### Environment and measurement scope

The setup runs on a **standard CPU-only laptop** (Windows, macOS, or Linux) with the four layers grouped across **two lightweight Docker containers** for running the core layers. Below are the computer's specifications:

- **OS:** Windows 11 Home
- **CPU:** Intel(R) Core(TM) Ultra 7 155U
- **RAM:** 32 GB

## 1. Tools warm-up

### 1.1 Streamlit — offline benchmark

### Offline CPU benchmark

The model was trained and the Treelite checkpoint exported before any load test.

The refreshed benchmark (median) gave:

| Engine / batch | Preprocess (ms) | Inference (ms) | ms/event | Approx. EPS |
|---|---:|---:|---:|---:|
| `sklearn-single`, 1 | 1.50 | 108.25 | 109.7497 | 9.1 |
| `treelite (1T)`, 64 | 0.45 | 10.85 | 0.1766 | 5,663.0 |

![Offline benchmark](report_assets/offline_benchmark.png)

---



### 1.2 Locust — generate load

The warm-up used one Locust process with Run Id `warmup`, Engine `treelite`, Batch Size 64, Threads 1, and the default 5 requests/s per user. The 5-user phase ran for 30 s; the load was then raised to 40 users for 60 s.

| Phase | Requests | Measured RPS | HTTP p95 | Failures |
|---|---:|---:|---:|---:|
| 5 users, 30s | 755 | 25.13 | 23 ms | 0 |
| 40 users, 60s | 12,060 | 201.00 | 76 ms | 0 |

**Why can ClickStack end-to-end p95 be higher?**
* Locust's p95 measures only the HTTP POST round trip from the producer to Redpanda's Pandaproxy.
* The worker's queue wait, feature preprocessing, inference, enrichment, and commit happen asynchronously after the POST is accepted, so they are not in Locust's response time. ClickStack's E2E p95 includes that downstream queue and processing time.

### 1.3 Dashboard — metrics

The highest worker utilization during the warm-up was **10.8%** (tile 5), with peak lag **28 events** and p95 E2E **96.36 ms**.
* A healthy pattern: produced and processed move together, lag stays near zero, and utilization is far below 70%.

### 1.4 ClickStack Logs — find an attack

A sample warm-up alert chosen:

| Field | Value |
|---|---|
| Host | `win-14` |
| User | `user_005` |
| MITRE technique | `T1059.001:PowerShell` |
| Anomaly score | `0.06828` |
| E2E latency | 99.81 ms |
| Event ID | `7bc17774-1987-458d-8f1e-63035425f93c` |

The warm-up produced **4,205 logged alerts** and scored **4,224 attacks**; **19** scored attacks were missed, precision was **100.0%**, and recall was **99.6%**.

* The Baseline run produced 172 alerts, **168 of them late**, across 30 hosts, with no duplicate rows. 

![ClickHouse export of exp0_baseline alert rows (additional 10 shown)](report_assets/clickstack_exp0_alerts.png)

### 1.5 ClickStack Traces — follow one event

The reconstructed Stage 5 trace (TraceId `f5b138fe9ba2e5b5d479e6a12c3d9162`, 16 spans) shows:

| Span | Service | Duration |
|---|---|---:|
| `produce.security_event` | `lab5-locust-producer` | 35.17 ms |
| `worker.process_batch` (first batch) | `lab5-ai-worker` | 72.16 ms |
| `inference_server.dynamic_batch` | `lab5-inference-server` | 8.58 ms |
| `worker.threat_intel_lookup` | `lab5-ai-worker` | 32.28 ms |

* The producer timestamp to the first `worker.process_batch` start is a **227.86 ms** queue/transport/batching gap. The worker then spent **72.16 ms** processing the batch, which includes the 2 ms/event enrichment wait and the inference call.
* The trace has five `worker.process_batch` spans and four inference-server/threat-intel pairs; the full list is in [`exports/exp5_trace_spans.csv`](exports/exp5_trace_spans.csv).

### 1.6 Streamlit — compare runs

The warm-up run is **PASS**. The numbers that decide it are:
* **p95 E2E 96.36 ms** (limit 1,000 ms),
* **peak lag 28 events** (limit 500).

The run also processed 13,575/13,575 events, with mean queue wait 47.44 ms, mean inference 0.38 ms, and max utilization 10.8%.

* The full list is in [`exports/warmup_check.csv`](exports/warmup_check.csv).


---

## 2. Reference experiments

### 2.1 How each stage was run

All runs used Locust's built-in shapes and the pipeline options below. Locust started and stopped the worker group (and, for Stage 5, the inference server) automatically.

| Stage | Run Id | Shape / topic | Produce batch | Engine | Batch size | Workers | Enrich ms |
|---|---|---|---|---:|---|---:|---:|
| 0 | `exp0_baseline` | `burst` / `secops.raw.1p` | 1 | `sklearn-single` | 1 | 1 | 0 |
| 1 | `exp1_batch` | `burst` / `secops.raw.1p` | 1 | `sklearn-batch` | 64 | 1 | 0 |
| 2 | `exp2_treelite` | `burst` / `secops.raw.1p` | 1 | `treelite` | 64 | 1 | 0 |
| 3 | `exp3_one_worker` | `attack_surge` / `secops.raw.4p` | 5 | `treelite` | 16 | 1 | 2 |
| 4 | `exp4_scaled` | `attack_surge` / `secops.raw.4p` | 5 | `treelite` | 16 | 4 | 2 |
| 5 | `exp5_dynbatch` | `attack_surge` / `secops.raw.4p` | 5 | `remote` | 16 | 4 | 2 |

Representative commands (the same options were used for every repeat):

```bash
# Stages 0–2
uv run locust -f src/lab5/locustfile.py --shape burst \
  --run-id exp0_baseline --target-topic secops.raw.1p \
  --engine sklearn-single --batch-size 1 --threads 1 \
  --headless --csv logs/exp0_baseline

# Stages 3–5
uv run locust -f src/lab5/locustfile.py --shape attack_surge \
  --run-id exp3_one_worker --target-topic secops.raw.4p \
  --engine treelite --batch-size 16 --threads 1 --enrich-ms 2 \
  --workers 1 --produce-batch 5 --headless --csv logs/exp3_one_worker
```

For Stage 4 only, `--workers 4`; for Stage 5, `--engine remote --workers 4`. The Stage 5 server was polled during the run; the last `/health` before shutdown was:

```json
{"status":"ok","total_requests":2602,"total_rows":33435,
 "total_batches":1278,"avg_dynamic_batch_rows":26.2}
```

That is 2,602 remote requests coalesced into 1,278 batches (2.04 requests/batch) and 33,435 rows (26.2 rows/batch), confirming that dynamic batching was active.

### 2.2 Measured results

**Reference machine:**

| `run_id` | SLA | Peak EPS | Max lag | Max utilization, % | p95 E2E, ms |
|---|---|---:|---:|---:|---:|
| `exp0_baseline` | FAIL | 12 | 3,048 | 99 | 49,042 |
| `exp1_batch` | PASS | 172 | 44 | 84 | 350 |
| `exp2_treelite` | PASS | 186 | 14 | 10 | 147 |
| `exp3_one_worker` | FAIL | 412 | 20,767 | 97 | 41,571 |
| `exp4_scaled` | PASS | 938 | 296 | 74 | 734 |
| `exp5_dynbatch` | FAIL (varies) | 773 | 534 | 85 | 1,886 |

**Results from stages:**

| Stage | `run_id` | SLA | Peak EPS | Max lag | Max utilization, % | p95 E2E, ms |
|---:|---|---|---:|---:|---:|---:|
| 0 | `exp0_baseline` | FAIL | 10.2 | 3,423 | 99.2% | 50,020.63 |
| 1 | `exp1_batch` | PASS | 204.6 | 30 | 79.4% | 258.99 |
| 2 | `exp2_treelite` | PASS | 207.2 | 12 | 9.8% | 103.52 |
| 3 | `exp3_one_worker` | FAIL | 355.2 | 18,516 | 95.7% | 29,452.05 |
| 4 | `exp4_scaled` | PASS | 1,013.4 | 176 | 65.6% | 212.95 |
| 5 | `exp5_dynbatch` | FAIL | 859.8 | 4,746 | 97.3% | 16,275.90 |

![Streamlit six-run comparison](report_assets/streamlit_summary.png)

**Stage 0 — Naive baseline.** The single-event sklearn engine overloaded: Locust accepted all 3,799 requests with 0 failures, but the worker scored only 476. Peak lag reached 3,423, utilization reached 99.2%, and p95 E2E was 50.0 s. This is the asynchronous blind spot: HTTP 2xx does not mean the event was scored.

**Stage 1 — Micro-batching.** Batching 64 events per sklearn call raised throughput to a 204.6 EPS peak, cleared the backlog (lag 30), and processed 3,794 of 3,793 produced events. p95 fell to 258.99 ms and the run passed.

**Stage 2 — Compiled model.** Treelite cut mean inference from 15.87 ms to 0.59 ms and utilization from 79.4% to 9.8%, with lag 12 and p95 103.52 ms. The gain is spare capacity: the same load is handled with far less worker busy time.

**Stage 3 — One worker is not enough.** The 2 ms/event enrichment wait caps one worker, and the `attack_surge` load with 5 events per POST exceeds that capacity. Processed 17,074 of 31,940 produced events, peak lag was 18,516, and p95 E2E was 29.45 s. Inference itself was only 0.40 ms/event; the time was lost in the queue.

**Stage 4 — Horizontal scaling.** Four workers on the four-partition topic processed 33,525 events, kept peak lag at 176, and held p95 to 212.95 ms. The SLA passed; utilization was 65.6%, well below the overload range.

**Stage 5 — Shared model server with dynamic batching.** Remote inference cost 5.33 ms/event (versus 0.39 ms in-process) because of the HTTP hop and dynamic-batch accumulation. Peak lag was 4,746 and p95 was 16.28 s, so the run failed even though 33,435 events were processed. `/health` showed 2,602 requests merged into 1,278 batches, so batching was working; for this tiny model the extra hop outweighed the batching benefit.

### 2.3 Security impact of overload

* The model's precision/recall are conditional on events that actually reached scoring. Events still in the queue have no model verdict, so the raw recall among scored events can look excellent while most attacks are unscored. The table below makes that gap explicit.
* “Unscored” is `produced − processed`; “approx. injected” is 30% of produced (the configured attack weight); “coverage” is attacks scored divided by that approximation.

| Run | Produced | Processed | Unscored | Attacks scored | True positives | Missed (scored) | Precision | Recall | Alerts | Late alerts | Duplicates |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `exp0_baseline` | 3,799 | 476 | 3,323 | 172 | 172 | 0 | 100.0% | 100.0% | 172 | 168 | 0 |
| `exp1_batch` | 3,793 | 3,794 | −1 | 1,214 | 1,209 | 5 | 100.0% | 99.6% | 1,209 | 0 | 0 |
| `exp2_treelite` | 3,795 | 3,799 | −4 | 1,216 | 1,212 | 4 | 100.0% | 99.7% | 1,212 | 0 | 0 |
| `exp3_one_worker` | 31,940 | 17,074 | 14,866 | 5,260 | 5,232 | 28 | 100.0% | 99.5% | 5,232 | 4,537 | 0 |
| `exp4_scaled` | 33,380 | 33,525 | −145 | 10,370 | 10,301 | 69 | 100.0% | 99.3% | 10,301 | 0 | 0 |
| `exp5_dynbatch` | 33,380 | 33,435 | −55 | 10,345 | 10,288 | 57 | 100.0% | 99.4% | 10,288 | 6,060 | 0 |

* The negative “unscored” values in Stages 1, 2, 4, and 5 are accounting differences (final requests/in-flight events), not negative backlog.

Additional reporting:
* Stage 0 only 172 of roughly 1,140 injected attacks (about 15%) were scored, and 168 of 172 alerts were late.
* Stage 3 scored about 55% of its approximately 9,582 injected attacks, with 4,537 late alerts.
* Stage 4 processed essentially everything and had zero late alerts.
* Stage 5 processed most events but still had 6,060 late alerts because the remote hop added latency.

These counts also show why the model's 100% precision among scored events is **not** the same as 100% protection under overload: the **unscored backlog** is the blind spot, and late alerts degrade the operational value of the detections even when the flag is correct.

---

## 3. Own experiment

**Question:** How many workers are needed for the `attack_surge` load with the 2 ms enrichment wait?

**Hypothesis:** One worker handles at most about 500 EPS because every event waits 2 ms in the enrichment step. The surge peaks at about 900–1,000 EPS, so two workers (about 1,000 EPS) should be just enough and meet the SLA.

**Load:** Locust `attack_surge` (5 → 40 → 5 users), `secops.raw.4p`, `--produce-batch 5`, `treelite`, batch size 16, threads 1, enrich-ms 2. Only the worker count changed. Each condition was repeated twice.

**Before / after:**

| Run ID | Workers | Produced / processed | Avg / peak EPS | Max lag | Mean queue (ms) | Mean inference (ms) | Mean enrich (ms) | p95 E2E (ms) | Max util | SLA |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `custom_w1_1` | 1 | 33,385 / 18,971 | 280.6 / 379.6 | 18,358 | 14,283.23 | 0.29 | 2.06 | 29,673.51 | 95.6% | FAIL |
| `custom_w1_2` | 1 | 33,090 / 18,402 | 275.2 / 376.4 | 18,782 | 14,429.03 | 0.30 | 2.06 | 29,525.26 | 94.7% | FAIL |
| `custom_w2_1` | 2 | 33,530 / 33,540 | 550.5 / 767.0 | 7,362 | 5,427.65 | 0.30 | 2.06 | 16,499.11 | 96.2% | FAIL |
| `custom_w2_2` | 2 | 33,435 / 33,525 | 536.9 / 756.2 | 7,566 | 5,545.98 | 0.31 | 2.06 | 16,496.81 | 96.2% | FAIL |
| `custom_w3_1` | 3 | 33,555 / 33,570 | 520.7 / 823.0 | 5,558 | 4,401.48 | 0.39 | 2.10 | 16,346.13 | 71.3% | FAIL |
| `custom_w3_2` | 3 | 33,450 / 33,525 | 511.8 / 819.6 | 5,708 | 4,540.81 | 0.34 | 2.08 | 16,945.63 | 70.2% | FAIL |

**Averages by condition:**

| Workers | Runs | Produced (mean) | Processed (mean) | Max lag (mean) | p95 E2E (mean) | Max util (mean) | SLA |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 2 | 33,237.5 | 18,686.5 | 18,570.0 | 29,599.4 | 95.2% | FAIL |
| 2 | 2 | 33,482.5 | 33,532.5 | 7,464.0 | 16,498.0 | 96.2% | FAIL |
| 3 | 2 | 33,502.5 | 33,547.5 | 5,633.0 | 16,645.9 | 70.8% | FAIL |

![Custom experiment — Number of workers vs SLA](report_assets/custom_experiment.png)

**Change:** worker count only (1 → 2 → 3), with the same load, engine, batch size, enrichment wait, topic, and produce batch.

**Conclusion: the hypothesis was rejected.**
* Two workers did not meet the SLA: peak lag was 7,464 and p95 was 16,498 ms. Three workers cut the mean peak lag from 18,570 to 5,633 (−70%) and freed capacity (mean max utilization 70.8% versus 95.2%), but p95 stayed at about 16.6 s and the run still failed
* The Stage 4 measurement with four workers is the first condition that met both SLA limits (lag 176, p95 212.95 ms). The simple “500 EPS per worker” estimate was optimistic: the measured peak throughput was about 380 EPS for one worker, 767 for two, 823 for three, and 1,013 for four.
* The third worker added much less capacity than the second, and the fourth worker was what covered the surge peak. The result is consistent with the queue being the bottleneck: with one worker the queue grew to about 18.5k events; with two it fell to about 7.5k; with three to about 5.6k; only four workers kept it near 176.

---

**Note:** The custom rows (for the experiment) and the six-run averages (reference experiments) are detailed in [`exports/lab5_comparison.csv`](exports/lab5_comparison.csv).

---

## 4. Answers to the seven analysis questions

### 1. Async blind spot

* Stage 0 had **0% Locust failures**, 3,799 requests, and an HTTP p95 of about 93 ms, but only **476 / 3,799** events were scored, peak lag was **3,423**, utilization reached **99.2%**, and p95 E2E was **50,020.63 ms**.
* Ingestion succeeds because Redpanda accepts the POST and acknowledges it; the consumer is the bottleneck.
* The producer cannot see the queue, so a load generator needs pipeline-side signals (processed EPS, lag, E2E latency) to validate an asynchronous system.

### 2. Little's Law

* Using the 40-user phase of the warm-up (14 four-second steps, 56 s), the average lag was **37.14 events** and the average scored throughput was **402.83 EPS**.
* Little's Law gives a mean queue delay of **37.14 / 402.83 ≈ 0.0922 s ≈ 92 ms**, close to the warm-up p95 E2E of **96.36 ms**. Across the whole warm-up the average lag was 20.62 and the average EPS 203.36, giving about 101 ms.

* Dividing peak lag by average throughput during a burst is a poor p95 estimate because the peak lag is a single 4-second bucket (56 events here), the average throughput includes ramp/drain/idle periods, and the ratio is a mean residence time, not the 95th percentile of the event-latency distribution.
* Queueing delay is nonlinear and depends on arrival/service variance; a 4-second aggregate also smooths short spikes. The 92 ms estimate is therefore a useful mean, not a p95 prediction.

### 3. Batching vs compilation

Streaming mean inference:

- `exp0 → exp1`: 120.10 → 15.87 ms, a reduction of **104.23 ms** (**−86.8%**).
- `exp1 → exp2`: 15.87 → 0.59 ms, a reduction of **15.28 ms** (**−96.3%**).

Batching saved more **absolute** time per event; compilation produced the larger **percentage** reduction. The offline benchmark supports the same progression: `sklearn-batch` 64 was 1,364.6 EPS, `treelite (1T)` 64 was 5,663.0 EPS, and `treelite (auto)` 64 was 22,998.4 EPS.

### 4. Amdahl's Law and the Stage 3 bottleneck

For `treelite (auto)` at batch 64: preprocess **0.42 ms**, inference **2.36 ms**, total **2.78 ms**. Preprocessing is **0.42 / 2.78 = 15.1%** of the batch. If inference took zero time, the batch would bottom out at 0.42 ms, a theoretical maximum speedup of **2.78 / 0.42 ≈ 6.62×**.

Stage 3 was not inference-bound: mean inference was **0.40 ms/event**, enrichment was **2.07 ms/event**, mean queue wait was **14,717.85 ms**, and utilization was **95.7%**.
* A faster model would not remove the 2 ms/event enrichment wait or the single-worker queue capacity; the bottleneck is the enrichment wait plus the consumer/queue design. More workers/partitions or a cheaper, cached enrichment path would help.

### 5. Model server

* Stage 4 mean inference was **0.39 ms/event**; Stage 5 mean worker-side remote inference was **5.33 ms/event**, an increase of **4.94 ms** (about **13.7×**). The remote path adds HTTP request/response and dynamic-batch accumulation; `/health` showed 2,602 requests merged into 1,278 batches with 26.2 rows per batch.
* A separate model server is still the right choice when many workers/services share one model, when inference must scale or version independently, when a centralized GPU/serving tier is needed, or when batching across services is valuable. For this tiny CPU model at this load, the extra hop outweighed the batching benefit.

### 6. Partitions and threads

`secops.raw.1p` has one partition, so a four-worker consumer group can assign work to at most one active worker; the other three idle. `secops.raw.4p` has four partitions and can use four consumers.
* With several worker processes, `--threads 1` prevents each Treelite process from independently trying to use all 14 CPUs and oversubscribing the host; one thread per process lets four processes run in parallel.

### 7. Custom experiment: surprise and next change

The **biggest surprise** was that two workers still failed and three workers only reduced the backlog by about 70% while leaving p95 near 16.5s.
* The measured per-worker peak throughput was about 380–400 EPS, not 500, and the third worker added much less capacity than the second.
* If traffic grew tenfold (about 10,000 EPS), we would consider first running a controlled scale-out test: add topic partitions and consumers, and decouple/cache the enrichment step, rather than optimizing already-fast Treelite inference.
* Four workers at roughly 250 EPS/worker cap near 1,000 EPS, so tenfold traffic would need a much larger partition/consumer count or a different architecture.
