# 600206 ARMA 参数谱估计 — 标准 Marple-Burg（修正版）
import json, math, cmath, numpy as np

closes = json.loads(open('data/_600206_daily.json').read())
n = len(closes)
print(f"=== 600206 士兰微 日线 ARMA 参数谱（Marple-Burg 修正版）===")
print(f"样本 {n} 根，最新收盘 {closes[-1]:.2f}\n")

# ── 对数价格 + 线性去趋势 + 标准化 ──
y = [math.log(max(c, 1e-9)) for c in closes]
xm = (n-1)/2.0; ym = sum(y)/n
sxy = sum((i-xm)*(y[i]-ym) for i in range(n)); sxx = sum((i-xm)**2 for i in range(n))
b = sxy/sxx if sxx > 0 else 0.0; a0 = ym - b*xm
det = [y[i]-(a0+b*i) for i in range(n)]
mu = sum(det)/n; sd = math.sqrt(sum((v-mu)**2 for v in det)/n) or 1e-9
x = [(v-mu)/sd for v in det]

def burg(x, p):
    """标准 Burg：返回预测系数 c（模型 x[t]=Σ c_i x[t-i]+ε）与 σ²。极点必在圆内/上。"""
    nn = len(x)
    f = list(x); b_ = list(x)
    s2 = sum(v*v for v in x)/nn
    a = [1.0]
    for m in range(1, p+1):
        num = den = 0.0
        for t in range(m, nn):
            num += f[t]*b_[t-1]; den += f[t]*f[t] + b_[t-1]*b_[t-1]
        k = -2.0*num/den if den > 1e-12 else 0.0
        k = max(-0.999, min(0.999, k))
        a_old = a[:]; a = a + [k]
        for i in range(1, m):
            a[i] = a_old[i] + k*a_old[m-i]
        s2 *= (1 - k*k)
        nf = f[:]; nb = b_[:]
        for t in range(m, nn):
            nf[t] = f[t] + k*b_[t-1]
            nb[t] = b_[t-1] + k*f[t]
        f, b_ = nf, nb
    c = [-a[i] for i in range(1, p+1)]
    return c, max(s2, 1e-12)

def find_roots(coeff_desc):
    """coeff_desc = [最高次, ..., 常数]，友矩阵特征值求根"""
    deg = len(coeff_desc)-1
    if deg == 1: return [complex(-coeff_desc[1]/coeff_desc[0], 0)]
    M = np.zeros((deg, deg), dtype=complex)
    for i in range(deg-1): M[i, i+1] = 1
    for j in range(deg): M[deg-1, j] = -coeff_desc[deg-j]/coeff_desc[0]
    return list(np.linalg.eigvals(M))

def psd(ar_c, ma_b, s2, npts=256):
    ws = [math.pi*k/(npts-1) for k in range(npts)]
    out = []
    for w in ws:
        re, im = 1.0, 0.0
        for i, ai in enumerate(ar_c, 1):
            re -= ai*math.cos(i*w); im += ai*math.sin(i*w)
        den = re*re + im*im
        re2, im2 = 1.0, 0.0
        for j, bj in enumerate(ma_b, 1):
            re2 += bj*math.cos(j*w); im2 -= bj*math.sin(j*w)
        num = re2*re2 + im2*im2
        out.append(s2*num/den if den > 1e-12 else 0.0)
    return ws, out

