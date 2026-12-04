# PopSeq 后台采集与日报

本版本以已发布仓库的提交 `0a7506ba527ef2ac8ddb828774769732efa98d84` 为 v0。数据库代码使用 Python 3.10+ 标准库。授权 PDF 的文字层提取另用 Poppler 的 `pdftotext`。在仓库根目录运行命令。

## 入口

| 操作 | 命令 |
|---|---|
| 从已有人工目录和 Run/VCF 清单初始化 | `python tools/metadata_agent.py init` |
| 批量补全 DOI 题录并排队获取全文 | `python tools/metadata_agent.py hydrate` |
| 回填指定日期范围（两端均含） | `python tools/metadata_agent.py history --start 2025-01-01 --end 2025-01-31 --pages 10 --jobs 40` |
| 回填单篇论文 | `python tools/metadata_agent.py article --doi 10.1186/s13059-025-03804-2 --jobs 8` |
| 日监控，包括尚未完成的历史窗口 | `python tools/metadata_agent.py daily --pages 12 --jobs 40` |
| 处理待查全文、补充表和归档 | `python tools/metadata_agent.py enrich --jobs 40` |
| 检查数据量 / 重新生成发现页面 | `python tools/metadata_agent.py status` / `python tools/metadata_agent.py render` |
| 导出 SQLite 数据库 | `python tools/metadata_agent.py sqlite popseq.sqlite`（使用新文件名） |

`history` 将区间登记为可续跑窗口。同一命令可重跑；每次成功处理一页后保存检查点。每日任务会继续未完的回填。首次部署时可先跑一个月，随后再回填其他年份。单日的迟到索引按重叠窗口捕捉；长期修订通过重新发现和全文任务刷新。不存在覆盖所有公共数据库及所有迟到上传的保证。若外部源更正、抑制或删除研究，应核对提供方记录，再修正人工目录；当前不会从一次空返回推断撤稿或删除样本。

## 启用 GitHub Actions 与邮件

1. 将本次提交合并到仓库默认分支。在 **Actions** 中启用 **PopSeq metadata agent**。在 **Settings → Actions → General** 允许该工作流写入仓库内容；若分支受保护，需依本仓库规则允许机器人提交或采用维护者合并流程。
2. 在 **Settings → Secrets and variables → Actions** 设置以下 Secrets：`ADMIN_EMAIL`（管理员收件地址）、`MAIL_FROM`（服务商认可的发件地址）、`SMTP_HOST`、`SMTP_USER`、`SMTP_PASSWORD`。可在 Variables 设置 `SMTP_PORT`，默认 587/STARTTLS，465 使用隐式 TLS。发件账号须已开通 SMTP；适用时使用应用专用密码。
3. 在 **Run workflow** 选择 `daily` 并勾选 `email_report` 进行验收。每日 cron 为 UTC 01:23（北京时间 09:23，GitHub 可能延迟启动），扫描已结束的 UTC 日期。定时任务默认发邮件；手动历史回填只在勾选时发邮件。
4. 任务提交公开数据库、生成的双语页面和日报。在分支型 Pages 配置下会请求 Pages build；若已使用 Actions 型 Pages，就上传专用站点产物并部署。工作流概要和 Artifacts 留有日报及可查询的 SQLite。定时运行缺少 SMTP 配置时，通知步骤会在摘要中列出缺少的设置，日报仍可在仓库查看。手动勾选发信时，缺少配置会使通知步骤失败。已配置发件服务后，SMTP 拒绝、认证失败及站点发布错误仍会显式报错。

本地 SMTP 使用同名环境变量。`python tools/metadata_agent.py email --date YYYY-MM-DD` 发送指定日报。`--record-delivery` 会在 SMTP 接受后写入该日收据，通常可避免重发；SMTP 接受后进程在保存收据前中断仍可能重复。收件地址和凭据不应提交到公共仓库。当前开发副本的忽略文件 `.mail.env` 只保存用户给定的收件地址，执行本地邮件测试时可先加载它。

## 数据在哪里

