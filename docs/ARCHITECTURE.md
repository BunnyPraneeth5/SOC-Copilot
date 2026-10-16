# System Architecture

SOC Copilot follows a **layered architecture** with clear separation of concerns. Each layer is independently testable and replaceable.

## High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                    PRESENTATION LAYER (PySide6)                     │
│                                                                     │
│  Dashboard  │  Alerts View  │  Assistant     │  Settings            │
│  Pipeline   │  Triage,      │  Explanations  │  Theme, providers,   │
│  graph      │  investigate  │  per alert     │  system logs         │
├─────────────┴───────────────┴────────────────┴──────────────────────┤
│              CONTROLLER BRIDGE (signals + worker threads)            │
│     Uploads on a QThread, investigations on QThreadPool workers      │
├─────────────────────────────────────────────────────────────────────┤
│                    CONTROLLER LAYER                                  │
│                                                                     │
│  AppController ─── orchestrates both detection layers:               │
│  ┌────────────────────┐   ┌───────────────────────────┐             │
│  │ Text Log Classifier│   │ Network-Flow ML Pipeline  │             │
│  │ (12 features, RF)  │   │ (64-78 features, IF + RF) │             │
│  └────────────────────┘   └───────────────────────────┘             │
│         ↓ merge alerts             ↓                                 │
│  ┌──────────────────────────────────────────────┐                   │
│  │        Unified Alert Stream + Dedup          │                   │
│  └──────────────────────────────────────────────┘                   │
├─────────────────────────────────────────────────────────────────────┤
│                    DATA LAYER                                        │
│                                                                     │
│  Log Ingestion ─── Preprocessing ─── Feature Engineering            │
│  • CSV/TSV         • Cleaning        • Statistical (33)             │
│  • JSON/JSONL      • Normalizing     • Temporal (9)                 │
│  • Syslog          • Validating      • Behavioral (10)              │
│  • EVTX            • Encoding        • Network (12)                 │
│  • Custom Text                                                      │
├─────────────────────────────────────────────────────────────────────┤
│                    INGESTION LAYER                                   │
│                                                                     │
│  File Tailer ─── Directory Watcher ─── System Log Reader            │
│  Micro-Batch Buffer ─── Kill Switch                                  │
└─────────────────────────────────────────────────────────────────────┘
```

Optional **investigation agents** (`src/soc_copilot/mcp/`) sit beside the controller: on request they look up an IP (WHOIS, geo-IP, AbuseIPDB, VirusTotal, Shodan) in parallel and ask an AI model (NVIDIA NIM / OpenRouter) for a threat report. They only run when online enrichment is enabled.

## Data Flow

```
Raw Logs → Parser Factory → Parsed Records → Preprocessor
     ↓
Feature Pipeline (64–78 features)
     ↓
┌────────────────┐    ┌─────────────────┐
│ Isolation Forest│    │  Random Forest   │
│ (anomaly score) │    │ (classification) │
└───────┬────────┘    └────────┬─────────┘
        └──────┐    ┌──────────┘
         Ensemble Coordinator
               ↓
        Risk Score + Priority
               ↓
        Alert Generation
               ↓
        Deduplication (5-min window)
               ↓
        Dashboard Display
```

## Module Reference

### `src/soc_copilot/core/`
Base infrastructure — `BaseParser`, configuration management (`Config`), and structured logging via `structlog`.

### `src/soc_copilot/data/log_ingestion/`
Multi-format log parser with automatic format detection. The `ParserFactory` routes files to the correct parser (CSV, JSON, Syslog, EVTX) based on extension and content heuristics.

### `src/soc_copilot/data/preprocessing/`
Data cleaning pipeline: missing value imputation, type normalization, label encoding, and outlier handling.

### `src/soc_copilot/data/feature_engineering/`
Four parallel feature extractors that produce a 64–78 dimensional vector per log record. Each extractor specializes in one feature category (statistical, temporal, behavioral, network).

### `src/soc_copilot/models/`
ML model layer with two independent models plus an ensemble:
- **Isolation Forest** — Unsupervised anomaly detection
- **Random Forest** — Supervised multi-class attack classification
- **Ensemble Coordinator** — Combines scores with configurable weights

### `src/soc_copilot/phase4/controller/`
Application orchestrator. `AppController` manages the ML pipeline, text log classifier, rule-based fallback, result storage (SQLite `data/alerts/results.db`, with triage status), pipeline stage events, and dashboard state reporting. It has no Qt dependency.

### `src/soc_copilot/mcp/`
Optional online investigation agents (Recon, Reputation, Shodan) run in parallel by `MCPOrchestrator`, with a 6-hour cache, and `ReportAgent`, which asks an AI model chain for a structured threat report. `assistant_agent.py` builds the Assistant's bounded prompt and answers typed questions with the same model chain (template fallback, off-topic refusal); a second opt-in in Settings controls it. Everything here is gated by `SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT`.

### `src/soc_copilot/phase4/ingestion/`
Real-time log ingestion with micro-batching. Watches files/directories, buffers records, and flushes batches to the controller at configurable intervals.

### `src/soc_copilot/phase4/ui/`
PySide6 (Qt for Python) desktop interface: dashboard with the live Pipeline graph, alerts view with triage and export, investigation page and report drawer, Assistant, All Logs, Settings, header status chips and tray notifications. `ControllerBridge` is the only way the UI talks to the controller; it is read-only for analysis data except feedback, triage status and clearing logs.

### `models/text_log_classifier/`
Separate Random Forest classifier (12 features, 5 classes) trained on text log characteristics. Used for custom log formats that the network-flow model can't handle.

## Configuration Architecture

All configs use YAML and live in `config/`:

| File | Purpose |
|------|---------|
| `thresholds.yaml` | Alert scoring, priority levels, deduplication |
| `features.yaml` | Feature definitions for all 4 extractors |
| `model_config.yaml` | ML model hyperparameters |
| `ingestion/system_logs.yaml` | System log monitoring settings |
| `governance/` | Governance policies and compliance |

## Security Architecture

- **Offline core** — Detection, inference, UI, governance, and storage run locally with no cloud dependency
- **Optional online enrichment** — External reputation/recon lookups and AI reports are blocked unless `SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT=true`; only the investigated target and lookup results are sent
- **Model integrity** — Model files are checked against SHA-256 hashes in `data/models/model_hashes.json` before loading (strict mode refuses unknown files)
- **Permission-aware** — Checks OS permissions before accessing system logs
- **Kill switch** — Emergency stop mechanism via file-based flag
- **Governance layer** — Phase 3 governance controls and audit logging
- **File permissions** — Secure mode (600/640) on model and log files
