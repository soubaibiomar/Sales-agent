# Guide de Démonstration Professeur — Selia MLOps & DevOps Académique

> **Projet :** Selia (Sales AI Management Platform)  
> **Branche :** `feat/academic-mlops-devops`  
> **Nature :** Module additif (`mlops/`) intégré à l'architecture existante sans remplacer PostgreSQL, Redis, MinIO, FastAPI, Ollama, RAG, ni l'écosystème de 18 agents.  
> **Données :** Tous les jeux de données utilisés pour la démonstration académique sont **SYNTHÉTIQUES** et reproductibles (graine fixe `seed=42`).

---

## 1. Objectif Métier de Selia

**Selia** est une plateforme SaaS multi-tenant de gestion commerciale augmentée par l'IA (CRM, devis, approbations, commandes, facturation marocaine TVA 20 %, stocks, logistique, support, omnicanal WhatsApp/Email/Web et agents vocaux).

Le module académique MLOps ajoute trois capacités prédictives gouvernées de bout en bout :
1. **Scoring de conversion des leads (`selia-lead-scoring`)** : probabilité de gain d'une opportunité commerciale (classification binaire, données CRM synthétiques).
2. **Prévision des ventes (`selia-sales-forecasting`)** : chiffre d'affaires journalier en MAD (régression, séparation chronologique stricte 70/15/15).
3. **Prédiction de churn client (`selia-customer-churn`)** : risque de départ B2B à 30 jours sur fenêtre d'observation de 90 jours (classification binaire).

---

## 2. Architecture Existante vs Nouvelle Architecture MLOps

```mermaid
flowchart LR
    subgraph SeliaCore["Selia Core (Inchangé — Local-First)"]
        FE["Frontend Selia<br/>(Carbon/Lime + MLOps Lab)"]
        API["FastAPI Core (:8000)"]
        PG["PostgreSQL 16 + RLS"]
        RD["Redis 7"]
        MO["MinIO S3"]
        OL["Ollama Qwen3.5 4B/9B"]
        FE --> API
        API --> PG
        API --> RD
        API --> MO
        API --> OL
    end

    subgraph AcademicMLOps["Module Additif Académique (mlops/)"]
        DVC["DVC + Stockage Local<br/>(.dvc_storage)"]
        PAN["Pandera Contracts"]
        FST["Feast Feature Store<br/>(Parquet Offline + SQLite Online)"]
        PRF["Prefect 3 Orchestration"]
        MLF["MLflow Tracking & Registry<br/>(:5050, SHA-256 Integrity)"]
        MAPI["FastAPI MLOps API (:8090)<br/>X-API-Key + X-Tenant-ID"]
        SQL["SQLite WAL<br/>Prediction History"]
        EVD["Evidently + PSI/KS/Chi2<br/>& Delayed Ground Truth"]
        PRM["Prometheus (:9091)"]
        GRF["Grafana (:3030)"]

        DVC --> PAN --> FST
        PRF --> PAN
        PRF --> MLF
        FST --> MAPI
        MLF --> MAPI
        MAPI --> SQL
        SQL --> EVD
        MAPI --> PRM --> GRF
    end

    FE -. "HTTP JSON + X-API-Key" .-> MAPI
```

### Architecture DevOps, Conteneurs & IaC

```mermaid
flowchart TD
    GIT["Git / GitHub<br/>(feat/academic-mlops-devops)"] --> GHA["GitHub Actions<br/>(academic-mlops.yml)"]
    GHA --> TEST["pytest + Pandera + Drift + Build + TF Validate"]
    GIT --> DC["Docker Compose<br/>(selia-mlops-net: 8090/5050/9091/3030)"]
    GIT --> KIND["Kubernetes local via kind<br/>(cluster: selia-mlops-lab)"]
    KIND --> K8S["kubectl -> Namespace selia-mlops<br/>(NodePort 30890 -> :8095)"]
    KIND --> TF["Terraform -> Namespace selia-mlops-tf<br/>(NodePort 30891 -> :8096)"]
```

---

## 3. Parcours de Démonstration Pas-à-Pas (24 Points)

### Démarrage et Arrêt en Une Commande
```powershell
# Démarrage ordonné de la stack académique (préserve les volumes)
.\mlops\scripts\start_demo.ps1

# Arrêt propre (conserve MLflow, SQLite, Feast, Grafana)
.\mlops\scripts\stop_demo.ps1
```

### Étapes de la Démonstration devant le Professeur

1. **Préparation des données (Pandas)** : `mlops/src/selia_mlops/data/generator.py` génère 1 800 leads CRM synthétiques multi-tenant (`tenant-atlas`, `tenant-acme`) avec séparation stratifiée stricte **60 % train / 20 % validation / 20 % test** (zéro chevauchement de `lead_id`).
2. **Validation de schéma (Pandera)** : `mlops/src/selia_mlops/data/validation.py` valide bornes numériques, types, catégories autorisées et absence de fuite entre splits.
3. **Versionnement des données (DVC + stockage local)** :
   ```powershell
   cd mlops
   dvc repro
   dvc push
   ```
   Démonstration V1 -> V2 (empreintes SHA-256 distinctes) -> restauration exacte de V1 via `dvc pull --force`.
