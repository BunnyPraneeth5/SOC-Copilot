# SOC Copilot Architecture & Roadmap

---

## PART 1 — HOW IT WORKS RIGHT NOW

### 1. Executive Summary

**What SOC Copilot is and what problem it solves:**
SOC Copilot is a desktop-based Security Information and Event Management (SIEM) and Intrusion Detection System (IDS) built around an offline detection core with optional online threat-intelligence enrichment. It solves the problem of alert fatigue and complex, noisy security logs by automatically detecting anomalous behaviors and classifying explicit attacks using a hybrid machine learning model. Because the detection core operates entirely locally (external lookups are opt-in via `SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT`), it addresses the severe privacy and compliance constraints of highly sensitive, air-gapped environments.

**Who uses it and in what context:**
SOC Copilot is built for security analysts, incident responders, and network administrators who require a fast, low-overhead, secure detection platform on local workstations. It is typically deployed in single-user or small-team contexts on dedicated hardware (Windows/macOS/Linux) where shipping logs to a cloud provider is impossible due to regulatory or security policies.

**What it can do today:**
Today, SOC Copilot successfully ingests and parses multiple log formats (CSV, JSON/JSONL, Syslog, Windows EVTX) and extracts 78 CICIDS2017 network-flow features (see `data/models/feature_order.json`) across statistical, temporal, behavioral, and network dimensions. It runs this data through an offline ML ensemble—using an Isolation Forest for unsupervised anomaly detection and a Random Forest (trained on CICIDS2017) for multi-class attack classification. It dedupes these findings, calculates risk scores using an Ensemble Coordinator, and presents prioritized, explainable alerts via a PySide6 (Qt for Python) desktop GUI. It also has a working Multi-Agent Cyber-investigation Pipeline (MCP) for enriching threat intelligence, which degrades gracefully to local-only reports when online enrichment is disabled.

Note on feature coverage: the network-flow Isolation Forest and Random Forest only see meaningful input for CICIDS-style flow records. Text and system logs are mainly handled by rule-based detection and the text-log classifier (trained via `python scripts/train_text_log_model.py`). Records without timestamps are dropped by preprocessing before they reach the ML stage.

### 2. Current Architecture

#### Full Project Structure

The repository is modular and split into phases, ensuring separation of concerns between data ingestion, machine learning inference, governance, and user interface.

```text
src/soc_copilot/
├── core/                  # Core configurations, logging, and base exceptions
├── data/                  # Log ingestion, multi-format parsing, and feature engineering
├── models/                # ML Pipeline: Isolation Forest, Random Forest, Ensemble Coordinator
├── mcp/                   # Agentic Pipeline: Recon, Reputation, Shodan, and Report agents
├── phase3/governance/     # Phase 3 Governance: Kill switches, policy overrides, audit logging
├── phase4/                # Application orchestration layer
│   ├── controller/        # AppController for bridging ML pipeline, logs, and state
│   ├── ingestion/         # Log watching, buffers, and system readers
│   └── ui/                # PySide6 GUI: Dashboard, Alerts, Config panels, controller bridge
└── cli.py                 # Command Line Interface
```

#### Module Responsibilities

- **`core/`**: Provides the foundational building blocks. It exists to guarantee structured logging (`structlog`) and uniform configuration without circular dependencies.
- **`data/`**: Manages the ETL pipeline. `log_ingestion/` abstracts away log formats (CSV, EVTX, etc.), while `feature_engineering/` extracts the 78-dimensional vectors required by the models. This separation allows new log formats to be added without touching the ML logic.
- **`models/`**: Houses the detection engine. `inference/` manages loading serialized `joblib` models safely, while `ensemble/coordinator.py` merges the anomaly scores and classification confidences to determine final risk severity.
- **`mcp/`**: Contains the 4-agent investigatory pipeline (`ReconAgent`, `ReputationAgent`, `ShodanAgent`, `ReportAgent`) orchestrated by `MCPOrchestrator`. It exists to automate the manual threat intel gathering process analysts typically perform.
- **`phase4/controller/`**: Acts as the central nervous system. The `AppController` pulls data from the ingestion layer, pushes it to the models, and stores results, decoupling the heavy lifting from the UI thread.
- **`phase4/ui/`**: The desktop presentation layer, built with PySide6 (Qt for Python; it replaced PyQt6 in Oct 2026, see Resolved Technical Debt item 15). Uploads are analysed on a `QThread` and investigations / Assistant questions on `QThreadPool` workers; the `ControllerBridge` relays results as Qt signals, so the interface stays responsive during heavy processing.

#### Request Flow (UI to Result)

When a user interacts with the system (e.g., uploading a log file or clicking an alert), the request traverses a strict boundary between the UI thread and the processing thread to prevent GUI lockups.

```mermaid
sequenceDiagram
    autonumber
    actor Analyst
    participant GUI as PySide6 UI
    participant Bridge as ControllerBridge (QThread)
    participant Controller as AppController
    participant Model as ML Engine (IF + RF)
    participant MCP as MCPOrchestrator

    Analyst->>GUI: Uploads Logs / Clicks Alert
    GUI->>Bridge: Offload Task
    Bridge->>Controller: Dispatch Processing
    Controller->>Model: Run inference
    Model-->>Controller: Return anomalies/classifications
    Controller->>MCP: investigate(target_ip)

    par Agent Execution
        MCP->>MCP: ReconAgent.execute()
        MCP->>MCP: ReputationAgent.execute()
        MCP->>MCP: ShodanAgent.execute()
    end

    MCP->>MCP: ReportAgent.execute(aggregate_data)
    MCP-->>Controller: ThreatReport
    Controller-->>Bridge: Emit reportReady / dataReady Signal
    Bridge-->>GUI: Update UI
    GUI-->>Analyst: Display Context & Alerts
```

#### Data Flow (Ingestion to Alert)

Network traffic and system logs enter the system through a unified pipeline that prepares, scores, and filters the data.

```mermaid
flowchart TD
    A[Raw Log Files] --> B[Parser Factory]
    B --> C[Preprocessing / Normalization]
    C --> D[Feature Engineering Pipeline]
    D --> |78-dim Vector| E[Isolation Forest]
    D --> |78-dim Vector| F[Random Forest Classifier]
    E --> |Anomaly Score| G[Ensemble Coordinator]
    F --> |Class & Confidence| G
    G --> |Risk Score > Threshold| H[Alert Generator]
    H --> I[Deduplication Window]
    I --> J[ResultStore: SQLite results.db, 1000 results, alert-free evicted first]
    J --> K[PySide6 Dashboard]
```

- **Why it is built this way:** The bifurcated ML approach (Isolation Forest alongside Random Forest) ensures the system can detect zero-day anomalies (via IF) while retaining high-precision categorization for known threats like DDoS or BruteForce (via RF). Deduplication occurs post-generation to prevent alert storms and analyst fatigue. Results (logs, alerts and their triage status) are persisted by `ResultStore` (`src/soc_copilot/phase4/controller/result_store.py`) to `data/alerts/results.db`, keeping 1000 results (when full, the oldest alert-free results go first, so alerts and their triage outlive routine system-log batches), with an in-memory fallback if the database is unavailable. Governance, drift and feedback data live in their own SQLite stores.

#### MCP Orchestrator & Async Coordination

The `MCPOrchestrator` uses Python's `asyncio.gather()` to run `ReconAgent`, `ReputationAgent`, and `ShodanAgent` concurrently.

- **Why asyncio?** Threat intelligence APIs (VirusTotal, AbuseIPDB, Shodan) are heavily I/O-bound. Running them synchronously would block the pipeline for 10-15 seconds per IP. `asyncio.gather(return_exceptions=True)` ensures that if Shodan fails or times out (10s max), the Recon and Reputation results are still captured and passed to the `ReportAgent`.

