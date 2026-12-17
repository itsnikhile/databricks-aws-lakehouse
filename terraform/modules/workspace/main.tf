# terraform/modules/workspace/main.tf
# Databricks workspace in a customer-managed VPC.
# Account-level resources only: use with the account-level provider
# (host = https://accounts.cloud.databricks.com). In-workspace configuration
# lives in modules/workspace-config.

terraform {
  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.40"
    }
  }
}

# ─── DATABRICKS WORKSPACE ──────────────────────────────────────────────────
resource "databricks_mws_networks" "main" {
  account_id         = var.databricks_account_id
  network_name       = "${var.prefix}-network"
  vpc_id             = var.vpc_id
  subnet_ids         = var.private_subnet_ids
  security_group_ids = [var.cluster_security_group_id]
}

resource "databricks_mws_storage_configurations" "main" {
  account_id                 = var.databricks_account_id
  storage_configuration_name = "${var.prefix}-storage"
  bucket_name                = var.workspace_root_bucket
}

resource "databricks_mws_credentials" "main" {
  account_id       = var.databricks_account_id
  credentials_name = "${var.prefix}-credentials"
  role_arn         = var.cross_account_role_arn
}

resource "databricks_mws_workspaces" "main" {
  account_id     = var.databricks_account_id
  workspace_name = "${var.prefix}-workspace"
  aws_region     = var.region

  credentials_id           = databricks_mws_credentials.main.credentials_id
  storage_configuration_id = databricks_mws_storage_configurations.main.storage_configuration_id
  network_id               = databricks_mws_networks.main.network_id
}
