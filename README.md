# PopSeq Atlas

**Population and pedigree sequencing data for animals and plants** · **动植物群体与家系测序资源库**

[English website](https://xuejinghub.github.io/pop-seq-resources/) · [中文网站](https://xuejinghub.github.io/pop-seq-resources/zh/) · [Download the catalogue (TSV)](https://xuejinghub.github.io/pop-seq-resources/data/catalog.tsv) · [Offline release](https://github.com/xuejinghub/pop-seq-resources/releases/latest)

Find which species were sequenced, how many individuals or families a study reports, where the reads are deposited, and whether the authors or an archive released variant calls. Follow each cohort back to its paper, archive accessions and evidence tables.

**In v0.1** · 327 catalogued cohorts · 154 cohorts with geographic records · 2,713 distinct reported coordinate pairs

[![Sampling atlas showing reported coordinates and the study record for a wild soybean sampling site](docs/sampling-atlas.png)](https://xuejinghub.github.io/pop-seq-resources/sampling.html)

## Explore the atlas

| Question | Where to look |
| --- | --- |
| Which datasets cover my species? | [Dataset directory](https://xuejinghub.github.io/pop-seq-resources/index.html) — search by species, study or accession. Open a cohort for sample counts, depth, reference genome and deposit links where reported. |
| Which population or family designs are available? | [Populations](https://xuejinghub.github.io/pop-seq-resources/population.html) and [Pedigrees](https://xuejinghub.github.io/pop-seq-resources/pedigree.html) — browse cohorts by design and inspect reported family relationships. |
| Which papers, preprints and deposits has the collector found? | [Literature & sequencing](https://xuejinghub.github.io/pop-seq-resources/discoveries.html) — inspect the indexed records, sample evidence and available file manifests. |
| Where were samples collected? | [Sampling atlas](https://xuejinghub.github.io/pop-seq-resources/sampling.html) — select a point for its source, or export filtered locality records. Place names without coordinates remain searchable in the list. |
| What studies exist for related species? | [Species tree](https://xuejinghub.github.io/pop-seq-resources/species-tree.html) — expand a clade, select a species and follow its links to studies and sampling sites. |

**中文快速入口** · [数据集目录](https://xuejinghub.github.io/pop-seq-resources/zh/) · [文献与测序](https://xuejinghub.github.io/pop-seq-resources/zh/discoveries.html) · [样点地图](https://xuejinghub.github.io/pop-seq-resources/zh/sampling.html) · [物种树](https://xuejinghub.github.io/pop-seq-resources/zh/species-tree.html)

## Download and interpret the data

| Resource | What it contains |
| --- | --- |
| [English TSV](https://xuejinghub.github.io/pop-seq-resources/data/catalog.tsv) · [中文 TSV](https://xuejinghub.github.io/pop-seq-resources/data/catalog.zh.tsv) · [Cohort JSON](https://xuejinghub.github.io/pop-seq-resources/data/datasets/index.json) | The published cohort directory. Counts retain the source unit, such as individuals, accessions, trios or families. |
| [Evidence reviews](data/cohort-reviews.tsv) · [File manifests](data/files/) | Study-level evidence and available archive identifiers or file links. A **public VCF** requires an identifiable public release. Variants called locally from FASTQ are recorded as sequencing-only for public availability. |
| [Metadata registry](data/registry/manifest.json) · [Discovery index](https://xuejinghub.github.io/pop-seq-resources/data/discovery/index.json) | Versioned records for literature, projects, samples, runs, files and source observations. Discovery hits enter the literature registry first. Evidence on species, study size and data location supports inclusion in the cohort directory. |
| [Offline website ZIP](https://github.com/xuejinghub/pop-seq-resources/releases/download/v0.1/PopSeq-Atlas-v0.1-offline.zip) | Extract and open `PopSeq-Atlas/index.html` for English or `PopSeq-Atlas/zh/index.html` for Chinese. Archive and publication links need an internet connection. |

Depth and reference genome entries retain their reported scope. A cohort average may cover several individuals. The sampling atlas counts coordinate pairs and source records separately. The species tree defaults to names listed by the study and can also include archive-listed taxa.

## Daily discovery and reports

[![Daily collector](https://github.com/xuejinghub/pop-seq-resources/actions/workflows/metadata-agent.yml/badge.svg?branch=main)](https://github.com/xuejinghub/pop-seq-resources/actions/workflows/metadata-agent.yml) · [Run history](https://github.com/xuejinghub/pop-seq-resources/actions/workflows/metadata-agent.yml) · [Daily reports](data/reports/) · [Collector and email setup](tools/harvest/README.md)

GitHub Actions schedules the collector at **01:23 UTC / 北京时间 09:23**. Actual start times can vary. It searches literature and preprints through Europe PMC, PubMed, Crossref, bioRxiv and medRxiv, and looks for deposits through ENA, NCBI SRA and DataCite. Linked repositories and reusable full text supply additional sample and file evidence.

- **Check a run.** Open its summary and the dated Markdown or JSON report. Each source lists pages read, records inspected, outstanding windows and errors. The run artifact includes a SQLite export.
- **Resume collection.** In Actions, choose **PopSeq metadata agent → Run workflow → main → daily**. Each source resumes from saved checkpoints. Use `history` with a date range for a backfill.
- **Email the administrator.** Scheduled runs send the report when SMTP is configured. Missing credentials produce a visible warning and leave the report in the repository. An explicit manual email test reports a failure if settings are incomplete. See the [setup guide](tools/harvest/README.md#启用-github-actions-与邮件).

## Local use

The checked-in website opens directly from disk. To inspect or rebuild from its versioned data, run the following from the repository root with Python 3.10 or newer.

```sh
python3 tools/metadata_agent.py status
python3 tools/metadata_agent.py render
python3 -m unittest discover -s tests
```

Maintainers edit the [curated catalogue](data/catalog.json) and [cohort review table](data/cohort-reviews.tsv). Keep sample counts, their units and source links together. The [collector guide](tools/harvest/README.md) documents source coverage, full-text licensing, queue retries, SQLite export and the optional extraction API. See the [photography credits](https://xuejinghub.github.io/pop-seq-resources/credits.html) for homepage image licences.

For the historical family and recombination search, see the [screening results and worked example](data/search/family-mapping-audit.md) and the [candidate list with PubMed IDs](data/search/family-mapping-hits.tsv).
