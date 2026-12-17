# terraform/environments/dev/main.tf

terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.40"
    }
  }

  # Fill in your state bucket, or run `terraform init -backend=false` to validate.
  backend "s3" {
    bucket         = "your-terraform-state-bucket"
    key            = "databricks-lakehouse/dev/terraform.tfstate"
    region         = "us-east-1"
    encrypt        = true
    dynamodb_table = "terraform-state-lock"
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = local.tags
  }
}

# Account-level provider: workspaces, metastore. Auth via DATABRICKS_CLIENT_ID /
# DATABRICKS_CLIENT_SECRET (account service principal, OAuth).
provider "databricks" {
  alias      = "account"
  host       = "https://accounts.cloud.databricks.com"
  account_id = var.databricks_account_id
}

# Workspace-level provider: everything inside the new workspace (same OAuth SP).
provider "databricks" {
  alias = "workspace"
  host  = module.workspace.workspace_url
}

locals {
  prefix      = "dev-lakehouse"
  environment = "dev"
  tags = {
    Environment = local.environment
    Project     = "databricks-lakehouse"
    ManagedBy   = "terraform"
  }
}

# ─── NETWORKING ────────────────────────────────────────────────────────────
module "networking" {
  source = "../../modules/networking"

  prefix             = local.prefix
  region             = var.aws_region
  vpc_cidr           = "10.10.0.0/16"
  availability_zones = var.availability_zones
  tags               = local.tags
}

# ─── IAM ROLES ─────────────────────────────────────────────────────────────
module "iam" {
  source    = "../../modules/iam-roles"
  providers = { databricks = databricks.account }

  prefix                = local.prefix
  region                = var.aws_region
  databricks_account_id = var.databricks_account_id
  tags                  = local.tags
}

# ─── S3 DATA LAKE ──────────────────────────────────────────────────────────
module "s3" {
  source    = "../../modules/s3-data-lake"
  providers = { databricks = databricks.account }

  prefix      = local.prefix
  environment = local.environment
  tags        = local.tags
}

# ─── DATABRICKS WORKSPACE (account level) ──────────────────────────────────
module "workspace" {
  source    = "../../modules/workspace"
  providers = { databricks = databricks.account }

  prefix                    = local.prefix
  region                    = var.aws_region
  databricks_account_id     = var.databricks_account_id
  vpc_id                    = module.networking.vpc_id
  private_subnet_ids        = module.networking.private_subnet_ids
  cluster_security_group_id = module.networking.databricks_cluster_sg_id
  workspace_root_bucket     = module.s3.workspace_bucket_name
  cross_account_role_arn    = module.iam.cross_account_role_arn
}

# ─── WORKSPACE CONFIGURATION (workspace level) ─────────────────────────────
module "workspace_config" {
  source    = "../../modules/workspace-config"
  providers = { databricks = databricks.workspace }

  prefix               = local.prefix
  instance_profile_arn = module.iam.instance_profile_arn
}

# ─── UNITY CATALOG ─────────────────────────────────────────────────────────
module "unity_catalog" {
  source = "../../modules/unity-catalog"
  providers = {
    databricks.account   = databricks.account
    databricks.workspace = databricks.workspace
  }

  prefix                 = local.prefix
  environment            = local.environment
  region                 = var.aws_region
  workspace_id           = module.workspace.workspace_id
  unity_catalog_bucket   = module.s3.unity_catalog_bucket_name
  bronze_bucket          = module.s3.bronze_bucket_name
  silver_bucket          = module.s3.silver_bucket_name
  gold_bucket            = module.s3.gold_bucket_name
  unity_catalog_role_arn = module.iam.unity_catalog_role_arn

  depends_on = [module.workspace_config] # grants reference its groups
}