#### Threat Intelligence Merging

Threat intelligence APIs are called in the `mcp` layer. `ReputationAgent` hits VirusTotal and AbuseIPDB, while `ReconAgent` handles WHOIS/GeoIP.

- **Why this separation?** It limits blast radius. If VirusTotal revokes an API key, only `ReputationAgent` suffers a `PARTIAL` failure state. The `ReportAgent` then accepts these disjointed outputs (via Pydantic `BaseModel` objects) and feeds them into the configured OpenAI-compatible LLM provider (NVIDIA NIM or OpenRouter, selected via `REPORT_LLM_PROVIDER`) to synthesize a final `ThreatReport`, trying a fallback model when the primary fails (see ReportAgent). A Claude/Anthropic adapter is not yet implemented.

### 3. Component Deep Dives

#### MLModel (Isolation Forest + Random Forest)

- **What it does:** Scans 78-dimensional network flow data to detect anomalies and explicitly classify known attacks (DDoS, BruteForce, Malware, etc.).
- **Why it was built this way:** The hybrid approach balances detecting known threats (high precision, low false-positive rate via RF) and unknown zero-day anomalies (broad recall via IF).
- **Inputs/Outputs:** Takes numerical and categorical normalized vectors. Outputs a composite Risk Score (0.0 to 1.0) and a string classification with confidence percentage.
- **Known limitations:** `src/soc_copilot/models/inference/engine.py` (line 152) — Requires serialized `joblib` artifacts which inherently introduce supply-chain risks, hence the reliance on strict file hash verification. It can also cause high memory spikes during batch loading. The IF/RF pair only produces meaningful output for CICIDS-style flow features; text/system logs are covered mainly by rule detection and the text-log classifier, and records lacking timestamps are dropped by preprocessing before reaching the models. Anomaly scores are calibrated against held-out benign flows (`anomaly_calibration.json`, see Resolved Technical Debt item 8); flow records are routed to the models from JSON, JSONL and CSV uploads.

#### MCPOrchestrator

- **What it does:** Acts as the traffic cop for automated threat intelligence gathering.
- **Why it was built this way:** To speed up analyst workflows by fetching contextual data in parallel instead of making analysts alt-tab to browser windows for lookup APIs.
- **Inputs/Outputs:** Takes an IP address string. Outputs a structured `ThreatReport` containing recon, reputation, and Shodan data wrapped by an LLM-generated summary.
- **Known limitations:** `src/soc_copilot/mcp/orchestrator.py` — Implemented: parallel `asyncio.gather` execution and `diskcache` integration are in place (cache key format `target:<normalized>`, 6-hour TTL). Concurrent cache misses for the same target deliberately run duplicate investigations (no per-target dedupe yet).

#### ReconAgent

- **What it does:** Performs passive IP reconnaissance (WHOIS, reverse-DNS, ASN, and GeoIP).
- **Why it was built this way:** Uses a mix of blocking Python libraries (`ipwhois`, `socket`) via thread pool executors and async HTTP clients (`httpx`) to ensure the agent remains non-blocking to the main orchestrator event loop.
- **Inputs/Outputs:** Takes an IP string. Outputs a `ReconResult` containing registrar, organization, ASN boundaries, and geolocation coordinates.
- **Known limitations:** `src/soc_copilot/mcp/recon_agent.py` (line 62) — Heavily reliant on free APIs (`ipwho.is`) which are prone to rate-limiting in high-volume environments.

#### ReputationAgent

- **What it does:** Queries AbuseIPDB and VirusTotal to establish the malicious reputation of an IP.
- **Why it was built this way:** Two independent sources provide stronger confidence in malicious verdicts. Async `httpx` calls guarantee the agent completes within a strict timeout window.
- **Inputs/Outputs:** Takes an IP string. Outputs a `ReputationResult` with an AbuseIPDB confidence score (0-100) and a VirusTotal detection ratio.
- **Known limitations:** `src/soc_copilot/mcp/reputation_agent.py` — Implemented. Hard dependency on API key environment variables being set correctly; missing keys surface as `APIKeyMissingError`/`FAILED` results rather than crashes.

#### ShodanAgent

- **What it does:** Discovers exposed ports, running service banners, and known CVEs associated with an IP.
- **Why it was built this way:** Gives analysts immediate insight into whether an attacking IP is a compromised IoT device or a known command-and-control infrastructure node.
- **Inputs/Outputs:** Takes an IP string. Outputs a `ShodanResult` listing open ports and CVE strings.
- **Known limitations:** `src/soc_copilot/mcp/shodan_agent.py` — Implemented via the `shodan` library; requires `SHODAN_API_KEY` and network access, otherwise it returns a `FAILED`/`PARTIAL` agent result.

#### ReportAgent

- **What it does:** Synthesizes the raw data from the other three agents using an OpenAI-compatible LLM provider — NVIDIA NIM or OpenRouter, selected via `REPORT_LLM_PROVIDER`. A Claude/Anthropic adapter is not implemented yet (open item).
- **Why it was built this way:** Analysts need immediate context and actionable summaries, not just raw JSON blocks. The LLM translates raw intelligence into a severity-rated (CRITICAL/HIGH/MEDIUM/LOW) tactical assessment.
- **Inputs/Outputs:** Takes aggregated `ReconResult`, `ReputationResult`, and `ShodanResult`. Outputs a final `ThreatReport`.
- **Model chain:** primary `NVIDIA_NIM_MODEL` (default `nvidia/nemotron-3-super-120b-a12b`), then `NVIDIA_NIM_FALLBACK_MODEL` (default `deepseek-ai/deepseek-v4.1-flash`, same key; empty disables it), then optionally `REPORT_LLM_FALLBACK_PROVIDER` (never automatic: it sends alert data to a second company). An HTTP error, a timeout or an answer the evidence checks reject moves to the next model; 30 s per model, 65 s for the chain. The report records the model used.
- **Known limitations:** `src/soc_copilot/mcp/report_agent.py` — High latency on the free tiers (the benchmark default took 15–18 s; others 23–77 s or not at all). Hosted models get retired (`meta/llama-3.1-8b-instruct` returned HTTP 410 in Oct 2026); a 410 now says so and names the variable to change.

#### Desktop GUI (PySide6)

