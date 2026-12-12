output "namespace" {
  description = "Provisioned Kubernetes namespace"
  value       = kubernetes_namespace.mlops.metadata[0].name
}

output "service_name" {
  description = "Kubernetes Service name for Selia MLOps API"
  value       = kubernetes_service.mlops_api.metadata[0].name
}

output "nodeport_endpoint" {
  description = "Local kind endpoint mapped to Terraform NodePort 30891"
  value       = "http://127.0.0.1:8096"
}