# ── AIC 自动选 p ──
best_p, best_aic = 1, float('inf')
print("阶数   AIC")
for p in range(1, min(14, n//4)+1):
    _, s2 = burg(x, p)
    aic = n*math.log(max(s2, 1e-12)) + 2*(p+1)
    mark = ""
    if aic < best_aic: best_aic, best_p, mark = aic, p, " ←"
    print(f"AR({p:2d})  {aic:.1f}{mark}")
p = best_p
print(f"\nAIC 选阶: p = {p}")

def show_model(tag, ar_c, ma_b, s2):
    print(f"\n{'='*62}\n{tag}")
    print(f"  AR系数=[{', '.join(f'{v:+.4f}' for v in ar_c)}]" +
          (f"\n  MA系数=[{', '.join(f'{v:+.4f}' for v in ma_b)}]" if ma_b else "") + f"  σ²={s2:.4f}")
    pp = len(ar_c)
    # 极点 = H(z) 分母 z^p - c1 z^{p-1} - ... - cp = 0 的根（z^{-1} 约定，平稳 ⇒ 圆内）
    desc = [1.0] + [-v for v in ar_c]
    poles = find_roots(desc)
    poles.sort(key=lambda z: -abs(z))
    print("  极点（|z|→1 峰越尖）:")
    for z in poles:
        mag = abs(z); ang = math.degrees(cmath.phase(z))
        per = f"{360/abs(ang):.0f}根" if abs(ang) > 5 else "DC/趋势"
        tagz = "圆内✓" if mag < 0.99 else ("圆上○" if abs(mag-1) < 0.02 else "圆外✗")
        print(f"    {z.real:+.4f}{z.imag:+.4f}j  |z|={mag:.3f}  arg={ang:+.1f}°  周期≈{per}  {tagz}")
    if ma_b:
        # 零点 = z^q + b1 z^{q-1} + ... + bq = 0 的根
        zdesc = [1.0] + list(ma_b)
        zeros = find_roots(zdesc)
        print("  零点:")
        for z in zeros:
            mag = abs(z); ang = math.degrees(cmath.phase(z))
            per = f"{360/abs(ang):.0f}根" if abs(ang) > 5 else "DC"
            print(f"    {z.real:+.4f}{z.imag:+.4f}j  |z|={mag:.3f}  arg={ang:+.1f}°  谷≈{per}")
    ws, pv = psd(ar_c, ma_b or [], s2)
    order = sorted(range(len(pv)), key=lambda i: -pv[i])
    shown = []
    for idx in order:
        if all(abs(idx-s) > 8 for s in shown):
            shown.append(idx)
        if len(shown) == 3: break
    print("  PSD 峰（绕单位圆 0→π）:")
    for r, idx in enumerate(shown):
        w = ws[idx]
        per = f"{2*math.pi/w:.0f}根" if w > 1e-6 else "∞"
        print(f"    峰{r+1}: ω={w:.4f} ({math.degrees(w):5.1f}°)  周期≈{per:>6s} bar  幅值={pv[idx]:.2f}")

# ── AR 通道 ──
ar_c, s2_ar = burg(x, p)
show_model(f"【AR({p}) 通道】", ar_c, [], s2_ar)

# ── ARMA 通道：Hannan-Rissanen（预白化也用 Burg）──
q = 2
L = min(p+q+5, n//6)
arL, _ = burg(x, L)
resid = [0.0]*n
for t in range(L, n):
    resid[t] = x[t] - sum(arL[i-1]*x[t-i] for i in range(1, L+1))
K = max(p, q)
rows, yv = [], []
for t in range(K, n):
    rows.append([x[t-i] for i in range(1, p+1)] + [resid[t-j] for j in range(1, q+1)])
    yv.append(x[t])
A = np.array(rows); yy = np.array(yv)
coef, *_ = np.linalg.lstsq(A, yy, rcond=None)
ar2 = list(coef[:p]); ma2 = list(coef[p:p+q])
sse = 0.0
for t in range(K, n):
    s = sum(ar2[i-1]*x[t-i] for i in range(1, p+1)) + sum(ma2[j-1]*resid[t-j] for j in range(1, q+1))
    sse += (x[t]-s)**2
s2_arma = sse/max(n-K-p-q, 1)
show_model(f"【ARMA({p},{q}) 通道】", ar2, ma2, s2_arma)

# ── 预测（AR 通道）──
def fc_price(z, t_idx):
    return math.exp((z*sd + mu) + (a0 + b*t_idx))

horizon = 5
xc = list(x[-p:])
fc_z = []
for h in range(horizon):
    s = sum(ar_c[i]*xc[-1-i] for i in range(p))
    xc.append(s); fc_z.append(s)
print(f"\n{'='*62}\nAR({p}) 未来 {horizon} 日预测（现价 {closes[-1]:.2f}）:")
for i, z in enumerate(fc_z):
    pr = fc_price(z, n-1)
    pct = (pr/closes[-1]-1)*100
    arrow = "↑" if pct > 0.3 else ("↓" if pct < -0.3 else "→")
    print(f"  T+{i+1}  {pr:.2f} ({pct:+.2f}%){arrow}")

# ── 滚动方向命中率（价格口径，末250根）──
evalN = 250
hit = [0]*horizon; tot = [0]*horizon
start = max(p+1, n-evalN)
for t in range(start, n):
    for h in range(1, horizon+1):
        if t+h >= n: break
        s = sum(ar_c[i]*x[t-1-i] for i in range(p) if t-1-i >= 0)
        pred_up = fc_price(s, t-1) > closes[t-1]
        dpct = (closes[t+h]-closes[t-1])/closes[t-1]
        if abs(dpct) < 0.003: continue
        tot[h-1] += 1
        if pred_up == (dpct > 0): hit[h-1] += 1
print(f"\n滚动方向命中率%（随机=50，末{evalN}根）:")
print("  " + "  ".join(f"h{i+1}={hit[i]*100.0/tot[i]:.0f}%(n={tot[i]})" if tot[i] else f"h{i+1}=-" for i in range(horizon)))

# ── 走查相关系数（末60根 1步拟合）──
walkN = 60
fits, acts = [], []
for t in range(n-walkN, n):
    s = sum(ar_c[i]*x[t-1-i] for i in range(p) if t-1-i >= 0)
    fits.append(fc_price(s, t-1)); acts.append(closes[t])
fm = sum(fits)/len(fits); am = sum(acts)/len(acts)
cov = sum((fits[i]-fm)*(acts[i]-am) for i in range(len(fits)))
vf = sum((v-fm)**2 for v in fits); va = sum((v-am)**2 for v in acts)
corr = cov/math.sqrt(vf*va) if vf*va > 1e-12 else 0.0
print(f"\n走查 1 步拟合相关系数（末{walkN}根）: {corr:.3f}")
