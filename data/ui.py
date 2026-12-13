import re, sys
t = open(sys.argv[1], encoding="utf-8").read()
print("len", len(t))
for m in re.finditer(r'text="([^"]*)"[^>]*bounds="([^"]*)"', t):
    s = m.group(1).strip()
    if s: print(s[:34].replace("\n","|"), m.group(2))
print("---- scroll ----")
for m in re.finditer(r'class="([^"]*ScrollView)"[^>]*scrollable="([^"]*)"[^>]*bounds="([^"]*)"', t):
    print(m.group(1), m.group(2), m.group(3))
