#!/usr/bin/env python3
"""
SOC Copilot Build Script
========================

Builds the SOC Copilot desktop application using PyInstaller.

Usage:
    python scripts/build_exe.py           # Full build
    python scripts/build_exe.py --clean   # Clean build (removes previous)
    python scripts/build_exe.py --dry-run # Validate only, no build
    python scripts/build_exe.py --skip-self-test  # Do not start the built exe

Output:
    dist/SOC Copilot/SOC Copilot.exe

Requirements:
    pip install pyinstaller>=6.0.0
"""

import os
import sys
import shutil
import subprocess
import argparse
from pathlib import Path


def get_project_root() -> Path:
    """Get project root directory"""
    return Path(__file__).parent.parent


def check_requirements(project_root: Path) -> bool:
    """Verify build requirements are met"""
    print("Checking build requirements...")
    
    errors = []
    
    # Check PyInstaller
    try:
        import PyInstaller
        print(f"  [OK] PyInstaller {PyInstaller.__version__}")
    except ImportError:
        errors.append("PyInstaller not installed. Run: pip install pyinstaller>=6.0.0")
    
    # Check spec file
    spec_file = project_root / "soc_copilot.spec"
    if spec_file.exists():
        print(f"  [OK] Spec file found: {spec_file.name}")
    else:
        errors.append(f"Spec file not found: {spec_file}")
    
    # Check source
    src_dir = project_root / "src" / "soc_copilot"
    if src_dir.exists():
        print(f"  [OK] Source directory found")
    else:
        errors.append(f"Source not found: {src_dir}")
    
    # Check models
    models_dir = project_root / "data" / "models"
    required_models = [
        "isolation_forest_v1.joblib",
        "random_forest_v1.joblib",
        "feature_order.json",
        "label_map.json"
    ]
    
    if models_dir.exists():
        missing = [m for m in required_models if not (models_dir / m).exists()]
        if missing:
            errors.append(f"Missing models: {', '.join(missing)}")
        else:
            print(f"  [OK] All required models found")
    else:
        errors.append(f"Models directory not found: {models_dir}")
    
    # Model hash manifest (written by the training scripts)
    if (models_dir / "model_hashes.json").exists():
        print("  [OK] Model hash manifest found")
    else:
        errors.append("Missing data/models/model_hashes.json (written by scripts/train_models.py)")

    # System-log exporter scripts (bundled for live Windows-log analysis)
    exporters_dir = project_root / "scripts" / "exporters"
    for script in ("export_windows_security.ps1", "export_windows_system.ps1"):
        if not (exporters_dir / script).exists():
            errors.append(f"Missing exporter script: scripts/exporters/{script}")
    if not any("exporter" in e for e in errors):
        print("  [OK] System-log exporter scripts found")

    # Check config
    config_dir = project_root / "config"
    if config_dir.exists():
        print(f"  [OK] Config directory found")
    else:
        errors.append(f"Config not found: {config_dir}")
    
    # Check assets (generate if missing)
    assets_dir = project_root / "assets"
    icon_file = assets_dir / "icon.ico"
    if not icon_file.exists():
        print("  Icon not found, attempting to generate...")
        try:
            from generate_assets import generate_ico_file
            success = generate_ico_file(icon_file)
            if success:
                print(f"  [OK] Generated icon.ico")
            else:
                print(f"  Warning: Could not generate icon (will use default)")
        except Exception as e:
            print(f"  Warning: Could not generate icon: {e}")
    else:
        print(f"  [OK] Icon found")
    
    if errors:
        print("\nBuild requirements not met:")
        for error in errors:
            print(f"  - {error}")
        return False
    
    print("\n[OK] All requirements satisfied")
    return True


def clean_build(project_root: Path):
    """Remove previous build artifacts"""
    print("Cleaning previous build...")
    
    dirs_to_remove = [
        project_root / "build",
        project_root / "dist",
    ]
    
    for dir_path in dirs_to_remove:
        if dir_path.exists():
            print(f"  Removing {dir_path}")
            shutil.rmtree(dir_path)
    
    print("  [OK] Clean complete")


