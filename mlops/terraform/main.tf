resource "kubernetes_namespace" "mlops" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of" = "selia"
      "selia.io/tier"             = "academic-mlops"
      "managed-by"                = "terraform"
    }
  }
}

resource "kubernetes_config_map" "mlops_config" {
  metadata {
    name      = "selia-mlops-config"
    namespace = kubernetes_namespace.mlops.metadata[0].name
  }

  data = {
    MLFLOW_EXPERIMENT_NAME  = "selia-lead-scoring"
    MLFLOW_REGISTERED_MODEL = "selia-lead-scoring"
    MLFLOW_TRACKING_URI     = "sqlite:////app/mlops/mlruns/mlflow.db"
    MLOPS_PREDICTIONS_DB    = "/app/mlops/state/predictions.db"
  }
}

resource "kubernetes_secret" "mlops_secrets" {
  metadata {
    name      = "selia-mlops-secrets"
    namespace = kubernetes_namespace.mlops.metadata[0].name
  }

  data = {
    MLOPS_API_KEY = var.mlops_api_key
  }

  type = "Opaque"
}

resource "kubernetes_deployment" "mlops_api" {
  metadata {
    name      = "selia-mlops-api"
    namespace = kubernetes_namespace.mlops.metadata[0].name
    labels = {
      app = "selia-mlops-api"
    }
  }

  spec {
    replicas = var.replicas

    selector {
      match_labels = {
        app = "selia-mlops-api"
      }
    }

    template {
      metadata {
        labels = {
          app = "selia-mlops-api"
        }
        annotations = {
          "prometheus.io/scrape" = "true"
          "prometheus.io/port"   = "8090"
          "prometheus.io/path"   = "/metrics"
        }
      }

      spec {
        security_context {
          run_as_non_root = true
          run_as_user     = 10001
        }

        container {
          name              = "mlops-api"
          image             = var.image
          image_pull_policy = "IfNotPresent"

          port {
            container_port = 8090
            name           = "http"
          }

          env_from {
            config_map_ref {
              name = kubernetes_config_map.mlops_config.metadata[0].name
            }
          }

          env_from {
            secret_ref {
              name = kubernetes_secret.mlops_secrets.metadata[0].name
            }
          }

          resources {
            requests = {
              cpu    = "100m"
              memory = "256Mi"
            }
            limits = {
              cpu    = "500m"
              memory = "768Mi"
            }
          }

          liveness_probe {
            http_get {
              path = "/health"
              port = 8090
            }
            initial_delay_seconds = 10
            period_seconds        = 15
          }

          readiness_probe {
            http_get {
              path = "/health"
              port = 8090
            }
            initial_delay_seconds = 5
            period_seconds        = 10
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "mlops_api" {
  metadata {
    name      = "selia-mlops-api"
    namespace = kubernetes_namespace.mlops.metadata[0].name
    labels = {
      app = "selia-mlops-api"
    }
  }

  spec {
    type = "NodePort"
    selector = {
      app = "selia-mlops-api"
    }

    port {
      name        = "http"
      port        = 8090
      target_port = 8090
      node_port   = 30890
    }
  }
}
