# 🛡️ SOC Copilot

**An AI-Powered Security Operations Center Assistant for Automated Threat Detection and Intelligent Incident Response**

SOC Copilot is an offline-first, desktop-based security analysis platform that combines hybrid Machine Learning (Isolation Forest + Random Forest) with rule-based detection to provide real-time threat monitoring, intelligent alert generation, and explainable incident analysis. The core detection pipeline runs locally with zero cloud dependency. Optional threat-intelligence enrichment agents can call external services only when explicitly enabled.

---

## 📋 Table of Contents

- [Key Features](#-key-features)
- [Architecture Overview](#-architecture-overview)
- [How It Works](#-how-it-works)
- [Tech Stack](#-tech-stack)
- [Prerequisites](#-prerequisites)
- [Installation](#-installation)
- [Usage](#-usage)
- [Project Structure](#-project-structure)
- [Configuration](#-configuration)
- [Detection Capabilities](#-detection-capabilities)
- [ML Models](#-ml-models)
- [Feature Engineering](#-feature-engineering)
- [Testing](#-testing)
- [Troubleshooting](#-troubleshooting)
- [Production Deployment](#-production-deployment)
- [Contributing](#-contributing)
- [License](#-license)

---

## ✨ Key Features

| Feature | Description |
|---------|-------------|
| **Hybrid ML Detection** | Isolation Forest (unsupervised anomaly detection) + Random Forest (supervised attack classification) ensemble |
| **Text Log ML Classifier** | Separate Random Forest model (99.65% accuracy) trained on text log features — detects brute force, malware, exfiltration, and suspicious activity |
| **Multi-Format Log Ingestion** | Supports CSV, JSON/JSONL, Syslog (RFC 3164/5424), Windows EVTX, and custom text log formats |
| **Desktop App** | PySide6 (Qt for Python) interface: dashboard with a live pipeline graph, paginated alerts with triage status and export, investigation details, All Logs, light/dark themes, desktop notifications |
| **AI-Powered Explanations** | Every alert includes human-readable reasoning, risk scoring, and actionable suggested responses |
| **Alert Deduplication** | Intelligent grouping of related alerts within configurable time windows to reduce analyst fatigue |
| **Fully Offline** | All inference, processing, and UI run entirely on-premise — no internet connection required |
| **Optional Investigations** | One click investigates an IP: WHOIS, geo-IP, AbuseIPDB, VirusTotal and Shodan lookups plus an AI-written threat report (NVIDIA NIM or OpenRouter), shown with a live investigation-steps graph. Disabled by default; requires explicit opt-in and your own API keys |
| **Assistant** | Explains the selected alert (why it was raised, risk, recommended action) from local analysis; optionally answers typed questions about your alerts with AI. Every answer is labelled AI, Template or Out of scope |
| **Kill Switch** | Emergency stop mechanism to instantly halt all processing |
| **Modular & Extensible** | Plugin-ready architecture designed for adding new ML models (Autoencoder, Transformer, etc.) |
| **Cross-Platform** | Python + Qt code runs on Windows, macOS and Linux; developed and tested on Windows 11. Live system-log monitoring is Windows-only and needs administrator rights |

---

## 🏗️ Architecture Overview

SOC Copilot follows a **layered architecture** with clear separation of concerns:

```
┌──────────────────────────────────────────────────────────────────────┐
│                    PRESENTATION LAYER (PySide6)                     │
│  ┌────────────┐  ┌─────────────┐  ┌──────────┐  ┌───────────────┐  │
│  │  Dashboard  │  │ Alerts View │  │ AI Asst. │  │ Config Panel  │  │
│  └─────┬──────┘  └──────┬──────┘  └────┬─────┘  └───────┬───────┘  │
│        └────────────────┼──────────────┼─────────────────┘          │
│            Controller Bridge (signals + worker threads)              │
├──────────────────────────────────────────────────────────────────────┤
│                      CONTROLLER LAYER                                │
│  ┌───────────────────────────────────────────────────────────┐      │
│  │               AppController (Orchestrator)                 │      │
│  │  ┌──────────────────┐    ┌──────────────────────────────┐ │      │
│  │  │ Rule-Based Detect │    │      ML Pipeline             │ │      │
│  │  │ • Brute Force     │    │  ┌─────────┐  ┌───────────┐ │ │      │
│  │  │ • Malware         │    │  │   IF    │  │    RF     │ │ │      │
│  │  │ • Exfiltration    │    │  │(Anomaly)│  │(Classify) │ │ │      │
│  │  └──────────────────┘    │  └─────────┘  └───────────┘ │ │      │
│  │                           │       Ensemble Coordinator   │ │      │
│  │                           └──────────────────────────────┘ │      │
│  └───────────────────────────────────────────────────────────┘      │
├──────────────────────────────────────────────────────────────────────┤
│                        DATA LAYER                                    │
│  ┌──────────────┐  ┌────────────────┐  ┌───────────────────────┐    │
│  │ Log Ingestion │  │ Preprocessing  │  │ Feature Engineering   │    │
│  │ • CSV         │  │ • Cleaning     │  │ • Statistical (33)    │    │
│  │ • JSON/JSONL  │  │ • Normalizing  │  │ • Temporal (9)        │    │
│  │ • Syslog      │  │ • Validating   │  │ • Behavioral (10)     │    │
│  │ • EVTX        │  │ • Encoding     │  │ • Network (12)        │    │
│  │ • Custom Text │  │                │  │   Total: 64-78        │    │
│  └──────────────┘  └────────────────┘  └───────────────────────┘    │
└──────────────────────────────────────────────────────────────────────┘
```

---

## ⚙️ How It Works

SOC Copilot processes security logs through a **six-stage pipeline**:

### Stage 1: Log Ingestion
Raw log files are ingested through format-specific parsers. The system auto-detects the format based on file extension and content analysis:
- **CSV/TSV** → Tabular network flow data (CICIDS, NetFlow)
- **JSON/JSONL** → Structured log entries
- **Syslog** → RFC 3164 (BSD) and RFC 5424 (modern) formats
- **EVTX** → Windows Event Logs
- **Custom Text** → Key-value log formats (e.g., `UserLogin user=admin ip=10.0.0.1`)

### Stage 2: Preprocessing
Raw parsed records are cleaned, normalized, and validated:
- Missing value imputation
- Field type normalization (IPs, timestamps, ports)
- Label encoding for categorical fields
- Outlier handling

### Stage 3: Feature Engineering
Four specialized extractors generate a **64–78 dimensional feature vector** per record:

| Extractor | Features | Examples |
|-----------|----------|----------|
| **Statistical** | 33 | Event counts, unique destinations, port entropy, byte totals, z-scores |
| **Temporal** | 9 | Hour of day, day of week, business hours flag, time-since-last-event |
| **Behavioral** | 10 | Session duration, request rate, deviation from baseline |
| **Network** | 12 | IP rarity score, protocol anomaly, port scan indicator, fanout ratio |

### Stage 4: Rule-Based Detection
Before ML inference, a deterministic rules engine scans for obvious threat patterns:

| Rule | Condition | Priority |
|------|-----------|----------|
| Brute Force (Critical) | `LoginAttempt` ≥ 10 attempts from external IP | P0-Critical |
| Brute Force (High) | `LoginAttempt` ≥ 5 attempts | P0-Critical (external) / P1-High (internal) |
| Malware Execution | `FileExecution` with `.exe` or `payload` | P0-Critical |
| Data Exfiltration (Critical) | `DataTransfer` > 2GB to external IP | P0-Critical |
| Data Exfiltration (High) | `DataTransfer` > 500MB to external IP | P1-High |
| Privilege Escalation | `PrivilegeEscalation` granting `admin`/`root` | P0-Critical |

### Stage 5: ML Inference & Ensemble Scoring
Each feature vector passes through both ML models in parallel:

1. **Isolation Forest** → Anomaly score (0.0 – 1.0)
   - Unsupervised: learns what "normal" looks like
   - High scores = rare/anomalous behavior
2. **Random Forest** → Attack classification + confidence
   - Supervised: trained on labeled CICIDS2017 data
   - Classifies into 5 SOC labels: Benign, DDoS, BruteForce, Malware, Exfiltration (raw CICIDS2017 labels are mapped via `data/models/label_map.json`)

> **Note:** these network-flow models expect the 78 CICIDS2017 flow features listed in `data/models/feature_order.json`. Text and system logs do not contain those fields, so for them detection relies on the text-log classifier and the rule engine.

The **Ensemble Coordinator** combines both signals using configurable weights:
```
Risk Score = (anomaly_weight × anomaly_score) + (classification_weight × classification_contribution)
```
Default weights: anomaly = 0.4, classification = 0.6

### Stage 6: Alert Generation & Deduplication
High-risk results generate alerts with:
- **Priority level** (from combined risk): P0-Critical (≥0.80), P1-High (≥0.65 for Malware/Exfiltration), P2-Medium (≥0.65), P3-Low (≥0.45 with confidence ≥0.70), otherwise P4-Info. Alerts are raised for P2-Medium and above.
- **Human-readable reasoning**: Explains *why* the alert was triggered
- **Suggested action**: Recommends concrete remediation steps
- **Deduplication**: Groups related alerts within a 5-minute window by source IP, destination IP, and attack class

Text log ML alerts and network-flow ML alerts are **merged into a unified alert stream** displayed on the dashboard. If the text log model is unavailable, the system falls back to rule-based detection.

---

## 🔧 Tech Stack

| Category | Technology | Purpose |
|----------|-----------|---------|
| **Language** | Python 3.10+ | Core platform |
| **ML Framework** | scikit-learn ≥ 1.3 | Isolation Forest, Random Forest, StandardScaler, LabelEncoder |
| **Data Processing** | pandas ≥ 2.0, NumPy ≥ 1.24 | Feature engineering, data manipulation |
| **Desktop UI** | PySide6-Essentials ≥ 6.8 | Qt for Python (signed Windows binaries): dashboard, alerts, investigation, assistant, settings |
| **Online agents (optional)** | httpx, ipwhois, diskcache, python-dotenv | Threat-intel lookups, AI report calls, 6-hour result cache, `.env` loading |
| **Model Persistence** | joblib ≥ 1.3 | Serialized model storage |
| **Configuration** | pydantic ≥ 2.0, PyYAML ≥ 6.0 | Type-safe config validation |
| **Log Parsing** | python-evtx ≥ 0.8 | Windows Event Log parsing |
| **Logging** | structlog ≥ 23.1 | Structured application logging |
| **Date Handling** | python-dateutil ≥ 2.8 | Timestamp parsing and normalization |
| **Packaging** | PyInstaller ≥ 6.0 | Standalone executable builds |

---

## 📦 Prerequisites

- **Python**: 3.10 or higher (3.11, 3.12 also supported)
- **RAM**: 4GB minimum, 8GB+ recommended
- **Storage**: ~500MB for models and dependencies
- **OS**: Windows 10/11, macOS 12+, or Linux (Ubuntu 20.04+)

---

## 🚀 Installation

### Quick Start (Recommended)

```bash
# 1. Clone the repository
git clone https://github.com/BunnyPraneeth5/SOC-Copilot.git
cd SOC-Copilot

# 2. Create virtual environment (recommended)
python -m venv venv
source venv/bin/activate        # Linux/macOS
# OR
.\venv\Scripts\activate         # Windows

# 3. Run automated setup
python setup_project.py

# 4. Verify installation
python check_requirements.py

# 5. Train ML models (required on first run)
#    Network-flow models need the CICIDS2017 CSVs extracted to
#    data/datasets/kaggle/CICIDS2017/ (the dataset is not included in the repo)
python scripts/train_models.py
#    Text-log classifier (synthetic training data, no download needed)
python scripts/train_text_log_model.py

# 6. (Optional) online investigations: copy the template and add your API keys
copy .env.example .env          # Windows (cp on Linux/macOS)

# 7. Launch the application
python launch_ui.py
```

Both training scripts update `data/models/model_hashes.json`, which the app uses to verify model files before loading them.

### Manual Installation

If the automated setup fails:

```bash
# Install the package in development mode
pip install -e .

# Install dev dependencies (optional, for testing)
pip install -e ".[dev]"

# Create required directories
mkdir -p data/models data/logs logs/system

# Train models
python scripts/train_models.py
python scripts/train_text_log_model.py

# Launch
python launch_ui.py
```

### CLI Entry Point

After installation, `soc-copilot` launches the desktop UI when run with no command (same as `soc-copilot ui`). Other commands: `analyze`, `status`, `feedback`, `drift`, `calibrate`, `governance`, `system-logs`, `killswitch`, `providers` (run `soc-copilot --help`).

---

## 📖 Usage

### Desktop Application (Primary)

Launch the full-featured desktop interface:

```bash
python launch_ui.py
```

The application opens with a **splash screen** → **main window** containing:

| Page | What you can do |
|------|-----------------|
| **Dashboard** | Threat level, alert counts per priority, the live **Pipeline** graph (each batch's path through ingest, text ML, brute-force rules, routing, the ML stages, alerts and storage, with replay of the last 20 runs) and the most recent alerts. **Upload logs** starts an analysis. |
| **Alerts** | Search and filter by priority and triage status, page through all alerts, set triage status (New, In progress, Resolved, False positive), export to CSV/JSON, right-click an IP (investigate, copy, filter, show logs), **Investigate** an alert's source IP. |
| **Investigation** | Full detail of one alert: scores, IPs, reasoning, suggested action, analyst feedback (accept, reject, reclassify). |
| **Assistant** | Quick buttons explain the selected alert (why it was raised, explanation, recommended action, risk) from local analysis. Typed questions are answered by AI when you turn it on (see below), otherwise from the same templates. |
| **All Logs** | Every processed log line with search and a filter (all, alerts only, benign only); **Clear logs** (with confirmation). |
| **Settings** | Theme (dark/light, colour-blind-safe severities, reduce motion), desktop notifications, Assistant AI switch, **Providers** (online-enrichment switch, API keys with Test key, AI provider and models), system log ingestion, system status. |

The header chips show pipeline, ingestion, enrichment, kill switch, model integrity, providers and drift status at a glance. An investigation opens a side drawer with the live investigation-steps graph and, when it finishes, the threat report.

### Online Investigations (Optional)

Detection never needs the internet. Investigations of an IP do, and stay off until you opt in:

1. Open **Settings → Providers** and turn on **Online enrichment**.
2. On each provider card press **Add key**, paste your key and press **Test key**, then **Save** (free accounts work, with daily limits; Shodan's free plan refuses some lookups). Keys are stored in Windows Credential Manager, encrypted for your Windows account, and take effect immediately. NVIDIA NIM (or OpenRouter) writes the AI report; pick which one under its card.
3. On the Alerts page, double-click an alert or press **Investigate**.

Prefer a file? Put the same settings in `.env` (see `.env.example`) next to the program or in `%LOCALAPPDATA%\SOC Copilot\.env`; values saved in Settings take priority.

Only the investigated IP (and, for the AI report, the lookup results) leave the machine. WHOIS and geo-IP need no key; providers without a key are skipped.

**Assistant AI answers** need one more opt-in: Settings → Assistant → *Use online AI for typed questions*. Then a typed question is sent to the same AI provider together with the selected alert, up to 5 related log lines (400 characters each), alert totals and your last 3 questions; log text is marked as untrusted data, and questions not about your alerts are refused. Quick buttons never go online, and if the AI is off, slow (45 s limit) or fails, you get the template answer with the reason.

### File Upload

In the dashboard, use the **Upload Logs** button to select log files for analysis. Supported formats:
- `.csv` — CSV/TSV network flow logs
- `.json` / `.jsonl` — Structured JSON logs
- `.log` / `.syslog` — Syslog and custom text logs
- `.evtx` — Windows Event Logs

### Real-Time Monitoring (Windows Event Logs)

Off by default. Switch on **Settings → System log ingestion**, then press **Run as Admin** in the banner (or restart the app and accept the Windows prompt). Two PowerShell exporters write the Security and System event logs to `logs/system/`, the app analyses them in small batches, and the Dashboard shows a quiet "System logs: live" line (batches that raise alerts appear on the Pipeline graph). Closing the app stops the analysis and the exporters.

The ingestion layer can also tail files and watch directories; the desktop app currently uses it for Windows event logs only.

### Command Line Analysis

Analyze log files directly from the terminal:

```bash
# Analyze a single file
soc-copilot analyze /path/to/logfile.log

# Analyze a directory
soc-copilot analyze /path/to/logs/ --recursive
```

---

## 📁 Project Structure

```
SOC-Copilot/
├── src/soc_copilot/                  # Main source code
│   ├── __init__.py                   # Package metadata (v1.0.0b1)
│   ├── main.py                       # CLI entry point
│   ├── cli.py                        # Command-line interface
│   ├── pipeline.py                   # End-to-end SOC pipeline orchestrator
│   │
│   ├── core/                         # Core infrastructure
│   │   ├── base.py                   # Base classes (BaseParser, ParsedRecord, ParseError)
│   │   ├── config.py                 # Configuration management
│   │   └── logging.py               # Structured logging (structlog)
│   │
│   ├── data/                         # Data processing layer
│   │   ├── log_ingestion/            # Multi-format log parsing
│   │   │   ├── parser_factory.py     # Auto-detection & parser routing
│   │   │   ├── parsers/
│   │   │   │   ├── csv_parser.py     # CSV/TSV network flow logs
│   │   │   │   ├── json_parser.py    # JSON/JSONL structured logs
│   │   │   │   ├── syslog_parser.py  # RFC 3164/5424 syslog
│   │   │   │   └── evtx_parser.py    # Windows Event Logs
│   │   │   └── validators/           # Input validation
│   │   │
│   │   ├── preprocessing/            # Data cleaning & normalization
│   │   │   └── pipeline.py           # PreprocessingPipeline
│   │   │
│   │   └── feature_engineering/      # Feature extraction (64-78 features)
│   │       ├── pipeline.py           # FeatureEngineeringPipeline
│   │       ├── base.py               # BaseFeatureExtractor
│   │       ├── statistical_features.py   # 33 statistical features
│   │       ├── temporal_features.py      # 9 temporal features
│   │       ├── behavioral_features.py    # 10 behavioral features
│   │       └── network_features.py       # 12 network features
│   │
│   ├── models/                       # Machine Learning layer (inference side)
│   │   ├── ensemble/                 # Ensemble scoring & coordination
│   │   │   ├── coordinator.py        # Combines IF + RF scores
│   │   │   ├── pipeline.py           # AnalysisPipeline (load, analyze)
│   │   │   ├── alert_generator.py    # Priority calculation & alert creation
│   │   │   └── deduplication.py      # Time-window alert deduplication
│   │   ├── inference/                # Model loading & prediction
│   │   └── training/                 # Training utilities
│   │
│   ├── intelligence/                 # Threat intelligence layer
│   │   └── __init__.py               # Alert engine, context enrichment (extensible)
│   │
│   ├── security/                     # Security & permissions
│   │   ├── permissions.py            # OS-level permission checks
│   │   ├── input_validator.py        # Path/file validation
│   │   ├── model_integrity.py        # SHA-256 model hash manifest
│   │   └── network.py                # IP classification, online-enrichment flag
│   │
│   ├── phase2/                       # Calibration, drift monitoring, explainability, feedback
│   ├── phase3/                       # Governance (approvals, audit log, kill switch state)
│   │
│   ├── mcp/                          # Optional online threat-intel investigation agents
│   │   ├── orchestrator.py           # Runs Recon/Reputation/Shodan in parallel, then ReportAgent
│   │   ├── *_agent.py                # Individual agents (disabled unless opted in)
│   │   ├── report_agent.py           # AI threat report (NVIDIA NIM / OpenRouter model chain)
│   │   ├── assistant_agent.py        # Assistant prompt, bounded alert context, AI answers
│   │   └── provider_registry.py      # Provider key/connectivity status
│   │
│   ├── phase4/                       # Real-time processing engine
│   │   ├── kill_switch.py            # Emergency stop mechanism
│   │   ├── ingestion/                # Real-time log ingestion
│   │   │   ├── buffer.py             # Micro-batch buffer
│   │   │   ├── controller.py         # Ingestion controller
│   │   │   ├── watcher.py            # File/directory watcher
│   │   │   ├── system_log_reader.py  # System log reader
│   │   │   └── system_logs.py        # System log utilities
│   │   ├── controller/               # Application orchestration
│   │   │   ├── app_controller.py     # Main controller (ML + rule-based)
│   │   │   ├── result_store.py       # Results + triage (SQLite data/alerts/results.db, 1000 results)
│   │   │   └── schemas.py            # AnalysisResult, AlertSummary, PipelineStats
│   │   ├── config/                   # Phase 4 configuration
│   │   └── ui/                       # Desktop UI (PySide6)
│   │       ├── main_window.py        # Main window, navigation, header status chips
│   │       ├── dashboard_v2.py       # Dashboard (metrics, upload, recent alerts)
│   │       ├── pipeline_card.py      # Live Pipeline card (+ replay); pipeline_graph.py draws it
│   │       ├── alerts_view.py        # Alert table: filters, triage, pagination, IP menu
│   │       ├── alert_details.py      # Investigation page (alert detail, feedback)
│   │       ├── report_drawer.py      # Investigation report side drawer + steps graph
│   │       ├── assistant_panel.py    # Assistant
│   │       ├── all_logs_view.py      # All Logs page
│   │       ├── config_panel.py       # Settings page
│   │       ├── controller_bridge.py  # UI ↔ controller: signals, background workers
│   │       ├── theme.py, components.py, icons.py, motion.py  # Design system
│   │       └── notifications.py      # System-tray notifications
│   │
│   └── ui/                           # Legacy/alternate UI components
│
├── models/                           # Model training code (artifacts go to data/models/)
│   ├── isolation_forest/trainer.py   # IsolationForestTrainer + config
│   ├── random_forest/trainer.py      # RandomForestTrainer + config
│   └── text_log_classifier/          # Text log Random Forest classifier
│
├── data/                             # Runtime data directory
│   ├── datasets/                     # Training datasets (download separately, gitignored)
│   ├── models/                       # Trained models, feature order, label map, hash manifest
│   ├── models_backup/                # Model backups
│   ├── logs/                         # Ingested logs
│   ├── ioc_database/                 # Indicators of Compromise
│   ├── drift/                        # Model drift monitoring (created at runtime)
│   ├── feedback/                     # Analyst feedback storage (created at runtime)
│   └── governance/                   # Audit & compliance data (created at runtime)
│
├── config/                           # Configuration files (YAML)
│   ├── thresholds.yaml               # Alert thresholds & priority scoring
│   ├── features.yaml                 # Feature definitions for all 4 extractors
│   ├── model_config.yaml             # ML model hyperparameters
│   ├── governance/                   # Governance policies
│   └── ingestion/                    # Log ingestion settings
│       └── system_logs.yaml          # System log monitoring config
│
├── scripts/                          # Utility scripts
│   ├── train_models.py               # Network-flow model training (CICIDS2017)
│   ├── train_text_log_model.py       # Text log classifier training
│   ├── calibrate_anomaly.py          # Anomaly-score calibration for existing models
│   ├── build_exe.py                  # PyInstaller build script (uses soc_copilot.spec)
│   ├── build_installer.py            # Inno Setup installer (installer/installer.iss)
│   ├── run_tests_batched.py          # Full test suite in fresh-process batches (~3 min)
│   ├── generate_assets.py            # Asset generation
│   └── exporters/                    # Data export utilities
│
├── tests/                            # Test suite
│   ├── unit/                         # Unit tests
│   ├── integration/                  # Integration tests
│   ├── fixtures/                     # Test data fixtures
│   └── conftest.py                   # Shared pytest fixtures
│
├── docs/                             # Documentation
│   ├── ARCHITECTURE_AND_ROADMAP.md   # Current architecture, resolved issues, roadmap
│   ├── DEVELOPER_MANUAL.md           # Developer guide (January 2026)
│   ├── USER_MANUAL.md                # End-user manual
│   ├── UML_Diagrams.md               # System design diagrams
│   ├── PROJECT_DOCUMENTATION.md      # Full project documentation
│   ├── Team_Contributions.md         # Team member contributions
│   └── diagrams/                     # Architecture & flow diagrams
│
├── assets/                           # Application assets
│   └── icon.ico                      # Application icon
│
├── logs/                             # Application logs directory
├── installer/                        # Installer artifacts
├── launch_ui.py                      # UI launcher script
├── setup_project.py                  # Automated setup script
├── check_requirements.py             # System requirements checker
├── pyproject.toml                    # Project metadata & dependencies
├── soc_copilot.spec                  # PyInstaller build specification
├── LICENSE                           # MIT License
└── README.md                         # This file
```

---

## ⚙️ Configuration

All configuration files use **YAML format** and live in the `config/` directory.

### `config/thresholds.yaml` — Alert Thresholds

```yaml
# Anomaly detection thresholds
anomaly:
  low_threshold: 0.3        # Below = normal
  high_threshold: 0.7       # Above = high anomaly

# Ensemble weight distribution (must sum to 1.0)
weights:
  isolation_forest: 0.4     # Anomaly detection contribution
  random_forest: 0.4        # Classification confidence contribution
  context: 0.2              # Business context contribution

# Alert priority levels (by final risk score)
priority:
  critical: 0.85
  high: 0.70
  medium: 0.50
  low: 0.30

# Deduplication: group related alerts within 5-minute windows
deduplication:
  window_seconds: 300
  group_by: [src_ip, dst_ip, attack_class]
```

### `config/features.yaml` — Feature Definitions

Defines the 64–78 features extracted by the four feature engineering pipelines (statistical, temporal, behavioral, network). See the file for full feature specifications.

### `config/model_config.yaml` — Model Hyperparameters

```yaml
isolation_forest:
  n_estimators: 100
  contamination: 0.1        # Expected proportion of anomalies
  max_features: 1.0

random_forest:
  n_estimators: 100
  max_depth: 20
  class_weight: "balanced"  # Handle class imbalance
  random_state: 42
  n_jobs: -1                # Use all CPU cores
```

> The training scripts set their own values: the shipped models use 1% contamination (Isolation Forest) and unlimited depth (Random Forest), as listed under [ML Models](#-ml-models).

### Production Security Flags

SOC Copilot defaults to developer-friendly local operation. For production releases, enable stricter runtime checks:

```bash
# Fail model loading if model_hashes.json is missing, incomplete, or invalid
SOC_COPILOT_STRICT_MODEL_INTEGRITY=true

# Keep false/unset for offline operation. Set true only after approving external lookups.
SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT=false
```

All settings and API keys are listed in `.env.example`; [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#environment-variables) explains each one. Never commit `.env`.

Production model bundles should include `data/models/model_hashes.json` generated from trusted model artifacts.

---

## 🎯 Detection Capabilities

### ML-Based Detection (Network Flow Data)

Trained on the **CICIDS2017** dataset, the ML pipeline maps raw dataset labels to 5 SOC classes (see `data/models/label_map.json`):

| SOC Class | Raw CICIDS2017 labels mapped to it |
|-----------|------------------------------------|
| **Benign** | BENIGN |
| **DDoS** | DDoS, DoS Hulk, DoS GoldenEye, DoS Slowloris, DoS Slowhttptest |
| **BruteForce** | FTP-Patator, SSH-Patator, Web Attack (Brute Force / XSS / SQL Injection), PortScan |
| **Malware** | Bot, Heartbleed |
| **Exfiltration** | Infiltration |

### Rule-Based Detection (Custom Text Logs)

For non-network-flow log formats, the rule-based engine detects:

| Threat | Indicators | Priority |
|--------|-----------|----------|
| **Brute Force** | ≥ 5 failed login attempts, especially from external IPs | P0-Critical / P1-High |
| **Malware Execution** | Execution of `.exe` files or files containing "payload" | P0-Critical |
| **Data Exfiltration** | Large data transfers (>500MB) to external (non-RFC1918) IPs | P0-Critical / P1-High |
| **Privilege Escalation** | User granted `admin`/`root` role | P0-Critical |

---

## 🤖 ML Models

### Isolation Forest (Anomaly Detection)

- **Type**: Unsupervised learning
- **Purpose**: Detects anomalous behavior without labeled data
- **How it works**: Learns the "normal" distribution of network features; data points that require fewer splits to isolate are flagged as anomalies
- **Output**: Anomaly score from 0.0 (normal) to 1.0 (highly anomalous)
- **Config**: 100 estimators, 1% contamination rate
- **Model file**: `data/models/isolation_forest_v1.joblib`

### Random Forest (Attack Classification)

- **Type**: Supervised learning
- **Purpose**: Classifies attacks into specific categories
- **Training data**: CICIDS2017 dataset (~2.8M labeled network flows)
- **Output**: Attack class label + confidence score (0.0–1.0)
- **Config**: 100 estimators, unlimited depth, balanced class weights
- **Performance**: 99.88% validation accuracy
- **Model file**: `data/models/random_forest_v1.joblib`

### Ensemble Coordinator

Combines both model outputs into a single risk assessment:

```
Final Risk = 0.4 × IF_anomaly_score + 0.6 × RF_classification_contribution
```

Generates alerts with priority levels, human-readable reasoning, and deduplication.

---

## 🔬 Feature Engineering

The four feature extractors produce a rich representation of each log event:

### Statistical Features (33 features)
- Per-entity event counts, unique destination counts
- Port entropy, byte totals, packet statistics
- Z-scores for deviation detection
- Entropy-based measures for distribution analysis

### Temporal Features (9 features)
- Hour of day, day of week
- Business hours flag (9 AM – 5 PM)
- Time-since-last-event per entity
- Temporal deviation from baseline

### Behavioral Features (10 features)
- Session duration, request rate
- Deviation from 24-hour baseline (z-score)
- Entity activity patterns

### Network Features (12 features)
- IP rarity score (how unusual is this IP?)
- Protocol anomaly detection
- Port scan indicators (>50 unique ports in 60s)
- Fanout ratio (connection distribution)

---

## 🧪 Testing

About 1,250 unit and integration tests run headless (offscreen Qt), with no network access:

```bash
# Full suite in fresh-process batches (~3 minutes) - the recommended way
python scripts/run_tests_batched.py

# Single process (works, but takes 15-50 minutes: leftover test widgets slow down theme switches)
QT_QPA_PLATFORM=offscreen python -m pytest tests/ -q

# Run unit tests only
python -m pytest tests/unit/ -v

# Run integration tests only
python -m pytest tests/integration/ -v

# Run with coverage report
python -m pytest tests/ --cov=soc_copilot --cov-report=html

# Run specific test files
python -m pytest tests/unit/test_controller_sprint15.py -v
python -m pytest tests/unit/test_m7_assistant_bridge.py -v
```

### Key Test Areas
- **Controller tests**: `test_controller_sprint15.py` (batch processing, stats, results)
- **Pipeline graph tests**: `test_m6a_*.py`, `test_m6b_*.py` (live pipeline and investigation graphs)
- **Assistant tests**: `test_assistant_agent.py`, `test_m7_*.py` (prompt limits, fallbacks, read-only)
- **Shutdown tests**: `test_controller_shutdown.py`, `test_launcher_shutdown.py` (graceful shutdown, kill switch)
- **Deduplication tests**: `tests/test_deduplication.py` (alert grouping)
- **UI guards**: colours only from theme tokens, no emoji, Qt callback errors fail the test

---

## 🔧 Troubleshooting

### Common Issues

| Problem | Solution |
|---------|----------|
| **"Pipeline not loaded" error** | Run `python scripts/train_models.py` to generate model files |
| **"DLL load failed ... An Application Control policy has blocked this file"** | Windows Smart App Control blocked an unsigned library. The app uses PySide6, whose libraries are signed; reinstall with `pip install -e .`. If another package is blocked, see the Smart App Control notes in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#troubleshooting) |
| **PySide6 import error** | Install the dependencies: `pip install -e .` |
| **Investigations show "enrichment disabled" or missing keys** | Turn on Online enrichment and add the keys in Settings → Providers; use **Test key** to see whether each key works |
| **"No module named soc_copilot"** | Install the package: `pip install -e .` or set `PYTHONPATH=src` |
| **0 records parsed from `.log` file** | The ML pipeline works with the full UI (file upload via dashboard). Use `python launch_ui.py` and upload logs through the GUI |
| **Permission errors** | Ensure write access to `data/` and `logs/` directories |
| **High memory usage** | Close other applications; the system needs ~4GB for model loading and inference |
| **Models not found** | Verify `data/models/` contains `isolation_forest_v1.joblib` and `random_forest_v1.joblib` |

### System Requirements Check

```bash
python check_requirements.py
```

This verifies Python version, required packages, directory structure, model availability, and system permissions.

### Fresh Installation

```bash
# Remove existing data
rm -rf data/models data/logs

# Re-run setup
python setup_project.py

# Retrain models
python scripts/train_models.py

# Verify
python check_requirements.py
```

---

## 🏭 Production Deployment

### System Requirements
- Dedicated machine with **8GB+ RAM**
- SSD storage for optimal I/O performance
- Network access to log sources

### Build Standalone Executable

```bash
# Install build dependency
pip install pyinstaller>=6.0.0

# Build executable
python scripts/build_exe.py
```

The app is built as `dist/SOC Copilot/SOC Copilot.exe`, with the trained models (`data/models/`), `config/` and the system-log exporter scripts bundled inside; train the models before building. Your `.env` and API keys are **not** included: testers add their own in Settings → Providers. The executable keeps its data in `%LOCALAPPDATA%\SOC Copilot`. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#3-standalone-executable-pyinstaller) for what the build checks (model hashes, a self-test of the built exe) and its remaining limitation (unsigned).

### Security Considerations
- Run with **minimal required permissions** (least privilege)
- Deploy in an **air-gapped / isolated network** — no internet access required
- Apply regular security updates to the host OS
- Rotate log files according to your organization's retention policy
- Enable strict model integrity for release builds
- Keep online enrichment disabled unless data-sharing with external providers is approved

### Limitations
- The text-log classifier can be trained from synthetic data for demos; production deployments should validate or retrain with representative SOC logs.
- Alert thresholds need environment-specific tuning to balance false positives and missed detections.
- Raw logs may contain sensitive usernames, IPs, hostnames, and file paths; define retention and access-control policy before production use.

### Monitoring
- Application logs are stored in `logs/`
- Model drift data is tracked in `data/drift/`
- Analyst feedback is stored in `data/feedback/` for future retraining

---

## 🤝 Contributing

### Development Setup

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Code formatting
black src/ tests/

# Linting
ruff check src/ tests/

# Type checking
mypy src/
```

### Code Style
- **Line length**: 100 characters
- **Formatter**: Black
- **Linter**: Ruff
- **Type checker**: mypy (strict mode)
- **Python versions**: 3.10, 3.11, 3.12

---

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

```
Copyright (c) 2026 SOC Copilot Team
```

---

## 📚 Additional Documentation

| Document | Description |
|----------|-------------|
| [Architecture & Roadmap](docs/ARCHITECTURE_AND_ROADMAP.md) | Current architecture, resolved issues, known gaps and milestones (the most up-to-date document) |
| [Architecture](docs/ARCHITECTURE.md) | System architecture, data flow, and module reference |
| [Deployment Guide](docs/DEPLOYMENT.md) | Local, admin, PyInstaller, and network deployment |
| [Developer Manual](docs/DEVELOPER_MANUAL.md) | Developer guide and code reference (January 2026; parts are outdated) |
| [Production Checklist](docs/PRODUCTION_CHECKLIST.md) | Checks before deploying or publishing |
| [User Manual](docs/USER_MANUAL.md) | End-user operation guide |
| [Contributing](CONTRIBUTING.md) | Contribution guidelines |
| [Changelog](CHANGELOG.md) | Version history |

---

## ⚡ Quick Commands

```bash
make setup          # Full automated setup
make train          # Train all ML models
make run            # Launch desktop UI
make run-admin      # Launch with admin (system logs)
make test           # Run all tests
make test-coverage  # Tests with HTML coverage report
make lint           # Code quality checks
make format         # Format code with black
make build          # Build standalone executable
make clean          # Remove build artifacts
```

---

<p align="center">
  <strong>SOC Copilot</strong> — AI-Powered Security Operations, Fully Offline.<br>
  Built with ❤️ by the SOC Copilot Team
</p>
