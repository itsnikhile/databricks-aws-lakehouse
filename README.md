# Databricks + AWS Data Lakehouse

[![Lakehouse CI/CD](https://github.com/itsnikhile/databricks-aws-lakehouse/actions/workflows/ci_cd.yml/badge.svg)](https://github.com/itsnikhile/databricks-aws-lakehouse/actions/workflows/ci_cd.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Spark 3.5](https://img.shields.io/badge/Spark-3.5-E25A1C?logo=apachespark&logoColor=white)
![Terraform](https://img.shields.io/badge/IaC-Terraform-7B42BC?logo=terraform&logoColor=white)

A medallion lakehouse on **Databricks + AWS**: one Lakeflow Declarative Pipeline (DLT) takes raw S3 files, AWS DMS change-data-capture and (optionally) Kinesis through **bronze → silver → gold** in Unity Catalog, and a daily job trains an **MLflow churn model** on the gold features. Infrastructure is Terraform; deployment is a Databricks Asset Bundle.

<p align="center">
  <img src="docs/assets/how-it-works.gif" width="900"
       alt="Animated diagram: S3 landing JSON, AWS DMS CDC parquet, CRM CSV and optional Kinesis flow into bronze tables, then silver (deduplicated events, SCD Type 2 orders, PII-masked customers), then gold (daily revenue, customer 360, product performance, ML features), feeding BI/SQL and an MLflow churn model. Governance strip: Unity Catalog, Terraform, Asset Bundle + CI.">
</p>

Interactive architecture page: [docs/architecture.html](docs/architecture.html)

## What's in it

| Layer | Tables | What happens |
|---|---|---|
| **Bronze** `bronze_catalog.raw` | `raw_events`, `raw_cdc_orders`, `raw_customers`, `raw_kinesis_stream`* | Auto Loader ingestion with schema tracking; DMS `Op` codes (`I/U/D`) mapped to `INSERT/UPDATE/DELETE`; source file path from `_metadata` |
| **Silver** `silver_catalog.conformed` | `silver_events`, `silver_orders`, `silver_customers`, `silver_stream_events`* | Typed + enriched events deduplicated within a 1-hour watermark; orders as **SCD Type 2** via `APPLY CHANGES`; customers deduplicated with **PII masked** (`j***@example.com`, `***-***-4567`) and raw PII dropped |
| **Gold** `gold_catalog.analytics` | `gold_daily_revenue`, `gold_customer_360`, `gold_product_performance`, `gold_ml_customer_features` | Revenue and refund KPIs on current SCD2 rows, customer segments and churn flag, monthly product ranking, ML feature table |
| **ML** `gold_catalog.ml` | `customer_churn_classifier` | Gradient-boosted classifier, MLflow tracking, registered in Unity Catalog; versions above an AUC threshold get the `challenger` alias |

\* only when `kinesis_stream_name` is set.

Data quality is enforced with DLT expectations (drop invalid IDs, event types and CDC operations; warn on negative values and missing countries).

## Design notes

- **Logic lives in a tested package.** All transformations are plain PySpark functions in [`src/lakehouse/`](src/lakehouse); the files in `databricks/pipelines/` are thin DLT wrappers. Unit tests run the real functions on local Spark — including a Structured Streaming test of the watermark dedup — plus a test that loads each pipeline file against a stub `dlt` module to check its table names, SCD2 settings and partitions.
- **One pipeline, fully qualified names.** Bronze, silver and gold are separate Unity Catalog catalogs written by a single pipeline, so cross-layer reads use `catalog.schema.table` rather than `dlt.read("short_name")`.
- **No label leakage.** Churn is defined as `days_since_last_order > 90`, so that column is excluded from the model's features, and a guard in `lakehouse.churn` fails if it's added back.

## Repository layout

```
databricks-aws-lakehouse/
├── src/lakehouse/            # transforms.py, churn.py, tables.py — the tested logic
├── databricks/pipelines/     # bronze / silver / gold DLT wrappers (one pipeline)
├── mlflow/train_churn_model.py
├── databricks.yml            # Asset Bundle: pipeline + daily refresh → train job
├── terraform/
│   ├── modules/
│   │   ├── networking/       # VPC, private subnets, S3 endpoint, cluster SG
│   │   ├── iam-roles/        # cross-account role, instance profile, UC role
│   │   ├── s3-data-lake/     # zone + UC buckets (KMS, versioning, lifecycle), workspace root
│   │   ├── workspace/        # account level: credentials, storage, network, workspace
│   │   ├── workspace-config/ # in workspace: cluster policies, pool, groups, instance profile
│   │   └── unity-catalog/    # metastore, storage credential, external locations, catalogs, grants
│   └── environments/dev/
├── tests/unit/               # 39 tests, local PySpark
└── .github/workflows/ci_cd.yml
```

## Getting started

**Prerequisites:** AWS account, Databricks account (Premium or above) with an account-level service principal, Terraform ≥ 1.6, Databricks CLI ≥ 0.218, Python 3.11, Java 17 for local tests.

```bash
git clone https://github.com/itsnikhile/databricks-aws-lakehouse.git
cd databricks-aws-lakehouse
pip install -r requirements-dev.txt
make test                      # 39 unit tests on local Spark, coverage gate 90%
```

**1. Infrastructure (dev)**

```bash
cp .env.example .env           # fill in, then: set -a; source .env; set +a
cd terraform/environments/dev  # set your state bucket in the backend block first
terraform init && terraform plan && terraform apply
```

Terraform authenticates to Databricks with the account service principal (`DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET`). One Unity Catalog metastore is allowed per region per account — if you already have one, set `create_metastore = false` and pass `metastore_id`.

**2. Pipelines and jobs**

```bash
export DATABRICKS_HOST=$(terraform -chdir=terraform/environments/dev output -raw workspace_url)
databricks bundle deploy -t dev --var aws_account_id=<your-aws-account-id>
databricks bundle run daily_refresh -t dev   # refresh bronze→gold, then train the model
```

Drop files into `s3://dev-lakehouse-datalake-bronze-<account>/landing/{events,cdc/orders,crm/customers}/` and the next refresh picks them up.

## CI

GitHub Actions on every PR:

- **Lint:** `ruff` and `black`.
- **Unit tests:** run on local PySpark with Java 17.
- **Terraform:** `terraform fmt -check`, then `terraform init -backend=false` and `terraform validate`. No cloud credentials needed.
- **Bundle validation:** only runs when `DATABRICKS_DEV_HOST` / `DATABRICKS_DEV_TOKEN` secrets are configured.
- **Deploy to dev on `main`:** opt-in, with the repository variable `DEPLOY_ENABLED=true`.

## Security

- Data buckets are KMS-encrypted (CMK, key rotation), versioned, block all public access, and deny non-TLS requests.
- The workspace runs in a customer-managed VPC with private subnets.
- Clusters reach S3 through a scoped instance profile; Unity Catalog uses its own role with external locations per zone.
- Raw PII stays in bronze. Silver and gold carry masked values only, and analysts get read access to silver and gold catalogs only.

## Roadmap

- Staging and prod Terraform environments (the modules are environment-agnostic; only `dev` is wired up)
- Integration test that runs the pipeline in a dev workspace on sample data
- Model serving endpoint for the `champion` alias

## License

[MIT](LICENSE)