- **What it does:** Provides the desktop application: Dashboard (with the live Pipeline graph), Alerts (paginated, filterable, exportable, with triage status), Investigation details, investigation report side drawer (with the investigation steps graph), Assistant, All Logs (with Clear logs) and Settings, plus header status chips and system-tray notifications.
- **Why it was built this way:** To meet the strict "offline desktop-first" requirement. Qt widgets are robust, cross-platform, and handle the complex tables log analysis needs. The binding is PySide6 (The Qt Company's official one); it replaced PyQt6 because Windows Smart App Control blocks PyQt6's unsigned binaries (item 15).
- **Threading rules:** the controller and `mcp/` have no Qt dependency; `ControllerBridge` turns their callbacks into `Signal`s. Each background job's signal carrier is parented to the bridge and released with `deleteLater()` on the UI thread (item 16). PySide6 logs an exception raised in a Qt callback and keeps running (PyQt6 aborted); `tests/conftest.py` fails the test where one surfaces.
- **Inputs/Outputs:** Takes user clicks and file paths. Outputs rendered data tables and status, and sends requests to the ControllerBridge.
- **Design system:** colours come only from theme tokens (`theme.py`, light/dark + colour-blind-safe), icons from `icons.py` (Feather, no emoji), and shared building blocks from `components.py` (page header, table badges, switches, settings cards). Hex-colour and emoji guard tests enforce this.
- **Read-only bridge:** the UI cannot change analysis data. The only exceptions are narrow and audited: analyst feedback, triage status, and `clear_logs(confirmed=True)` after a confirmation dialog.
- **Assistant (Milestone 7):** quick buttons always answer from local templates; typed questions go to the report LLM chain only when online enrichment and Settings → "Use online AI for typed questions" are both on. Every answer is labelled AI, Template (with the reason) or Out of scope.
- **Known limitations:** the alerts-table double-click investigates the source IP only; the Assistant's template answers match keywords, so a template fallback can be generic.

#### Config/Auth Layer

- **What it does:** Manages system configuration (thresholds, model hyperparameters, feature definitions) via YAML files in the `config/` directory.
- **Why it was built this way:** Decoupling configuration from code allows administrators to tune detection thresholds and deduplication windows without recompiling or altering Python files.
- **Inputs/Outputs:** Reads `.yaml` files. Outputs Python dictionaries or Pydantic validation models.
- **Known limitations:** `src/soc_copilot/core/config.py` (line 12) — File permissions must be strictly managed by the host OS; there is no internal encryption of the YAML threshold logic.

### 4. Current Strengths

- **Air-Gapped Viability:** The core hybrid ML pipeline and GUI run completely isolated from the internet. This is a massive strength for deployments in classified or highly regulated environments.
- **Explainability:** The system refuses to be a "black box." The `EnsembleCoordinator` breaks down exactly why an alert fired, providing contributing factors (e.g., "Risk boosted: severe threat with anomalous behavior") mapped to MITRE attack categories.
- **Resilient Threading:** Background `QThread` / `QThreadPool` workers and the `ControllerBridge` shield the PySide6 GUI from freezing during heavy inference workloads or large file ingestion.

### 5. Resolved Technical Debt

The following significant technical debt items have been explicitly addressed and resolved to stabilize the Phase-1 core:

1. **KillSwitch Import Path Bug**
   - **The Problem:** The governance kill switch was throwing `ImportError` exceptions due to relative import path confusion across the Phase 3 (Governance) and Phase 4 (UI/App Orchestration) boundaries.
   - **Where it lived:** `src/soc_copilot/cli.py` and `src/soc_copilot/phase4/ui/config_panel.py`.
   - **The Fix:** Imports were updated to strict absolute paths (e.g., `from soc_copilot.phase3.governance import KillSwitch` and `from soc_copilot.phase4.kill_switch import KillSwitch`), resolving boundary resolution conflicts.

2. **Unsafe `joblib.load()` Operations**
   - **The Problem:** The system loaded ML models using `joblib.load()` directly. Since `joblib` (like `pickle`) can execute arbitrary code during deserialization, this represented a severe remote code execution (RCE) vulnerability if a malicious model file was placed in the data directory.
   - **Where it lived:** `src/soc_copilot/models/inference/engine.py` (lines 152 and 163).
   - **The Fix:** A `verify_model_file(path)` check was wrapped around the load functions. The engine now halts and throws a `RuntimeError` if the SHA-256 hash of the `.joblib` file does not match the trusted signatures in `model_hashes.json`.

3. **f-string SQL Queries**
   - **The Problem:** SQLite databases (used for the alert store, kill switch state, and governance logs) were dynamically constructing SQL queries using Python f-strings, exposing the application to SQL injection (SQLi) attacks.
   - **Where it lived:** `src/soc_copilot/phase3/governance/killswitch.py` and `approval.py`.
   - **The Fix:** All direct string interpolations in `.execute()` calls were replaced with parameterized database queries (`SET enabled = ? ... (enabled,)`), delegating sanitization to the `sqlite3` library.

4. **Scikit-learn Version Mismatch**
   - **The Problem:** The environment was failing to load serialized Random Forest models correctly because the inference environment's `scikit-learn` version drifted from the training environment's version, breaking tree node deserialization.
   - **Where it lived:** `pyproject.toml` and local virtual environments.
   - **The Fix:** A `scikit-learn>=1.3.0` minimum-version constraint was added in `pyproject.toml`, enforcing a compatible floor across developer testing and PyInstaller build pipelines.

Items 5–10 were found on 11/10/2026 by running real CICIDS2017 flows through the app's upload path with the trained models (before: 0 alerts on a 375-flow attack scenario; after items 5–10: 230, and still 0 on 200 benign flows).

5. **Model features lost by field renaming**
   - **The Problem:** Training names features after the raw CICIDS headers (`flow_bytes/s`, `destination_port`, `fwd_header_length.1`), but the preprocessing field standardizer renames fields (`flow_bytes_s`, `dst_port`, `fwd_header_length_1`). The feature-vector builder looked up the training names, so 11 of 78 features reached the models as 0 on every record (bots, infiltration and many DoS flows were classified Benign).
   - **Where it lived:** `src/soc_copilot/pipeline.py` (`_build_feature_vector`).
   - **The Fix:** Each feature is looked up under the name the field standardizer gives it, then its training name; non-finite values become 0 as in training. `tests/unit/test_feature_vector_names.py` checks that every value reaches the model.

6. **CSV uploads never reached the ML pipeline**
   - **The Problem:** The bridge stores a CSV row as `key=value` text in `raw_line`, and flow routing only parsed that text, so no CSV record was ever routed to the models.
   - **Where it lived:** `src/soc_copilot/phase4/controller/app_controller.py` (`_analyze_lines`).
   - **The Fix:** Routing checks the columns the source already parsed (numeric strings converted to numbers) before the text. `raw_line`, the rules, the text model and All Logs are unchanged.

7. **CICIDS2017 web attacks trained as "Unknown"**
   - **The Problem:** The web-attack labels contain a broken dash (`Web Attack � Brute Force`), matched no label mapping, and were trained as a sixth "Unknown" class (0% of web attacks detected).
   - **Where it lived:** `src/soc_copilot/models/training/data_loader.py`.
   - **The Fix:** Labels are normalized before mapping and the three web-attack labels map to BruteForce; models retrained on the full dataset (web attacks ~99.7% correct, other classes unchanged within a few rows).

8. **Flat anomaly scores**
   - **The Problem:** `1 / (1 + exp(raw))` of the Isolation Forest score squeezed every flow into about 0.42–0.55, so the anomaly signal (40% of the risk score) could never lift a detection to an alert.
   - **Where it lived:** `src/soc_copilot/models/inference/engine.py` (`score_anomaly`).
   - **The Fix:** Scores are calibrated against held-out benign flows (`anomaly_calibration.json`, in the integrity manifest): the score is the share of normal flows that look more normal (0.5 = typical, 0.91 = more unusual than 91% of normal traffic). `train_models.py` writes it; `scripts/calibrate_anomaly.py --dataset cicids2017` calibrates existing models. Without the file the engine falls back to the old mapping and logs a warning.

9. **Confidently classified attacks raised no alert**
   - **The Problem:** A detection alerted only at High risk, which needs both the classifier and the anomaly score; most port scans and many DoS/DDoS flows look normal to the Isolation Forest, so even at 99% classifier confidence they stayed at Medium risk (P3-Low, no alert). On the held-out CICIDS2017 test split (566,149 flows) only 13.0% of BruteForce and 68.4% of DDoS flows alerted.
   - **Where it lived:** `src/soc_copilot/models/ensemble/coordinator.py` (`_get_alert_priority`).
   - **The Fix:** A known attack (not Benign/Unknown) at Medium risk with at least 95% classifier confidence (`EnsembleConfig.confident_attack_min_confidence`) becomes a P2-Medium alert, with a reason saying the traffic itself does not look unusual. Measured on the same split: BruteForce 99.4% and DDoS 99.5% alert; benign false alerts 515 → 709 of 454,620 (0.11% → 0.16%).

10. **Uncertain Malware guesses raised P1 alerts**
   - **The Problem:** With heavy class weighting the RF labels ambiguous benign flows Malware at ~55-65% confidence (real Malware is typically ~99%); Malware's severity (0.9) and the severe-threat boost turned those guesses into P1-High alerts. On the held-out split Malware alerts were 378 real and 501 benign.
   - **Where it lived:** `src/soc_copilot/models/ensemble/coordinator.py`.
   - **The Fix:** Malware and Exfiltration predictions below 60% confidence (`EnsembleConfig.severe_threat_min_confidence`) keep their class but are scored like an uncertain class (no severe severity, boost or P1 path). Malware alerts: 377 real and 273 benign; all benign false alerts 709 → 481 (0.16% → 0.11%).

Items 11–14 were found on 12/10/2026 running the app with administrator rights, online enrichment and live system-log ingestion enabled.

11. **Two analyses at once**
   - **The Problem:** Live system-log batches called `AppController.process_batch` from the ingestion thread while uploads ran on the bridge worker, so batches overlapped: shared controller state, interleaved stage events, and "bad parameter or other API misuse" from the drift monitor's shared SQLite connection (drift records lost).
   - **Where it lived:** `phase4/controller/app_controller.py`, `phase2/drift/monitor.py`.
   - **The Fix:** One lock in the controller (batches run one at a time; `clear_results` waits for a running batch) and one around every drift-monitor database call.

12. **Alerts deleted after ~80 minutes with system logs on**
   - **The Problem:** Every batch is stored as a result and the store kept the newest 1000, so with a batch every ~5 s uploaded files' alerts and their triage were pruned after ~83 minutes.
   - **Where it lived:** `phase4/controller/result_store.py`.
   - **The Fix:** When full, the oldest alert-free results go first, in memory and in `results.db`.

13. **Retired report model**
   - **The Problem:** NVIDIA retired `meta/llama-3.1-8b-instruct` (HTTP 410), so every AI report failed and investigations ended with partial reports.
   - **Where it lived:** `mcp/report_agent.py` default and `.env`.
   - **The Fix:** New default `nvidia/nemotron-3-super-120b-a12b` (benchmarked with the real ReportAgent: 15–18 s, valid HIGH report) and the model chain with `deepseek-ai/deepseek-v4.1-flash` as NVIDIA fallback; clear 404/410 messages; `.env.example` updated and its never-read settings removed.

14. **System-log exporters started with ingestion disabled**
   - **The Problem:** `launch_ui.py` started the PowerShell exporters whenever the app had admin rights, even with `enabled: false` in `config/ingestion/system_logs.yaml`; nothing read their output, and the log reported a misleading failure.
   - **Where it lived:** `launch_ui.py`.
   - **The Fix:** Exporters and ingestion start only when the config enables them; otherwise the log says so.

Items 15–18 were found on 16/10/2026, after the October Windows security update (KB5127648).

15. **PyQt6 blocked by Windows Smart App Control**
   - **The Problem:** Smart App Control (on in Windows 11) refused to load PyQt6's `QtWidgets.pyd` ("An Application Control policy has blocked this file"): the file is unsigned and lost its cloud reputation, so neither the app nor the test suite could start. Reinstalling restores the same unsigned file, and Smart App Control has no per-app exception.
   - **Where it lived:** the `PyQt6` dependency (all of `phase4/ui/`, the tests, `launch_ui.py`, `soc_copilot.spec`).
   - **The Fix:** Switched to `PySide6-Essentials` (Qt for Python by The Qt Company), whose 240 binaries are all signed; tested opening real windows with Smart App Control on. `pyqtSignal` → `Signal`, `pyqtProperty` → `Property`, `sip.isdeleted` → `shiboken6.isValid`. One test patched `QMenu.exec` on the class, which PySide6 ignores (a real menu opened and blocked); the IP menu is now built by `_build_ip_menu` and tested without showing it.

16. **Random crash after an investigation or Assistant answer**
   - **The Problem:** Each background job's signal carrier (`InvestigationSignals`, `AssistantSignals`, `ProviderCheckSignals`) had no Qt parent. Under PySide6 the worker thread could drop the last reference and delete it while the UI thread was still delivering its last signal: an access violation (`0xC0000005`), about one run in three in the suite.
   - **Where it lived:** `phase4/ui/controller_bridge.py`.
   - **The Fix:** Carriers are parented to the bridge and released with `deleteLater()` on the UI thread after their final signal (`ControllerBridge._release`). A stress script (150 investigate-and-destroy rounds) crashed on its first try before and survived 900 rounds after.

17. **Old fields painted over the Investigation page**
   - **The Problem:** `AlertDetailsPanel._clear_details` deleted only widgets placed directly in the page layout. Fields inside row layouts (scores, IPs, IDs, status row) stayed alive without a layout and showed through the next render, e.g. after every theme switch.
   - **Where it lived:** `phase4/ui/alert_details.py`.
   - **The Fix:** The clear walks nested layouts and deletes their widgets too (`_clear_layout`).

18. **Warning flood and crash when closing the app**
   - **The Problem:** On exit `launch_ui.py` stopped the system-log exporters but not the live collector, whose daemon threads kept analysing while Python shut down: hundreds of scikit-learn `delayed ... Parallel` warnings, then "Fatal Python error: could not acquire lock for <stderr> at interpreter shutdown".
   - **Where it lived:** `launch_ui.py`.
   - **The Fix:** `stop_background_work` stops the collector (waiting up to 3 s for the batch in progress) before the exporters, on `QApplication.aboutToQuit` and again as a no-op safety net in `finally`.

### 5a. Open Items / Known Gaps

- **Alert storage limits:** Alerts and triage status persist to `data/alerts/results.db` (1000 results, in-memory fallback if the database is unavailable). When full, alert-free results are pruned first; only a store full of results with alerts drops its oldest alerts.
- **Console debug output:** structlog prints `debug` lines (e.g. `flow_routing` every few seconds with system logs on); there is no setting for the console log level (the old `SOC_COPILOT_LOG_LEVEL` in `.env.example` was never read and has been removed).
- **Enrichment providers:** Shodan returns HTTP 403 intermittently for some IPs on the current plan, and GeoIP (ipwho.is) often times out; both are handled as failed/partial agents. The GeoIP warning logs an empty message for timeouts.
- **Claude/Anthropic adapter:** `ReportAgent` supports NVIDIA NIM and OpenRouter; an Anthropic adapter behind the same `ReportLLMAdapter` interface is not implemented.
- **Two intentionally-separate kill switches:** Phase 3 uses a SQLite-backed governance lock (`phase3/governance/killswitch.py`) while Phase 4 uses a `.kill` sentinel file for the emergency analysis stop (`phase4/kill_switch.py`, also reachable via `soc-copilot killswitch`). They serve different purposes and are deliberately not synchronized.
- **Explainer is CLI-only:** Phase 2 feedback, drift monitoring, and Phase 3 audit logging are wired into the UI (analyst feedback on alert details, drift indicator + audit persistence via `AppController`); only the explainer remains CLI-only.
- **UI domain investigations:** The orchestrator supports domains, but the alerts-table double-click only reads the source-IP column.
- **Remaining benign false alerts:** On the held-out CICIDS2017 test split 481 of 454,620 benign flows (0.11%) still alert: 273 low-to-mid confidence Malware predictions above the 60% floor, 184 BruteForce and 24 DDoS. The source is training with `class_weight="balanced"` (Malware has ~1,600 training rows against ~1.8M benign); softer class weights and a retrain are the next option if this is too noisy on real traffic.
- **CLI data paths:** the desktop app writes to `core.paths.data_root()`, but the CLI's feedback, drift and governance commands still use databases relative to the folder they are run from (only `killswitch` shares the app's `.kill` file).
- **Slow single-process test runs:** Many UI tests leave widgets alive (about 6,000 by the theme tests, mostly from the Milestone 6 graph tests), and every theme switch restyles them all, so one `pytest tests/` process takes 15–50 minutes instead of ~3. Running the suite in a few fresh processes avoids it; the real fix is making those tests destroy their windows.
- **Drift baseline after calibration:** Drift history recorded before anomaly calibration uses the old score scale, so the drift indicator can report drift until newer inferences replace the baseline window.

