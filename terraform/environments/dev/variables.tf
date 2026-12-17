variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "availability_zones" {
  description = "Two or more AZs for the workspace subnets"
  type        = list(string)
  default     = ["us-east-1a", "us-east-1b"]
}

variable "databricks_account_id" {
  description = "Databricks account ID (from the account console)"
  type        = string
}
