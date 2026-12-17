# terraform/modules/unity-catalog/main.tf
# Unity Catalog: metastore (account level), storage credential, external
# locations, and the bronze / silver / gold catalogs and schemas the pipeline
# writes to (see src/lakehouse/tables.py), with group grants.

terraform {
  required_providers {
    databricks = {
      source                = "databricks/databricks"
      version               = "~> 1.40"
      configuration_aliases = [databricks.account, databricks.workspace]
    }
  }
}

# ─── METASTORE (account level) ─────────────────────────────────────────────
# One metastore per region per Databricks account: environments that share an
# account and region should share it (set create_metastore = false and pass
# metastore_id).
resource "databricks_metastore" "main" {
  count    = var.create_metastore ? 1 : 0
  provider = databricks.account

  name          = "${var.prefix}-metastore"
  storage_root  = "s3://${var.unity_catalog_bucket}/metastore"
  region        = var.region
  force_destroy = var.environment != "prod"
}

locals {
  metastore_id = var.create_metastore ? databricks_metastore.main[0].id : var.metastore_id
}

resource "databricks_metastore_assignment" "main" {
  provider     = databricks.account
  metastore_id = local.metastore_id
  workspace_id = var.workspace_id
}

# ─── STORAGE CREDENTIAL & EXTERNAL LOCATIONS ───────────────────────────────
resource "databricks_storage_credential" "s3" {
  provider = databricks.workspace
  name     = "${var.prefix}-s3-credential"

  aws_iam_role {
    role_arn = var.unity_catalog_role_arn
  }

  depends_on = [databricks_metastore_assignment.main]
}

locals {
  zone_buckets = {
    bronze = var.bronze_bucket
    silver = var.silver_bucket
    gold   = var.gold_bucket
  }
}

resource "databricks_external_location" "zone" {
  for_each = local.zone_buckets
  provider = databricks.workspace

  name            = "${var.prefix}-${each.key}"
  url             = "s3://${each.value}/"
  credential_name = databricks_storage_credential.s3.name
  comment         = "${each.key} zone"
}

# Auto Loader reads raw files from the bronze landing area.
resource "databricks_grants" "landing" {
  provider          = databricks.workspace
  external_location = databricks_external_location.zone["bronze"].name

  grant {
    principal  = "data-engineers"
    privileges = ["READ_FILES", "WRITE_FILES"]
  }
}

# ─── CATALOGS & SCHEMAS ────────────────────────────────────────────────────
locals {
  # catalog -> schemas; must match src/lakehouse/tables.py and the model name
  catalogs = {
    bronze = { name = "bronze_catalog", schemas = ["raw"], comment = "Raw ingested data — immutable, append-only" }
    silver = { name = "silver_catalog", schemas = ["conformed"], comment = "Cleaned, conformed data (SCD2 orders, masked PII)" }
    gold   = { name = "gold_catalog", schemas = ["analytics", "ml"], comment = "Business aggregates, ML features and models" }
  }
  schemas = merge([
    for zone, c in local.catalogs : {
      for s in c.schemas : "${zone}.${s}" => { zone = zone, catalog = c.name, schema = s }
    }
  ]...)
}

resource "databricks_catalog" "zone" {
  for_each = local.catalogs
  provider = databricks.workspace

  name         = each.value.name
  comment      = each.value.comment
  storage_root = "s3://${local.zone_buckets[each.key]}/managed"

  depends_on = [databricks_external_location.zone]
}

resource "databricks_schema" "zone" {
  for_each = local.schemas
  provider = databricks.workspace

  catalog_name = databricks_catalog.zone[each.value.zone].name
  name         = each.value.schema
}

# ─── GRANTS ────────────────────────────────────────────────────────────────
locals {
  read  = ["USE_CATALOG", "USE_SCHEMA", "SELECT"]
  write = ["USE_CATALOG", "USE_SCHEMA", "SELECT", "MODIFY", "CREATE_TABLE", "CREATE_MATERIALIZED_VIEW"]
  catalog_grants = {
    bronze = { "data-engineers" = local.write }
    silver = { "data-engineers" = local.write, "data-analysts" = local.read }
    gold = {
      "data-engineers" = local.write
      "data-analysts"  = local.read
      "ml-engineers"   = concat(local.read, ["CREATE_MODEL", "EXECUTE"])
    }
  }
}

resource "databricks_grants" "catalog" {
  for_each = local.catalog_grants
  provider = databricks.workspace

  catalog = databricks_catalog.zone[each.key].name

  dynamic "grant" {
    for_each = each.value
    content {
      principal  = grant.key
      privileges = grant.value
    }
  }

  depends_on = [databricks_schema.zone]
}