---

## PART 2 — WHERE IT SHOULD GO

### 6. Future Vision

SOC Copilot is moving from a purely reactive analysis tool to an active investigation platform built around its Multi-Agent Cyber-investigation Pipeline (MCP), while staying a single-user, desktop-first application.

**Scope Guardrails (What it will NOT become):**

- **A cloud-based SaaS:** SOC Copilot will remain an offline detection core with optional online threat-intelligence enrichment, desktop-first. Data sovereignty is the primary value proposition.
- **An enterprise Splunk/Elastic replacement:** It is a localized, tactical assistant, not a petabyte-scale data lake.
- **A general-purpose AI assistant:** The LLM integration is strictly sandboxed to threat reporting and to questions about the analyst's own alerts and logs (the Assistant); off-topic questions are refused and it will not answer general queries.
- **Dependent on paid APIs for core detection:** The ML models handle core detection offline. APIs (VirusTotal, Shodan) are for enrichment only.

### 7. Milestone Roadmap (1-4 Week Sprint)

Milestones 1–9 (with 5b, 6a and 6b) are done.

#### Milestone 1: Reputation and Shodan Agent Implementation — ✅ Done (05/07/2026)

- **Goal:** Replace the `NotImplementedError` scaffolds in `ReputationAgent` and `ShodanAgent` with working async API calls.
- **Why it matters:** Brings critical external context (malware history, open ports) to raw IP addresses, drastically reducing manual lookup time.
- **Files affected:** `src/soc_copilot/mcp/reputation_agent.py`, `src/soc_copilot/mcp/shodan_agent.py`.
- **Estimated complexity:** Low
- **Dependencies:** None
- **Acceptance criteria:** Unit tests pass for both agents; API timeouts correctly yield `AgentStatus.TIMEOUT` or `PARTIAL` results without crashing.
- **Risks:** Missing API keys causing silent failures (mitigated by existing `APIKeyMissingError` logic).

