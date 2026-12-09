"""Automated PyInstaller build pipeline for K617 Movie Mode release executables."""

from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from movie_mode.icons import ensure_assets

DIST_DIR = ROOT / "dist"
WORK_DIR = ROOT / "build" / "pyinstaller"
PAYLOAD_DIR = DIST_DIR / "payload"
RELEASE_DIR = ROOT / "release"

COMMON_EXCLUDES = [
    "cv2",
    "PySide6",
    "shiboken6",
    "PyQt5",
    "PyQt6",
    "pandas",
    "matplotlib",
    "scipy",
    "playwright",
    "vosk",
    "lxml",
    "google",
    "fastapi",
    "uvicorn",
    "starlette",
    "torch",
    "IPython",
    "jupyter",
    "pytest",
    "sqlalchemy",
    "cryptography",
    "boto3",
    "botocore",
]


def _run_pyinstaller(args: list[str]) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", *args]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def build_all() -> None:
    ico_path = ensure_assets()
    PAYLOAD_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    exclude_flags: list[str] = []
    for mod in COMMON_EXCLUDES:
        exclude_flags.extend(["--exclude-module", mod])

    # 1. Build standalone K617MovieMode.exe
    _run_pyinstaller([
        "--onefile",
        "--windowed",
        "--name", "K617MovieMode",
        "--icon", str(ico_path),
        "--distpath", str(DIST_DIR),
        "--workpath", str(WORK_DIR / "app"),
        "--specpath", str(ROOT / "packaging" / "specs"),
        "--add-data", f"{ROOT / 'movie_mode' / 'assets'};movie_mode/assets",
        *exclude_flags,
        str(ROOT / "run_movie_mode.py"),
    ])

    # 2. Build standalone Uninstall_K617MovieMode.exe (minimal tkinter-only executable)
    _run_pyinstaller([
        "--onefile",
        "--windowed",
        "--name", "Uninstall_K617MovieMode",
        "--icon", str(ico_path),
        "--distpath", str(DIST_DIR),
        "--workpath", str(WORK_DIR / "uninstaller"),
        "--specpath", str(ROOT / "packaging" / "specs"),
        "--paths", str(ROOT / "packaging"),
        "--exclude-module", "numpy",
        "--exclude-module", "PIL",
        "--exclude-module", "pystray",
        *exclude_flags,
        str(ROOT / "packaging" / "uninstaller_app.py"),
    ])

    # 3. Stage payload for the one-click Smart Installer
    shutil.copy2(DIST_DIR / "K617MovieMode.exe", PAYLOAD_DIR / "K617MovieMode.exe")
    shutil.copy2(DIST_DIR / "Uninstall_K617MovieMode.exe", PAYLOAD_DIR / "Uninstall_K617MovieMode.exe")
    shutil.copy2(ROOT / "packaging" / "QUICK_START_GUIDE.txt", PAYLOAD_DIR / "QUICK_START_GUIDE.txt")
    shutil.copy2(ROOT / "packaging" / "KNOWN_LIMITATIONS.txt", PAYLOAD_DIR / "KNOWN_LIMITATIONS.txt")

    # 4. Build one-click Smart Installer K617MovieMode_Setup.exe
    _run_pyinstaller([
        "--onefile",
        "--windowed",
        "--name", "K617MovieMode_Setup",
        "--icon", str(ico_path),
        "--distpath", str(DIST_DIR),
        "--workpath", str(WORK_DIR / "installer"),
        "--specpath", str(ROOT / "packaging" / "specs"),
        "--paths", str(ROOT / "packaging"),
        "--add-data", f"{PAYLOAD_DIR};payload",
        "--add-data", f"{ico_path};movie_mode/assets",
        "--exclude-module", "pystray",
        *exclude_flags,
        str(ROOT / "packaging" / "installer_app.py"),
    ])

    # 5. Populate clean release/ folder separate from development scripts
    portable_dir = RELEASE_DIR / "portable"
    portable_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DIST_DIR / "K617MovieMode_Setup.exe", RELEASE_DIR / "K617MovieMode_Setup.exe")
    shutil.copy2(DIST_DIR / "K617MovieMode.exe", portable_dir / "K617MovieMode.exe")
    shutil.copy2(DIST_DIR / "Uninstall_K617MovieMode.exe", portable_dir / "Uninstall_K617MovieMode.exe")
    for doc_name in ("QUICK_START_GUIDE.txt", "INSTRUCTIONS_INSTALL_UNINSTALL.txt", "KNOWN_LIMITATIONS.txt"):
        shutil.copy2(ROOT / "packaging" / doc_name, RELEASE_DIR / doc_name)

    print("Build finished successfully:")
    for out_path in (
        RELEASE_DIR / "K617MovieMode_Setup.exe",
        portable_dir / "K617MovieMode.exe",
        portable_dir / "Uninstall_K617MovieMode.exe",
    ):
        print(f"  {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)")


if __name__ == "__main__":
    build_all()