- `data/registry/manifest.json` 是版本入口。SHA-256 指向 `objects/` 中按实体和键分片的 JSON Lines，每片一般约 2 MB 以内。数据在 SQLite 事务中更新，通过临时文件和原子替换发布新 manifest；Git 提交同时保存数据、检查点与网页。脚本用写锁避免同一副本中的采集进程互相覆盖。
- `papers`、`identifiers`、`versions` 保存题录、来源标识和预印本/正式稿等关系。`projects`、`samples`、`sample_relations`、`runs`、`files` 保存项目、归档样本及文件。`observations` 保存论文中的样本事实，包括来源许可、URL 和行列／段落坐标。`documents` 记录证据文件的摘要。表定义在 `store.py`。
- `links` 的关系值区分人工整理、正文提及、数据可用性声明和归档交叉引用。正文提到一个 BioProject 不等同于作者使用其中所有个体。Run、BioSample、样本别名、研究规模分别保存。论文中的群体深度和父母/子代列应按 locator 审核后用于核心队列。
- `deposits` 和 `deposit_files` 保存研究数据 DOI 与文件明细。`tasks`、`windows`、`completed` 保存工作状态。`data/discovery/index.json`、`data/discovery/records/*.json` 和配套 TSV 是静态读取接口；下载所有表可用 workflow 中的 SQLite 产物。例：`SELECT project, count(*), count(DISTINCT sample) FROM runs GROUP BY project;`
- 人工维护的 `data/catalog.json` 继续作为 v0 的精选目录。采集命中直接进入双语“文献与测序”栏目，自动事实保留来源，未验证的推断不会改变人工目录的高深度、亲缘或作者 VCF 标签。
- 每日 `data/reports/YYYY-MM-DD.md` 和同名 JSON 包含新增／变更的实体、文献、读过的页数、未完成窗口、失败原因和下次重试时间。指标为该日已提交的采集事件；“页面成功”与“研究全部解析”有各自的状态。历史模式对不同日期意义的说明见下表。

## 采集覆盖与更新语义

| 来源 | 历史发现 / 每日监控 | 取回的证据 |
|---|---|---|
| Europe PMC（含 MED、PMC、PPR） | 日期窗口、游标；历史用首次发表，每日用首次索引及修订 | 题录、PMCID、开放 JATS 正文、正文表格、许可允许的补充文件，或带许可的 OA PDF 入口 |
| PubMed | ESearch 按发表日回填、入库或修改日监控，EFetch XML | 作者、期刊、DOI、PMID/PMCID、发表类型，交给全文队列 |
| Crossref | 历史按出版日、增量按索引日期 | 论文、posted-content、DOI 关系，交给 Europe PMC 查开放全文 |
| bioRxiv、medRxiv | 分日提交/版本 API，按返回游标向后取页 | 预印本版本、公布的正式稿 DOI 和可取得的 JATS；按本站非人研究主题筛选 |
| ENA / INSDC / EVA 已提交分析 | 按动物/植物种子 TaxID 查询新公开或更新的 read_run、analysis；已知项目按完整 filereport 补全 | 分开记录样本与 Run、策略、平台、碱基量、FASTQ 及校验元数据、确实列出的 VCF。与 NCBI、DDBJ 共享的归档号去重 |
| NCBI SRA / BioProject | SRA ESearch 日期窗口及 EFetch；RNA 和非 WGS 排除 | 归档的样本、运行、项目，可回查 ENA 项目 XML 中论文链接 |
| DataCite | dataset DOI 按创建或更新时间检索 | 数据集、仓储、关联 DOI。遇到已识别的 Zenodo、Figshare、Dryad DOI 再读取各自的文件 API |
| GSA / GVM、GEO、BioSamples | 正文编号、文献和项目交叉引用触发；这些适配器不是各库独立的全量日订阅 | GSA/GVM 查公开项目页面列出的文件；GEO 读取 series SOFT 信息；BioSamples 查家系项目中已登记样本的显式关系。无列表、无关系字段或访问失败分别处理 |
| CNSA、其他存储或期刊补充材料 | 可识别编号及归档入口保留以复核；无通用接口时只能覆盖已链接记录 | 不能据入口推断已有样本表或公开 VCF |

默认物种名、TaxID 与查询式可在 `config.json` 调整。历史和每日发现都先做相关性筛选，命中属于自动候选。尤其是混池数据、物种混合项目和同时讨论人类的论文需要按原研究复核。ENA 的地理采样深度不作为测序深度。自动归档检索的 TaxID 是配置范围，文献和归档编号回查补充这一范围。`--sources` 可选择单个或多个适配器复测。源失败保留检查点，程序返回 2 表示部分成功和待重试，若所有当次有待处理的每日发现来源均失败且未读到一页，程序在保存日报和检查点后返回 3，工作流将采集标为失败。其他运行错误返回 1。

