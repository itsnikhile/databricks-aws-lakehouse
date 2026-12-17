variable "prefix" {
  description = "Resource naming prefix, e.g. dev-lakehouse"
  type        = string
}

variable "region" {
  description = "AWS region"
  type        = string
}

variable "databricks_account_id" {
  description = "Databricks account ID (used as the STS external ID)"
  type        = string
}

variable "tags" {
  description = "Common resource tags"
  type        = map(string)
  default     = {}
}
