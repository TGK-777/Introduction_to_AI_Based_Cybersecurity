# Lab 2 — Anomaly Detection

## Overview
This lab requires us to generate synthetic data and demonstrate how we can use unsupervised Machine Learning (`Isolation Forest` and an `Autoencoder`) to identify operational anomalies based on temporal features, moving beyond rigid threshold rules.

| File | Content |
|---|---|
| `Isolation_Forest_and_autoencoder_with_Evaluation_Metrics.ipynb` | Data generation, Isolation Forest, and Autoencoder code with their outputs |
| `employee_access_dataset.csv` | The generated access log (500 records) used for the results below |
| `Evaluation_Metrics.png` | Isolation Forest dashboard (decision boundary, ground truth, confusion matrix) |
| `Autoencoder_Evaluation_Metrics.png` | Autoencoder dashboard (reconstruction-error map, ground truth, confusion matrix) |

---

## Scenario — Employee Access & Facility Security
Employee office activity follows structured operational hours.
This scenario analyzes a 3-day access log (Nov 1–3, 2026, plus the early hours of Nov 4) of 500 check-ins by a pool of 50 employees, with a 15% anomaly rate:

* **Standard Working Hours (08:00–17:59) [Normal] — 425 records (85%):** Regular business operations where legitimate employee access and check-ins occur frequently.
* **Closed / Restricted Hours (20:00–05:59) [High-Risk Anomaly] — 63 records:** The facility is locked down. Most anomalies (63 of 75, about 85%) occur during these hours due to unauthorized or suspicious late-night access.
* **Sneaky Daytime Anomalies (08:00–17:59) [Stealth Anomaly] — 12 records:** Suspicious access events that happen *during* regular working hours (the remaining 12 of 75, about 15%).

No records fall between 18:00–19:59 or 06:00–07:59, so there is a clean empty gap between office hours and closed hours.

> **Note:** The sneaky daytime anomalies are generated exactly like normal records (same hours, same random minutes). Their timestamps contain no signal that separates them from legitimate check-ins, so a model that only sees the time of day cannot reliably detect them. They are included on purpose to show the limits of time-only features.

---

## Methodology & Models
Both models are **unsupervised**: they never see the `Anomaly` label during training. The label is only used afterwards to evaluate them.
Both use the same two features extracted from the timestamp: `hour` (0–23) and `minute` (0–59).

### Isolation Forest
* **Concept:** Isolates observations by randomly partitioning the feature space. Anomalies require fewer splits because they are sparse and distinct from the dense baseline.
* **Configuration:** `IsolationForest(contamination='auto', random_state=42)`. With `'auto'` the model decides by itself how many points to flag. It is **not** told the true 15% anomaly rate.

### Autoencoder
* **Concept:** A neural network trained to reconstruct its own input through a narrow middle layer (the bottleneck). It learns to reconstruct the common (normal) patterns well, so records it reconstructs poorly (high reconstruction error) are treated as anomalies.
* **Architecture:** `MLPRegressor` with layers `2 → 8 → 2 → 8 → 2` (bottleneck of 2), ReLU activation, Adam optimizer, `max_iter=600`, `random_state=42`. Features are standardized with `StandardScaler` first. The model is trained on all 500 records (anomalies included), as is normal for unsupervised detection.
* **Bottleneck size:** With only 2 input features, a bottleneck of 2 does not actually compress the data. Detection works only because the network does not learn a perfect reconstruction.
* **Decision rule:** Reconstruction error = mean squared error per record. Records at or above the **85th percentile** of the error (threshold ≈ 0.739) are flagged as anomalies.
* **Note:** This threshold uses the known 15% anomaly rate, so the Autoencoder gets information the Isolation Forest does not. Training also stops at 600 iterations with a `ConvergenceWarning` (not fully converged).

---

## Visual Metrics & Results

*(Note: These numbers come from the run saved in the notebook, on the included `employee_access_dataset.csv`. Re-running the data generation cell creates a new random dataset, so the exact numbers will change, but the overall pattern stays similar.)*

### Model Comparison

| Metric (Anomaly class) | Isolation Forest | Autoencoder |
|---|---|---|
| Anomalies caught (Recall) | **65 / 75 (86.7%)** | 41 / 75 (54.7%) |
| Precision | 48.9% | **53.9%** |
| F1-score | **0.625** | 0.54 |
| False alarms (normal flagged) | 68 | **35** |
| Total records flagged | 133 | 76 |
| Closed-hour anomalies caught | **63 / 63** | 38 / 63 |
| Sneaky daytime anomalies caught | 2 / 12 | 3 / 12 |
| Overall accuracy | 84.4% | **86.2%** |

**Bottom line:** The Isolation Forest catches far more threats (including every closed-hour access) but raises about twice as many false alarms. The Autoencoder is quieter, but misses about 4 in 10 closed-hour accesses. In security monitoring, missed threats are usually more costly, so the Isolation Forest is the stronger model here.

---

### Isolation Forest

Overall verdict: **High Sensitivity, but prone to False Alarms.**

The model is exceptionally good at catching actual security threats (anomalies), but it is also "trigger-happy," flagging quite a few normal daytime logins as suspicious.

| Class | Precision | Recall | F1-score | Support |
|---|---|---|---|---|
| Normal | 0.973 | 0.840 | 0.902 | 425 |
| Anomaly | 0.489 | 0.867 | 0.625 | 75 |

