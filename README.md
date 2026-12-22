# EDM—PC · 多仓无人配送空车调配

《考虑预计需求匹配与主动回充的多仓无人配送空车调配方法》｜2026 年 12 月 22 日 · 内部审阅稿

| 阅读入口 | 内容 | 源码 |
|---|---|---|
| [5 页删减版](short/paper/main.pdf) | 先读方法与主要结果。保留合成场景和苏州有向路网。 | [短稿 LaTeX](short/paper/main.tex) |
| [11 页原版](experiments/draft/paper/main.pdf) | 补充苏州同站点直线距离对照、消融、敏感性分析和车辆案例。 | [原稿 LaTeX](experiments/draft/paper/main.tex) |
| [模型从入门到求解](模型从入门到求解.md) | 从 16 时卸完货、剩余电量 15.44% 的 9 号车出发，逐式解释原版第 3 节。 | [调度实现](experiments/source/delivery.py) |

## 建议重点核对

1. **回充判断**　对照原版表 8 和 [9 号车事件记录](experiments/outputs/trace_S1_40.json)，检查剩余电量、到站耗电和安全门槛能否解释 16 时的决策。
2. **预计需求匹配**　对照[模型公式](experiments/draft/paper/sections/4_method.tex)，检查两辆空车同时选择一个仓库时，同一笔预计需求是否会被重复计入收益。
3. **实验结论**　按相同场景和随机种子比较 [逐日记录](experiments/outputs/daily.json) 与 [配对汇总](experiments/outputs/summary.json)。EDM-PC 相对 Baseline 的平均日利润在合成场景增加 7.07 元，在苏州直线对照增加 9.61 元，在苏州有向路网增加 35.47 元。另批订单见[消融与复核](experiments/outputs/modules_summary.json)。

程序中 D、M1、M2、E 依次对应 Baseline、Baseline + PC、Baseline + EDM、EDM-PC。PC 在派单前判断主动回充，EDM 在派单后为剩余空车选仓。[实验结果汇总表](实验结果汇总.xlsx) 请看末页“当前稿 12月22日”，前面工作表沿用历史定义。

## 复现与反馈

进入 [experiments](experiments/README.md) 按说明安装依赖，运行 `python -B verify.py` 核验现有记录。完整重跑、出图和编译步骤见同一说明。短稿请在 short/paper 下依次执行 XeLaTeX、BibTeX、两遍 XeLaTeX，主文件为 main.tex。

请在 Issues 中写明版本、页码或公式编号、发现的问题和建议。涉及数据时请附场景、种子和对应记录。稿件尚未公开，请勿外传。
