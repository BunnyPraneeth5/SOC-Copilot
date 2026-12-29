# Deployment Guide

This guide covers deploying SOC Copilot in different environments.

## Deployment Options

| Method | Use Case | Complexity |
|--------|----------|------------|
| **Local (Development)** | Testing, development, demos | Simple |
| **Local (Admin)** | Full system log analysis | Medium |
| **Standalone Executable** | Sharing with testers, no Python needed (Windows) | Medium |
| **Network Deployment** | Multiple analysts, shared models | Advanced |

---

## 1. Local Development Deployment

### Quick Start

```bash
# Clone and setup
git clone https://github.com/BunnyPraneeth5/SOC-Copilot.git
cd SOC-Copilot
python -m venv venv
source venv/bin/activate        # Linux/macOS
.\venv\Scripts\activate         # Windows

# Install
pip install -r requirements.txt
pip install -e .

# Train models
python scripts/train_models.py
python scripts/train_text_log_model.py

# Launch
python launch_ui.py
```

### Verify Installation

```bash
python check_requirements.py
```

This checks: Python version, package versions, directory structure, model files, and permissions.

---

## 2. Administrator Deployment (System Logs)

To analyze live Windows Event Logs, SOC Copilot must run with administrator privileges.

### Windows

```powershell
# Option 1: Auto-elevation (recommended)
python launch_ui.py
# Switch on Settings -> System log ingestion (off by default), then press
# "Run as Admin"; later starts request UAC elevation by themselves

# Option 2: Elevated terminal
# Right-click PowerShell → "Run as Administrator"
cd C:\path\to\SOC-Copilot
.\venv\Scripts\Activate.ps1
python launch_ui.py

# Option 3: Using Make
make run-admin
```

**What happens when running as admin:**
1. Two PowerShell exporter processes start in the background
2. Windows Security and System event logs are exported every 5 seconds to `logs/system/`
3. The ingestion controller tails those files and feeds events into the ML pipeline
4. Events appear on the dashboard in real-time
5. On close, live analysis stops first (the batch in progress finishes), then the exporter processes

### Linux

```bash
sudo python launch_ui.py
```

This grants read access to `/var/log/syslog`, `/var/log/auth.log`, etc.

---

## 3. Standalone Executable (PyInstaller)

Build a self-contained `.exe` that doesn't require Python.

### Build

```bash
# Train the models first: the build bundles data/models/
python scripts/train_models.py
python scripts/train_text_log_model.py

# Install PyInstaller (included in the dev extras) and build
pip install -e ".[dev]"
python scripts/build_exe.py

# Output: dist/SOC Copilot/SOC Copilot.exe (folder build)
# Optional installer (needs Inno Setup): python scripts/build_installer.py
```

The build bundles Python, PySide6, the ML libraries, `config/`, `assets/`, the system-log exporter scripts (`scripts/exporters/`) and the trained models from `data/models/`. It never includes `.env` or your API keys.

What `build_exe.py` checks:

- **Before building:** the models must match `data/models/model_hashes.json`, which the training scripts write. The build never rewrites that file: a model changed since training stops the build ("changed since training") instead of being approved silently.
- **After building:** it starts the new exe once with `--self-test` (no window, a temporary data folder) and prints the result of each check: bundled exporter scripts and config, model hashes, the Windows Credential Manager backend, loading the pipeline with the real models, and building the main window. A failed check fails the build. `--skip-self-test` turns this off. You can run the check by hand: `"dist\SOC Copilot\SOC Copilot.exe" --self-test report.json`.

### Deploy

1. Copy the whole `dist/SOC Copilot/` folder (or run the installer) on the target machine
2. Run `SOC Copilot.exe`

### Current limitations of the executable

- **Unsigned:** Windows SmartScreen shows "Windows protected your PC" (More info → Run anyway). On PCs with **Smart App Control** on, an unsigned exe can be blocked with no override; only code signing fixes that.
- **Live Windows-log collection** needs administrator rights. System logs are off by default, so a first start shows no prompt. After switching on Settings → System log ingestion, press **Run as Admin** in the banner; later starts ask by themselves (UAC prompt). Declining continues without system logs.
- **Startup problems:** the exe has no console window; its startup messages are written to `%LOCALAPPDATA%\SOC Copilot\logs\launcher.log`.

**Keys and data in the executable.** Testers add their own API keys in Settings → Providers (stored in Windows Credential Manager) or in `%LOCALAPPDATA%\SOC Copilot\.env`. The executable writes its alerts, logs, feedback, drift and governance data, the investigation cache and its settings to `%LOCALAPPDATA%\SOC Copilot`, so it also works when installed under `C:\Program Files`.
- **Licences:** PySide6 is LGPL-licensed; keep the bundled Qt libraries as separate files (the folder build does) and include its licence notice when distributing.

### Requirements for Target Machine

- Windows 10/11 (the executable is built for Windows)
- 4GB+ RAM
- No Python installation needed
- No internet connection needed (except for optional investigations)

---

## 4. Directory Structure on Deployment

