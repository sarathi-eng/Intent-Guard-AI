variable "kubeconfig_path" {
  type        = string
  description = "Path to kubeconfig"
  default     = "~/.kube/config"
}

variable "namespace" {
  type        = string
  description = "Kubernetes namespace"
  default     = "intentguard"
}

variable "release_name" {
  type        = string
  description = "Helm release name"
  default     = "intentguard"
}

variable "image_repo" {
  type        = string
  description = "Base image repo name (without -service suffix)"
}

variable "image_tag" {
  type        = string
  description = "Image tag"
}
