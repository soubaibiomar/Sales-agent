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
          fs_group        = 10001
        }

        init_container {
          name              = "bootstrap-model-artifacts"
          image             = var.image
          image_pull_policy = "IfNotPresent"
          command = [
            "sh",
            "-c",
            "python -m selia_mlops.data.generator && python -m selia_mlops.features.store && python -m selia_mlops.training.pipeline"
          ]

          env_from {
            config_map_ref {
              name = kubernetes_config_map.mlops_config.metadata[0].name
            }
          }

          volume_mount {
            name       = "mlops-data"
            mount_path = "/app/mlops/data"
          }
          volume_mount {
            name       = "mlops-mlruns"
            mount_path = "/app/mlops/mlruns"
          }
          volume_mount {
            name       = "mlops-feast"
            mount_path = "/app/mlops/feature_repo/data"
          }
          volume_mount {
            name       = "mlops-reports"
            mount_path = "/app/mlops/reports"
          }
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

          volume_mount {
            name       = "mlops-data"
            mount_path = "/app/mlops/data"
          }
          volume_mount {
            name       = "mlops-mlruns"
            mount_path = "/app/mlops/mlruns"
          }
          volume_mount {
            name       = "mlops-feast"
            mount_path = "/app/mlops/feature_repo/data"
          }
          volume_mount {
            name       = "mlops-state"
            mount_path = "/app/mlops/state"
          }
          volume_mount {
            name       = "mlops-reports"
            mount_path = "/app/mlops/reports"
          }

          resources {
            requests = {
              cpu    = "100m"
              memory = "256Mi"
            }
            limits = {
              cpu    = "500m"
              memory = "1Gi"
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
              path = "/ready"
              port = 8090
            }
            initial_delay_seconds = 5
            period_seconds        = 10
          }
        }

        volume {
          name = "mlops-data"
          empty_dir {}
        }
        volume {
          name = "mlops-mlruns"
          empty_dir {}
        }
        volume {
          name = "mlops-feast"
          empty_dir {}
        }
        volume {
          name = "mlops-state"
          empty_dir {}
        }
        volume {
          name = "mlops-reports"
          empty_dir {}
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
      node_port   = 30891
    }
  }
}