## 全文、附件与可选 API

抽取器读取可复用的原始文档。允许列表为 CC0、CC BY 和 CC BY-SA。JATS 以内嵌 licence 为准，其他许可、无许可、需要订阅的全文保留书目信息与处理状态。明确另有权利说明的表格/附件跳过。全文与附件内容只在内存解析；提交结构化事实、短样本标识、原始链接、许可和位置。遇到仅列有摘要的来源，会排队寻找开放全文；找不到全文的记录可识别为未取得。

支持正文段落中的归档号、带单位的规模／深度提及，正文表格、作者声明的 CSV/TSV/XLSX 及部分开放 PDF。XLSX 按工作表、行和列定位，排除典型逐位点结果表；相同来源更正后重取事实。PDF 仅处理可提取文本的前 200 页。未配置 OCR，对图片表、复杂合并单元格、未知列名或超出大小上限的文件仍有漏检。单个元数据响应和压缩包均有明确字节上限，不下载 FASTQ/BAM 或整份 VCF。

若手上已有依法下载的作者文件，可用：

```sh
python tools/metadata_agent.py article --doi DOI --jats article.xml \
  --supplement ORIGINAL_FILENAME ORIGINAL_HTTPS_URL local.xlsx --jobs 0
```

文件名须与 JATS 的补充材料声明匹配。可配置 `POPSEQ_EXTRACTOR_URL`（GitHub Variable，HTTPS）与可选的 `POPSEQ_EXTRACTOR_TOKEN`（Secret）。后台以 POST JSON 发送 `version, paper, source, license, sections:[{locator,text}]`，接收 `{"facts":[{"subject":"CK-7","attribute":"depth","value":"31","locator":"body/p[3]"}]}`。仅处理有允许许可的选段，subject/value 必须在同一定位段落中，输出以 API candidate 标注。接口超时独立重试；原始许可证和来源证据可复查。

