import json, math, cmath, numpy as np

closes = json.loads(open('data/_600206_daily.json').read())
n = len(closes)
print(f"=== 600206 有研新材 日线 ARMA 参数谱估计 ===\n样本 {n} 根，最新收盘 {closes[-1]:.2f}")

lr = [math.log(closes[i]/closes[i-1]) for i in range(1, n)]
n2 = len(lr); lr_mu = sum(lr)/n2
lr_sd = math.sqrt(sum((v-lr_mu)**2 for v in lr)/n2) or 1e-9
x = [(v-lr_mu)/lr_sd for v in lr]

def autocorr(x, maxlag):
    m = sum(x)/len(x)
    r = [0.0]*(maxlag+1); s0 = sum((v-m)**2 for v in x)
    if s0<1e-12: return r
    for k in range(maxlag+1): r[k] = sum((x[i]-m)*(x[i+k]-m) for i in range(len(x)-k))/s0
    return r

def levinson(r, p):
    a = []; e = r[0]
    for i in range(1, p+1):
        k = r[i]
        for j in range(1, i): k -= a[j-1]*r[i-j]
        if abs(e) < 1e-12: break
        k /= e
        na = [a[j] - k*a[i-2-j] for j in range(i-1)] + [k]
        a = na; e *= (1 - k*k)
    return a, max(e, 1e-12)

def find_roots(coeff_desc):
    deg = len(coeff_desc)-1
    if deg==1: return [complex(-coeff_desc[1]/coeff_desc[0],0)]
    M = np.zeros((deg,deg),dtype=complex)
    for i in range(deg-1): M[i,i+1]=1
    for j in range(deg): M[deg-1,j] = -coeff_desc[deg-j-1]/coeff_desc[0]
    return list(np.linalg.eigvals(M))

def psd_real(ar, sigma2):
    ws = [math.pi*k/255 for k in range(256)]
    out = []
    for w in ws:
        re, im = 1.0, 0.0
        for i,ai in enumerate(ar,1):
            re -= ai*math.cos(i*w); im += ai*math.sin(i*w)
        den = float(re*re+im*im)
        out.append(float(sigma2/den) if den>1e-12 else 0.0)
    return ws, out

for p in [4, 6, 8]:
    print(f"\n{'='*60}")
    ar, s2 = levinson(autocorr(x, p), p)
    print(f"AR({p})  a=[{', '.join(f'{v:+.4f}' for v in ar)}]  σ²={s2:.5f}")
    desc = [-ar[p-1-i] for i in range(p)] + [1.0]
    poles = find_roots(desc)
    print("极点（|z|=模长，arg=相位角，周期=2π/arg）:")
    for z in poles:
        mag = abs(z); ang = math.degrees(cmath.phase(z))
        period = abs(360/ang) if abs(ang) > 5 else None
        tag = "✓圆内" if mag<0.99 else ("○圆上" if abs(mag-1)<0.02 else "✗圆外")
        pt = f"{period:.0f}根" if period else "低频/DC"
        print(f"  {z.real:+.4f}{z.imag:+.4f}j  |z|={mag:.3f}  arg={ang:+.1f}°  ≈{pt}  {tag}")
    ws, psdv = psd_real(ar, s2)
    pk = max(range(len(psdv)), key=lambda i: psdv[i])
    pw = ws[pk]; pa = math.degrees(pw)
    pp = 2*math.pi/pw if pw>1e-6 else float('inf')
    print(f"PSD 主峰: ω={pw:.4f}  arg={pa:.1f}°  周期≈{pp:.0f}根 bar  幅值={psdv[pk]:.1f}")

# 选 p=6 完整预测
p = 6
ar, s2 = levinson(autocorr(x, p), p)

horizon = 5; last = closes[-1]

def fc_pred(x_arr, ar, last_price, horizon, sd_val, mu_val):
    pp = len(ar); xc = list(x_arr[-pp:])
    fc_z = []
    for hh in range(horizon):
        s = sum(ar[i]*xc[-1-i] for i in range(pp))
        xc.append(s); fc_z.append(s)
    rets = [z*sd_val + mu_val for z in fc_z]
    fc_prices = []; cum = 0.0
    for r in rets:
        cum += r; fc_prices.append(last_price * math.exp(cum))
    fc_pct = [(v/last_price-1)*100 for v in fc_prices]
    return fc_prices, fc_pct

def roll_hit(x_arr, closes_arr, ar, horizon):
    pp = len(ar); evalN = 250
    start = max(pp+1, len(closes_arr)-evalN)
    hit = [0]*horizon; tot = [0]*horizon
    for t in range(start, len(closes_arr)-horizon):
        for h in range(1, horizon+1):
            if t+h >= len(closes_arr): break
            s = sum(ar[i]*x_arr[t-i-1] for i in range(pp) if t-i-1>=0)
            pred_up = s > x_arr[t]
            act_up = closes_arr[t+h] > closes_arr[t]
            flat = abs((closes_arr[t+h]-closes_arr[t])/closes_arr[t]) < 0.003
            if not flat:
                tot[h-1] += 1
                if pred_up == act_up: hit[h-1] += 1
    return [hit[i]*100.0/tot[i] if tot[i]>0 else 0.0 for i in range(horizon)]

fc_p, fc_pct = fc_pred(x, ar, closes[-1], horizon, lr_sd, lr_mu)
hit = roll_hit(x, closes[1:], ar, horizon)

print(f"\n{'='*60}")
print(f"AR({p}) 最终预测（收益率累乘还原价格）")
print(f"现价 {closes[-1]:.2f}  滚动方向命中率%（随机=50）: {' '.join(f'{v:.0f}' for v in hit)}")
for i in range(horizon):
    arrow = "↑" if fc_pct[i]>0.3 else ("↓" if fc_pct[i]<-0.3 else "→")
    print(f"  T+{i+1}  {fc_p[i]:.2f} ({fc_pct[i]:+.2f}%){arrow}")
