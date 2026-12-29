# -*- mode: python ; coding: utf-8 -*-
"""
SOC Copilot PyInstaller Specification
=====================================

This spec file configures PyInstaller to create a standalone Windows executable
for SOC Copilot. The application is bundled as a folder (not single-file) for
faster startup and easier debugging.

Usage:
    pyinstaller soc_copilot.spec

Output:
    dist/SOC Copilot/SOC Copilot.exe
"""

import os
from pathlib import Path

project_root = Path(SPECPATH)
src_path = project_root / 'src'
config_path = project_root / 'config'
models_path = project_root / 'data' / 'models'
assets_path = project_root / 'assets'
exporters_path = project_root / 'scripts' / 'exporters'

a = Analysis(
    ['launch_ui.py'],
    pathex=[str(project_root), str(src_path)],
    binaries=[],
    datas=[
        (str(config_path), 'config'),
        (str(models_path), 'data/models'),
        (str(assets_path), 'assets'),
        # PowerShell exporters for live Windows-log analysis (launch_ui.py
        # starts them from <bundle>/scripts/exporters when system logs are on)
        (str(exporters_path / 'export_windows_security.ps1'), 'scripts/exporters'),
        (str(exporters_path / 'export_windows_system.ps1'), 'scripts/exporters'),
    ],
    hiddenimports=[
        # PySide6
        'PySide6',
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtWidgets',
        'PySide6.QtSvg',
        'shiboken6',

        # ML stack
        'sklearn',
        'sklearn.ensemble',
        'sklearn.tree',
        'sklearn.neighbors',
        'sklearn.preprocessing',
        'sklearn.utils',
        'numpy',
        'pandas',
        'joblib',

        # Config & logging
        'yaml',
        'pydantic',
        'pydantic_settings',
        'structlog',
        'dotenv',

        # MCP enrichment agents
        'httpx',
        'ipwhois',
        'diskcache',

        # API keys in Windows Credential Manager (keyring picks its backend
        # through entry points, which PyInstaller cannot follow)
        'keyring',
        'keyring.backends.Windows',
        'win32ctypes.core.ctypes',

        # Windows Event Logs
        'Evtx',

        # SOC Copilot
        'soc_copilot',
        'soc_copilot.pipeline',
        'soc_copilot.phase2',
        'soc_copilot.phase3',
        'soc_copilot.phase4',
        'soc_copilot.phase4.ui',
        'soc_copilot.phase4.controller',
        'soc_copilot.phase4.ingestion',
        'soc_copilot.mcp',
        'models.text_log_classifier.text_log_classifier',

        # Security
        'soc_copilot.security',
        'soc_copilot.security.input_validator',
        'soc_copilot.security.model_integrity',
        'soc_copilot.security.permissions',
    ],
    excludes=[
        'pytest',
        'black',
        'ruff',
        'mypy',
        'tkinter',
        'matplotlib',
        'IPython',
        'jupyter',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SOC Copilot',
    console=False,
    icon=str(assets_path / 'icon.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name='SOC Copilot',
)
