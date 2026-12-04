# 家系测序历史复筛 · 2026-12-04

Venu 等（2024）的三刺鱼研究在原历史候选表中已有 PMID 38839849，命中字段为标题或摘要，纯标题对照未命中。更新前的文献索引保存了 DOI、PMCID 和发表日期，但其家系设计被标为群体，全文任务尝试次数为 0，数据归档关联为空。该版注册库有 1,535 项待办，其中 253 项是全文任务。在正式数据集目录中检索这篇论文或 BioProject 均无结果。[更新前的文献记录](https://github.com/xuejinghub/pop-seq-resources/blob/4bb8f6ae003fb89a790a102ae980d5c5d3dcad43/data/discovery/records/6c5c8887648dc663d4939a1a.json)

## 标杆研究的证据

| 口径 | 核验结果 |
| --- | --- |
| 论文中的家系 | 苏格兰泰恩河三刺鱼 *Gasterosteus aculeatus*。补充表 1 逐行合计 1,669 个子代，加上方法中记录的 36 个不同亲本，18 个家系共 1,705 个个体。 |
| 深度和参考 | 亲本目标约 60×，子代目标约 10×，参考为 gasAcu1（Broad S1）。同时收录每个家系的父本深度、母本深度和子代平均深度，共 54 项补充表实测值。 |
| 公开测序文件 | ENA 的 PRJNA1062151 有 1,731 个 WGS Run 和 1,721 个不同的 WGS BioSample，每个 WGS Run 均列有 FASTQ。另有 12 个 ATAC-seq 和 12 个 ChIP-seq Run，单独计算。 |
| 变异文件 | 论文描述了 gVCF 调用，但作者的数据可用性声明及本次 ENA analysis 文件清单未核实可下载的作者 VCF。目录保留测序文件标记。 |

[论文与数据可用性声明](https://doi.org/10.1038/s41559-024-02434-4) · [补充表 1，第 17 页](https://pmc-oa-opendata.s3.amazonaws.com/PMC11239493.1/41559_2024_2434_MOESM1_ESM.pdf) · [ENA 项目](https://www.ebi.ac.uk/ena/browser/view/PRJNA1062151) · [中文队列详情与下载](https://xuejinghub.github.io/pop-seq-resources/zh/studies/PRJNA1062151.html)

## 同期历史检索对照

检索覆盖 2005-01-01 至 2026-12-03（含两端）。哺乳类、鸟类、鱼类及两栖爬行类、无脊椎动物和植物五组均在 PubMed 查询标题与摘要，并另跑纯标题对照。新旧查询在同一日期区间独立提交，按 PMID 对齐。

| 指标 | 数量 |
| --- | ---: |
| 原查询同期返回的去重 PMID | 15,149 |
| 扩展查询同期返回的去重 PMID | 16,269 |
| 仅扩展查询返回 / 仅原查询返回 | 1,121 / 1 |
| 成功解析为期刊或预印本文献记录 / 其中有摘要 | 16,268 / 16,244 |
| 命中家系研究语境筛选 | 1,245 |
| 其中之前尚未进入注册库 / 其中属于新查询独有命中 | 1,215 / 658 |
| 家系候选中题名或摘要有明确全基因组测序措辞 | 351 |

一个检索结果（PMID 32809547）在 EFetch 中是书籍章节 *Molecular Genetics Testing*，单独列出。关键词命中可以涵盖使用已有数据的再分析、芯片或遗传作图研究。351 条也仍需逐篇核对数据共享范围。这里的文献条数与可下载队列数各自统计。[完整查询和分组](search.json) · [新旧查询差集](family-query-delta.tsv) · [家系候选逐条清单](family-mapping-hits.tsv) · [机器可读汇总](family-mapping-screen.json)

## 本轮全文与归档复核

从候选中优先检查此前未关联正式目录、有 DOI 和 PMCID、含全基因组措辞且标题直接涉及重组、交换或新生突变的 17 篇。7 篇按允许的许可解析全文，7 篇的许可超出本站自动抽取范围，3 篇在本次请求中未取回全文。[17 篇逐条状态](family-mapping-review.tsv)

本轮新增 3 个有论文和归档依据的家系队列。除上述三刺鱼研究外，还包括荷斯坦牛父本及两个子代（3 个个体），以及由 15 个父本、4 个不同母本和 30 个子代组成的种间刺鱼家系（49 个个体）。种间刺鱼作者的 Dryad VCF 文件覆盖第 XII 和 XIX 号染色体。另将佛罗里达文昌鱼的重组论文关联到已有项目 CRA027444，项目只计一次。[荷斯坦牛](https://xuejinghub.github.io/pop-seq-resources/zh/studies/PRJNA350593.html) · [种间刺鱼](https://xuejinghub.github.io/pop-seq-resources/zh/studies/PRJNA742065.html) · [Dryad 文件清单](https://doi.org/10.5061/dryad.jm63xsj7s) · [文昌鱼](https://xuejinghub.github.io/pop-seq-resources/zh/studies/CRA027444.html)

## 每日如何使用新规则

独立的 Europe PMC 家系通道在标题和摘要中交叉检索核心家系、全同胞、半同胞、作图家系和实验杂交等措辞，以及重组、交换、遗传图谱或测序证据。用扩展查询重放论文发表日的窗口，无须输入 DOI 即可找回三刺鱼论文。家系全文与直接关联的归档任务共享保留配额；其余任务继续按原队列处理。可查找的公开 VCF、论文个体数、归档样本数和测序 Run 均分别记录。[后台运行和复现说明](../../tools/harvest/README.md#家系重组研究的追踪和历史复筛)
