# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools', '..'],
    binaries=[],
    datas=[],
    hiddenimports=['_qmt_status', '_qmt_sim_audit', '_qmt_sim_to_view', '_qmt_history_sync', '_qmt_sim_positions', '_qmt_data_source', '_qmt_live', '_engulf_bull', '_wbo_short', 'autoquant.gui.qmt_monitor_tab', '_node_ablation_bt', '_kline_store', '_review_tools', '_table_img', '_chip_dist', '_sector_quote', '_board_peg_report', '_publish_candidates', '_push_bundle', '_account_labels', '_t_plan_text'],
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
    name='run_gui',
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
    name='run_gui',
)
