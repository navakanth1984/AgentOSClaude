---
date: 2026-12-13
tags: [microsoft-fabric, azure, azure-databricks, migration, oss-audit, repo-harness-audit]
project: "AI-Automation"
source: "Live GitHub API (gh api) + scripts/oss_vet.py, run 2026-12-13"
---

# Fabric / Azure / Azure Databricks open-source repos — evidence-backed audit

## Key Idea

38 candidate repos were checked against the live GitHub API on 2026-12-13: license, age, last push,
archive state, latest release, and contributor count. The house vetter (`scripts/oss_vet.py`) was then run
on each one. Every number below comes from that run. Nothing is from memory. Claims about what a repo
*does* are limited to its own description and the folder listings that were read.

The best migration tools are not in a repo called "migration". `microsoft/fabric-migration` was last
pushed on 2024-04-09. The maintained migration tooling is in **`microsoft/fabric-toolbox`**, under
`tools/` and `accelerators/`.

## Method (reproducible)

```powershell
python scripts/oss_vet.py --json microsoft/fabric-cicd microsoft/fabric-toolbox ...   # house verdicts
gh api repos/<owner>/<repo>/license --jq .content   # read any NOASSERTION license by hand
```

Verdict meanings: **Adopt** = integrate now; **Adopt (scoped)** = only inside the boundary stated;
**Monitor** = trial in `fabric-trial-lab` first; **Skip** = do not depend on it (reference reading at most).

## Details

### 1. Migration to Fabric (assess → convert → load → validate)

