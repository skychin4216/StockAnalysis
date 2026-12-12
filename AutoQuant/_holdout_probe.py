# -*- coding: utf-8 -*-
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
for name in ["wf_H_1518.json", "wf_M_1923.json", "wf_R1_2324.json", "wf_R2_2526.json"]:
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        print(name, "MISSING")
        continue
    d = json.load(open(p, encoding="utf-8"))
    tr = d.get("trades") or {}
    print("==", name, "window=", d.get("window"), "mode=", d.get("mode"))
    for eng in tr:
        cnt = {k: len(v) for k, v in tr[eng].items()} if isinstance(tr[eng], dict) else "?"
        print("   eng=", eng, cnt)
