variable "prefix" {
  description = "Resource naming prefix, e.g. dev-lakehouse"
  type        = string
}

variable "environment" {
  description = "Environment name (dev, staging, prod)"
  type        = string
}

variable "tags" {
  description = "Common resource tags"
  type        = map(string)
  default     = {}
}

variable "dr_bucket_arn" {
  description = "Destination bucket ARN for gold-zone cross-region replication; null disables it"
  type        = string
  default     = null
}

variable "dr_kms_key_arn" {
  description = "KMS key ARN in the DR region for replicated objects"
  type        = string
  default     = null
}

variable "replication_role_arn" {
  description = "IAM role S3 assumes for replication"
  type        = string
  default     = null
}