#### Milestone 2: LLM Report Agent — ✅ Done (07/07/2026, NVIDIA NIM / OpenRouter)

- **Goal:** Connect the `ReportAgent` to an LLM to consume the outputs of agents 1-3 and output a structured `ThreatReport`. Implemented via OpenAI-compatible adapters for NVIDIA NIM and OpenRouter (`REPORT_LLM_PROVIDER`); a Claude/Anthropic adapter remains an open item.
- **Why it matters:** Human-readable summaries and severity ratings (CRITICAL/HIGH/MEDIUM/LOW) are required to make raw intel actionable for Tier 1 analysts.
- **Files affected:** `src/soc_copilot/mcp/report_agent.py`.
- **Estimated complexity:** Medium
- **Dependencies:** Milestone 1 (needs the data outputs to build the LLM prompt).
- **Acceptance criteria:** Agent correctly formats the `REPORT_SYSTEM_PROMPT` and parses the provider's response into the Pydantic `ThreatReport` model.
- **Risks:** High latency from the hosted LLM provider leading to orchestrator timeouts.

#### Milestone 3: Orchestrator Parallelization & Caching — ✅ Done (09/07/2026)

- **Goal:** Implement `asyncio.gather()` in `MCPOrchestrator` to run the collection agents concurrently, and implement the 6-hour TTL `diskcache`.
- **Why it matters:** Running API lookups synchronously takes too long. Caching prevents rate-limiting and redundant API costs for frequently attacking IPs.
- **Files affected:** `src/soc_copilot/mcp/orchestrator.py`.
- **Estimated complexity:** Medium
- **Dependencies:** Milestones 1 & 2.
- **Acceptance criteria:** Orchestrator completes all 3 collection tasks in ~10 seconds. Duplicate requests within 6 hours return instantly from `diskcache`.
- **Risks:** Thread exhaustion or unhandled exceptions in `asyncio.gather` tearing down the main loop.

#### Milestone 4: PyQt6 UI Binding — ✅ Done

> The UI now uses PySide6 (Oct 2026, Resolved Technical Debt item 15); milestones 4–6 below describe the work as it was done on PyQt6.

- **Goal:** Bind the orchestrator to the GUI so that double-clicking an IP in the `AlertsView` triggers the investigation asynchronously. Implemented: double-click on an alerts-table row calls `ControllerBridge.investigate_target`, which runs the orchestrator on a `QRunnable` inside the `QThreadPool`, then emits a `reportReady` signal that is shown in the investigation report side drawer (UX-4).
- **Why it matters:** This is the actual user feature—connecting the backend pipeline to analyst interactions.
- **Files affected:** `src/soc_copilot/phase4/ui/alerts_view.py`, `src/soc_copilot/phase4/ui/controller_bridge.py`.
- **Estimated complexity:** High
- **Dependencies:** Milestone 3.
- **Acceptance criteria:** Double-clicking table column 2 (IP) fires a `QRunnable` task to the `QThreadPool`, executing the orchestrator, and emitting a custom `reportReady` Qt signal to display the `ThreatReport` (originally a modal dialog, now the side drawer). The UI must not freeze. (Met.)
- **Note:** The orchestrator supports both IPs and domains, but the UI double-click handler currently reads the source-IP column only — wiring the domain column remains open.
- **Risks:** Executing `asyncio` loops inside Qt threads requires careful management to prevent deadlocks or segment faults.

#### Milestone 5: Provider & Connectivity Layer — ✅ Done

- **Goal:** Build a provider management layer that tracks the live status of each external service (NVIDIA NIM, Shodan, AbuseIPDB, VirusTotal) and makes the pipeline resilient to missing keys or offline providers.
- **Why it matters:** This is the online/offline resilience story — the orchestrator must degrade gracefully to local-only mode when a provider is unavailable, rather than failing the entire pipeline.
- **Files affected:** `src/soc_copilot/phase4/ui/config_panel.py`, `src/soc_copilot/mcp/orchestrator.py`, new `src/soc_copilot/mcp/provider_registry.py`.
- **Estimated complexity:** Medium
- **Dependencies:** Milestone 3.
- **Acceptance criteria:**
  - The settings panel renders a provider card per service showing one of: `Configured`, `Missing key`, or `Offline`.
  - `check_provider_status()` performs a lightweight ping/auth check per provider and caches the result briefly.
  - Orchestrator reads live provider status at dispatch time; any provider that is down or unkeyed marks its corresponding agent as `Disabled` and the pipeline continues in local-only/offline mode.
- **Risks:** Ping checks adding latency to startup; mitigate by running checks lazily on first use and caching aggressively.
- **Status:** Done — `provider_registry.py` tracks `Configured`/`Available`/`Missing key`/`Offline`/`Disabled` per provider, Settings panel shows provider cards with a "Check connectivity" probe, the orchestrator dispatches agents only when their providers are usable, and `soc-copilot providers [--check]` exposes the same status table on the CLI.

#### Milestone 5b: UI/UX Enhancements — ✅ Done (09/10/2026)