Confusion matrix: 357 true normal, 68 false alarms, 10 missed anomalies, 65 caught anomalies.

#### 1. Outstanding Anomaly Recall (86.7% / 65 out of 75 caught):
* **What it means:** Out of the 75 actual anomalies, the model detected **65 of them**, including **all 63** closed-hour accesses.
* **Why it matters:** In security monitoring, high recall is critical because we want to minimize missed threats. The 10 missed anomalies are all sneaky daytime anomalies, which look identical to normal check-ins (see the note in the Scenario section).

#### 2. Moderate Anomaly Precision (48.9%):
* **What it means:** Out of all the times the model raised an alarm (133 total flags: 65 true + 68 false), only about half were real threats.
* **Why it matters:** This is caused by the `contamination='auto'` setting. Because the unsupervised model didn't know the true 15% rate, it cast a wider net and flagged 133 records instead of the true 75, resulting in 68 False Positives (normal employees getting flagged).

#### 3. Solid Normal Recognition (97.3% Precision / 84.0% Recall):
* When the model says a login is normal, it is almost always correct (0.973 precision). However, it misclassified 68 normal daytime check-ins as anomalies.

#### What the Scatter Plot Tells Us
Because the model only looked at the **hour and minute,** it mapped a time-density boundary (dashed red line). The dense cluster of normal office hours is cleanly separated from the sparse late-night hours.
However, the model treats `minute` as an independent feature. Normal check-ins with a minute near the edge of the hour (e.g. 09:02 or 14:57) sit at the border of the dense area in the *minute* direction, so the model treats them as outliers. In fact, **57 of the 68 false alarms** have a minute value of :00–:05 or :54–:59, even though there is nothing suspicious about those times. Most of the other 11 are 08:xx or 16:xx–17:xx check-ins at the start or end of the working day (several with minutes just outside those windows, such as :06–:09). One is at 14:06.

The `contamination='auto'` setting adds to this. For comparison, setting `contamination=0.15` (the true rate) makes the model flag 74 records, with 63 real anomalies and only 11 false alarms.

![Isolation Forest Metrics](Evaluation_Metrics.png)

---

### Autoencoder

Overall verdict: **Fewer False Alarms, but misses many real threats.**

| Class | Precision | Recall | F1-score | Support |
|---|---|---|---|---|
| Normal | 0.92 | 0.92 | 0.92 | 425 |
| Anomaly | 0.54 | 0.55 | 0.54 | 75 |

Confusion matrix: 390 true normal, 35 false alarms, 34 missed anomalies, 41 caught anomalies.

#### 1. Low Anomaly Recall (54.7% / 41 out of 75 caught):
* The Autoencoder caught all evening accesses (20:00–23:59) but **missed 25 of the early-morning accesses (00:00–05:59)**, plus 9 of the 12 sneaky daytime anomalies.
* **Why:** The network is not fully trained and learned an uneven error surface. The evening hours get a high reconstruction error, but the early-morning hours get a surprisingly low one. On the error map, the low-error (yellow) area stretches into the early-morning hours, so many 00:00–05:59 accesses are reconstructed "well enough" to fall below the threshold.

#### 2. Moderate Precision (53.9%) with half the false alarms:
* Because the threshold is fixed at the top 15% of errors, the model flags about 75 records (76 due to ties), which keeps false alarms down to 35.
* The false alarms are concentrated in the morning (08:00–11:59), especially check-ins with low minute values, which sit inside the same high-error band that reaches into the early-morning area.

#### What the Error Map Tells Us
The left panel shows the reconstruction error for every possible (hour, minute) point. Black lines mark the threshold (error ≥ 0.739), and points on the orange side of the line are flagged. The colour scale goes up to about 6.7, so even the light-orange areas are above the threshold. Unlike the Isolation Forest, the boundary does not form a clean box around office hours: it catches the evening well but leaves a large gap in the early morning, which explains most of the missed anomalies.

![Autoencoder Metrics](Autoencoder_Evaluation_Metrics.png)

---

## Limitations & Possible Improvements
* **Minute as a separate feature:** Treating `minute` on its own creates false alarms at the start and end of every hour. Using a single time-of-day feature (`hour + minute/60`) would largely remove this effect. Logins right at the start or end of the working day might still be flagged.
* **Midnight wraparound:** 23:59 and 00:00 are one minute apart, but numerically they are at opposite ends of the scale. A cyclic encoding (sin/cos of the time of day) would let the models see this.
* **Sneaky daytime anomalies:** These can't be detected from the timestamp alone. Catching them would need extra context, such as the employee's usual schedule, access frequency, or the door/area accessed.
* **Unequal thresholds:** The Autoencoder uses the known 15% anomaly rate, the Isolation Forest does not. For a fully fair comparison both should use the same rule.
* **Autoencoder training:** The network didn't converge within 600 iterations. More iterations, plus richer features with a bottleneck smaller than the input, may give a cleaner error surface.
* **Reproducibility:** The data generation cell has no random seed, so each re-run produces a different dataset and different numbers. The jitter on the Isolation Forest ground-truth plot is also unseeded, so that panel looks slightly different on every run.
* **Running the notebook:** The Autoencoder cell reuses the `df` built in the Isolation Forest cell, so run the cells in order.
