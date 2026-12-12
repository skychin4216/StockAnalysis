# LightGBM 多因子排序 + TopkDropout 回测

生成：2026-10-28 01:20:12 ｜ 样本 200 只 / 412604 行 ｜ 标签前向 5 日 ｜ topk=20 drop=3 每5日调仓

口径出处：Qlib `contrib/model/gbdt.py::LGBModel` + `contrib/strategy/signal_strategy.py::TopkDropoutStrategy`；特征见 `smalltools/_alpha158.py`（Alpha158）。

| 指标 | 策略 | 等权基准 |
|---|---|---|
| 累计收益 | 58.70% | 63.64% |
| 年化 | 31.08% | 33.46% |
| 夏普 | 1.02 | 1.27 |
| 最大回撤 | -25.55% | -19.60% |
| 日胜率 | 55.3% | 56.7% |

超额（相对等权基准）：-5.22% ｜ 平均换手 15.2% ｜ 调仓 87 次

## 特征重要性 Top20（LightGBM gain）

- KLEN：167.5
- MA10：114.8
- RESI20：95.8
- IMIN10：93.2
- IMIN5：78.3
- IMIN30：76.5
- HIGH0：72.2
- IMIN60：70.7
- STD5：64.2
- RANK5：62.9
- LOW0：57.0
- MIN5：54.3
- IMIN20：53.6
- RSQR60：48.0
- BETA60：44.3
- KSFT2：43.4
- MA5：39.2
- KUP：39.0
- IMAX30：38.9
- CORR30：38.8
