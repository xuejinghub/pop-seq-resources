# PopSeq Atlas

[Website](https://xuejinghub.github.io/pop-seq-resources/) · [Version 0.1](https://github.com/xuejinghub/pop-seq-resources/releases/tag/v0.1)

A bilingual directory of population and pedigree sequencing datasets. Open `index.html` for English or `zh/index.html` for Chinese. The language selector opens the corresponding page and retains catalogue search and filters. Pages, image credits and file manifests are served locally. Study and archive links lead to the external publishers.

## GitHub Pages

Extract the contents of the distribution ZIP into the root of the GitHub repository. Include `.nojekyll`. Under **Settings → Pages**, select **Deploy from a branch**, the branch containing these files, and **/ (root)**. The site uses relative links and supports project URLs such as `https://<owner>.github.io/pop-seq-resources/`.

## Updating the directory

Edit `data/catalog.json` for study metadata. Chinese text is stored in the main record and the corresponding English text in `en`. Each source has one URL and two labels. Records can belong to both the population and pedigree views. Study counts retain their units, such as individuals, families, accessions or runs. The public VCF flag requires a study or archive release; locally derived calls alone do not qualify.

Public manifests are in `data/files/`. When adding one, update the matching count in the JSON record. Photo credits, source URLs and licences for the homepage are in `data/photos.json` and are rendered on each language edition’s photography page.

Regenerate both editions and their downloadable TSV catalogues with Python 3:

```sh
python3 tools/build.py
```

Lab quotations appear in the original English in both editions and link directly to the official lab pages.

## Metadata registry and daily collection

The repository also contains a normalized, Git-versioned [metadata registry](data/registry/manifest.json). The [literature and sequencing pages](discoveries.html) expose discovered papers, preprints, study records, sample evidence and run/file manifests. Records have stable URLs and machine-readable JSON. See the [collector and email setup guide](tools/harvest/README.md) for backfills, scheduling, supported repositories, full-text licences and the optional extraction API.

## Sampling atlas and species tree

The sampling atlas links source-reported localities to cohort records and places reported coordinates on an optional Natural Earth physical land layer. Filtered localities can be downloaded as TSV. The species tree connects named taxa to cohorts, publications and their sampling records. Its default view uses study-listed names. Archive-listed taxa can be included with the evidence selector. The Open Tree of Life reference (opentree16.1, OTT 3.7draft3) is stored in `data/explorer/`. Branch lengths do not represent time or genetic distance.

To browse the v0.1 snapshot offline, extract `PopSeq-Atlas-v0.1-offline.zip` from the release and open `PopSeq-Atlas/index.html` or `PopSeq-Atlas/zh/index.html`. Original archive and publication links require internet access. To refresh the site from the checked-out metadata, run `python3 tools/metadata_agent.py render`. This also refreshes the explorer data in `data/datasets/`.
