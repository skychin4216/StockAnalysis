# AutoQuant scripts

根目录只保留构建入口（build.py/build.bat）与运行主链（run_gui.py、ui/、data/、dist/）。

- `maintenance/`：一次性/低频数据抓取、生成、修复脚本（fetch_*、generate_*、fix_div_index）。
- `archive/root_tests_20261211/`：原 AutoQuant 根目录的临时测试脚本，未纳入 pytest（pytest.ini 只收集 tests/）。

新的低频脚本请放本目录对应子文件夹，不要继续堆在 AutoQuant 根目录。
