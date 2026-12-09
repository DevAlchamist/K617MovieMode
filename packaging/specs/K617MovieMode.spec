# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['C:/Users/Asus/.gemini/antigravity/scratch/k617-movie-mode/run_movie_mode.py'],
    pathex=[],
    binaries=[],
    datas=[('C:/Users/Asus/.gemini/antigravity/scratch/k617-movie-mode/movie_mode/assets', 'movie_mode/assets')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['cv2', 'PySide6', 'shiboken6', 'PyQt5', 'PyQt6', 'pandas', 'matplotlib', 'scipy', 'playwright', 'vosk', 'lxml', 'google', 'fastapi', 'uvicorn', 'starlette', 'torch', 'IPython', 'jupyter', 'pytest', 'sqlalchemy', 'cryptography', 'boto3', 'botocore'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='K617MovieMode',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['C:/Users/Asus/.gemini/antigravity/scratch/k617-movie-mode/movie_mode/assets/app.ico'],
)