def run_pyinstaller(project_root: Path) -> bool:
    """Run PyInstaller with spec file"""
    print("\nBuilding executable...")
    
    spec_file = project_root / "soc_copilot.spec"
    
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        str(spec_file)
    ]
    
    print(f"  Command: {' '.join(cmd)}")
    print("-" * 60)
    
    result = subprocess.run(
        cmd,
        cwd=str(project_root),
        capture_output=False
    )
    
    print("-" * 60)
    
    if result.returncode != 0:
        print(f"\n[FAIL] Build failed with exit code {result.returncode}")
        return False
    
    return True


def verify_build(project_root: Path) -> bool:
    """Verify the build output"""
    print("\nVerifying build output...")
    
    dist_dir = project_root / "dist" / "SOC Copilot"
    exe_path = dist_dir / "SOC Copilot.exe"
    
    if not dist_dir.exists():
        print(f"  [FAIL] Distribution directory not found: {dist_dir}")
        return False
    
    if not exe_path.exists():
        print(f"  [FAIL] Executable not found: {exe_path}")
        return False
    
    # Check file size
    exe_size = exe_path.stat().st_size / (1024 * 1024)  # MB
    print(f"  [OK] Executable: {exe_path.name} ({exe_size:.1f} MB)")
    
    # Check bundled files (PyInstaller 6.x puts them in _internal)
    internal_dir = dist_dir / "_internal"
    config_bundled = (internal_dir / "config").exists()
    models_bundled = (internal_dir / "data" / "models").exists()
    
    exporters_bundled = (internal_dir / "scripts" / "exporters" / "export_windows_security.ps1").exists()
    ok = True
    for label, present in (("Config", config_bundled), ("Models", models_bundled),
                           ("Exporter scripts", exporters_bundled)):
        print(f"  [{'OK' if present else 'FAIL'}] {label} bundled: {present}")
        ok = ok and present
    if not ok:
        return False
    
    # Calculate total distribution size
    total_size = sum(f.stat().st_size for f in dist_dir.rglob("*") if f.is_file())
    total_size_mb = total_size / (1024 * 1024)
    print(f"  [OK] Total distribution size: {total_size_mb:.1f} MB")
    
    return True


def create_version_file(project_root: Path):
    """Create a version info file in the dist"""
    print("\nCreating version file...")
    
    version_content = """SOC Copilot Desktop Application
Version: 1.0.0-beta.1
Build Date: {date}
Platform: Windows x64

Features:
- Hybrid ML Detection (Isolation Forest + Random Forest)
- Real-time Log Ingestion
- Offline Operation
- Governance Controls
- Model Integrity Verification
- Input Path Validation
- Windows ACL Permissions

© 2026 SOC Copilot Team
MIT License
"""
    
    from datetime import datetime
    content = version_content.format(date=datetime.now().strftime("%Y-%m-%d"))
    
    dist_dir = project_root / "dist" / "SOC Copilot"
    version_file = dist_dir / "VERSION.txt"
    
    if dist_dir.exists():
        version_file.write_text(content)
        print(f"  [OK] Created {version_file.name}")


def verify_model_hashes(project_root: Path) -> bool:
    """Check the models against data/models/model_hashes.json before bundling.

    The manifest is written by the training scripts (``update_manifest``).
    The build used to regenerate it from whatever files were present, which
    re-approved modified models and dropped entries it did not know about
    (anomaly_calibration.json), so the built app refused to load them.
    """
    print("\nVerifying model integrity hashes...")
    sys.path.insert(0, str(project_root / "src"))
    from soc_copilot.security.model_integrity import verify_models

    result = verify_models(project_root / "data" / "models", strict=True)
    if not result.is_valid:
        print(f"  [FAIL] {result.error or 'hash mismatch'}")
        for name in result.failed_files:
            print(f"    changed since training: {name}")
        for name in result.missing_files:
            print(f"    missing: {name}")
        print("  Retrain (scripts/train_models.py) or re-run the script that wrote the file.")
        return False
    print(f"  [OK] {len(result.verified_files)} model files match the manifest")
    return True


