variable "prefix" {
  type = string
}

variable "environment" {
  type = string
}

variable "region" {
  type = string
}

variable "workspace_id" {
  type = string
}

variable "create_metastore" {
  description = "Create a metastore (false: reuse metastore_id)"
  type        = bool
  default     = true
}

variable "metastore_id" {
  description = "Existing metastore ID when create_metastore = false"
  type        = string
  default     = null
}

variable "unity_catalog_bucket" {
  type = string
}

variable "bronze_bucket" {
  type = string
}

variable "silver_bucket" {
  type = string
}

variable "gold_bucket" {
  type = string
}

variable "unity_catalog_role_arn" {
  type = string
}
