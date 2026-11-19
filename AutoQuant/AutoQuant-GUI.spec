# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools', '..'],
    binaries=[],
    datas=[('data', 'data'), ('qmt_inner', 'qmt_inner'), ('..\\app\\src\\main\\assets\\usecases', 'app\\src\\main\\assets\\usecases'), ('..\\app\\src\\main\\assets\\data', 'app\\src\\main\\assets\\data'), ('..\\data\\kline_store.json', 'data'), ('cloud_config.json', '.'), ('ai_keys.properties', '.')],
    hiddenimports=['_qmt_inner_config', '_user_vault', '_candidate_resonance_filter', '_resonance_config', '_resonance_pool', '_resonance_quality', '_resonance_executor', '_resonance_order', '_resonance_range', '_resonance_trade', '_trend_gate', '_live_trade_switch', '_resonance_short_bt', '_resonance_ambush', 'autoquant.gui.resonance_ambush_tab', 'autoquant.gui.resonance_trade_tab'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PySide6', 'fitz', 'pymupdf', 'pymupdf_layout', 'pymupdf4llm', 'onnxruntime'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AutoQuant-GUI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='AutoQuant-GUI',
)
