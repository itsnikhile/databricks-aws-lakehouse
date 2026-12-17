variable "prefix" {
  type = string
}

variable "region" {
  type = string
}

variable "databricks_account_id" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "cluster_security_group_id" {
  type = string
}

variable "workspace_root_bucket" {
  type = string
}

variable "cross_account_role_arn" {
  type = string
}