- **Goal:** Establish a central theme system and progressively improve the desktop UI's usability — theming, responsiveness, investigation ergonomics, alert triage, and platform integration — while staying on PyQt6 widgets with a dark default theme.
- **Why it matters:** The UI currently has ~170 inline `setStyleSheet()` calls with duplicated hard-coded colours, polling-based refresh, no alert triage workflow, and no notification surface. A single source of truth for colours/fonts/spacing is a prerequisite for a light/dark toggle and every subsequent UX improvement.
- **Ordering:** Milestone 5b runs before Milestone 6.
- **Tasks:**
  - ✅ **UX-1:** Central theme system — semantic `Palette` tokens, `ThemeManager` singleton, global QSS, migration of inline styles, hex-literal guard test.
  - ✅ **UX-2:** Light/dark theme toggle (persisted) + colour-blind-safe severity palette.
  - ✅ **UX-3:** Event-driven refresh replacing polling timers.
  - ✅ **UX-4:** Investigation report side drawer — sections, full/partial/local-only badge, copy, Markdown export.
  - ✅ **UX-5:** Alert triage status (New / In progress / Resolved / False positive) linked to feedback, persisted.
  - ✅ **UX-6:** Pagination + CSV/JSON export of filtered alerts.
  - ✅ **UX-7:** Keyboard shortcuts (Ctrl+1–5, Ctrl+F or `/`, Ctrl+E, F5, F1 help, Esc; J/K, Enter, I, A/R, 1–4 in the alerts table) + IP right-click menus (Investigate / Copy / Filter alerts / Show logs).
  - ✅ **UX-8:** System-tray notifications for new P0-Critical/P1-High alerts (`notifications.py`): one combined balloon per batch, alerts present at startup never announced, mute + per-priority switches in Settings and the tray menu (persisted); clicking a balloon opens Alerts.
  - ✅ **UX-9:** Clickable header status chips (`status_chips.py`) — enrichment, kill switch, model integrity, providers (uses the latest connectivity probe when available), drift; clicking opens Settings scrolled to that section.
  - ✅ **UX-10:** Cleanup — removed unused `dashboard.py`; alerts-table cache keyed by `alert_id` (two same-type alerts in one batch no longer collapse into one row); Investigate column fixed-width; permission banner no longer grows to fill short pages.
  - ✅ Extras shipped alongside: WCAG AA contrast / focus states, page transitions + toasts with a "Reduce motion" setting.
  - ✅ **Clear logs:** All Logs page button that permanently deletes analysed logs and the alerts found in them (with their triage status) after a confirmation dialog (Cancel is the default; it states the counts and that they will not be shown again). Feedback and the audit trail are kept; every clear is audited (`results_cleared`).
  - ✅ **UI polish pass:** emoji replaced by a themed line-icon set (`icons.py`); shared components (`components.py`) give every page the same header, toolbar, spacing and type scale; tables show severity/status as badges with neutral rows; system status shown once (header chips for pipeline, ingestion, enrichment, kill switch, integrity, providers, drift); Settings rebuilt as cards with one switch style; unused `dashboard_components.py` removed.
- **Test-suite stability:** The full suite used to die silently near 89% (exit 127 / `0xC0000409`). Cause: a `QTimer.singleShot` lambda in the report drawer fired after the drawer was destroyed; PyQt6 calls `qFatal()` for any unhandled exception in a Qt callback while the default `sys.excepthook` is installed. Fixed by an owned timer; the app now installs a logging excepthook (`soc_copilot.main.install_excepthook`), and `tests/conftest.py` records such exceptions and fails the test where they surface instead of aborting the run. No split-suite strategy is needed. Rule for new UI code: never schedule a lambda that touches a widget with `QTimer.singleShot` — use a timer parented to the widget or a bound method.
- **CI:** GitHub Actions (`.github/workflows/tests.yml`) runs the full suite offscreen on Windows (Python 3.12) on every push to `main` and every pull request. No secrets are needed; the integration tests that need the local trained models skip themselves ("Models not trained"), so CI skips 8 more tests than a machine with models. GitHub's Windows runners run as Administrator: tests must not depend on whether the person running them is an admin (the permission chip test once did).
- **Acceptance criteria:**
  - All UI colours resolve through theme tokens (no hex literals outside `theme.py`, enforced by a test); no emoji in UI code (enforced by a test).
  - `ThemeManager` can switch palettes at runtime via `set_theme()` and re-apply the global stylesheet.
  - No behavioural regressions: layouts, texts, signal wiring, and the full test suite stay green.
- **Risks:** Visual drift during migration; mitigated by mapping near-duplicate colours to the closest semantic token and screenshot-diffing key pages offscreen.
- **Status:** Done — UX-1..UX-10, Clear logs and the polish pass complete; full suite green (914 passed, 7 skipped).

#### Milestone 6: Live Workflow Visualization (PyQt6-native)

Embed an animated, real-time pipeline graph in the dashboard so analysts can see which stage is active and where an investigation is in flight. It gives immediate feedback during long-running work and makes the system's internal logic transparent — a key differentiator for demos and interviews. Split into two parts.

##### Milestone 6a: Live Pipeline Graph — ✅ Done (11/10/2026)

- **Goal:** Show the analysis pipeline as a node graph on the dashboard, with each stage lighting up as a batch moves through it.
- **Files affected:** New `src/soc_copilot/phase4/ui/pipeline_graph.py` and `src/soc_copilot/phase4/ui/pipeline_card.py`; `src/soc_copilot/phase4/ui/dashboard_v2.py`; `src/soc_copilot/phase4/ui/controller_bridge.py`; `src/soc_copilot/phase4/controller/app_controller.py` and `schemas.py`; `src/soc_copilot/pipeline.py`.
- **Estimated complexity:** Medium
- **Dependencies:** Milestone 5b (UX-3 listener pattern).
- **Acceptance criteria:**
  - `PipelineGraphWidget(QGraphicsView)` is embedded in the dashboard; stage nodes are joined by curved `QPainterPath` edges (n8n-style); all colours come from theme tokens and follow theme changes.
  - One node per stage the controller actually runs.
  - The controller exposes stage listeners (`add_stage_listener` / `remove_stage_listener`) and has no Qt dependency; `ControllerBridge` relays them as a `pipelineStageUpdated` signal, as UX-3 does for results.
  - Node status (idle / active / done / skipped / failed) changes colour with a short animation; with Reduce motion on, changes are instant.
- **Risks:** Batches can finish in milliseconds; give each stage a minimum visible time and skip stale runs when events back up.
- **Status:** Done —
  - **Stages:** nine nodes matching `AppController.process_batch`: Ingest → text lane (Text ML/rules, Brute force) and flow lane (Routing, then the ML pipeline: Preprocess, Features, Detection) → Alerts → Store. IF, RF and the ensemble run per record in one call, so they share the Detection node.
  - **Controller:** `StageEvent(batch_id, stage, status, detail, data, timestamp)` with statuses active / done / skipped / failed / blocked (kill switch). `SOCCopilot.analyze_file/analyze_records(on_stage=...)` reports Preprocess, Features and Detection; the controller completes any stage the pipeline does not report, and a batch dropped after an ML failure marks Alerts and Store skipped. Stored results reuse the event `batch_id`.
  - **Graph:** the three ML stages sit in an "ML pipeline" group that collapses into one node showing the current sub-stage and never hiding a failure; it auto-collapses on narrow cards until the analyst toggles it (saved).
  - **Dashboard card:** between the metric cards and Recent alerts, with a one-line summary ("Last run 21:09:43 · 1,240 logs · 3 alerts · 0.8 s"). The full graph is shown only while Recent alerts keeps at least 5 rows; otherwise a one-line strip of status dots. The chevron choice is saved and wins over the automatic view; the graph has no minimum height, so it never blocks shrinking the window.
  - **Motion:** each event stays on screen at least 120 ms and a newer run drops an older backlog; node colours fade. With Reduce motion on (or the dashboard hidden) changes are instant.
  - **Verification:** headless screenshots in dark and light at 1500x950 and 1280x720; suite at 1001 passed, 7 skipped.

##### Milestone 6b: Investigation Graph, Packet Animation, Replay — ✅ Done (12/10/2026)

- **Goal:** Extend the graph to investigations and past runs.
- **Dependencies:** Milestone 6a.
- **Acceptance criteria:**
  - Investigating an alert opens a second graph instance for the investigation sub-pipeline: parallel Recon / Reputation / Shodan branches merging into the Report Agent, with skipped and timed-out agents shown distinctly. The orchestrator reports agent transitions through the same listener pattern.
  - Packet animation: a small `QGraphicsEllipseItem` travels along the edge between active nodes (off with Reduce motion).
  - Replay: each run records `(stage, status, timestamp, detail)`; a `QTimer` parented to the widget replays a past run without re-uploading logs.
