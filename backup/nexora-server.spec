# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_submodules

hiddenimports = []
binaries = []
datas = [('data/model_profiles.json', 'data')]

for pkg in (
    'backend',
    'uvicorn',
    'fastapi',
    'starlette',
    'pydantic',
    'pydantic_settings',
    'huggingface_hub',
    'yaml',
):
    hiddenimports += collect_submodules(pkg)

llama_datas, llama_bins, llama_hidden = collect_all('llama_cpp')
datas += llama_datas
binaries += llama_bins
hiddenimports += llama_hidden


a = Analysis(
    ['backend/server_entrypoint.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='nexora-server',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