| Repo | License | Last push | Release | Contrib | Verdict | Evidence / why |
|---|---|---|---|---|---|---|
| [microsoft/fabric-toolbox](https://github.com/microsoft/fabric-toolbox) | MIT | 2026-11-30 | none (pin a SHA) | 71 | **Adopt** | `tools/` has `FabricDataFactoryMigrationAssistant`, `fabric-assessment-tool`, `Gen2toFabricDW`, `copy-warehouse`, `Lineage_Extractor`. `accelerators/` has `DFG2-migration-accelerator` and `power-bi-to-fabric-data-warehouse-modernization`. A grab-bag with 160 open issues, so judge each tool on its own. |
| [tobymao/sqlglot](https://github.com/tobymao/sqlglot) | MIT | 2026-12-13 | — | 505 | **Adopt** | `sqlglot/dialects/` contains `tsql.py`, `fabric.py`, `spark.py`, `databricks.py`, so it can transpile T-SQL/Synapse into Fabric or Spark SQL. Transpiling does not prove the meaning is unchanged, so pair it with row/aggregate reconciliation tests. |
| [microsoft/DacFx](https://github.com/microsoft/DacFx) | MIT | 2026-12-03 | sdk-2.4.0 (2026-11-30) | 25 | **Adopt** | SqlPackage plus SQL projects: extract schemas from the source and keep the warehouse schema as code. Check whether your Fabric Warehouse target is supported in the SqlPackage docs before you rely on it. |
| [dataplat/dbatools](https://github.com/dataplat/dbatools) | MIT | 2026-12-13 | v2.9.3 (2026-12-12) | 362 | **Adopt** | SQL Server-side inventory and instance migration (PowerShell, fits this Windows box). It is the source-side half of an on-prem SQL → Fabric move. |
| [microsoft/dbt-fabric](https://github.com/microsoft/dbt-fabric) | MIT | 2026-12-08 | v1.12.0 (2026-10-26) | 40 | **Adopt** (if dbt) | dbt adapter for Fabric Warehouse. |
| [microsoft/dbt-fabricspark](https://github.com/microsoft/dbt-fabricspark) | MIT | 2026-12-13 | v1.13.16 (2026-12-12) | 12 | **Adopt** (if dbt) | dbt adapter for Fabric Lakehouse (Spark). |
| [delta-io/delta-rs](https://github.com/delta-io/delta-rs) | Apache-2.0 | 2026-12-13 | rust-v1.1.5 | 347 | **Adopt** | Reads and writes Delta tables from Python without Spark. Good for cheap parity checks between ADB and OneLake copies. |
| [microsoft/fabric-migration](https://github.com/microsoft/fabric-migration) | MIT | **2024-04-09** | none | 4 | **Skip** (read only) | Passes the license check, but has had no push in 978 days. Its `data-warehouse/` and `data-engineering/` scripts are background reading, not a dependency. |
| [Andreas-bersgtedt/SynapseMigrationAnalyzer](https://github.com/Andreas-bersgtedt/SynapseMigrationAnalyzer) | MIT | 2026-05-18 | 4.0.0 | **1** | **Skip** | 3 stars and a single maintainer: bus factor of 1. |

### 2. Fabric CI/CD, IaC and administration

| Repo | License | Last push | Release | Contrib | Verdict | Evidence / why |
|---|---|---|---|---|---|---|
| [microsoft/fabric-cicd](https://github.com/microsoft/fabric-cicd) | MIT | 2026-12-13 | v1.5.0 (2026-12-03) | 47 | **Adopt** (top pick) | The official Python library for deploying workspace items across environments. Released and very active. |
| [microsoft/fabric-cli](https://github.com/microsoft/fabric-cli) | MIT | 2026-12-10 | v1.9.0 (2026-11-04) | 25 | **Adopt** | The official CLI (`fab`), scriptable in pipelines. |
| [microsoft/terraform-provider-fabric](https://github.com/microsoft/terraform-provider-fabric) | MPL-2.0 | 2026-12-11 | v1.16.0 (2026-12-09) | 11 | **Adopt** | IaC for capacities, workspaces and items. MPL-2.0 is file-level copyleft, so using the provider is fine. |
| [microsoft/semantic-link-labs](https://github.com/microsoft/semantic-link-labs) | MIT | 2026-12-06 | 0.19.0 (2026-11-28) | 35 | **Adopt** | Notebook library (sempy_labs) for semantic-model and admin automation inside Fabric. It is still 0.x and has 144 open issues, so pin the version. |
| [TabularEditor/TabularEditor](https://github.com/TabularEditor/TabularEditor) | MIT | 2026-09-11 | 2.29.0 (2026-09-11) | 24 | **Adopt** | Tabular Editor 2: the free CLI and Best Practice Analyzer for semantic models in CI. |
| [dataplat/FabricTools](https://github.com/dataplat/FabricTools) | MIT | 2026-11-10 | v0.34.0 | 13 | **Monitor** | PowerShell admin module from the community. It is pre-1.0, so prefer fabric-cli for anything critical. |
| [microsoft/Analysis-Services](https://github.com/microsoft/Analysis-Services) | MIT | 2026-07-08 | 5.1.20 (2025-11-05) | 25 | **Monitor** | Samples plus ALM Toolkit / BismNormalizer (model diff and merge). Activity is slowing. |
| [pbi-tools/pbi-tools](https://github.com/pbi-tools/pbi-tools) | **AGPL-3.0** | 2026-01-30 | 1.2.0 (2025-01-06) | 5 | **Skip** | `oss_vet` REJECT: copyleft. Fabric Git integration (PBIP/TMDL) now covers most of what it was used for. |

### 3. AI / agent integration (fits the Claude Code workflow)

| Repo | License | Last push | Release | Contrib | Verdict | Evidence / why |
|---|---|---|---|---|---|---|
| [microsoft/mcp](https://github.com/microsoft/mcp) | MIT | 2026-12-12 | Azure.Mcp.Server-3.0.3 | 189 | **Adopt** | Official Azure MCP server. It is already connected in this Claude Code session as `Azure_MCP_Server`. |
| [microsoft/skills-for-fabric](https://github.com/microsoft/skills-for-fabric) | MIT | 2026-12-10 | v0.3.25 | 12 | **Monitor → trial** | Ships `.claude-plugin/`, `.mcp.json`, `skills/` and a `.gitleaks.toml`, so it installs into Claude Code directly. It is v0.x and 298 days old. Check which credentials and scopes its MCP needs before you install it. |
| [microsoft/powerbi-modeling-mcp](https://github.com/microsoft/powerbi-modeling-mcp) | MIT | 2026-12-07 | v1.0.1 | **4** | **Monitor** | 1,331 stars but only 4 contributors. It *writes* to semantic models, so run it read-only or against a dev workspace first. |
| [microsoft/fabric-rti-mcp](https://github.com/microsoft/fabric-rti-mcp) | MIT | 2026-11-21 | 0.6.2 (2026-07-16) | 25 | **Monitor** | MCP for Eventhouse/KQL. Adopt it only if you use Real-Time Intelligence. The last release was 5 months ago. |
| [Azure-Samples/agentic-app-with-fabric](https://github.com/Azure-Samples/agentic-app-with-fabric) | MIT | 2026-08-11 | none | 8 | **Skip** (reference) | Sample app. Read it for patterns but do not depend on it. |
| [microsoft/Ontology-Playground](https://github.com/microsoft/Ontology-Playground) | MIT | 2026-12-10 | none | 31 | **Skip** (learning) | Learning web app for Fabric IQ ontologies. Useful for DP-700-style study, not something to integrate. |

### 4. Azure data services

| Repo | License | Last push | Release | Contrib | Verdict | Evidence / why |
|---|---|---|---|---|---|---|
| [Azure/data-api-builder](https://github.com/Azure/data-api-builder) | MIT | 2026-12-11 | v2.1.7 (2026-11-20) | 88 | **Adopt** (if serving APIs) | REST, GraphQL and MCP endpoints over Azure SQL and other databases. It has 553 open issues, so pin the version. |
| [Azure/Azure-DataFactory](https://github.com/Azure/Azure-DataFactory) | MIT (read by hand) | 2026-10-29 | v1.0 (2015) | 105 | **Adopt** (reference) | `oss_vet` said REVIEW (NOASSERTION). Reading the LICENSE file showed MIT. It is a templates/samples repo, useful for mapping ADF pipelines to Fabric Data Factory. |
| [Azure-Samples/modern-data-warehouse-dataops](https://github.com/Azure-Samples/modern-data-warehouse-dataops) | MIT | 2026-02-25 | — | 71 | **Skip** | **Archived** (`oss_vet` REJECT). The DataOps patterns are still worth reading. |
| [Azure/AzureDatabricksBestPractices](https://github.com/Azure/AzureDatabricksBestPractices) | CC-BY-4.0 | 2023-10-06 | — | 17 | **Skip** | Documentation only, and stale since 2023. |

### 5. Azure Databricks

> **License trap, verified by reading the text.** Every `databricks/*` and `databrickslabs/*` repo
> marked NOASSERTION uses the **Databricks License**, which permits use "solely for the purposes of using the
> Licensed Materials within or connecting to the Databricks Services". These repos are fine on the
> Azure Databricks side. **Do not copy their code into Fabric-only pipelines** (for example, porting DQX
> rules into Fabric notebooks).

| Repo | License | Last push | Release | Contrib | Verdict |
|---|---|---|---|---|---|
| [databricks/databricks-sdk-py](https://github.com/databricks/databricks-sdk-py) | Apache-2.0 | 2026-12-10 | v0.175.0 | 55 | **Adopt** |
| [databricks/mlops-stacks](https://github.com/databricks/mlops-stacks) | Apache-2.0 | 2026-11-13 | v0.5 | 32 | **Adopt** (if ML) |
| [delta-io/delta](https://github.com/delta-io/delta) | Apache-2.0 | 2026-12-12 | v4.5.0 | 515 | **Adopt** (the table format both platforms share) |
| [databricks/cli](https://github.com/databricks/cli) | Databricks License | 2026-12-13 | v1.31.0 | 126 | **Adopt (scoped)**: Asset Bundles on ADB |
| [databricks/terraform-provider-databricks](https://github.com/databricks/terraform-provider-databricks) | Databricks License | 2026-12-09 | v1.147.1 | 274 | **Adopt (scoped)** |
| [databricks/bundle-examples](https://github.com/databricks/bundle-examples) | Databricks License | 2026-10-26 | — | 20 | **Adopt (scoped)**, reference |
| [databrickslabs/ucx](https://github.com/databrickslabs/ucx) | Databricks License | 2026-11-17 | v0.61.0 | 50 | **Adopt (scoped)**: Hive → Unity Catalog migration |
| [databrickslabs/lakebridge](https://github.com/databrickslabs/lakebridge) | Databricks License | 2026-12-11 | v0.17.0 | 41 | **Adopt (scoped)**: migrates *to* Databricks, not to Fabric |
| [databrickslabs/dqx](https://github.com/databrickslabs/dqx) | Databricks License | 2026-12-12 | v0.17.2 | 78 | **Adopt (scoped)** |
| [databrickslabs/migrate](https://github.com/databrickslabs/migrate) | Databricks License | **2023-11-27** | — | 35 | **Skip** (stale) |

## Recommended starter stack by migration path

- **Synapse / SQL Server → Fabric Warehouse:** dbatools (inventory) → DacFx (schema extract) → sqlglot
  (`tsql` → `fabric` transpile) → fabric-toolbox `fabric-assessment-tool` / `copy-warehouse` → reconcile
  with row-count and aggregate checks.
- **ADF / Dataflow Gen2 → Fabric Data Factory:** fabric-toolbox `FabricDataFactoryMigrationAssistant` and
  `DFG2-migration-accelerator`, with Azure-DataFactory templates as the mapping reference.
- **Azure Databricks ↔ Fabric:** keep the data in Delta (delta / delta-rs). Use ucx on the ADB side to get
  tables into Unity Catalog. Linking Fabric to ADB data (OneLake shortcuts / mirroring) is a *product feature,
  not a repo*, so check the current Microsoft Learn docs.
- **Ongoing delivery:** fabric-cicd + fabric-cli + terraform-provider-fabric + Tabular Editor 2 BPA in CI.

## Limits of this audit

- The checks cover repo health and license only. No tool was cloned, installed, or run here, so none of them
  is shown to *work* on your workspace yet. Per the Evidence Rule, trial each Adopt in `fabric-trial-lab`
  before depending on it.
- CI configuration, test suites and mutation gates inside each repo were not inspected.
- Search coverage: GitHub search on "fabric", "fabric migration", "fabric cicd" and "power bi" in the
  microsoft and Azure-Samples orgs, the databrickslabs org, plus known ecosystem repos. Small community repos
  may have been missed.

## Action / Next Steps
- [x] Registered the 17 unscoped Adopt repos in `wiki/oss-tools-registry.json` (category `data`) on 2026-12-13. Not registered: microsoft/mcp (already a desktop-app connector the doctor cannot see) and the Databricks-License repos, which are Adopt (scoped) only.
- [ ] Trial `skills-for-fabric` and `powerbi-modeling-mcp` against a dev workspace only
- [ ] Teach `scripts/oss_vet.py` to recognize the Databricks License as "scoped" instead of REVIEW

