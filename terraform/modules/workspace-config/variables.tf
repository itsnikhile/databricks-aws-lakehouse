variable "prefix" {
  type = string
}

variable "instance_profile_arn" {
  description = "IAM instance profile ARN to register for clusters"
  type        = string
}