设计依据包括 [Europe PMC 全文与数据交叉链接](https://pmc.ncbi.nlm.nih.gov/articles/PMC4383902/)、[PMC 文本挖掘政策](https://pmc.ncbi.nlm.nih.gov/tools/textmining/)、[ENA 程序化检索](https://ena-docs.readthedocs.io/en/latest/retrieval/programmatic-access/advanced-search.html)、[DataCite API](https://support.datacite.org/docs/api-queries)、[Crossref 过滤器](https://www.crossref.org/documentation/retrieve-metadata/rest-api/rest-api-filters/)及 [bioRxiv/medRxiv API](https://api.biorxiv.org/)。

## Dataset directory 的纳入和复核

首页及群体、家系标签页读取同一版目录。每项须具备物种、带单位的正样本数和公开数据仓储位置。旧版仅提供 Run 数的条目优先使用该项目的 WGS BioSample 清单。BioSample、个体、种质、VCF 样本列等单位保留原口径。旧研究中缺基础字段的记录仍可在历史研究详情及 `data/datasets/incomplete.tsv` 查找。

人工复核写在 `data/cohort-reviews.tsv`，一行描述一个可区分的队列；`doi` 指向论文，`archive` 指向数据，`evidence` 记录文章章节或补充表，`depth` 标明逐样本、队列、子集或设计目标。后续管理员可录入新的独立队列。检索程序也会根据已完成的项目归档清单、论文关联、物种和研究设计发现新的条目。混合物种项目单独记录每个物种已归档的 BioSample 数。正式纳入的记录见 `data/datasets/index.json` 和 `data/catalog.tsv`。从仓库根目录执行 `python tools/metadata_agent.py render` 即可重新生成两种语言的页面与下载文件。

`data/datasets/articles.tsv` 每篇一行，汇总来源、全文解析状态、已确认的队列、对应样本数、归档以及单独的深度表。深度表的 `metric` 保留作者列名，`locator` 指向文档位置，`subject` 为作者使用的样本或表内对象编号。不同论文、不同表格或不同种群可复用一个编号；队列和子集可能重叠。测序目标、逐点过滤阈值、以百分比表示的覆盖广度和每个样本的实际测序深度各自保留其含义。仓储记录中仅有碱基量时保留碱基量。

SQLite 导出同时包含已发布快照的 `dataset_directory` 和 `dataset_articles` 表，使用 `dataset_articles.paper = observations.paper` 可关联到样本证据。

## 历史检索的题名–摘要对照

`python tools/search_cohorts.py --start 2005-01-01 --end 2026-12-01 --output data/search --cache tmp/search-cache` 可复跑本轮 PubMed 检索。日期为发表日期，两端均纳入。按哺乳类、鸟类、鱼类及爬行两栖类、无脊椎动物、植物分别检索。检索词涵盖全基因组重测序、种群和种质资源，也单独组合系谱设计与生殖系突变、重组等术语。各组使用相同的分类词与 MeSH 条件做对照，只把测序和研究设计词从 `[tiab]` 改为 `[ti]`。PubMed 的 `[tiab]` 包含题名、摘要以及作者关键词。只在宽检索中出现的 PMID 因而并不全部等同于摘要正文独有命中。跨类群按 PMID 去重。检索上限按日期拆分，完整查询、返回数和数据库警告写入 `data/search/search.json`。

`candidates.tsv` 是初筛结果，可能命中临床、微生物、芯片、RAD 或仅一个参考个体的文章。优先核查有数据归档线索的文献，跨发表年代、期刊、类群补查宽检索独有记录，并辅以经典项目定向检索。逐篇用论文 DOI/PMCID、原始数据声明、ENA/GSA 或作者发布文件核对。Run、BioSample、测序个体及分析子集分开记录；同一归档的别名合并。公开的本轮核对结果见 `screened.tsv`，其中未命中宽检索的资料可以由上述定向途径纳入。后台每日最多取两批、每批 40 个历史候选 PMID 核对题录和摘要，队列及断点随仓库保存。通过初筛的论文继续进入已有全文、补充材料与归档任务。

## 采样地与系谱

采样地点与已发布的经纬度可在研究详情页下载 TSV。同一来源的多个 Run 按 BioSample 去重，作者补充表单独计数。带实际亲本 ID 的样本表按亲本组展示，可切换查看子代；研究设计图的依据保存在 `data/pedigree-designs.json`。家系规模、论文分析样本以及归档中的样本范围可能不同。采样地及可核实的亲子边可从详情页下载 TSV。

## 仓储反向检索

从仓库根目录运行 `python tools/search_deposits.py --end-year 2026 --cache tmp/repository-search --output data/search`。查询分别覆盖哺乳类、鸟类、鱼类与两栖爬行类、无脊椎和植物。DataCite 同时检索数据集题名及描述，按游标读完各组，并对照总数核实完整性。按数据 DOI 去重。平台返回的引用、补充或描述关系是反查论文的线索，仍需核对论文及仓储文件目录才能收录。PubMed 统计的单位是文献 PMID，DataCite 统计的单位是数据 DOI。

网页提供本轮查询与去重计数（`data/search/deposit-search.json`），及按队列列出的新增结果（`data/search/expanded-cohorts.tsv`）。后者记录 DOI、物种、样本口径、原始入口、首要发现途径与证据定位。工作目录的缓存保留完整候选索引，方便更换类群或继续评审。常规采集还会沿 DOI 的补充材料、论文描述和正式发表关系排队回查。新核实队列的科学属名会用于后续文献摘要识别和已确认测序项目的分类。

## 家系重组研究的追踪和历史复筛

`epmc_family_maps` 是独立的 Europe PMC 检索通道，沿用每日首次索引和修订日期窗口及逐页检查点。它查询核心家系、全同胞、杂交、作图家系与重组、遗传图谱或测序的组合。摘要中的家系措辞可纠正原有的群体设计提示。队列每八个补全名额优先为家系文献和直接关联的归档各分配一个；无匹配任务时名额由普通队列使用。专题检索和摘要提示均进入待核查文献，目录沿用论文关联、物种、规模和公开归档等证据要求。

历史阶段先分五个动植物类群枚举 PubMed 标识，再按 PMID 分批读取题录摘要，使用与每日专题相同的本地识别规则。保留完整旧日期作为起点，例如在仓库根目录执行以下命令。第二条命令会更新本地注册库、历史复筛表和网站页面；文献原始响应缓存在本地临时目录。

```sh
python tools/search_cohorts.py --start 2005-01-01 --end 2026-12-03 --output data/search --cache tmp/pubmed-search
python tools/rescreen_families.py --cache tmp/pubmed-abstracts
```

[历史检索结果与实例](../../data/search/family-mapping-audit.md) · [家系候选清单](../../data/search/family-mapping-hits.tsv)