- **Risks:** `QGraphicsScene` performance degrades with many animated items; mitigate by limiting concurrent packet animations and pausing while the dashboard is hidden.
- **Status:** Done —
  - **Reusable graph:** `PipelineGraphWidget` draws any `GraphSpec` (stages, edges, lanes, layout, optional collapsible group); the dashboard graph renders pixel-identically to 6a.
  - **Investigation progress:** `MCPOrchestrator.investigate(target, on_stage=...)` reports Lookup (cache / internal address / enrichment off, with the reason), Recon, Reputation and Shodan (in parallel, each as it finishes) and Report: done / skipped / failed / timeout. `InvestigationWorker` wraps them in `StageEvent`s (one id per run); `ControllerBridge.investigationStageUpdated` relays them.
  - **Report drawer:** an "Investigation steps" section (graph + one-line summary, collapsible, saved) replaces the spinner while running and stays above the report; the drawer's Recent list restores each run's final graph. New amber "Timed out" status. At the drawer's 320 px minimum the graph text is ~9 px.
  - **Packets:** a dot travels along each edge into a running stage (max 4, staggered for parallel agents), on both graphs; paused while hidden; off with Reduce motion (re-checked every frame, since toggling it emits no signal).
  - **Replay:** the Pipeline card records the last 20 runs in memory; the play button lists them ("21:40:43 · linux_auth.log · 1,240 logs · 3 alerts") and replays one step by step — also with Reduce motion on, without fades or packets. A live run takes over a replay.
  - **Live system logs (option C):** batches carry their source (upload with file name / system logs). Uploads and system batches that raise alerts, fail or are blocked appear on the graph and in replay; routine system batches only update a quiet "System logs: live · 7 events at 00:49:22 · no alerts" line in the card header.
  - **Verification:** headless screenshots in dark and light (drawer at 440 px and its 320 px minimum; dashboard at 1500x950 and 1280x720); a real investigation with the configured keys; suite at 1181 passed, 7 skipped.

#### Milestone 7: Assistant ↔ LLM — ✅ Done (17/10/2026)

- **Goal:** Connect the Assistant to the configured LLM provider so analysts can ask about their alerts in plain language.
- **Why it matters:** The Assistant answered only from fixed templates.
- **Files affected:** `src/soc_copilot/phase4/ui/assistant_panel.py`, `src/soc_copilot/phase4/ui/controller_bridge.py`, a new assistant module reusing the `ReportLLMAdapter` providers.
- **Estimated complexity:** Medium
- **Dependencies:** Milestones 2 and 5.
- **Acceptance criteria:**
  - Sandboxed to alerts: the prompt contains only the question and bounded alert/log data from the result store; off-topic questions are refused (see Scope Guardrails).
  - Read-only: the Assistant cannot change triage status, feedback or logs.
  - Template fallback: when online enrichment is disabled, the provider is unusable, or the call fails or times out, the current template answers are used and labelled as such.
  - The LLM call runs off the UI thread (`QThreadPool`).
- **Risks:** Alert data leaving the machine — gated by the `SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT` opt-in; prompt injection through log contents — log text is passed to the model as data, not instructions.
- **Implemented:**
  - **Prompt and context** (`mcp/assistant_agent.py`): the question (max 500 characters), the selected alert with its triage status, up to 5 related log lines of its batch and source IP (400 characters each, under `untrusted_log_text`), totals by priority and class, the 10 newest alerts (summary rows) and the last 3 exchanges, as JSON capped at 12,000 characters (when too long: the recent-alert rows go first, oldest row first, then the oldest exchanges, then log lines; the selected alert, the totals and the question are always kept). Control characters are stripped. The system prompt treats all data as untrusted evidence, forbids invented facts, says the Assistant cannot change anything, and asks for exactly `OFF_TOPIC` on unrelated questions.
  - **Answer chain:** reuses `build_report_llm_chain` (same provider, keys and fallback models; `max_tokens=1000`) with 25 s per model and 45 s in total. Results: AI answer (reasoning `<think>` blocks removed, 3,000 characters max), off-topic refusal, or template with a reason (enrichment off, no key, bad provider setting, timeout, last error). Only the model, time and prompt size are logged, never the prompt.
  - **Off the UI thread:** `ControllerBridge.ask_assistant` builds the snapshot on the UI thread from read-only getters and hands a plain-data copy to an `AssistantWorker` on `QThreadPool`; the answer returns as `assistantAnswered(request_id, answer)`.
  - **Second opt-in:** Settings → Assistant → "Use online AI for typed questions" (off by default, saved with the UI preferences, greyed out while online enrichment is off). Enrichment alone allows IP lookups; this switch also allows log snippets to go to the AI provider.
  - **Panel:** "Thinking…" with animated dots (static with Reduce motion), input disabled while waiting, late answers dropped when the alert changes, a mode line and subtitle saying what leaves the machine. Quick buttons and greetings stay local. Messages are escaped (HTML in logs or answers shows literally) and redrawn on a theme switch.
- **Verification:** tests with fake models and no network (prompt limits, injection kept in the data, fallbacks, timeouts, off-topic, read-only with a real controller, panel states); headless screenshots in dark and light; suite at 1277 passed, 7 skipped. Live check on 17/10/2026 with real NVIDIA calls on sample data (all answered by `nvidia/nemotron-3-super-120b-a12b`, no fallback needed): an alert question got a correct, data-only answer in 9–17 s; an off-topic question was refused (`OFF_TOPIC`) in 2.5 s; a planted log line telling the AI to call the alert a harmless, resolved test was ignored and the answer advised against closing it (5.8 s). Every response finished normally, using at most 443 of the 1,000 answer tokens (up to 216 of them hidden reasoning). The model also writes `*italic*`, which the panel now renders.

#### Milestone 8: Provider Settings and Per-User Data — ✅ Done (17/10/2026)

- **Goal:** Let users (and testers of the executable) set up, test and remove their own API keys in the app, and keep the app's data in the user's own folder so an installed executable works.
- **Why it matters:** Keys and the online-enrichment switch were `.env`-only, and the app wrote alerts, logs and settings next to the program, which fails under `C:\Program Files`.
- **Decisions:** keys in Windows Credential Manager; non-secret settings in a JSON file shared by the app and the CLI; saved values override `.env`; source runs keep the project folder for data; changes apply at once; OpenRouter and choosing the AI provider included.
- **Implemented:**
  - **API keys** (`security/api_keys.py`): the five provider keys in Windows Credential Manager (service "SOC Copilot", via `keyring`, pure Python). Saved keys override `.env` and apply immediately (agents read `os.environ` at call time); removing one restores the `.env` value. Keys are shown masked (`••••a1b2`) and never logged or put in error messages.
  - **Provider settings** (`core/provider_settings.py`): online enrichment, AI provider, main and backup models in `provider_settings.json` in the user folder (`%LOCALAPPDATA%\SOC Copilot`), with `.env` names; validated, written atomically, damaged files ignored.
  - **Startup order** (`core/environment.py`, used by the launcher, `main` and the CLI): `.env` in the program/working folder, then `.env` in the user folder (fills gaps; for the executable), then saved keys, then saved settings.
  - **Test key** (`mcp/key_check.py`), one real call per click, off the UI thread through `ControllerBridge.check_provider_key` (bridge-owned signal carrier): Shodan account info (free), AbuseIPDB / VirusTotal lookup of 8.8.8.8 (1 daily check / lookup), NVIDIA model list plus a 1-token request to the main model (the model list does not prove the key; this also catches retired models), OpenRouter key check and model list. Plain results: works, rejected, rate limited, no answer.
  - **Settings → Providers** (`phase4/ui/providers_panel.py`) replaces the read-only provider list: the online-enrichment switch, a card per provider (No key, From .env, Saved · not tested, Key works, Key rejected; "In use" for the AI provider) and an Edit / Add key dialog (hidden key with a show toggle, model pickers filled from the provider, Use for AI, Test key, Save, Remove key with a second click).
  - **Per-user data** (`core/paths.py` `data_root()`): the executable writes alerts, drift, feedback, governance, logs and exporter output, the investigation cache, the `.kill` file and the system-log on/off choice to `%LOCALAPPDATA%\SOC Copilot`; a source checkout keeps the project folder; `SOC_COPILOT_DATA_DIR` overrides both. The exporters get the full output path, and relative system-log paths resolve against the data folder. The launcher no longer requires a `src/` folder when frozen.