def run_self_test(project_root: Path) -> bool:
    """Start the built exe with --self-test (no window) and show its report.

    The exe checks its bundled files, model hashes, the credential store,
    the pipeline with the real models and the main window offscreen. It
    uses a temporary data folder, so the user's own data is not touched.
    """
    import json
    import tempfile

    print("\nRunning the executable's self-test...")
    exe_path = project_root / "dist" / "SOC Copilot" / "SOC Copilot.exe"
    with tempfile.TemporaryDirectory(prefix="soc_copilot_build_") as tmp:
        report_path = Path(tmp) / "self_test.json"
        env = {k: v for k, v in os.environ.items() if not k.startswith("SOC_COPILOT_")}
        env["SOC_COPILOT_DATA_DIR"] = str(Path(tmp) / "data")
        env["QT_QPA_PLATFORM"] = "offscreen"
        try:
            proc = subprocess.run([str(exe_path), "--self-test", str(report_path)],
                                  env=env, timeout=300)
        except subprocess.TimeoutExpired:
            print("  [FAIL] Self-test did not finish within 5 minutes")
            return False
        if not report_path.exists():
            print(f"  [FAIL] No self-test report (exit code {proc.returncode})")
            log = report_path.with_suffix(".log")
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace")[-3000:])
            return False
        report = json.loads(report_path.read_text(encoding="utf-8"))
    for name, check in report["checks"].items():
        mark = "[OK]  " if check["ok"] else "[FAIL]"
        detail = f" - {check['detail']}" if check["detail"] else ""
        print(f"  {mark} {name}{detail}")
        if not check["ok"] and check.get("trace"):
            print("        " + check["trace"].replace("\n", "\n        "))
    return bool(report["ok"])


def main():
    parser = argparse.ArgumentParser(description="Build SOC Copilot executable")
    parser.add_argument("--clean", action="store_true", help="Clean build (remove previous)")
    parser.add_argument("--dry-run", action="store_true", help="Validate only, no build")
    parser.add_argument("--skip-self-test", action="store_true",
                        help="Do not run the built exe's self-test")
    args = parser.parse_args()
    
    project_root = get_project_root()
    print(f"SOC Copilot Build Script")
    print(f"Project root: {project_root}")
    print("=" * 60)
    
    # Check requirements
    if not check_requirements(project_root):
        sys.exit(1)
    
    if args.dry_run:
        print("\n[OK] Dry run complete - all requirements satisfied")
        sys.exit(0)
    
    # Clean if requested
    if args.clean:
        clean_build(project_root)
    
    # The models must match the manifest written at training time
    if not verify_model_hashes(project_root):
        sys.exit(1)
    
    # Build
    if not run_pyinstaller(project_root):
        sys.exit(1)
    
    # Verify
    if not verify_build(project_root):
        sys.exit(1)
    
    # Create version file
    create_version_file(project_root)

    # Start the exe once without a window to prove it runs
    if args.skip_self_test:
        print("\n[SKIP] Self-test (--skip-self-test)")
    elif not run_self_test(project_root):
        print("\n[FAIL] The executable built but failed its self-test")
        sys.exit(1)
    
    print("\n" + "=" * 60)
    print("[OK] BUILD SUCCESSFUL")
    print("=" * 60)
    print(f"\nExecutable: {project_root / 'dist' / 'SOC Copilot' / 'SOC Copilot.exe'}")
    print("\nTo test: Run the executable directly")
    print("To package: Run scripts/build_installer.py (if available)")


if __name__ == "__main__":
    main()