4. **Feature Store (Feast)** : `mlops/feature_repo/features.py` définit l'entité `lead` et la `FeatureView` `lead_commercial_features` (incluant `tenant_id` pour l'isolation). `feast apply` + `materialize` chargent le store en ligne SQLite ; `/predict/by-lead` récupère les features en ligne filtrées par tenant.
5. **Entraînement & Comparaison de Baselines (scikit-learn)** : `mlops/src/selia_mlops/training/pipeline.py` compare 4 modèles (`DummyClassifier`, `LogisticRegression`, `RandomForestClassifier`, `GradientBoostingClassifier`) avec prétraitement ajusté **uniquement sur `train`**, sélection stricte sur `validation`, et évaluation finale sur `test` jamais vu.
6. **Suivi & Registre de Modèles (MLflow `:5050`)** : Ouvrir `http://127.0.0.1:5050` pour montrer les 3 expériences (`selia-lead-scoring`, `selia-sales-forecasting`, `selia-customer-churn`), hyperparamètres, métriques, artefacts et versions enregistrées avec empreinte `artifact_sha256`.
7. **Promotion & Rollback** :
   - Promotion conditionnée par un seuil qualité (`val_roc_auc >= 0.72`, `val_f1 >= 0.65`) vers l'alias `@champion` (l'ancien champion passe en `@previous-champion`).
   - Rollback authentifié via `X-Admin-Key` sur `POST /model/rollback` : le modèle servi par FastAPI bascule immédiatement vers la version précédente avec journal d'audit.
8. **Inférence FastAPI (`:8090`), Sécurité Multi-Tenant & SQLite WAL** :
   - Requête sans `X-API-Key` -> `HTTP 401`.
   - Clés liées par tenant (`MLOPS_TENANT_API_KEYS`) : toute tentative d'usurpation via `X-Tenant-ID` est bloquée (`HTTP 403`).
   - Endpoints administratifs (`/model/promote`, `/model/rollback`, `/monitoring/drift/simulate`) : fail-closed (`HTTP 503` si `MLOPS_ADMIN_API_KEY` absent, `HTTP 403` pour une clé tenant ordinaire).
   - Prédictions `lead_scoring`, `sales_forecasting` et `customer_churn` servies via `ModelRuntime` en cache (médiane `< 7 ms`) et journalisées dans SQLite WAL avec `Idempotency-Key` sans doublon.
9. **Orchestration (Prefect 3)** : `mlops/src/selia_mlops/orchestration/flows.py` exécute `training_and_promotion_flow` et `monitoring_and_retraining_flow` avec retries et traçabilité par tâche.
10. **Détection de Drift (Evidently + Contrôles Statistiques Custom)** :
    - `POST /monitoring/drift/simulate` compare `train.parquet` vs `drift_batch.parquet`.
    - Génère `mlops/reports/drift_evidently.html` (Evidently `DataDriftPreset`) + `drift_summary.json` (PSI, test de Kolmogorov-Smirnov, Chi-deux, et dérive des probabilités prédites).
11. **Évaluation Différée (Delayed Ground Truth)** : `POST /ground-truth` rattache les résultats commerciaux réels (synthétiques) aux prédictions SQLite ; `GET /evaluation/delayed` calcule accuracy/F1/Brier réels et déclenche `DEGRADED` si l'accuracy chute sous 0.65.
12. **Prometheus (`:9091`) & Grafana (`:3030`)** :
    - Ouvrir `http://127.0.0.1:9091/targets` (cible `selia-mlops-api` `UP`).
    - Ouvrir `http://127.0.0.1:3030` (tableau de bord provisionné automatiquement : version champion, volume de prédictions, latence p95, PSI drift, accuracy différée, erreurs & échecs d'authentification).
13. **Docker & Docker Compose** : `mlops/Dockerfile` (non-root UID 10001, `HEALTHCHECK`) + `mlops/docker-compose.yml` sur réseau isolé `selia-mlops-net` avec volumes persistants.
14. **Kubernetes & kind (`selia-mlops-lab`)** :
    - Déploiement `mlops/k8s/` dans le namespace `selia-mlops` (NodePort `30890` -> `127.0.0.1:8095`).
    - Démonstration de suppression de pod + recréation automatique, rolling update et rollback `kubectl rollout undo`.
15. **Terraform (`mlops/terraform/`)** :
    - Gestion déclarative du namespace dédié `selia-mlops-tf` (frontière de propriété explicite distincte de `kubectl`), validée par `terraform init`, `fmt -check`, `validate`, `plan`, `apply`, puis deuxième `plan` confirmant la convergence (`No changes`).
16. **GitHub Actions (`.github/workflows/academic-mlops.yml`)** : Workflow isolé déclenché sur `mlops/**` (pytest, Pandera, pipeline Bash, Docker build, Terraform validate) sans impacter le pipeline local de Selia.
17. **Interface Selia intégrée (`src/frontend/mlops_lab.html`)** : Espace *MLOps & Intelligence Prédictive* aux couleurs officielles **Carbon `#0B0B0B` / Lime `#C5F536` / Off-white `#F5F6F2`**, connecté en direct à l'API `:8090` avec accès rapide vers MLflow, Prometheus, Grafana et Prefect.
