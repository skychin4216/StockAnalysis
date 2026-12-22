# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools', '..\\smalltools\\qmt', '..'],
    binaries=[],
    datas=[],
    hiddenimports=['qmt_status', 'qmt_sim_audit', 'qmt_sim_to_view', 'qmt_history_sync', 'qmt_sim_positions', 'qmt_data_source', 'qmt_live', 'engulf_bull', 'wbo_short', 'ui.gui.qmt_monitor_tab', 'node_ablation_bt', 'kline_store', 'review_tools', 'table_img', 'chip_dist', 'sector_quote', 'board_peg_report', 'publish_candidates', 'push_bundle', 'account_labels', 't_plan_text'],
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