```
SOC-Copilot/                 # Source checkout (the exe bundles the same files under _internal/)
├── launch_ui.py             # Or: SOC Copilot.exe
├── config/
│   ├── thresholds.yaml      # Alert thresholds
│   ├── features.yaml        # Feature definitions
│   ├── model_config.yaml    # Model parameters
│   └── ingestion/
│       └── system_logs.yaml # System log settings
├── data/
│   ├── models/              # Trained model files
│   │   ├── isolation_forest_v1.joblib
│   │   ├── random_forest_v1.joblib
│   │   ├── text_log_rf_v1.joblib
│   │   ├── anomaly_calibration.json
│   │   ├── feature_order.json
│   │   ├── label_map.json
│   │   └── model_hashes.json # Integrity manifest (generated by the training scripts)
│   ├── alerts/results.db    # Stored results and triage status (auto-created)
│   ├── feedback/            # Analyst feedback (auto-created)
│   └── drift/               # Drift monitoring (auto-created)
├── logs/                    # Application logs (auto-created)
│   └── system/              # System log exports (auto-created)
└── scripts/
    └── exporters/           # PowerShell exporters (for admin mode)
```

---

## 5. Configuration

### Environment Variables

Copy `.env.example` to `.env` and customize:

```bash
cp .env.example .env
```

Key variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `SOC_COPILOT_ENABLE_ONLINE_ENRICHMENT` | `false` | Allow external lookups (Recon, Reputation, Shodan, report LLM) |
| `SOC_COPILOT_STRICT_MODEL_INTEGRITY` | `false` (the template sets `true`) | Refuse to load models missing from the hash manifest |
| `ABUSEIPDB_API_KEY`, `VIRUSTOTAL_API_KEY`, `SHODAN_API_KEY` | — | Threat-intelligence enrichment keys |
| `REPORT_LLM_PROVIDER` | `nvidia_nim` | Report LLM provider (`nvidia_nim` or `openrouter`) |
| `NVIDIA_API_KEY` | — | Key from build.nvidia.com (`nvapi-…`) |
| `NVIDIA_NIM_MODEL` | `nvidia/nemotron-3-super-120b-a12b` | Primary report model |
| `NVIDIA_NIM_FALLBACK_MODEL` | `deepseek-ai/deepseek-v4.1-flash` | Tried when the primary fails or times out; empty disables it |
| `REPORT_LLM_FALLBACK_PROVIDER` | unset | Optional last-resort provider (sends alert data there too) |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | — | OpenRouter key and model, when `REPORT_LLM_PROVIDER=openrouter` or as the fallback provider |
| `SOC_COPILOT_THEME` | `dark` | Initial UI theme (`dark` or `light`) |
| `SOC_COPILOT_DATA_DIR` | unset | Folder for everything the app writes (default: the project folder from source, `%LOCALAPPDATA%\SOC Copilot` for the executable) |

Keys, the online-enrichment switch, the AI provider and its models can also be set in **Settings → Providers**; those values are saved in Windows Credential Manager (keys) and `%LOCALAPPDATA%\SOC Copilot\provider_settings.json`, and override `.env`. The app reads `.env` from the program/working folder first, then from `%LOCALAPPDATA%\SOC Copilot\.env`.

System log ingestion is configured in `config/ingestion/system_logs.yaml` (`enabled`, off by default; `export_interval`), not in `.env`.

### YAML Configuration

See `config/thresholds.yaml` for:
- Anomaly score thresholds
- Ensemble weight distribution
- Alert priority thresholds
- Deduplication settings
- Conservative mode settings

---

## 6. Integration with Other Systems

### Log File Integration

SOC Copilot can monitor any directory for new log files:

1. Configure your SIEM/log shipper to write logs to a directory
2. Point SOC Copilot's file watcher at that directory
3. Events are ingested, processed, and displayed in real-time

### Supported Input Formats

| Format | Extension | Example Source |
|--------|-----------|---------------|
| CSV/TSV | `.csv` | Network flow exports, firewall logs |
| JSON/JSONL | `.json`, `.jsonl` | Structured log pipelines |
| Syslog | `.log`, `.syslog` | rsyslog, syslog-ng |
| Windows EVTX | `.evtx` | Windows Event Viewer exports |
| Custom text | `.log` | Application logs, custom formats |

### API Integration (Programmatic)

Use the Python API directly:

```python
from soc_copilot.pipeline import create_soc_copilot

# Load the pipeline
pipeline = create_soc_copilot("data/models")

# Analyze a log file
results, alerts, stats = pipeline.analyze_file("path/to/logfile.csv")

# Process results
for alert in alerts:
    print(f"{alert['priority']}: {alert['classification']} ({alert['confidence']:.0%})")
```

---

## 7. Monitoring & Maintenance

### Application Logs

- Stored in `logs/` directory
- Structured JSON format via `structlog`
- Includes: model loading, batch processing, alert generation, errors

### Model Retraining

Models should be retrained when:
- Detection accuracy degrades
- New attack types emerge
- Network topology changes significantly

```bash
# Retrain all models
make train

# Retrain specific models
make train-network   # Network-flow model only
make train-textlog   # Text log classifier only
```

### Health Checks

```bash
# Verify all system requirements
python check_requirements.py

# Check model files exist
ls data/models/

# Run test suite
make test
```

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "Pipeline not loaded" | Run `python scripts/train_models.py` |
| "System log access limited" | Run as administrator |
| UI becomes unresponsive | Heavy processing runs on background threads — wait for the batch |
| "DLL load failed ... An Application Control policy has blocked this file" | Windows Smart App Control refused an unsigned library. The UI uses PySide6, whose libraries are signed; reinstall with `pip install -e .`. Smart App Control has no per-app exception: for another blocked package, try a different version or turn Smart App Control off (Windows Security → App & browser control) |
| Models not found | Check `data/models/` has `.joblib` files |
| Permission denied | Ensure write access to `data/` and `logs/` |
| PowerShell exporter fails | Run `Set-ExecutionPolicy RemoteSigned` in admin PowerShell |
