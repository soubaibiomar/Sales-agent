variable "kubeconfig_path" {
  description = "Path to kubeconfig file (e.g. ~/.kube/config for kind cluster)"
  type        = string
  default     = "~/.kube/config"
}

variable "kube_context" {
  description = "Kubernetes context targeting the local kind cluster"
  type        = string
  default     = "kind-selia-mlops-lab"
}

variable "namespace" {
  description = "Dedicated Terraform-owned Kubernetes namespace (isolated from kubectl-managed selia-mlops)"
  type        = string
  default     = "selia-mlops-tf"
}

variable "image" {
  description = "Container image for the Selia MLOps FastAPI service"
  type        = string
  default     = "selia-mlops-api:1.0.0"
}

variable "replicas" {
  description = "Number of API replicas"
  type        = number
  default     = 1
}

variable "mlops_api_key" {
  description = "Runtime API key injected into Kubernetes Secret (supply via TF_VAR_mlops_api_key)"
  type        = string
  sensitive   = true
}
