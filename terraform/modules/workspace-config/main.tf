# terraform/modules/workspace-config/main.tf
# Configuration inside the workspace: cluster policies, instance pool, groups,
# instance profile. Use with a workspace-level provider (host = workspace URL).

terraform {
  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.40"
    }
  }
}

# ─── CLUSTER POLICY: Standard ETL ──────────────────────────────────────────
resource "databricks_cluster_policy" "etl" {
  name = "${var.prefix}-etl-policy"

  definition = jsonencode({
    "spark_version" : {
      "type" : "allowlist",
      "values" : ["14.3.x-scala2.12", "15.4.x-scala2.12"],
      "defaultValue" : "15.4.x-scala2.12"
    },
    "node_type_id" : {
      "type" : "allowlist",
      "values" : ["r5.xlarge", "r5.2xlarge", "r5.4xlarge", "m5.xlarge", "m5.2xlarge"]
    },
    "autotermination_minutes" : {
      "type" : "fixed",
      "value" : 30
    },
    "aws_attributes.availability" : {
      "type" : "fixed",
      "value" : "SPOT_WITH_FALLBACK"
    },
    "aws_attributes.spot_bid_price_percent" : {
      "type" : "fixed",
      "value" : 100
    }
  })
}

# ─── CLUSTER POLICY: Interactive / Analyst ─────────────────────────────────
resource "databricks_cluster_policy" "interactive" {
  name = "${var.prefix}-interactive-policy"

  definition = jsonencode({
    "spark_version" : {
      "type" : "allowlist",
      "values" : ["14.3.x-scala2.12", "15.4.x-scala2.12"],
      "defaultValue" : "15.4.x-scala2.12"
    },
    "node_type_id" : {
      "type" : "allowlist",
      "values" : ["m5.xlarge", "m5.2xlarge", "r5.xlarge"]
    },
    "autotermination_minutes" : {
      "type" : "range",
      "minValue" : 10,
      "maxValue" : 120,
      "defaultValue" : 30
    },
    "num_workers" : {
      "type" : "range",
      "minValue" : 1,
      "maxValue" : 10
    }
  })
}

# ─── INSTANCE POOL ─────────────────────────────────────────────────────────
resource "databricks_instance_pool" "main" {
  instance_pool_name = "${var.prefix}-pool"
  min_idle_instances = 1
  max_capacity       = 20

  aws_attributes {
    availability           = "SPOT" # pools accept SPOT or ON_DEMAND only
    zone_id                = "auto"
    spot_bid_price_percent = 100
  }

  node_type_id                          = "m5.xlarge"
  idle_instance_autotermination_minutes = 15
}

# ─── GROUPS ────────────────────────────────────────────────────────────────
# Referenced by the Unity Catalog grants (modules/unity-catalog).
resource "databricks_group" "data_engineers" {
  display_name = "data-engineers"
}

resource "databricks_group" "data_analysts" {
  display_name = "data-analysts"
}

resource "databricks_group" "ml_engineers" {
  display_name = "ml-engineers"
}

# ─── INSTANCE PROFILE ──────────────────────────────────────────────────────
# Registers the IAM instance profile so clusters can read the landing zone and
# Kinesis. (Secrets: Databricks secret scopes on AWS are Databricks-backed —
# Azure Key Vault-backed scopes, used here before, don't exist on AWS.)
resource "databricks_instance_profile" "data_access" {
  instance_profile_arn = var.instance_profile_arn
}
