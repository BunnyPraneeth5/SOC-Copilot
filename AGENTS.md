# AGENTS.md

## Environment
- Python 3.12 virtualenv at `venv/` (use `venv/Scripts/python.exe` on Windows).
- Install: `pip install -e ".[dev]"` (all runtime deps are declared in `pyproject.toml`; keep `requirements.txt` in sync).
- The UI uses PySide6 (`PySide6-Essentials`), not PyQt6: Windows Smart App Control blocks PyQt6's unsigned `QtWidgets.pyd`, while PySide6's binaries are signed.

## Tests
- Full suite (~3 min): `venv/Scripts/python.exe scripts/run_tests_batched.py` (fresh process per batch, offscreen Qt). A single `QT_QPA_PLATFORM=offscreen venv/Scripts/python.exe -m pytest tests/ -q -o addopts=""` also works but takes 15-50 min, because leftover widgets make every theme switch slower.
- `tests/conftest.py` strips `SOC_COPILOT_*` env vars per test, points `SOC_COPILOT_DATA_DIR` at a temp folder and swaps the credential store for an in-memory one (`memory_keyring`); don't rely on `.env`, real saved keys or the project's data folders in tests.
- `tests/conftest.py` fails a test when an exception escapes a Qt callback (slot, timer, signal). PySide6 only logs such errors and keeps running, so this guard is what catches them.
- Executable: `venv/Scripts/python.exe scripts/build_exe.py` (5-15 min) builds `dist/SOC Copilot/` and then runs the exe's `--self-test`; a failed check fails the build. The build verifies `data/models/model_hashes.json` and never rewrites it.
- Integration tests in `tests/integration/test_pipeline.py` use the local trained models in `data/models/` (gitignored); they need a valid `data/models/model_hashes.json`.

## Conventions
- Alert priority labels everywhere use the ML enum values: `P0-Critical`, `P1-High`, `P2-Medium`, `P3-Low`, `P4-Info`.
- `phase4/controller/app_controller.py` must not import from `soc_copilot.models` (enforced by `test_no_phase_coupling`).
- Training scripts update `data/models/model_hashes.json` via `update_manifest`; the manifest is generated locally, not committed.
- Qt code: `from PySide6...`, `Signal` / `Property` (not `pyqtSignal`). The controller and `mcp/` have no Qt dependency; `ControllerBridge` turns their callbacks into signals.
- Background jobs (`QRunnable` workers): parent the per-job signal carrier to the bridge and release it with `deleteLater()` after its last signal (`ControllerBridge._release`). An unparented carrier can be deleted from the worker thread and crash the app.
- Patching a Qt method on the class (e.g. `QMenu.exec = ...`) has no effect in PySide6; split such code into "build" and "show" and test the build part.
- Files the app writes go under `core.paths.data_root()` (the project folder from source, `%LOCALAPPDATA%\SOC Copilot` for the executable), never next to the program. Bundled read-only files are found with `core.paths.program_root()`; counting parent folders from a module breaks in the executable. Settings that override `.env` live in `core.provider_settings` (non-secret) and `security.api_keys` (Credential Manager); never log or show a full key.