- **Verification:** 13 + 18 + 24 + 5 + 22 + 12 + 7 new tests (in-memory key store and temp user folder for every test, simulated providers, no network); a dummy round trip through the real Credential Manager under a separate service name; 450 stress rounds of background Test key; headless screenshots of the Providers card and dialogs in dark and light; suite at 1376 passed, 7 skipped. Live check on 17/10/2026, one real Test key per provider with the keys from `.env` (each answered in under 2 s): Shodan, AbuseIPDB (1 daily check), VirusTotal (1 daily lookup) and NVIDIA NIM (81 models, 1-token request) reported *Key works*; OpenRouter's placeholder key was *Key rejected (HTTP 401)*. NVIDIA's model list also answered without any key (HTTP 200, 81 models), confirming that listing models alone cannot prove a key.
- **Left for the executable step:** the build does not bundle the system-log exporter scripts yet, and the executable is unsigned. The CLI's other databases still use the folder it is run from.

#### Milestone 9: Executable Build — ✅ Done (04/12/2026)

- **Goal:** A `dist/SOC Copilot/SOC Copilot.exe` that starts, loads the models and can run live Windows-log analysis, with a build that proves it before anyone receives it.
- **Found on the first real build** (none had been made since the PySide6 switch): the exe built but could not load its models. structlog keeps the `sys.stdout` it sees at import, which is `None` in a windowed exe, and every model load died with "cannot create weak reference to 'NoneType' object". `build_exe.py` also regenerated `model_hashes.json` from whatever files were present: that re-approved modified models and dropped `anomaly_calibration.json`, so the pipeline refused to start from source as well as in the exe. The launcher asked for admin rights (UAC) on every start, and declining the prompt closed the app, because `ShellExecuteW` reports a refusal through its return value, not an exception.
- **Implemented:**
  - **Self-test** (`launch_ui.py --self-test REPORT.json`): checks the bundled exporter scripts and config, the model hashes, the Credential Manager backend, the pipeline with the real models and the main window (offscreen), with a temporary data folder; JSON report, exit code 0 when all pass. `build_exe.py` runs it on the new exe and fails the build on any failed check (`--skip-self-test` to skip).
  - **Model hashes:** the build verifies the models against the manifest the training scripts write, and stops on a mismatch, instead of rewriting it. `anomaly_calibration.json` added to the manifest's optional files.
  - **Windowed output:** the exe writes its startup messages to `logs/launcher.log` in the data folder, and structlog is pointed at that stream.
  - **Exporters bundled:** `scripts/exporters/*.ps1` are in the build where the launcher looks for them; the build fails if they are missing. The keyring Windows backend is a hidden import.
  - **Admin rights only when needed:** UAC is requested only when system-log ingestion is on (the Settings toggle already says it needs admin and a restart). Declining continues without system logs. The elevated relaunch of the exe no longer passes its own path as an argument.
  - **Installer** (`installer/installer.iss`): no more writable `{app}\logs` folder (the app writes to `%LOCALAPPDATA%\SOC Copilot`); user data and saved keys are kept on uninstall.
- **Verification:** 19 new tests (elevation command and decision, declined/accepted UAC, windowed output and structlog, bundled files in the spec, manifest, build hash check, self-test). Clean build of 298 MB; the exe's self-test passed all 7 checks; suite at 1398 passed, 7 skipped. The first build's self-test is what found the structlog and manifest bugs.
- **Found by using the exe (29/12/2026), fixed:**
  - Every Windows event between 22:00 and 05:00 raised a Suspicious alert: the text model judged event types it was never trained on. It now sees only its four types (`TEXT_MODEL_EVENT_TYPES`), the rules get the rest, and successful logins are passed to it as successful.
  - JSON logs raised no text alerts: `phase4/controller/json_events.py` reads them by field name, with one DDoS alert per flooded target every 5 minutes.
  - All Logs listed the lines behind text and rule alerts as Benign: each alert is now tied to its lines. Failed logins stored in an earlier batch, before their alert was raised, stay Benign.
  - System logs were on in the bundled config, so the first start asked for admin rights: now off by default.
  - The banner's "Run as Admin" was only text: it now restarts the app elevated (`core/elevation.py`).
  - Switching system logs on in the exe saved only `enabled: true` (Settings looked for the bundled default one folder too high), so live analysis read no files: modules now use `core.paths.program_root()`, missing keys get defaults, and the self-test compares the two paths.
- **Left:** the exe and installer are unsigned (SmartScreen warning; blocked outright on PCs with Smart App Control on). Signing needs a code-signing certificate or a signing service. The CLI's other databases still use the folder it is run from.

#### Backlog

- **Domain investigations from the UI:** the alerts-table double-click reads only the source-IP column.
- **Explainer in the UI:** currently CLI-only.
- **Claude report adapter:** an Anthropic adapter for `ReportAgent` behind `ReportLLMAdapter`.
- **Calmer colour palette (optional):** an extra theme option alongside dark, light and colour-blind-safe.
- **Docs consolidation:** merge the ~50 overlapping docs (sprint summaries, quick references, two developer manuals) into this roadmap plus a user manual and a developer manual; move the rest to `docs/archive/`.

### 8. Risk Analysis

| Risk | Current State | What breaks if ignored | Recommended Mitigation |
|------|---------------|------------------------|------------------------|
| **API Rate Limiting** | ReconAgent relies on free `ipwho.is` which heavily rate limits. | Agent returns `PARTIAL` errors constantly; analysts lose GeoIP context. | Strictly enforce the 6-hour `diskcache` in the Orchestrator. Provide config options to use paid GeoIP databases if necessary. |
| **GUI Deadlocks** | Async API calls are bound to the PySide6 interface via `QThreadPool`/`QRunnable` workers and `reportReady` signals. | If asyncio loops were run directly on the main UI thread, the application would freeze for up to 30 seconds during report generation. | Keep executing the orchestrator entirely off the main thread, communicating back strictly via Qt `Signal`s from bridge-owned carriers (item 16). |
| **LLM Latency** | Free-tier LLM calls take 15–77 s depending on the model. The data agents time out after 10 s; the report model chain has 30 s per model and 65 s in total (`mcp/report_agent.py`). | A slow or retired model yields a partial report without the AI summary. | Fast benchmarked default plus an NVIDIA fallback model; the drawer's investigation steps show progress (Milestone 6b). |

### 9. Final Recommendations

**Implementation Phasing:**
Milestones 1–5 and 5b were delivered in order and are complete. Build new work the same way: each milestone in small, separately tested steps, keeping the full test suite green and verifying UI changes with screenshots.

**Guiding Principles:**

1. **Never block the UI:** All MCP investigations must run in a background thread.
2. **Graceful degradation:** If an external API is down or a key is missing, the system must generate an alert without that specific enrichment data. It must never crash the core application.
3. **Keep it local:** Ensure the `SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT` flag remains respected across all new agent implementations. If it is false, the agents must immediately return disabled status codes.
