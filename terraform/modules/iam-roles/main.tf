# terraform/modules/iam-roles/main.tf
# IAM roles for a customer-managed-VPC Databricks workspace on AWS:
#   - cross-account role: assumed by the Databricks control plane to launch clusters
#   - instance profile:   attached to clusters for S3 / KMS / Kinesis access
#   - Unity Catalog role: used by UC storage credentials for governed S3 access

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

data "aws_caller_identity" "current" {}

locals {
  account_id      = data.aws_caller_identity.current.account_id
  datalake_bucket = "arn:aws:s3:::${var.prefix}-datalake-*"
  uc_role_name    = "${var.prefix}-uc-access"
}

# ─── INSTANCE PROFILE (cluster data access) ────────────────────────────────
data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "instance_profile" {
  name               = "${var.prefix}-cluster-data-access"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
  tags               = var.tags
}

data "aws_iam_policy_document" "data_access" {
  statement {
    sid       = "ListDatalakeBuckets"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [local.datalake_bucket]
  }

  statement {
    sid       = "ReadWriteDatalakeObjects"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.datalake_bucket}/*"]
  }

  statement {
    sid       = "UseDatalakeKmsKeyViaS3"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com"]
    }
  }

  statement {
    sid = "ReadKinesisStreams"
    actions = [
      "kinesis:DescribeStream",
      "kinesis:DescribeStreamSummary",
      "kinesis:GetRecords",
      "kinesis:GetShardIterator",
      "kinesis:ListShards",
    ]
    resources = ["arn:aws:kinesis:${var.region}:${local.account_id}:stream/${var.prefix}-*"]
  }
}

resource "aws_iam_role_policy" "data_access" {
  name   = "${var.prefix}-cluster-data-access"
  role   = aws_iam_role.instance_profile.id
  policy = data.aws_iam_policy_document.data_access.json
}

resource "aws_iam_instance_profile" "this" {
  name = "${var.prefix}-cluster-data-access"
  role = aws_iam_role.instance_profile.name
}

# ─── CROSS-ACCOUNT ROLE (Databricks control plane) ─────────────────────────
data "databricks_aws_assume_role_policy" "cross_account" {
  external_id = var.databricks_account_id
}

data "databricks_aws_crossaccount_policy" "this" {
  # Lets Databricks pass the instance profile role to the clusters it launches.
  pass_roles = [aws_iam_role.instance_profile.arn]
}

resource "aws_iam_role" "cross_account" {
  name               = "${var.prefix}-crossaccount"
  assume_role_policy = data.databricks_aws_assume_role_policy.cross_account.json
  tags               = var.tags
}

resource "aws_iam_role_policy" "cross_account" {
  name   = "${var.prefix}-crossaccount"
  role   = aws_iam_role.cross_account.id
  policy = data.databricks_aws_crossaccount_policy.this.json
}

# ─── UNITY CATALOG ROLE ────────────────────────────────────────────────────
data "databricks_aws_unity_catalog_assume_role_policy" "uc" {
  aws_account_id = local.account_id
  role_name      = local.uc_role_name
  external_id    = var.databricks_account_id
}

data "aws_iam_policy_document" "uc_access" {
  statement {
    sid       = "ListDatalakeBuckets"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"]
    resources = [local.datalake_bucket]
  }

  statement {
    sid = "ReadWriteDatalakeObjects"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:AbortMultipartUpload",
      "s3:ListMultipartUploadParts",
    ]
    resources = ["${local.datalake_bucket}/*"]
  }

  statement {
    sid       = "UseDatalakeKmsKeyViaS3"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey*", "kms:DescribeKey"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com"]
    }
  }

  statement {
    sid       = "SelfAssume" # required by Unity Catalog storage credentials
    actions   = ["sts:AssumeRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/${local.uc_role_name}"]
  }
}

resource "aws_iam_role" "unity_catalog" {
  name               = local.uc_role_name
  assume_role_policy = data.databricks_aws_unity_catalog_assume_role_policy.uc.json
  tags               = var.tags
}

resource "aws_iam_role_policy" "unity_catalog" {
  name   = local.uc_role_name
  role   = aws_iam_role.unity_catalog.id
  policy = data.aws_iam_policy_document.uc_access.json
}
