# PyInstaller spec for SurvivalAI backend
# Run from the survivalai-pc directory:
#   conda activate rag
#   pyinstaller backend/service.spec

import sys
from pathlib import Path

block_cipher = None

a = Analysis(
    ['backend/service.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[
        'flask',
        'flask_cors',
        'faiss',
        'torch',
        'sentence_transformers',
        'sentence_transformers.cross_encoder',
        'transformers',
        'numpy',
        'pdfplumber',
        'docx',
        'sklearn',
        'sklearn.metrics.pairwise',
        'huggingface_hub',
        'tqdm',
        'filelock',
        'packaging',
        'PIL',
        'PIL.Image',
        'pytesseract',
        'pdf2image',
        'fitz',
        'faster_whisper',
        'ctranslate2',
        'requests',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'notebook', 'ipython', 'scipy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='service',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,  # Keep console for debug; set False for silent production
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
)
