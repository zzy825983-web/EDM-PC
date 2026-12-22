# 考虑预计需求匹配与主动回充的多仓无人配送空车调配方法

2026 年 12 月 22 日更新。原工程沿用既有实验目录名。包内 [论文](draft/paper/main.pdf) 与原工程 paper/main.pdf 相同。[LaTeX 源码](draft/paper/main.tex) 通过 [章节文件](draft/paper/sections/) 引入正文、公式及表格。原工程编译时优先使用论文交付下的 paper，随后同步包内的 draft。解压后可以独立使用。

## 1 复核随包结果

Windows、Python 3.14、PowerShell 7。依赖版本见 [requirements.txt](requirements.txt)。PuLP 自带 CBC，异常重求用 SciPy 的 HiGHS 交叉核验。同分方案可能受 CBC 版本影响。复查记录无需联网下载地图。命令都在本目录内运行。

```powershell
python -m pip install -r requirements.txt
python -B verify.py
```

核查程序读取 outputs、正文和 PDF。它会核对 10 个输入文件的指纹、配对身份、利润与订单数、配对区间、表格和 9 号车的事件，并对 PR 的 171 个高估记录用线性规划复查分配上限。默认不覆盖报告。在原工程上一级的论文交付目录运行 python -B code/paper_pipeline.py check 还会逐字节比对原稿和随包文件。

## 2 重新实验

```powershell
python -B run.py --workers 4 --smoke --output smoke
python -B run.py --workers 10 --output repeat
python -B module_tests.py --workers 10 --output repeat
python -B trace.py repeat
python -B summarize.py repeat
python -B plot.py repeat
pwsh -NoProfile -File ./figures.ps1
pwsh -NoProfile -File ./build.ps1
```

第一行是可选的 12 个策略日试跑。完整重算须把两次批量输出指向同一新目录，先完成主实验，后完成补充实验。中断后可在相同环境和配置下续跑。复现实验产生的耗时会随机器变化。随包的 outputs 仍为论文引用的原记录。切勿把 smoke 作为完整输入。

summarize.py 会写入所选结果目录的汇总数据和论文的六份表格行文件，plot.py 更新图 4 的 TikZ 源码。trace.py 从第 40 号种子的苏州 S1、S3 重放车辆事件，表 8 和图 5 的案例取自 S1。正文、案例与部分图注为手写，变更设定后须重核，不能只换表格。使用随包记录恢复表图时，省去 summarize.py 和 plot.py 后的 repeat，再运行两条 PowerShell 命令。verify.py 固定核查本稿的 outputs 和相应的版面，不能用它为其他路径的结果背书。

## 3 原模型与扩展实验

两版论文均采用方法名称。复现代码和原始记录保留原有策略键，以下代号仅用于查数据。

| 论文名称 | 程序与数据中的策略键 |
|---|---|
| Baseline（时间折算基准模型） | D |
| Baseline + PC（仅加主动回充） | M1 |
| Baseline + EDM（仅加预计需求匹配） | M2 |
| EDM-PC（完整方法） | E |
| V + PC（逐车基准加主动回充） | VR |

[run.py](run.py) 共用 [仿真器](source/simulation.py)、[基础调度](source/strategies.py) 和 [模型实现](source/delivery.py)。派当前订单与分配空车分步执行。A 原地等待，B 最近仓，C 按预计需求比例调车，D 按到仓后的剩余时间折算运力。EDM-PC 在程序中记为 E。E 保留时间折算，先按 M1 检查主动回充，再派当前订单，最后用 M2 逐车筛选可接的预计需求，对共享同一组可接车辆的需求设置额度。

[module_tests.py](module_tests.py) 复用主实验的模拟器和订单生成过程。记录中 M1 表示 D 仅加主动回充，M2 表示 D 仅加预计需求匹配。V 为逐车但不按预计需求分组的对照，VR 为 V 加 M1。PR 只限制单车可接量和全仓可接量。F20、F25、F30 改用固定电量阈值。Time、Energy 分别拆开时间与电量限制。主批 40–59，复核批 60–79。每个种子内先将四种布局等权平均，再以种子为单位形成配对 t 区间。参数变化用 40–49 号种子配对。

| 记录 | 用途 |
|---|---|
| [daily.json](outputs/daily.json) · [summary.json](outputs/summary.json) | 原程序本轮重算 1,200 个主实验和 400 个敏感性策略日。用于表 2–4、6 和图 4。 |
| [modules.jsonl](outputs/modules.jsonl) · [modules_summary.json](outputs/modules_summary.json) | 复用既有同口径记录，含同批 640、复核 960、参数变化 480 个策略日。用于表 5 和表 7。苏州道路主实验 400 个策略日已在 daily 中计入一次。 |
| [S1 车辆事件](outputs/trace_S1_40.json) · [S3 车辆事件](outputs/trace_S3_40.json) | 复查回充时点、可接线路和后续订单。 |
| [输入信息](outputs/meta.json) · [核查报告](outputs/verification.json) · [文件指纹](交付文件指纹.json) | 文件指纹对应打包时的文件，重新编译后 PDF 元数据可能改变。 |

主实验含合成场景、苏州同站点直线距离和苏州有向路网。七组原敏感性实验在合成 S1 上分别改变取货时限、调配成本、距离衰减或订单比例估计。部分组只比较 C 和 E。补充实验中日均 60 单时，S1 种子 44、S2 种子 48 各遇到一次 CBC 误判不可行，关闭预处理后重求并用 HiGHS 核对目标值。reference_experiment.py 和 previous_verification.json 仅保留历史来源。

## 4 编译与地图

使用 TeX Live 2025、XeLaTeX 和 BibTeX，需 ctex、gbt7714、TikZ、adjustbox、fancyhdr、flushend 等宏包。独立导出图件还需 standalone。build.ps1 按 XeLaTeX、BibTeX、两遍 XeLaTeX 的顺序生成 PDF。图 1、4、5 是 TikZ，图 2、3 使用现成 PDF。可选的 draw_layouts.py 使用 Matplotlib、微软雅黑和本地道路快照重绘底图。

[苏州固定场景](source/scenarios.json) 的道路数据来自 [OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright)，遵循 ODbL，由 [Geofabrik](https://download.geofabrik.de/asia/china/jiangsu.html) 提供。站点人工布设，订单由仿真生成。结论仅适用于给定的模型和实验条件。

本版按执行顺序编号。12 月 21 日旧版的两个单模块编号与本版相反。逐日记录仅重标策略名，数值未改。勿将旧版续跑文件混入本版。输入元数据保留调序前调度代码的指纹。
