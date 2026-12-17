# terraform/modules/s3-data-lake/main.tf
# S3 buckets for the bronze / silver / gold zones and Unity Catalog storage
# (KMS-encrypted, versioned, lifecycle-managed), plus the Databricks workspace
# root bucket. Access is granted by IAM role policies (modules/iam-roles), not
# bucket policies, so this module doesn't depend on role ARNs.

terraform {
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
}

locals {
  # Zone buckets hold lakehouse data; "uc" is the Unity Catalog metastore root.
  zones = toset(["bronze", "silver", "gold", "uc"])
}

data "aws_caller_identity" "current" {}

# ─── KMS KEY for S3 encryption ─────────────────────────────────────────────
resource "aws_kms_key" "datalake" {
  description             = "${var.prefix} data lake CMK"
  deletion_window_in_days = 30
  enable_key_rotation     = true

  # Delegate to IAM: roles get kms:* via their own policies (scoped by
  # kms:ViaService = s3) — see modules/iam-roles.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableIAMPolicies"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      }
    ]
  })

  tags = merge(var.tags, { Name = "${var.prefix}-datalake-kms" })
}

resource "aws_kms_alias" "datalake" {
  name          = "alias/${var.prefix}-datalake"
  target_key_id = aws_kms_key.datalake.key_id
}

# ─── ZONE BUCKETS ──────────────────────────────────────────────────────────
resource "aws_s3_bucket" "zone" {
  for_each = local.zones

  bucket        = "${var.prefix}-datalake-${each.key}-${data.aws_caller_identity.current.account_id}"
  force_destroy = var.environment != "prod"

  tags = merge(var.tags, {
    Name        = "${var.prefix}-datalake-${each.key}"
    DataZone    = each.key
    Environment = var.environment
  })
}

resource "aws_s3_bucket_public_access_block" "zone" {
  for_each = local.zones

  bucket                  = aws_s3_bucket.zone[each.key].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "zone" {
  for_each = local.zones

  bucket = aws_s3_bucket.zone[each.key].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.datalake.arn
    }
    bucket_key_enabled = true
  }
}

# Versioning protects against accidental deletes/overwrites of Delta files.
resource "aws_s3_bucket_versioning" "zone" {
  for_each = local.zones

  bucket = aws_s3_bucket.zone[each.key].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_policy" "zone" {
  for_each = local.zones

  bucket = aws_s3_bucket.zone[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.zone[each.key].arn,
          "${aws_s3_bucket.zone[each.key].arn}/*",
        ]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      }
    ]
  })

  depends_on = [aws_s3_bucket_public_access_block.zone]
}

# ─── LIFECYCLE RULES ───────────────────────────────────────────────────────
resource "aws_s3_bucket_lifecycle_configuration" "bronze" {
  bucket = aws_s3_bucket.zone["bronze"].id

  rule {
    id     = "bronze-tiering"
    status = "Enabled"

    filter {}

    transition {
      days          = 30
      storage_class = "INTELLIGENT_TIERING"
    }

    transition {
      days          = 90
      storage_class = "GLACIER_IR"
    }

    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "silver" {
  bucket = aws_s3_bucket.zone["silver"].id

  rule {
    id     = "silver-tiering"
    status = "Enabled"

    filter {}

    transition {
      days          = 60
      storage_class = "INTELLIGENT_TIERING"
    }

    noncurrent_version_expiration {
      noncurrent_days = 60
    }
  }
}

# ─── CROSS-REGION REPLICATION (optional, prod) ─────────────────────────────
resource "aws_s3_bucket_replication_configuration" "gold_dr" {
  count = var.dr_bucket_arn == null ? 0 : 1

  bucket = aws_s3_bucket.zone["gold"].id
  role   = var.replication_role_arn

  rule {
    id     = "gold-cross-region-dr"
    status = "Enabled"

    filter {}

    delete_marker_replication {
      status = "Disabled"
    }

    destination {
      bucket        = var.dr_bucket_arn
      storage_class = "STANDARD_IA"

      encryption_configuration {
        replica_kms_key_id = var.dr_kms_key_arn
      }
    }

    source_selection_criteria {
      sse_kms_encrypted_objects {
        status = "Enabled"
      }
    }
  }

  depends_on = [aws_s3_bucket_versioning.zone]
}

# ─── DATABRICKS WORKSPACE ROOT BUCKET ──────────────────────────────────────
# DBFS root for the workspace. Databricks' control plane needs access, granted
# with the policy generated by the Databricks provider. SSE-S3, not the CMK.
resource "aws_s3_bucket" "workspace_root" {
  bucket        = "${var.prefix}-workspace-root-${data.aws_caller_identity.current.account_id}"
  force_destroy = var.environment != "prod"
  tags          = merge(var.tags, { Name = "${var.prefix}-workspace-root" })
}

resource "aws_s3_bucket_public_access_block" "workspace_root" {
  bucket                  = aws_s3_bucket.workspace_root.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "workspace_root" {
  bucket = aws_s3_bucket.workspace_root.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

data "databricks_aws_bucket_policy" "workspace_root" {
  bucket = aws_s3_bucket.workspace_root.bucket
}

resource "aws_s3_bucket_policy" "workspace_root" {
  bucket     = aws_s3_bucket.workspace_root.id
  policy     = data.databricks_aws_bucket_policy.workspace_root.json
  depends_on = [aws_s3_bucket_public_access_block.workspace_root]
}
