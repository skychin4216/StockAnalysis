# -*- coding: utf-8 -*-
"""QMT 完整链路演示（2026-11-20）：选股 → 挂单 → 撤单。

前提：QMT 模拟模式 + 策略在运行（日志有 market_snapshot OK）。
流程：
  1. 确认桥接账号为模拟账号（sim_account，不碰 TRADE_LIVE 真闸）
  2. 调生产选股 _resonance_executor.candidates() 选1只
  3. write_orders() 挂单（走生产路径，meta.sim=True）
  4. 等 --wait 秒，读 fills.json 看 SENT
  5. write_cancels() 发撤单请求
  6. 再等，读 fills 看 CANCELLED
  7. 自动恢复闸/清理（除非 --keep）
用法：python -u smalltools/qmt/qmt_demo_flow.py [--wait 3]
"""
from __future__ import print_function
import argparse,json,os,shutil,sys,time
# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
from live import live_trade_switch as LTS 
from qmt import qmt_inner_config as QMT 
from resonance import resonance_executor as EX 

def fills_tail(n=6):
    p=os.path.join(ROOT, 'data', 'qmt_bridge', 'fills.json')
    if not os.path.exists(p): return []
    try:
        d=json.load(open(p,encoding='utf-8'))
        return (d.get('fills') or [])[-n:]
    except Exception:
        return []

def show_fills(tag):
    fs=fills_tail()
    print('--- fills @%s (%d) ---'%(tag,len(fs)))
    for f in fs:
        print('  ',f.get('ts'),f.get('status'),f.get('ret',''),f.get('code',''),
              f.get('qty',''),f.get('price',''),f.get('remark','') or f.get('reason',''))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--wait',type=int,default=3)
    ap.add_argument('--keep',action='store_true',help='保留桥接状态不清理')
    a=ap.parse_args()
    # 2026-11-22 P0：真闸开启时严禁演示（避免误写真单）
    st=LTS.status()
    _per = st.get('periods') or {}
    if st.get('TRADE_LIVE') or any(_per.values()):
        print('[FAIL-CLOSED] 真闸已开(TRADE_LIVE/四周期开关)，拒绝运行演示。')
        return
    try:
        _cfg = QMT.load()
        if not bool(_cfg.get('sim_account', False)):
            print('[FAIL-CLOSED] 当前为实盘账号(sim_account=false)，禁止运行演示。')
            return
    except Exception:
        pass
    fp=LTS.FLAGS_PATH
    try:
        bak=open(fp,encoding='utf-8').read()
    except Exception:
        bak='{}'   # flags 文件不存在也能安全运行
    fb=os.path.join(ROOT, 'data', 'qmt_bridge', 'fills.json')
    if os.path.exists(fb) and not a.keep:
        shutil.move(fb,fb+'.demo_%d'%int(time.time()))
    # 清旧撤单请求
    cp=QMT.CANCEL_PATH
    if os.path.exists(cp): os.remove(cp)
    try:
        print('[1/5] 选股（生产 _resonance_executor）...')
        cands=EX.candidates(EX.load_store())
        if not cands:
            print('  无候选，退出'); return
        c=cands[0]
        print('  选中: %s %s score=%.1f 挂单价=%.2f'%(c['code'],c.get('name',''),c['score'],c['price']))
        print('[2/5] 确认桥接模拟账号（仅 sim_account=true 演示；实盘账号已 refuse）...')
        tok=QMT.live_token()
        print('  token issued:',bool(tok),'TRADE_LIVE:',LTS.status().get('TRADE_LIVE'))
        print('[3/5] 挂单（生产 write_orders）...')
        remark='BS|DEMO'   # 与 QMT 端 user_order_id=_pfx+tag 一致
        payload=QMT.write_orders([{
            'code':c['code'],'name':c.get('name',''),'side':'buy',
            'qty':100,'price':c['price'],'tag':'DEMO'
        }],meta={'tag':'DEMO','remark':remark},live=True)
        print('  orders meta.sim=',payload['meta'].get('sim'),'remark=',remark)
        print('  sent @',time.strftime('%H:%M:%S'))
        # 等 fills 出现 SENT 再撤单（避免竞态）；最多等 --wait*3 秒
        for i in range(a.wait * 3):
            time.sleep(1)
            if any(f.get('status') == 'SENT' for f in fills_tail(20)):
                break
        show_fills('挂单后')
        print('[4/5] 撤单（write_cancels）...')
        QMT.write_cancels([remark])
        print('  cancel requested remark=',remark,'@',time.strftime('%H:%M:%S'))
        for i in range(a.wait):
            time.sleep(1)
        show_fills('撤单后')
        print('[5/5] 完成。检查上面 fills 是否有 SENT / CANCELLED。')
    finally:
        if not a.keep:
            open(fp,'w',encoding='utf-8').write(bak)
            QMT.live_token()
            sf=os.path.join(ROOT, 'data', 'qmt_bridge', 'sim_mode.flag')
            if os.path.exists(sf): os.remove(sf)
            QMT.write_orders([],meta={'tag':'cleared'},live=False)
            if os.path.exists(cp): os.remove(cp)
            print('已恢复闸/清理桥接')

if __name__=='__main__': main()
