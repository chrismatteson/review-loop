terraform {
  required_version = ">= 1.0"
}

variable "unused" {
  type = string
}

variable "name" {
  type    = string
  default = "demo"
}

output "name" {
  value = var.name
}
