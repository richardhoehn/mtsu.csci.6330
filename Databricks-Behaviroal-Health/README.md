# CSCI-6330 Databricks Project

**Clinical supervision and mental health treatment use**

How often do Tennessee treatment facilities report supervision-related practices, and how does adult use of mental health treatment vary across the same states? Two 2024 surveys give complementary views. The facility survey describes reported workplace practices. The population survey estimates how many adults received treatment. The project compares Tennessee with its eight neighbors and uses all 50 states and D.C. for the broader comparison.

[CliniWard](https://cliniward.com/) helps clinicians and supervisors record supervision hours, coordinate reviews and approvals, and document progress toward licensure. Supervisor case review and staff education provide context for those workflows. The public surveys do not measure hours toward licensure or CliniWard usage.

## Batch pipeline

![Top-to-bottom pipeline showing SAMHSA ZIP inputs, the Workspace notebook, and the Delta table, notebook plots, and volume PNG outputs](architecture.svg)

1. **Retrieve** the two original ZIPs from SAMHSA over HTTPS, or read staged copies from a Unity Catalog volume. Log the source and SHA-256 fingerprint of each archive.
2. **Extract and validate** the selected CSV member in each ZIP. Check record counts, state keys, and estimate bounds.
3. **Transform** with Spark. Aggregate facilities by state, join to the treatment estimates, and check that all 51 geographies matched.
4. **Publish** the 2024 snapshot as `workspace.default.csci6330_state_comparison`, a managed Delta table. A successful rerun replaces the same snapshot.
5. **Visualize** the published data. The notebook displays two figures and saves both as PNG files in the volume's `figures/` folder.

The [broadcast join diagram](diagrams/broadcast-join.svg) shows how Spark can distribute the small treatment-estimate lookup to join tasks after facility aggregation.

## External data and methodology

| Survey | Unit and scope | How the notebook uses it |
| --- | --- | --- |
| 2024 N-SUMHSS | One record per facility. The prepared CSV preserves all 27,957 records and four source fields. | Select `FOCUS` codes 2 and 3 for mental health or mixed mental health and substance use. Group by `LOCATIONSTATE`. Compute each percentage from yes/no responses to `CASEREV` or `CONTED`, and count skipped or missing responses separately. |
| 2024 NSDUH, state prevalence Table 37 | One estimate per state or D.C. from the civilian, noninstitutionalized adult population aged 18 and older. | Use the past-year treatment percentage and published 95% credible interval. Join on the two-letter state code. |

- **Facility source.** [Prepared reference extract](data/nsumhss_2024_supervision.csv) · [Original archive](data/N-SUMHSS-2024-DS0001-bndl-data-csv_v1.zip) · [Dataset](https://www.samhsa.gov/data/data-we-collect/n-sumhss-national-substance-use-and-mental-health-services-survey/datafiles/2024) · [Codebook](https://www.samhsa.gov/data/system/files/media-puf-file/N-SUMHSS-2024-DS0001-info-codebook_v1.pdf)
- **Treatment source.** [Prepared reference extract](data/nsduh_2024_adult_treatment.csv) · [Original archive](data/2024-nsduh-sae-tables-percent-CSVs.zip) · [Release page](https://www.samhsa.gov/data/report/2023-2024-nsduh-state-prevalence-estimates) · [Published Table 37, PDF pages 74–75](https://www.samhsa.gov/data/sites/default/files/reports/rpt56957/2024-nsduh-sae-tables-percent-csvs/2024-nsduh-sae-tables-percent.pdf#page=74)

The treatment extract uses the `18+` estimate, lower bound, and upper bound columns from `2024-nsduh-sae-excel-tab37.csv`. It drops the U.S. total and Census-region rows, maps state names to postal codes, and stores values in percentage-point units. The release covers 2023–2024 overall, and Table 37 uses **2024** data for this measure.

The facility survey is voluntary and the facility rates are unweighted. NSDUH state estimates are model-based and carry uncertainty. The sources have different denominators and cover different populations. Use the joined table to describe geographic patterns. It cannot establish whether a particular facility practice affects treatment use or whether any state difference is statistically significant.

## Run in Databricks Free Edition

1. Import the [pipeline notebook](CSCI-6330-Databricks-Project.ipynb) into your workspace and select **Serverless**. To keep a prior version's run output, rename that workspace notebook before importing.
2. Select **Run all** with `SOURCE_MODE = "auto"` to attempt the official URLs. The ingestion log names the source used for each ZIP. Use `"online"` to require HTTPS and surface a download failure directly.
3. If HTTPS is blocked, upload **both original ZIPs**, with their original names, directly to **Catalog → workspace → default → csci6330**. Use the [facility ZIP](data/N-SUMHSS-2024-DS0001-bndl-data-csv_v1.zip) and the [treatment ZIP](data/2024-nsduh-sae-tables-percent-CSVs.zip). Leave the archives zipped. Run again in `"staged"` mode to skip the download attempt. Future runs can reuse the same staged files. The project extracts the CSVs inside Databricks in either mode. [Free Edition network limits](https://docs.databricks.com/aws/en/getting-started/free-edition-limitations) · [Volume upload instructions](https://docs.databricks.com/aws/en/volumes/volume-files)
4. Look for **14,882** eligible facility records, **51** matched and published rows, and **9** rows in the Tennessee and neighbors table. Open the published table under **Catalog → workspace → default**, or run this in SQL Editor.

```sql
SELECT state_name, case_review_pct, continuing_ed_pct, adult_treatment_pct
FROM workspace.default.csci6330_state_comparison
WHERE state = 'TN';
```

### Run it as a Lakeflow Job

In **Jobs & Pipelines**, create a Job with one **Notebook** task. Select the pipeline notebook and **Serverless** compute, then use **Run now**. In the run details, open the task output to see the source logs, validation counts, and published table. This is a pinned 2024 release, so an on-demand job is enough to demonstrate orchestration. [Lakeflow Jobs setup](https://docs.databricks.com/aws/en/jobs/configure-job)

## Verified data results

| Tennessee metric | Result |
| --- | --- |
| Supervisor case review | 305 of 314 answering facilities (97.1%) |
| Staff continuing education requirement | 299 of 313 answering facilities (95.5%) |
| Adults receiving mental health treatment in the past year | 25.65%, with a 95% credible interval of 22.04%–29.63% |

Tennessee had the highest reported supervisor case-review share among the nine comparison states. Its adult treatment estimate fell between neighboring Mississippi (18.89%) and Missouri (29.31%), the lowest and highest point estimates in this group. The results and 51 matched rows were reproduced locally from the two CSVs.

## Figures

After the notebook runs, use **Catalog → workspace → default → csci6330 → figures** to download the PNGs. Both figures also appear in the notebook under **Create and save the figures**.

- [Tennessee and neighboring states](diagrams/tennessee-and-neighbors.png) compares facility practices and shows the 95% credible intervals for adult treatment use.
- [State-level scatterplots](diagrams/state-comparison.png) compare both facility practices with adult treatment use across all 50 states and D.C.

## Earlier partition experiment

The [partition and shuffle diagram](diagrams/partition-shuffle.svg) documents the original comparison. Both configurations produced identical counts. The original Databricks run measured a median of **0.649 seconds** for 1 partition and **0.776 seconds** for 8. The initial eight-partition plan added a sort and a shuffle to merge partial counts by state. The pipeline notebook focuses on acquisition, validation, transformation, and publishing.
