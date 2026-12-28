# SELIA — Manuel Complet d'Architecture MLOps, DevOps et Compréhension du Code Source

> **Finalité de ce manuel** — Ce dossier technique constitue à la fois un **guide de compréhension approfondie du code source** (module par module, fonction par fonction, sans aucune boîte noire) et un **support complet de soutenance MLOps & DevOps** pour la plateforme **SELIA** (plateforme SaaS multi-tenant d'agent commercial vocal IA, CRM et intelligence prédictive). Chaque chemin de fichier, classe, fonction, route HTTP, métrique Prometheus, règle Pandera, manifeste Kubernetes/Terraform et chiffre expérimental cité dans ce document a été vérifié directement sur le dépôt réel.

---

## 0. Comment lire ce guide et Carte mentale du dépôt

Ce guide est structuré pour permettre deux niveaux de lecture complémentaires avant une soutenance orale :

1. **Lecture architecture & gouvernance (Sections 1, 2 et 8)** : comprendre *pourquoi* SELIA sépare le cœur applicatif CRM/Voix de la chaîne MLOps, vérifier la couverture exhaustive des **15 outils** et des **6 garde-fous clés**, et anticiper les modes de défaillance (*fail-closed*, intégrité SHA-256, idempotence).
2. **Lecture code pas à pas & traces d'exécution (Sections 3 à 7 et 9)** : suivre concrètement trois flux réels de bout en bout (**Trace A** : entraînement et promotion ; **Trace B** : prédiction HTTP et audit SQLite ; **Trace C** : simulation de dérive, *ground truth* différé et *rollback*), puis s'appuyer sur la banque de **12 questions-réponses jury** et le **glossaire FR/EN**.

> **Mention d'honnêteté scientifique** — Toutes les données d'entraînement, de validation, de test et de dérive du sous-système `mlops/` sont des **données synthétiques déterministes (`SYNTHETIC`)** reproduisant le schéma commercial marocain de SELIA (montants en MAD, canaux WhatsApp/voix/web/email, régions du Maroc). Elles permettent de démontrer la chaîne MLOps complète en local et en CI sans jamais exposer ni altérer de données clients réelles.

### Carte mentale annotée du dépôt

```text
Sales agent/
├── docker-compose.canonical.yml              # Socle infra cœur : PostgreSQL 16 (RLS), Redis, MinIO S3
├── docker-compose.app.yml                    # Application SELIA : migrate, api, worker, frontend Nginx (:8088)
├── .github/workflows/
│   ├── ci.yml                                # Pipeline CI de la plateforme cœur SELIA
│   └── academic-mlops.yml                    # CI/CD isolé MLOps : pytest + pipeline Bash + Docker + Terraform
├── infra/
│   ├── frontend/                             # Conteneur web dédié (Dockerfile non-root, nginx.conf durci CSP/HSTS)
│   ├── docker-compose.commercial-mlops.yml   # Stack ML commerciale isolée (:8092 / MLflow :5055, zéro partage)
│   └── observability/                        # Prometheus, alertes et dashboard Grafana du cœur applicatif
├── src/
│   ├── backend/api/mlops_bridge.py           # Pont sécurisé RS256 + RBAC + step-up MFA vers l'API MLOps
│   └── frontend/mlops_lab.html               # Page console web "MLOps & Intelligence Prédictive"
└── mlops/                                    # Sous-système MLOps & DevOps autonome (package selia_mlops)
    ├── pyproject.toml, poetry.lock           # Contrat de dépendances Python 3.12 verrouillé (Poetry 2.1.2)
    ├── poetry.toml                           # Force le virtualenv in-project (mlops/.venv)
    ├── dvc.yaml, dvc.lock, .dvc/config       # Pipeline reproductible DVC à 5 étapes + remote localstore
    ├── Dockerfile, docker-compose.yml        # Stack académique : API (:8090), MLflow (:5050), Prom (:9091), Grafana (:3030)
    ├── data/
    │   ├── raw/selia_leads.csv               # Jeu brut synthétique (1 800 leads CRM)
    │   └── processed/                        # train, val, test, lead_features, drift_batch (.parquet)
    ├── feature_repo/                         # Feast : feature_store.yaml, features.py, data/online_store.db
    ├── infra/                                # prometheus.yml (scrape 10s) + provisioning Grafana (7 panneaux)
    ├── k8s/                                  # kind-config.yaml + manifestes Kubernetes (namespace selia-mlops)
    ├── terraform/                            # main.tf, variables.tf, outputs.tf, versions.tf (namespace selia-mlops-tf)
    ├── scripts/                              # bootstrap.sh, run_pipeline.sh, demo_e2e.sh, start_demo.ps1, stop_demo.ps1
    ├── state/                                # predictions.db (SQLite WAL) + registry_audit.jsonl (audit append-only)
    ├── reports/                              # training_summary.json, forecasting_summary.json, churn_summary.json,
    │                                         # drift_summary.json, drift_evidently.html, delayed_evaluation.json
    ├── src/selia_mlops/
    │   ├── config.py                         # Chemins, constantes métier, seuils PSI/KS/Chi2 et portes qualité
    │   ├── data/                             # generator.py (génération + split 60/20/20), validation.py (Pandera)
    │   ├── training/                         # pipeline.py (lead), forecasting.py (CA), churn.py, registry.py (MLflow)
    │   ├── features/                         # store.py (matérialisation & lecture online/offline Feast multi-tenant)
    │   ├── serving/                          # app.py (FastAPI + Auth + ModelRuntime), storage.py (SQLite), metrics.py
    │   ├── monitoring/                       # drift.py (Evidently + PSI/KS/Chi2), delayed_eval.py (ground truth)
    │   └── orchestration/                    # flows.py (Prefect 3 : training_and_promotion & monitoring_and_retraining)
    └── tests/                                # 7 suites pytest couvrant données, modèles, API, SQLite, drift, Feast, Prefect
```

---

## 1. Architecture Globale & Séparation des Responsabilités (SELIA App vs. MLOps Lab)

### 1.1 Pourquoi découpler le cœur commercial SELIA du sous-système MLOps ?

Dans une plateforme SaaS commerciale comme **SELIA**, les contraintes opérationnelles du cœur métier (CRM, catalogue produits, calcul déterministe des devis, gestion d'inventaire multi-entrepôts, agent vocal client temps réel via Ollama/WebSockets) diffèrent profondément de celles d'une chaîne Machine Learning :

- **Rythme d'évolution** : le cœur commercial obéit à des invariants transactionnels stricts (ACID dans PostgreSQL avec Row-Level Security, aucune décision financière prise par un modèle IA), tandis que les modèles ML sont réentraînés, comparés, promus ou rétrogradés (*rollback*) indépendamment.
- **Isolation des défaillances (*blast radius*)** : une indisponibilité du serveur MLflow ou une simulation de dérive ne doit jamais ralentir un appel vocal client ni bloquer la création d'un devis. C'est pourquoi l'API MLOps tourne dans un service dédié (`mlops-api:8090` pour le labo académique, `commercial-mlops-api:8092` pour la pile commerciale isolée) interrogé en HTTP borné par timeout (`mlops_request_timeout_seconds`) via `src/backend/api/mlops_bridge.py`.
- **Sécurité par défense en profondeur** : le navigateur de l'utilisateur connecté à `src/frontend/mlops_lab.html` ne connaît **jamais** les clés `X-API-Key` ou `X-Admin-Key` du service MLOps. Le frontend parle exclusivement au reverse-proxy Nginx (`:8088`), qui relaie vers l'API cœur SELIA ; celle-ci valide le JWT RS256, les permissions RBAC (`ai:copilot`, `ai:manage`) et le **step-up MFA**, puis injecte côté serveur la clé API correspondant exactement au `tenant_id` authentifié.

### Diagramme 1 — Architecture Globale (Application SELIA + MLOps Lab + Infra Locale)

![Architecture globale de SELIA et du sous-système MLOps Lab](assets/mlops-diagrams/01-global-architecture.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 1</summary>

```mermaid
flowchart TB
    subgraph CORE["Cœur Applicatif SELIA (Docker Compose core)"]
        UI["Console Web SELIA (Nginx :8088, ro)"]
        API["API Cœur FastAPI (CRM, Devis, Voix)"]
        PG["PostgreSQL 16 (RLS) + Redis + MinIO"]
        LLM["Ollama Local (:11434) + Voix"]
        BRIDGE["Passerelle MLOps (mlops_bridge.py)"]
    end

    subgraph MLOPS["Sous-système MLOps Lab (mlops/ :8090)"]
        MLAPI["API Prédictive FastAPI (:8090)"]
        SQLITE["SQLite WAL (predictions.db)"]
        FEAST["Feast Store (online_store.db)"]
        MLFLOW["MLflow Tracking & Registry (:5050)"]
        MONITOR["Evidently + PSI/KS/Chi2 + Ground Truth"]
        PREFECT["Prefect 3 (Training & Drift Flows)"]
    end

    subgraph INFRA["Observabilité & Infrastructure Locale"]
        OBS["Prometheus (:9091) + Grafana (:3030)"]
        K8S["Cluster kind (selia-mlops-lab :8095/:8096)"]
    end

    UI --> API
    API --> PG
    API --> LLM
    API --> BRIDGE
    BRIDGE -->|"X-API-Key / X-Admin-Key"| MLAPI
    MLAPI --> SQLITE
    MLAPI --> FEAST
    MLAPI --> MLFLOW
    PREFECT --> MLFLOW
    PREFECT --> FEAST
    PREFECT --> MONITOR
    MONITOR --> SQLITE
    OBS -->|"Scrape /metrics (10s)"| MLAPI
    K8S -.->|"Manifestes K8s & Terraform"| MLAPI

    style CORE fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style MLOPS fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
    style INFRA fill:#E2EAF6,stroke:#1D4787,stroke-width:1.5px,color:#0B0B0B
```

</details>

### Topologie réseau et isolation des ports locaux (`127.0.0.1`)

Tous les services d'administration et d'inférence sont liés exclusivement sur l'interface de bouclage locale (`127.0.0.1`) et répartis dans des projets Docker Compose et réseaux bridge distincts afin d'empêcher toute collision de ports ou fuite d'état entre démonstration académique et plateforme commerciale :

```text
+------------------------------------------------------------------------------------+
| POSTE LOCAL (127.0.0.1) — QUATRE PLANS ISOLÉS SANS COLLISION DE PORTS              |
+------------------------------------+-----------------------------------------------+
| 1. Cœur SELIA (réseau selia-net)   | 2. MLOps Académique (réseau selia-mlops-net)  |
|  :8088  Nginx Frontend (uid 101 ro)|  :8090  FastAPI MLOps API (uid 10001)         |
|  :5432  PostgreSQL 16 (RLS)        |  :5050  MLflow Tracking & Model Registry      |
|  :6379  Redis (cache/rate-limit)   |  :9091  Prometheus (scrape mlops-api:8090 10s)|
|  :9000  MinIO S3 (stockage privé)  |  :3030  Grafana (dashboard 7 panneaux)        |
| :11434  Ollama (LLM local GPU)     |                                               |
+------------------------------------+-----------------------------------------------+
| 3. Cluster kind (selia-mlops-lab)  | 4. ML Commercial Isolé (selia-commercial-mlops|
|  :8095  NodePort 30890 (kubectl)   |  :8092  Commercial Predictive API             |
|         namespace: selia-mlops     |  :5055  Commercial MLflow Server              |
|  :8096  NodePort 30891 (Terraform) |         volumes dédiés selia-comm-*           |
|         namespace: selia-mlops-tf  |         jamais couplé au port académique :8090|
+------------------------------------+-----------------------------------------------+
```

---

## 2. Matrice de Traçabilité Complète (Les 15 Outils & Les 6 Garanties Clés)

### 2.1 Les 15 briques technologiques MLOps & DevOps

| # | Couche / Objectif | Outils de référence | Fichiers vérifiés dans SELIA | Rôle exact dans le code | Preuve vérifiable | Statut |
|---|---|---|---|---|---|---|
| 1 | Programmation et traitement | `Python`, `Pandas`, `scikit-learn` | `mlops/pyproject.toml`, `mlops/src/selia_mlops/data/generator.py`, `mlops/src/selia_mlops/training/pipeline.py`, `mlops/src/selia_mlops/training/forecasting.py`, `mlops/src/selia_mlops/training/churn.py` | Génération déterministe, prétraitement `ColumnTransformer`, 3 pipelines ML (classification binaire + régression). | `mlops/reports/training_summary.json`, `forecasting_summary.json`, `churn_summary.json` | **VERIFIED** |
| 2 | Terminal et environnements | `Bash`, `venv` et instructions `Poetry` | `mlops/scripts/bootstrap.sh`, `mlops/scripts/run_pipeline.sh`, `mlops/scripts/demo_e2e.sh`, `mlops/poetry.toml`, `mlops/poetry.lock`, `mlops/README.md` | Configuration d'un `.venv` local in-project via Poetry `2.1.2` et exécution reproductible par scripts Bash (+ scripts `.ps1` Windows). | `mlops/scripts/bootstrap.sh`, `mlops/scripts/start_demo.ps1` | **VERIFIED** |
| 3 | Versionner le code | `Git` et configuration `GitHub` | `.gitignore`, `.github/workflows/academic-mlops.yml`, `.github/workflows/ci.yml` | Historique multi-branches isolé (`feat/academic-mlops-devops`, `feat/selia-commercial-production`, `feat/docker-frontend-container`). | Historique Git et workflows GitHub Actions | **VERIFIED** |
| 4 | Tester le code et les données | `pytest` et `Pandera` | `mlops/src/selia_mlops/data/validation.py`, `mlops/tests/test_data_and_pandera.py`, `mlops/tests/test_training_mlflow_registry.py`, `mlops/tests/test_serving_api_and_sqlite.py`, `mlops/tests/test_drift_and_delayed_eval.py`, `mlops/tests/test_feast_feature_store.py`, `mlops/tests/test_prefect_flows.py`, `mlops/tests/test_security_multitenant_and_usecases.py` | Schémas `TRAINING_DATASET_SCHEMA` et `INFERENCE_SCHEMA` (`lazy=True`), contrôle d'absence de fuite de `lead_id`, et 7 suites `pytest`. | `poetry run pytest tests/ -v` | **VERIFIED** |
| 5 | Suivre les expériences | `MLflow Tracking` | `mlops/src/selia_mlops/training/pipeline.py`, `mlops/src/selia_mlops/training/forecasting.py`, `mlops/src/selia_mlops/training/churn.py`, `mlops/docker-compose.yml` | Traçage des hyperparamètres, métriques `train`/`val`/`test`, lifts vs baseline, signatures `infer_signature` et artefacts. | Serveur `mlflow-server` (`:5050`) + `mlops/reports/training_summary.json` | **VERIFIED** |
| 6 | Organiser les versions des modèles | `MLflow Model Registry` | `mlops/src/selia_mlops/training/registry.py`, `mlops/state/registry_audit.jsonl` | Enregistrement versionné des 3 modèles, alias `@champion` / `@previous-champion`, scellement SHA-256 et journal d'audit JSONL. | `promote_model_version()`, `rollback_to_previous_champion()`, `mlops/state/registry_audit.jsonl` | **VERIFIED** |
| 7 | Versionner les datasets et artefacts | `DVC` (stockage local pour le TP) | `mlops/dvc.yaml`, `mlops/dvc.lock`, `mlops/.dvc/config` | Graphe reproductible à 5 stages (`prepare`, `validate`, `feast_materialize`, `train`, `drift`) vers le remote local `localstore` (`../.dvc_storage`). | `mlops/dvc.lock` + hashes MD5 dans `mlops/.dvc_storage` | **VERIFIED** |
| 8 | Exposer les prédictions | `FastAPI` | `mlops/src/selia_mlops/serving/app.py`, `src/backend/api/mlops_bridge.py`, `src/frontend/mlops_lab.html` | API REST typée Pydantic (`/predict`, `/predict/by-lead`, `/predict/forecast`, `/predict/churn`, `/ground-truth`, `/model/*`) + pont SELIA. | `create_app()` + `mlops/tests/test_serving_api_and_sqlite.py` | **VERIFIED** |
| 9 | Conteneuriser | `Docker` et `Docker Compose` | `mlops/Dockerfile`, `mlops/docker-compose.yml`, `infra/docker-compose.commercial-mlops.yml`, `docker-compose.canonical.yml`, `docker-compose.app.yml`, `infra/frontend/Dockerfile`, `infra/frontend/nginx.conf` | Isolation par image non-root (`uid 10001` API MLOps, `uid 101` Nginx lecture seule), volumes persistants nommés et healthchecks. | `mlops/scripts/verify_compose_stack.py`, `tests/security/test_frontend_container.py` | **VERIFIED** |
| 10 | Automatiser CI/CD | `GitHub Actions` | `.github/workflows/academic-mlops.yml`, `.github/workflows/ci.yml` | 2 jobs CI sur `ubuntu-24.04` : tests + pipeline complet (`mlops-pipeline-and-tests`) et validation Compose/Docker/Terraform (`devops-validation`). | `.github/workflows/academic-mlops.yml` (paths `mlops/**`) | **VERIFIED** |
| 11 | Surveiller la qualité ML | `Evidently` et contrôles statistiques personnalisés | `mlops/src/selia_mlops/monitoring/drift.py`, `mlops/reports/drift_evidently.html`, `mlops/reports/drift_summary.json` | `DataDriftPreset` d'Evidently + `compute_psi()`, `ks_2samp`, `chisquare` et shift des scores prédits. | `mlops/reports/drift_evidently.html` et `drift_summary.json` | **VERIFIED** |
| 12 | Surveiller les services | `Prometheus` et `Grafana` | `mlops/src/selia_mlops/serving/metrics.py`, `mlops/infra/prometheus.yml`, `mlops/infra/grafana/provisioning/datasources/prometheus.yml`, `mlops/infra/grafana/provisioning/dashboards/selia-mlops-dashboard.json` | 8 métriques Prometheus exposées sur `/metrics`, scrappées toutes les `10s`, et dashboard Grafana provisionné à 7 panneaux. | `GET /metrics` (`:8090`), Prometheus (`:9091`), Grafana (`:3030`) | **VERIFIED** |
| 13 | Orchestrer les traitements | `Prefect` | `mlops/src/selia_mlops/orchestration/flows.py`, `mlops/tests/test_prefect_flows.py` | Deux flows Prefect 3 (`training_and_promotion_flow` et `monitoring_and_retraining_flow`) avec retries et réentraînement conditionnel. | `mlops/tests/test_prefect_flows.py` | **VERIFIED** *(ADAPTED : mode éphémère/CLI sans serveur UI `:4200` dans Compose)* |
| 14 | Gérer l'infrastructure | `Kubernetes` et `Terraform`, avec `kind` local | `mlops/k8s/kind-config.yaml`, `mlops/k8s/namespace.yaml`, `mlops/k8s/configmap.yaml`, `mlops/k8s/secret.example.yaml`, `mlops/k8s/deployment.yaml`, `mlops/k8s/service.yaml`, `mlops/terraform/main.tf`, `mlops/terraform/variables.tf`, `mlops/terraform/outputs.tf`, `mlops/terraform/versions.tf` | Cluster local `selia-mlops-lab` (`kind`), manifestes déclaratifs (`selia-mlops` `:8095`) et provisionnement Terraform (`selia-mlops-tf` `:8096`). | `terraform fmt -check && terraform validate` en CI + cluster local `kind` | **VERIFIED** *(ADAPTED : `MLOPS_ADMIN_API_KEY` omis volontairement du Secret TF pour rester fail-closed)* |
| 15 | Partager les caractéristiques ML | `Feast` (parcours complémentaire) | `mlops/feature_repo/feature_store.yaml`, `mlops/feature_repo/features.py`, `mlops/src/selia_mlops/features/store.py`, `mlops/tests/test_feast_feature_store.py` | `FeatureView` `lead_commercial_features` (Parquet offline + SQLite online `online_store.db`) avec filtrage par `tenant_id` sur `POST /predict/by-lead`. | `mlops/tests/test_feast_feature_store.py` + `mlops/feature_repo/data/online_store.db` | **VERIFIED** |

### 2.2 Les 6 garde-fous d'ingénierie ML (Encadré de référence)

| # | Garde-fou exigé | Mécanisme vérifié dans le code | Fichiers clés | Statut |
|---|---|---|---|---|
| **G1** | **SQLite** pour enregistrer les prédictions et la version du modèle | Classe `PredictionStore` en mode SQLite `WAL` (`busy_timeout=5000`) dans `mlops/state/predictions.db` ; table `prediction_history` journalisant `model_name`, `model_version`, `algorithm`, `tenant_id`, `task_type`, `idempotency_key`, sortie et latence pour les 3 cas d'usage. | `mlops/src/selia_mlops/serving/storage.py`, `mlops/src/selia_mlops/serving/app.py` | **VERIFIED** |
| **G2** | **Une clé API** pour protéger l'accès aux prédictions | Dépendance `authenticate_tenant()` validant `X-API-Key` en temps constant (`hmac.compare_digest`), déduisant le `tenant_id` uniquement depuis la clé (anti-spoofing `403` si `X-Tenant-ID` diverge), plus `require_admin_key()` fail-closed (`503`/`403`) sur `X-Admin-Key`. | `mlops/src/selia_mlops/serving/app.py`, `src/backend/api/mlops_bridge.py` | **VERIFIED** |
| **G3** | **Un modèle de référence simple** (*baseline*) | `DummyClassifier(strategy="stratified")` + `LogisticRegression` (lead & churn) et `NaiveLag7Baseline` (prévision CA) évalués dans la même expérience MLflow avec journalisation des lifts (`val_roc_auc_lift_vs_dummy`, `val_roc_auc_lift_vs_logreg`). | `mlops/src/selia_mlops/training/pipeline.py`, `forecasting.py`, `churn.py` | **VERIFIED** |
| **G4** | **Séparation entraînement / validation / test** | Split stratifié `60 % / 20 % / 20 %` (lead & churn) et split chronologique `70 % / 15 % / 15 %` (forecasting) ; disjonction `lead_id` vérifiée par Pandera ; préprocesseur ajusté uniquement sur `X_train` ; sélection uniquement sur `X_val` ; évaluation finale unique sur `X_test`. | `mlops/src/selia_mlops/data/generator.py`, `validation.py`, `pipeline.py`, `forecasting.py` | **VERIFIED** |
| **G5** | **Promotion explicite et retour arrière (*rollback*)** | Porte qualité (`MIN_VAL_ROC_AUC = 0.72`, `MIN_VAL_F1 = 0.65`, gain > dummy), alias `@champion` et `@previous-champion`, scellement SHA-256, journal `registry_audit.jsonl`, rechargement à chaud `ModelRuntime.reload()`, routes admin `POST /model/promote` & `POST /model/rollback`. | `mlops/src/selia_mlops/training/registry.py`, `app.py`, `mlops/state/registry_audit.jsonl` | **VERIFIED** |
| **G6** | **Simulation de dérive (*drift*) et évaluation différée (*ground truth*)** | Générateur `drift=True` (covariate + concept shift), contrôle double Evidently + PSI/KS/Chi-deux (`POST /monitoring/drift/simulate`), réconciliation par `POST /ground-truth` et calcul réalisé `GET /evaluation/delayed` avec alerte de dégradation et déclenchement Prefect optionnel. | `mlops/src/selia_mlops/data/generator.py`, `drift.py`, `delayed_eval.py`, `flows.py` | **VERIFIED** |

---

## 3. Données, Validation Pandera, Versioning DVC & Entraînement Anti-Fuite

### 3.1 Architecture des données et contrat centralisé (`config.py` et `generator.py`)

Le fichier `mlops/src/selia_mlops/config.py` joue le rôle de **source de vérité unique** pour tout le sous-système MLOps : il définit les chemins (`RAW_DATA_PATH`, `TRAIN_PATH`, `VAL_PATH`, `TEST_PATH`, `DRIFT_BATCH_PATH`, `PREDICTIONS_DB_PATH`), les listes exactes de caractéristiques (`NUMERIC_FEATURES` = 7 variables, `CATEGORICAL_FEATURES` = 3 variables), les domaines autorisés (`ALLOWED_CHANNELS`, `ALLOWED_SEGMENTS`, `ALLOWED_REGIONS`, `ALLOWED_TENANTS`), les seuils statistiques de dérive (`PSI_WARNING_THRESHOLD = 0.10`, `PSI_CRITICAL_THRESHOLD = 0.20`, `KS_PVALUE_THRESHOLD = 0.05`, `CHI2_PVALUE_THRESHOLD = 0.05`) et les seuils de promotion (`MIN_VAL_ROC_AUC = 0.72`, `MIN_VAL_F1 = 0.65`). Centraliser ces constantes évite qu'un changement de nom de colonne ou de seuil ne désynchronise l'entraînement, la validation Pandera, Feast et l'API de serving.

**Lire le code pas à pas — `mlops/src/selia_mlops/data/generator.py`** :
- **Entrées** : `n_samples=1800`, `seed=42`, `drift=False` (ou `drift=True` pour le lot dérivé de 400 lignes).
- **Transformation** : `generate_selia_leads_dataset()` tire des distributions réalistes pour un CRM marocain (montant log-normal en MAD, remise selon une loi Bêta, nombre d'interactions selon une loi de Poisson, temps de réponse exponentiel, canaux `whatsapp`/`voice`/`web`/`email`, segments `enterprise`/`mid_market`/`smb`, régions marocaines). La probabilité réelle de conversion suit une fonction logistique non linéaire intégrant une interaction `voice_enterprise_boost` (+1.25), un bonus de rapidité (`response_time_hours <= 3.0`), et une pénalité quadratique sur les remises excessives (`-0.0045 * discount_pct**2`). Chaque ligne reçoit un `lead_id` unique (`LEAD-10000`…), un `event_timestamp` UTC (requis par Feast) et un `tenant_id` alterné entre `tenant-atlas` et `tenant-acme` pour tester l'isolation multi-tenant.
- **Découpage anti-fuite** : `split_train_val_test()` réalise deux appels successifs à `train_test_split(..., stratify=df[TARGET_COLUMN])` : d'abord `60 %` train / `40 %` temporaire, puis `50 % / 50 %` sur le jeu temporaire, produisant exactement **60 % train (`1 080` lignes), 20 % validation (`360` lignes) et 20 % test (`360` lignes)** avec conservation exacte du taux de positifs.
- **Artefacts produits** : `mlops/data/raw/selia_leads.csv` et 5 fichiers Parquet dans `mlops/data/processed/` (`train.parquet`, `val.parquet`, `test.parquet`, `lead_features.parquet`, `drift_batch.parquet`).

### 3.2 Versioning des données et graphe reproductible (`dvc.yaml` et `.dvc/config`)

> **Pourquoi ce choix ?** Git est excellent pour le code source texte, mais inadapté aux fichiers binaires/Parquet qui alourdissent l'historique. **DVC** remplace les fichiers de données par des pointeurs de hachage MD5 (`mlops/dvc.lock`), stocke les binaires dans `mlops/.dvc_storage` (`remote "localstore"` dans `mlops/.dvc/config`), et ne réexécute une étape de `mlops/dvc.yaml` que si ses dépendances (`deps`) ont réellement changé.

```yaml
# mlops/dvc.yaml (extrait des 5 stages reproductibles)
stages:
  prepare:
    cmd: poetry run python -m selia_mlops.data.generator
    deps: [src/selia_mlops/data/generator.py, src/selia_mlops/config.py]
    outs: [data/raw/selia_leads.csv, data/processed/train.parquet, data/processed/val.parquet, data/processed/test.parquet, data/processed/lead_features.parquet, data/processed/drift_batch.parquet]
  validate:
    cmd: poetry run python -m selia_mlops.data.validation
    deps: [src/selia_mlops/data/validation.py, data/processed/train.parquet, data/processed/val.parquet, data/processed/test.parquet]
  feast_materialize:
    cmd: poetry run python -m selia_mlops.features.store
  train:
    cmd: poetry run python -m selia_mlops.training.pipeline
    metrics: [reports/training_summary.json: {cache: false}]
  drift:
    cmd: poetry run python -m selia_mlops.monitoring.drift
    metrics: [reports/drift_summary.json: {cache: false}]
```

### 3.3 Contrats de qualité de données (`mlops/src/selia_mlops/data/validation.py`)

**Lire le code pas à pas** :
- **Entrées** : un `DataFrame` Pandas labellisé (entraînement/validation/test) ou non labellisé (requête d'inférence).
- **Mécanisme** : `FEATURE_COLUMNS` définit des bornes métier explicites (`estimated_amount_mad` entre `100` et `5 000 000`, `discount_pct` entre `0` et `60`, `response_time_hours` entre `0` et `240`, `channel`/`segment`/`region` appartenant strictement aux énumérations autorisées, `nullable=False`). `INFERENCE_SCHEMA` valide les 10 features ; `TRAINING_DATASET_SCHEMA` ajoute l'unicité stricte de `lead_id` (`unique=True`) et le caractère binaire de `deal_won` (`isin([0, 1])`).
- **Pourquoi `lazy=True` ?** Au lieu de s'arrêter à la première cellule invalide, Pandera inspecte tout le DataFrame et rapporte **l'ensemble des violations** en une seule erreur structurée (`SchemaErrors`), accélérant le diagnostic data.
- **Verrou anti-leakage** : `validate_splits()` vérifie explicitement que les ensembles d'identifiants `train_ids`, `val_ids` et `test_ids` sont deux à deux disjoints :

```python
# mlops/src/selia_mlops/data/validation.py
def validate_splits(
    train_path: Path = TRAIN_PATH,
    val_path: Path = VAL_PATH,
    test_path: Path = TEST_PATH,
) -> dict[str, Any]:
    train_df = validate_training_dataframe(pd.read_parquet(train_path))  # Schéma Pandera + unique lead_id
    val_df = validate_training_dataframe(pd.read_parquet(val_path))
    test_df = validate_training_dataframe(pd.read_parquet(test_path))

    train_ids, val_ids, test_ids = set(train_df["lead_id"]), set(val_df["lead_id"]), set(test_df["lead_id"])
    if train_ids & val_ids or train_ids & test_ids or val_ids & test_ids:  # Zéro chevauchement toléré
        raise ValueError("Data leakage detected: overlapping lead_id across train/val/test splits.")

    return {
        "status": "PASS",
        "train_rows": len(train_df), "val_rows": len(val_df), "test_rows": len(test_df),
        "train_positive_rate": round(float(train_df[TARGET_COLUMN].mean()), 4),
    }
```

### Diagramme 2 — Chaîne Données, Validation Pandera, Entraînement & Sélection

![Pipeline données, validation Pandera, entraînement et enregistrement MLflow](assets/mlops-diagrams/02-data-training-pipeline.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 2</summary>

```mermaid
flowchart LR
    subgraph DATA["1. Données & Versioning"]
        GEN["Générateur CRM (generator.py)"]
        DVC["Versioning DVC (localstore)"]
        SPLIT["Split Stratifié 60 / 20 / 20"]
        PAN["Contrat Pandera (validation.py)"]
    end

    subgraph TRAIN["2. Entraînement & Baselines"]
        BASE["Baselines (Dummy + LogReg)"]
        CAND["Candidats (RF + GradientBoosting)"]
    end

    subgraph EVAL["3. Sélection & Registre"]
        VAL["Sélection sur Validation (X_val)"]
        TEST["Évaluation Finale (X_test)"]
        REG["MLflow Tracking & Registry"]
    end

    GEN --> DVC
    DVC --> SPLIT
    SPLIT --> PAN
    PAN --> BASE
    PAN --> CAND
    BASE --> VAL
    CAND --> VAL
    VAL -->|"Gagnant uniquement"| TEST
    TEST -->|"Gate AUC>=0.72 & F1>=0.65"| REG

    style DATA fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style TRAIN fill:#E2EAF6,stroke:#1D4787,stroke-width:1.5px,color:#0B0B0B
    style EVAL fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
```

</details>

### 3.4 Intuition mathématique : anti-fuite (*Data Leakage*) et rôle des *Baselines*

Deux principes méthodologiques fondamentaux structurent l'entraînement dans SELIA :

1. **Pourquoi le préprocesseur doit vivre *dans* le `Pipeline` scikit-learn ?**
   Si l'on appliquait `StandardScaler().fit_transform(X)` sur le dataset complet avant le découpage, la moyenne $\mu$ et l'écart-type $\sigma$ calculés intégreraient des informations issues du jeu de test (fuite statistique ou *preprocessing leakage*). Dans `mlops/src/selia_mlops/training/pipeline.py`, `build_preprocessor()` crée un `ColumnTransformer` (médiane + standardisation sur `NUMERIC_FEATURES` ; mode + `OneHotEncoder(handle_unknown="ignore")` sur `CATEGORICAL_FEATURES`) qui est passé comme première étape du `Pipeline`. Lors de `pipe.fit(X_train, y_train)`, les statistiques sont apprises **uniquement sur `X_train`**, puis figées et réappliquées à l'identique sur `X_val`, `X_test` et lors de chaque prédiction FastAPI (zéro *training-serving skew*).
2. **Pourquoi la séparation Train / Validation / Test à 3 jeux est indispensable ?**
   Le jeu `train` ajuste les paramètres internes (poids logistiques, seuils d'arbres). Le jeu `val` sert à **comparer les 4 algorithmes** et choisir le gagnant (`comparison.sort(key=lambda r: (r["val_roc_auc"], r["val_f1"]), reverse=True)`). Si l'on utilisait `test` pour choisir l'algorithme, le score de test serait artificiellement optimiste (biais de sélection). Dans `pipeline.py`, `X_test` n'est évalué **qu'une seule fois**, sur le seul modèle déjà sélectionné.
3. **Pourquoi les modèles de référence simples (*baselines*) ne sont pas une formalité ?**
   Les résultats réels vérifiés sur les trois cas d'usage `SYNTHETIC` de SELIA illustrent magistralement l'intérêt concret des baselines :

#### Résultats comparatifs vérifiés sur les 3 cas d'usage (`SYNTHETIC`)

| Cas d'usage & Fichier | Split anti-fuite | Modèles comparés (ordre de sélection sur `val`) | Métrique Validation | Métrique Test (gagnant) | Enseignement d'ingénierie |
|---|---|---|---|---|---|
| **Lead Scoring** (`mlops/reports/training_summary.json`) | Stratifié 60 / 20 / 20 (`generator.py`) | 1. **`candidate_random_forest`** *(Champion v12)*<br>2. `baseline_logistic_regression` *(v11, cible rollback)*<br>3. `candidate_gradient_boosting`<br>4. `baseline_dummy_stratified` | ROC-AUC `0.9169` / F1 `0.8603`<br>ROC-AUC `0.9075` / F1 `0.8805`<br>ROC-AUC `0.8756` / F1 `0.8485`<br>ROC-AUC `0.5250` / F1 `0.6914` | ROC-AUC **`0.8391`**<br>F1 **`0.8539`**<br>Brier **`0.1571`** | Le Random Forest capte les synergies non linéaires (voix × enterprise, remise²), avec un lift de **`+0.3919`** AUC vs Dummy et `+0.0094` vs LogReg. |
| **Sales Forecasting** (`mlops/reports/forecasting_summary.json`) | Chronologique strict 70 / 15 / 15 (`train.max < val.min < test.min`) | 1. **`candidate_ridge`** *(Champion v1)*<br>2. `candidate_gbr`<br>3. `baseline_naive_lag7` (`NaiveLag7Baseline`) | MAE `4 740.03 MAD` (MAPE `5.97 %`)<br>MAE `7 327.86 MAD` (MAPE `9.14 %`)<br>MAE `8 558.93 MAD` (MAPE `10.62 %`) | MAE **`5 533.95 MAD`**<br>RMSE **`6 855.72 MAD`**<br>MAPE **`6.83 %`** | **Le modèle linéaire régularisé (`Ridge`) bat `GradientBoostingRegressor`**, car un modèle d'arbres ne sait pas extrapoler une tendance haussière temporelle hors plage d'entraînement. |
| **Customer Churn** (`mlops/reports/churn_summary.json`) | Stratifié 60 / 20 / 20 + fenêtre 90j / maturité 30j | 1. **`baseline_logreg`** *(Champion v1)*<br>2. `candidate_rf`<br>3. `baseline_dummy` | ROC-AUC `0.8450` / F1 `0.5781`<br>ROC-AUC `0.8254` / F1 `0.5271`<br>ROC-AUC `0.4915` / F1 `0.2897` | ROC-AUC **`0.8156`**<br>F1 **`0.5630`**<br>Acc **`0.7542`** | **La baseline logistique bat le Random Forest** sur une frontière log-linéaire ; elle est promue automatiquement : plus simple, plus rapide et mieux généralisée. |

> **Pourquoi `forecasting.py` impose un `assert train_df["date"].max() < val_df["date"].min() < test_df["date"].min()` ?**
> Sur une série temporelle (`revenue_mad` avec variables `lag_1`, `lag_7`, `rolling_mean_7`), un découpage aléatoire mélangerait des jours futurs dans `train` et des jours passés dans `test` (*look-ahead bias*). L'assertion chronologique rend ce bug structurellement impossible. De même, `churn.py` documente explicitement `OBSERVATION_WINDOW_DAYS = 90` et `LABEL_MATURITY_DAYS = 30` afin de ne jamais mélanger des signaux postérieurs à la date de prédiction dans les features.

---

## 4. Suivi d'Expériences, Model Registry, Promotion Explicite & Rollback

### 4.1 De l'expérience MLflow au registre gouverné (`registry.py`)

Dans `mlops/src/selia_mlops/training/pipeline.py`, chaque candidat ouvre un run MLflow (`mlflow.start_run(run_name=algo_name)`), journalise ses paramètres, ses métriques `train_*` et `val_*`, la signature typée `infer_signature(...)` ainsi que le pipeline scikit-learn sérialisé. Une fois le gagnant sélectionné sur `val` et évalué sur `test`, le code applique la **porte qualité explicite** avant de toucher à la production :

```python
# mlops/src/selia_mlops/training/pipeline.py
gate_passed = (
    winner["val_roc_auc"] >= MIN_VAL_ROC_AUC        # >= 0.72
    and winner["val_f1"] >= MIN_VAL_F1              # >= 0.65
    and winner["val_roc_auc"] > dummy_row["val_roc_auc"]  # doit battre la baseline aléatoire
)
if gate_passed:
    # 1) Promeut d'abord la baseline logistique -> garantit un @previous-champion sain pour rollback
    promote_model_version(version=baseline_mv.version, model_name=model_name,
                          reason="Initial baseline registration prior to champion promotion", tracking_uri=tracking_uri)
    # 2) Promeut ensuite le gagnant -> bascule @champion sur winner et @previous-champion sur baseline
    promotion_result = promote_model_version(version=winner_mv.version, model_name=model_name,
                                             reason=f"Selected {winner_name}: val_roc_auc={winner['val_roc_auc']}...",
                                             tracking_uri=tracking_uri)
```

**Lire le code pas à pas — `mlops/src/selia_mlops/training/registry.py`** :
- **Alias MLflow modernes** : le code n'utilise pas les anciens stages dépréciés de MLflow (`Staging`/`Production`), mais les **alias** recommandés par MLflow 2.19 : `CHAMPION_ALIAS = "champion"` et `PREVIOUS_ALIAS = "previous-champion"`.
- **Scellement d'intégrité SHA-256** : dès que `promote_model_version()` désigne un `@champion`, `stamp_model_artifact_integrity()` télécharge le dossier d'artefacts localement, calcule un condensat SHA-256 déterministe sur tous les fichiers triés (`_compute_artifact_sha256()`), et enregistre ce digest dans le tag MLflow `artifact_sha256`. Lors du chargement par l'API (`load_champion_model()`), le hash est recalculé et comparé ; en cas de corruption disque ou de falsification d'un pickle scikit-learn, le chargement échoue immédiatement avec une `RuntimeError` **avant** `mlflow.sklearn.load_model()`.
- **Audit append-only** : `_append_audit()` écrit une entrée JSON horodatée UTC dans `mlops/state/registry_audit.jsonl` pour chaque `PROMOTE` et chaque `ROLLBACK`.

### Diagramme 4 — Cycle de Vie du Modèle (Promotion Explicite & Rollback)

![Machine à états du cycle de vie des modèles : promotion explicite et rollback](assets/mlops-diagrams/04-model-lifecycle-state.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 4</summary>

```mermaid
stateDiagram-v2
    [*] --> Entrainement : run_training_and_selection()
    Entrainement --> EvaluationValidation : Log MLflow Tracking
    EvaluationValidation --> Rejete : Gate echoue (AUC < 0.72 ou F1 < 0.65)
    EvaluationValidation --> Enregistre : Gate reussi + evaluation finale test
    Enregistre --> ChampionActif : promote_model_version() -> champion + SHA-256
    ChampionActif --> AlerteQualite : Drift PSI >= 0.20 ou Accuracy < 0.65
    AlerteQualite --> RollbackActif : rollback_to_previous_champion() -> previous-champion
    RollbackActif --> ChampionActif : Nouveau modele valide promu
    Rejete --> [*]
```

</details>

### Trace A — Suivre un cycle complet d'Entraînement et Promotion (de bout en bout)

Voici exactement ce qui se produit lorsque l'on exécute `bash mlops/scripts/run_pipeline.sh` (ou `dvc repro` / `training_and_promotion_flow()`) :

1. **Étape 1 (`generator.py`)** : génère `1 800` leads synthétiques (`seed=42`) avec `tenant_id` (`tenant-atlas`/`tenant-acme`) → écrit `selia_leads.csv`, `train.parquet` (`1 080`), `val.parquet` (`360`), `test.parquet` (`360`), `lead_features.parquet` et `drift_batch.parquet` (`400` leads dérivés).
2. **Étape 2 (`validation.py`)** : `validate_splits()` contrôle les 3 fichiers Parquet contre `TRAINING_DATASET_SCHEMA` en mode `lazy=True` et vérifie `train_ids & val_ids == set()` et `train_ids & test_ids == set()`.
3. **Étape 3 (`features/store.py`)** : `apply_and_materialize()` enregistre l'entité `lead` et la vue `lead_commercial_features` dans `mlops/feature_repo/data/registry.db`, puis matérialise les 10 features + `tenant_id` dans `mlops/feature_repo/data/online_store.db`.
4. **Étape 4 (`training/pipeline.py`)** : entraîne les 4 pipelines (`Dummy`, `LogReg`, `RandomForest`, `GradientBoosting`) sur `X_train`, compare sur `X_val`, sélectionne `candidate_random_forest` (`val_roc_auc = 0.9169`), puis évalue `X_test` une seule fois (`test_roc_auc = 0.8391`).
5. **Étape 5 (`training/registry.py`)** : enregistre `baseline_logistic_regression` (ex. `v11`) et `candidate_random_forest` (ex. `v12`) dans `selia-lead-scoring`. La porte qualité réussit → `v11` reçoit `@previous-champion`, `v12` reçoit `@champion`, le condensat SHA-256 `afa46dce697f...` est posé en tag MLflow, une ligne `{"action": "PROMOTE", "new_champion_version": "12", "previous_champion_version": "11", ...}` est ajoutée à `mlops/state/registry_audit.jsonl`, et `mlops/reports/training_summary.json` est écrit.

---

## 5. Exposition Sécurisée des Prédictions, Clé API, SQLite WAL & Pont Applicatif

### 5.1 Sécurité multi-tenant et cache `ModelRuntime` (`mlops/src/selia_mlops/serving/app.py`)

**Lire le code pas à pas** :
- **Authentification liée au tenant (`authenticate_tenant`)** : la fonction `_build_tenant_key_map()` construit une table `{clé_api: tenant_id}` depuis `MLOPS_TENANT_API_KEYS` (JSON) ou `MLOPS_API_KEY` + `MLOPS_API_KEY_TENANT`. À chaque requête, `authenticate_tenant()` compare l'en-tête `X-API-Key` via `hmac.compare_digest` (protection contre les attaques temporelles). Si le client envoie en plus un `X-Tenant-ID` différent du tenant lié à sa clé, la requête est bloquée en `403` (`tenant_spoofing_blocked`) et incrémente le compteur Prometheus d'erreurs.
- **Autorisation admin *fail-closed* (`require_admin_key`)** : les opérations critiques (`POST /model/promote`, `POST /model/rollback`, `POST /monitoring/drift/simulate`) exigent `X-Admin-Key` comparé à `MLOPS_ADMIN_API_KEY`. Si `MLOPS_ADMIN_API_KEY` est vide, l'API retourne `503` : il n'existe **aucune élévation de privilège** depuis une clé tenant ordinaire.
- **Performance d'inférence (`ModelRuntime`)** : plutôt que de recharger le modèle MLflow sur disque à chaque appel HTTP, `create_app()` instancie trois `ModelRuntime` en mémoire (`selia-lead-scoring`, `selia-sales-forecasting`, `selia-customer-churn`). Chaque appel passe par `ensure_loaded()` (latence de l'ordre de quelques millisecondes) ; seul un appel explicite à `POST /model/promote` ou `POST /model/rollback` appelle `runtimes[target_model].reload()`, rechargeant immédiatement la nouvelle version vérifiée SHA-256 et mettant à jour la jauge Prometheus `selia_mlops_active_model_version`.

```python
# mlops/src/selia_mlops/serving/app.py
def authenticate_tenant(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
) -> str:
    key_map = _build_tenant_key_map(api_key=api_key, tenant_api_keys=tenant_api_keys)
    if not key_map:
        raise HTTPException(status_code=503, detail="No tenant API keys configured; failing closed.")
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header.")
    bound_tenant = next((tid for k, tid in key_map.items() if hmac.compare_digest(x_api_key, k)), None)
    if bound_tenant is None:
        raise HTTPException(status_code=401, detail="Invalid X-API-Key credential.")
    if x_tenant_id is not None and x_tenant_id.strip() != bound_tenant:
        raise HTTPException(status_code=403, detail="X-Tenant-ID does not match the authenticated credential's bound tenant.")
    return bound_tenant
```

### Diagramme 3 — Séquence de Prédiction, Journalisation SQLite & Collecte Prometheus

![Séquence de prédiction FastAPI, authentification clé API, SQLite WAL et Prometheus](assets/mlops-diagrams/03-serving-logging-sequence.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 3</summary>

```mermaid
sequenceDiagram
    actor Client as Client ou Bridge SELIA
    participant API as FastAPI (app.py :8090)
    participant Auth as authenticate_tenant()
    participant Runtime as ModelRuntime (Cache)
    participant DB as SQLite WAL (predictions.db)
    participant Prom as Prometheus (:9091)

    Client->>API: POST /predict + X-API-Key + Idempotency-Key
    API->>Auth: Valide cle (hmac.compare_digest) et tenant
    Auth-->>API: tenant_id autoritatif (ou 401/403/503)
    API->>DB: Verifie Idempotency-Key existante
    API->>Runtime: ensure_loaded() (champion SHA-256 verifie)
    Runtime-->>API: Pipeline scikit-learn + version active
    API->>API: Validation Pandera + predict_proba()
    API->>DB: INSERT prediction_history (version, score, latence)
    API-->>Client: 200 OK (prediction_id, probability, model_version)
    Prom->>API: GET /metrics (toutes les 10s)
    API-->>Prom: Counters, Histograms, Gauges Prometheus
```

</details>

### 5.2 Journalisation SQLite WAL et idempotence (`mlops/src/selia_mlops/serving/storage.py`)

> **Pourquoi SQLite en mode WAL plutôt qu'un fichier CSV ou PostgreSQL ?**
> Un fichier CSV n'offre ni concurrence multi-requêtes ni mise à jour atomique lorsque le *ground truth* arrive plus tard. À l'inverse, coupler le labo MLOps à la base PostgreSQL du CRM briserait l'isolation. `PredictionStore` ouvre `mlops/state/predictions.db` avec `PRAGMA journal_mode=WAL;`, `PRAGMA synchronous=NORMAL;` et `PRAGMA busy_timeout=5000;` : les lectures concurrentes (tableau de bord, évaluation différée) ne bloquent pas les écritures d'inférence, et une migration additive (`PRAGMA table_info`) préserve les enregistrements historiques lors des montées de version.

#### Schéma physique vérifié de la table `prediction_history` (`storage.py`)

```text
+------------------------------------------------------------------------------+
| TABLE SQLite : prediction_history (mlops/state/predictions.db — mode WAL)    |
+------------------------+--------------+--------------------------------------+
| Colonne                | Type / Contr.| Rôle                                 |
+------------------------+--------------+--------------------------------------+
| prediction_id          | TEXT PK      | Identifiant unique (pred-<12 hex>)   |
| created_at             | TEXT NOT NULL| Horodatage ISO-8601 UTC              |
| tenant_id              | TEXT NOT NULL| Cloisonnement locataire autoritatif  |
| task_type              | TEXT NOT NULL| lead_scoring | sales_forecasting |   |
|                        |              | customer_churn                       |
| idempotency_key        | TEXT         | Unique par tenant (index partiel)    |
| lead_id                | TEXT         | ID lead ou account_id CRM (optionnel)|
| model_name             | TEXT NOT NULL| Ex. selia-lead-scoring               |
| model_version          | TEXT NOT NULL| Version exacte servie (ex. "12")     |
| algorithm              | TEXT NOT NULL| Ex. candidate_random_forest          |
| feature_source         | TEXT NOT NULL| payload | feast_online | forecast... |
| features_json          | TEXT NOT NULL| Snapshot JSON des features reçues    |
| predicted_label        | INTEGER      | Classe prédite (0 ou 1)              |
| probability            | REAL         | Probabilité prédite [0.0 .. 1.0]     |
| predicted_value        | REAL         | Montant prédit (MAD, régression)     |
| latency_ms             | REAL NOT NULL| Latence d'inférence mesurée (ms)     |
| actual_label           | INTEGER      | Véritable classe reçue plus tard     |
| actual_value           | REAL         | Véritable montant reçu plus tard     |
| ground_truth_at        | TEXT         | Date d'arrivée du ground truth (UTC) |
+------------------------+--------------+--------------------------------------+
| Index : idx_pred_tenant_created, idx_pred_tenant_task, idx_pred_lead_id,     |
|         idx_pred_model_ver, uq_pred_tenant_idempotency (WHERE NOT NULL)      |
+------------------------------------------------------------------------------+
```

### 5.3 Intégration avec le frontend SELIA (`nginx.conf`, `mlops_lab.html`, `mlops_bridge.py`)

Le pont `src/backend/api/mlops_bridge.py` relie la console web `src/frontend/mlops_lab.html` à l'API MLOps sans jamais exposer de secret dans le navigateur :
1. Le navigateur soumet le formulaire `#leadScoreForm` (ou clique sur `#btnFeastPredict` / `#btnSimDrift`) vers `http://127.0.0.1:8088/api/v1/mlops/...` avec son jeton JWT RS256.
2. Le conteneur Nginx dédié (`infra/frontend/nginx.conf`, `uid 101`, lecture seule) applique les en-têtes de sécurité (`Content-Security-Policy`, `Strict-Transport-Security`, `X-Frame-Options: DENY`, `Permissions-Policy`), masque `/metrics`, `/openapi.json` et `/api/docs`, et relaie l'appel vers `api:8000` (en filtrant les query strings des logs via `log_format path_only`).
3. `mlops_bridge.py` valide `SecurityContext` (`_require_mlops_read_access` ou `_require_mlops_admin_access` qui impose `ai:manage` **et** `ctx.mfa_verified`), interdit en non-développement tout ciblage du port académique `:8090` (imposant le port commercial isolé `:8092`), résout la clé du tenant dans `settings.mlops_tenant_keys`, relaie la requête via `httpx.AsyncClient` avec timeout strict, et annote chaque réponse d'un champ `provenance` (`synthetic_bootstrap`, `tenant_historical`, etc.) et `is_production_conversion_validated: false`.

### Trace B — Suivre une requête de Prédiction temps réel (de bout en bout)

```text
[1] Navigateur (mlops_lab.html)
    POST http://127.0.0.1:8088/api/v1/mlops/predict/lead
    Headers : Authorization: Bearer <JWT_RS256> | Idempotency-Key: demo-req-001
    Body    : {"lead_id":"LEAD-10000","estimated_amount_mad":95000,"discount_pct":8,
               "interactions_count":9,"response_time_hours":1.5,"days_in_stage":6,
               "account_tenure_months":24,"has_voice_contact":1,
               "channel":"voice","segment":"enterprise","region":"casablanca"}
        │
        ▼
[2] Nginx (infra/frontend/nginx.conf :8088) -> proxy_pass http://api:8000 (sans buffer)
        │
        ▼
[3] SELIA Bridge (src/backend/api/mlops_bridge.py)
    - Vérifie signature RS256 + rôle (ai:copilot / ai:agents / crm:read)
    - Résout tenant_id côté serveur -> injecte X-API-Key: <MLOPS_API_KEY>
    - Relaie POST /predict vers l'API MLOps
        │
        ▼
[4] MLOps FastAPI (mlops/src/selia_mlops/serving/app.py :8090)
    - authenticate_tenant() vérifie X-API-Key (hmac.compare_digest) -> tenant_id = "tenant-atlas"
    - store.get_by_idempotency_key("tenant-atlas", "demo-req-001") -> None (nouvelle requête)
    - runtimes["selia-lead-scoring"].ensure_loaded() -> RandomForest v12 (déjà en cache, SHA-256 vérifié)
    - validate_inference_dataframe(df) -> contrat Pandera OK (sinon 422)
    - model.predict_proba(df[ALL_FEATURES])[0, 1] -> probabilité + bande de risque (LOW/MEDIUM/HIGH)
    - store.log_prediction(...) -> INSERT dans prediction_history (SQLite WAL) -> pid = "pred-a1b2c3d4e5f6"
    - PREDICTIONS_TOTAL.inc() + PREDICTION_LATENCY_SECONDS.observe() + PREDICTION_PROBABILITY.observe()
        │
        ▼
[5] Réponse JSON retournée (HTTP 200)
    {
      "prediction_id": "pred-a1b2c3d4e5f6", "tenant_id": "tenant-atlas",
      "task_type": "lead_scoring", "lead_id": "LEAD-10000",
      "predicted_label": 1, "win_probability": 0.9412, "risk_band": "LOW",
      "model_name": "selia-lead-scoring", "model_version": "12",
      "algorithm": "candidate_random_forest", "feature_source": "payload",
      "latency_ms": 11.42, "idempotent_replay": false
    }
```

*(Note : si la même requête est renvoyée avec le même `Idempotency-Key: demo-req-001` après une coupure réseau, l'étape 4 court-circuite l'inférence et l'écriture SQLite et retourne exactement la ligne initiale avec `"idempotent_replay": true`.)*


---

## 6. Surveillance ML, Mathématiques de la Dérive, Évaluation Différée & Observabilité

### 6.1 Pourquoi surveiller un modèle après son déploiement ?

Un modèle qui obtient `test_roc_auc = 0.8391` le jour $J$ peut devenir silencieux et faux au jour $J+45$ sans jamais lever d'exception Python ni d'erreur HTTP `500`. Deux phénomènes en sont la cause :
- Le **Covariate Shift (dérive des entrées)** : la distribution $P(X)$ des prospects change (par exemple, une campagne publicitaire amène soudain 55 % de leads `web` au lieu de 20 %, et l'équipe saturée met 16 h à répondre au lieu de 4,5 h).
- Le **Concept Drift (dérive de la relation métier)** : la distribution conditionnelle $P(Y \mid X)$ évolue (par exemple, dans un contexte de marché tendu, offrir une remise très élevée érode la confiance au lieu de faciliter la vente).

Dans `mlops/src/selia_mlops/data/generator.py`, `generate_selia_leads_dataset(..., drift=True)` injecte **explicitement ces deux dérives** pour produire `mlops/data/processed/drift_batch.parquet` : il décale les distributions des 10 variables (`discount_pct`, `response_time_hours`, `channel`, `segment`, etc.) et modifie le logit métier (`logit = logit - 0.07 * discount_pct - 0.65`).

### 6.2 Intuition mathématique des contrôles statistiques (`mlops/src/selia_mlops/monitoring/drift.py`)

Plutôt que de reposer aveuglément sur une seule librairie boîte noire, `drift.py` croise **Evidently** (`Report(metrics=[DataDriftPreset()])`, qui génère `mlops/reports/drift_evidently.html`) avec quatre contrôles statistiques explicites dans `run_custom_statistical_controls()` :

1. **PSI (*Population Stability Index*) sur chaque variable numérique (`compute_psi()`)** :
   On découpe la distribution de référence (`train.parquet`) en 10 déciles ($b = 1 \dots 10$), puis on compare la proportion d'observations tombant dans chaque classe sur la référence ($p_b$) et sur le lot courant ($q_b$) :
   $$\mathrm{PSI} = \sum_{b=1}^{B} (q_b - p_b)\,\ln\!\left(\frac{q_b}{p_b}\right)$$
   - $\mathrm{PSI} < 0{,}10$ → **`OK`** (distribution stable).
   - $0{,}10 \le \mathrm{PSI} < 0{,}20$ → **`WARNING`** (`PSI_WARNING_THRESHOLD = 0.10`, surveillance renforcée).
   - $\mathrm{PSI} \ge 0{,}20$ → **`CRITICAL`** (`PSI_CRITICAL_THRESHOLD = 0.20`, dérive majeure confirmée).
   Dans `compute_psi()`, un plancher `eps = 1e-6` (`np.clip`) empêche toute division par zéro ou $\ln(0)$ si une classe est vide.

2. **Test de Kolmogorov-Smirnov bilatéral (`scipy.stats.ks_2samp`) sur chaque variable numérique** :
   Mesure la distance maximale $D = \sup_x |F_{\text{ref}}(x) - F_{\text{cur}}(x)|$ entre les fonctions de répartition empiriques. Si la *p-value* est inférieure à `KS_PVALUE_THRESHOLD = 0.05`, l'hypothèse nulle d'égalité des distributions est rejetée. Combiner PSI (amplitude pratique du décalage) et KS (significativité statistique) évite les faux négatifs sur des queues de distribution.

3. **Test du Chi-deux d'adéquation (`scipy.stats.chisquare`) sur chaque variable catégorielle (`channel`, `segment`, `region`)** :
   Compare les effectifs observés $O_c$ par modalité aux effectifs attendus $E_c$ issus des fréquences de référence. Une *p-value* inférieure à `CHI2_PVALUE_THRESHOLD = 0.05` signale une dérive catégorielle.

4. **Dérive des prédictions (*Prediction Shift*)** :
   `run_drift_analysis()` calcule aussi le PSI et le test KS sur les probabilités `predict_proba` sorties par le modèle champion sur la référence vs le lot courant. C'est un indicateur avancé extrêmement utile lorsque le *ground truth* n'est pas encore disponible.

#### Lecture des chiffres réels observés dans `mlops/reports/drift_summary.json` (`SYNTHETIC`)

| Indicateur vérifié (`drift_summary.json`) | Valeur observée | Seuil d'alerte (`config.py`) | Interprétation opérationnelle |
|---|---|---|---|
| `evidently.number_of_drifted_columns` | **`10 / 10`** (`drift_share = 1.0`) | `>= 0.30` | Toutes les variables numériques et catégorielles ont dérivé. |
| `numeric_controls.response_time_hours.psi` | **`6.8733`** (`ks_stat = 0.6064`, `p = 0.0`) | `>= 0.20` (`CRITICAL`) | Cause principale : temps de réponse explosé par surcharge commerciale. |
| `numeric_controls.discount_pct.psi` | **`4.1106`** (`ks_stat = 0.7047`, `p = 0.0`) | `>= 0.20` (`CRITICAL`) | Glissement fort vers des remises plus élevées. |
| `categorical_controls.channel.chi2_statistic` | **`355.5686`** (`p = 0.0`) | `p < 0.05` | Chute des leads `voice`/`whatsapp` et afflux de leads `web`. |
| `prediction_shift.psi` / `ks_statistic` | **`7.1672`** / **`0.7944`** (`p = 0.0`) | `>= 0.20` / `p < 0.05` | La distribution des scores de conversion prédits s'est déplacée massivement. |
| `overall_drift_alert` | **`true`** | Booléen combiné | Active `selia_mlops_drift_alert_active = 1` dans Prometheus et alerte Grafana. |

```python
# mlops/src/selia_mlops/monitoring/drift.py
for col in NUMERIC_FEATURES:
    psi = compute_psi(ref_vals, cur_vals)
    ks_stat, ks_p = ks_2samp(ref_vals, cur_vals)
    status = "CRITICAL" if psi >= PSI_CRITICAL_THRESHOLD else "WARNING" if psi >= PSI_WARNING_THRESHOLD else "OK"
    drifted = bool(psi >= PSI_CRITICAL_THRESHOLD or ks_p < KS_PVALUE_THRESHOLD)
    if drifted:
        drifted_features.append(col)
```

### 6.3 Évaluation différée (*Delayed Ground Truth* — `mlops/src/selia_mlops/monitoring/delayed_eval.py`)

**Lire le code pas à pas** :
- **Problème résolu** : le *drift* mesure un changement de distribution des entrées, pas directement la perte de précision métier. La vérité terrain (*ground truth* : affaire gagnée ou perdue, chiffre d'affaires encaissé, client résilié à 30 jours) arrive en différé.
- **Mécanisme** : `evaluate_delayed_ground_truth()` lit uniquement les lignes labellisées (`actual_label IS NOT NULL` ou `actual_value IS NOT NULL` pour `sales_forecasting`) filtrées par `tenant_id`, `task_type` et optionnellement `model_version` via `PredictionStore.fetch_labeled_predictions()`.
- **Métriques calculées** :
  - *Classification (`lead_scoring` / `customer_churn`)* : **Accuracy**, **Precision**, **Recall**, **F1**, **Brier Score** (erreur quadratique moyenne des probabilités prédites : plus elle est proche de `0`, mieux les probabilités sont calibrées) et **ROC-AUC** (calculée uniquement si les deux classes `0` et `1` sont présentes dans l'échantillon labellisé, évitant un crash `ValueError` sur petits lots — visible dans `mlops/reports/delayed_evaluation.json` où `labeled_count: 2` donne `roc_auc: null` proprement). L'alerte `degradation_alert` se déclenche si `accuracy < 0.65`.
  - *Régression (`sales_forecasting`)* : **MAE**, **RMSE** et **MAPE** (*Mean Absolute Percentage Error*). L'alerte se déclenche si `mape > 0.20` (plus de 20 % d'erreur relative moyenne).

### Diagramme 5 — Boucle de Surveillance : Drift, Ground Truth Différé & Réaction

![Boucle de surveillance ML : drift Evidently/PSI, ground truth différé et réentraînement Prefect](assets/mlops-diagrams/05-drift-ground-truth-loop.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 5</summary>

```mermaid
flowchart LR
    subgraph PROD["1. Production & Audit"]
        SERVE["Prédictions servies (/predict)"]
        LEDGER["Journal SQLite (prediction_history)"]
    end

    subgraph DRIFT["2. Détection de Dérive"]
        SIM["Lot dérivé (drift_batch.parquet)"]
        CTRL["Evidently + PSI/KS/Chi2 (drift.py)"]
    end

    subgraph FEEDBACK["3. Véritables Réponses & Action"]
        GT["Arrivée Ground Truth (/ground-truth)"]
        EVAL["Évaluation différée (delayed_eval.py)"]
        PROM["Gauges Prometheus & Grafana"]
        FLOW["Prefect (monitoring_and_retraining_flow)"]
    end

    SERVE --> LEDGER
    SIM --> CTRL
    CTRL -->|"PSI max + Alerte"| PROM
    GT -->|"UPDATE actual_label/value"| LEDGER
    LEDGER --> EVAL
    EVAL -->|"Accuracy / F1 / MAPE"| PROM
    CTRL --> FLOW
    EVAL -->|"degradation_alert"| FLOW

    style PROD fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style DRIFT fill:#FBEBD2,stroke:#6B3C00,stroke-width:1.5px,color:#0B0B0B
    style FEEDBACK fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
```

</details>

### 6.4 Observabilité de service : `Prometheus` et `Grafana`

`mlops/src/selia_mlops/serving/metrics.py` isole les métriques MLOps dans un registre dédié `MLOPS_REGISTRY = CollectorRegistry(auto_describe=True)` servi sur `GET /metrics` :

| Métrique Prometheus | Type | Labels / Buckets | Rôle opérationnel |
|---|---|---|---|
| `selia_mlops_predictions_total` | `Counter` | `model_version`, `predicted_label`, `feature_source` | Suivi du volume de prédictions par version et source (`payload` vs `feast_online`). |
| `selia_mlops_prediction_errors_total` | `Counter` | `error_type` | Détecte les tentatives de spoofing (`tenant_spoofing_blocked`), clés invalides (`unauthorized`), échecs Pandera ou modèles indisponibles. |
| `selia_mlops_prediction_latency_seconds` | `Histogram` | `5ms` → `2.5s` | Calcule les quantiles p50 / p95 / p99 de latence dans Grafana. |
| `selia_mlops_prediction_probability` | `Histogram` | `0.1` → `1.0` | Visualise en continu la distribution des scores de conversion. |
| `selia_mlops_active_model_version` | `Gauge` | — | Affiche instantanément quelle version `@champion` est en mémoire (passe de `12` à `11` sur rollback). |
| `selia_mlops_drift_max_psi` | `Gauge` | — | Dernier PSI maximal observé entre référence et lot courant. |
| `selia_mlops_drift_alert_active` | `Gauge` | — | Drapeau binaire (`1` = dérive active, `0` = normal). |
| `selia_mlops_delayed_ground_truth_accuracy` | `Gauge` | — | Accuracy réelle mesurée sur les prédictions ayant reçu leur ground truth. |

`mlops/infra/prometheus.yml` configure un scrape toutes les `10s` sur `mlops-api:8090/metrics`. Grafana (`:3030`) charge automatiquement la source de données (`mlops/infra/grafana/provisioning/datasources/prometheus.yml`) et le tableau de bord `mlops/infra/grafana/provisioning/dashboards/selia-mlops-dashboard.json` (**7 panneaux** : *Active Champion Model Version*, *Total Predictions Served*, *Max Feature PSI (Drift Control)*, *Delayed Ground-Truth Accuracy*, *Prediction Latency p95 (seconds)*, *Predictions by Label & Feature Source*, *Auth Failures & Prediction Errors*).

### Trace C — Suivre un scénario Dérive → Ground Truth Différé → Rollback / Réentraînement

1. **Déclenchement de la dérive** : un administrateur authentifié appelle `POST /monitoring/drift/simulate` avec `X-Admin-Key: <MLOPS_ADMIN_API_KEY>` (ou `monitoring_and_retraining_flow()` via Prefect).
2. **Analyse statistique (`drift.py`)** : `app.py` charge `train.parquet` et `drift_batch.parquet`, calcule les probabilités prédites par le `@champion` actuel (`v12`), puis invoque `run_drift_analysis()`. Evidently génère `mlops/reports/drift_evidently.html` et `drift_summary.json` ; `DRIFT_MAX_PSI.set(6.8733)` et `DRIFT_ALERT_ACTIVE.set(1.0)` basculent immédiatement dans Prometheus/Grafana.
3. **Arrivée des vraies réponses (`storage.py` + `delayed_eval.py`)** : plusieurs jours plus tard, le CRM envoie `POST /ground-truth` (`{"prediction_id": "pred-...", "actual_label": 0}`) pour les prospects clos. `GET /evaluation/delayed` recalcule l'accuracy réalisée ; si elle passe sous `0.65`, `status` passe à `"DEGRADED"` et `degradation_alert` passe à `true`.
4. **Réaction gouvernée (deux options)** :
   - **Rollback immédiat (sécurité)** : l'opérateur appelle `POST /model/rollback` (`X-Admin-Key`, `{"reason": "Drift PSI=6.87 + accuracy degraded"}`). `rollback_to_previous_champion()` bascule `@champion` de `v12` vers `v11` (`baseline_logistic_regression`), consigne l'événement `ROLLBACK` dans `mlops/state/registry_audit.jsonl`, et `runtimes["selia-lead-scoring"].reload()` recharge `v11` en mémoire après contrôle SHA-256 (`selia_mlops_active_model_version` passe immédiatement à `11`).
   - **Réentraînement automatisé (Prefect)** : `monitoring_and_retraining_flow(retrain_on_drift=True)` détecte `overall_drift_alert or degradation_alert` et relance `task_train_and_promote()` pour entraîner et soumettre un nouveau candidat à la porte qualité.

---

## 7. Orchestration Prefect, Feature Store Feast, Conteneurisation, CI/CD & IaC

### 7.1 Orchestration des traitements (`mlops/src/selia_mlops/orchestration/flows.py`)

**Lire le code pas à pas** :
- Le module définit 6 `@task` atomiques (`task_prepare_datasets` avec `retries=1, retry_delay_seconds=2`, `task_validate_splits`, `task_materialize_feast`, `task_train_and_promote`, `task_detect_drift`, `task_delayed_ground_truth`) assemblées en deux `@flow` Prefect 3 :
  - `training_and_promotion_flow(n_samples=1800, seed=42)` : chaîne complète de préparation jusqu'à la promotion MLflow.
  - `monitoring_and_retraining_flow(retrain_on_drift=False)` : détection de dérive + évaluation différée + branchement conditionnel de réentraînement.
- **Nuance d'architecture (`ADAPTED`)** : afin de rester léger sur un poste développeur à 16 Go de RAM (qui exécute déjà Docker, PostgreSQL, Ollama et `kind`), ces flows Prefect 3 tournent en mode éphémère/CLI (`poetry run python -m selia_mlops.orchestration.flows`) sans démarrer un conteneur serveur Prefect UI permanent sur `:4200` dans `mlops/docker-compose.yml`. Les tests `mlops/tests/test_prefect_flows.py` valident l'exécution réelle des deux flows de bout en bout.

### 7.2 Feature Store complémentaire (`Feast` : `feature_store.yaml`, `features.py`, `store.py`)

> **Pourquoi Feast est-il utile même sur un projet de taille moyenne ?**
> Sans Feature Store, l'équipe Data calcule souvent des agrégats en Python/Pandas lors de l'entraînement, puis l'équipe Backend réécrit les mêmes requêtes SQL en production — créant un écart silencieux (*training-serving skew*). **Feast** impose une définition unique (`lead_commercial_features` dans `mlops/feature_repo/features.py`, TTL 365 jours) partagée entre le store offline (`FileSource` Parquet pour les jointures temporelles *point-in-time* via `fetch_historical_features()`) et le store online (`sqlite` dans `mlops/feature_repo/data/online_store.db` pour les lectures basse latence sur `POST /predict/by-lead`).

Point clé de sécurité dans `mlops/src/selia_mlops/features/store.py` : Feast stocke aussi la colonne `tenant_id`, et `fetch_online_features(lead_ids, tenant_id=tenant_id)` écarte silencieusement toute ligne appartenant à un autre locataire (`if tenant_id is not None and row_tenant != tenant_id: continue`). Ainsi, un appel `POST /predict/by-lead` authentifié pour `tenant-acme` demandant un `lead_id` appartenant à `tenant-atlas` reçoit proprement une erreur `404` sans fuite d'information.

### 7.3 Conteneurisation (`Docker` & `Docker Compose`) et durcissement sécurité

| Stack Compose | Fichiers | Services & Images | Durcissement sécurité vérifié |
|---|---|---|---|
| **SELIA Cœur + Frontend dédié** | `docker-compose.canonical.yml`, `docker-compose.app.yml`, `infra/frontend/Dockerfile`, `infra/frontend/nginx.conf` | `postgres`, `redis`, `minio`, `migrate`, `api`, `worker`, `frontend` (`:8088`) | `read_only: true`, `tmpfs: ["/tmp"]`, `cap_drop: ["ALL"]`, `no-new-privileges:true`, Nginx non-root (`uid 101`), CSP stricte, `/metrics` et `/api/docs` bloqués en `404`. |
| **MLOps Académique** | `mlops/Dockerfile`, `mlops/docker-compose.yml` | `mlflow-server` (`:5050`), `mlops-api` (`:8090`), `mlops-prometheus` (`:9091`), `mlops-grafana` (`:3030`) | Image `python:3.12-slim` non-root (`uid 10001`), healthcheck HTTP `/health`, bind loopback `127.0.0.1` uniquement, secrets obligatoires via `${VAR:?...}`, signup/anonymous Grafana désactivés. |
| **MLOps Commercial Isolé** | `infra/docker-compose.commercial-mlops.yml` | `commercial-mlflow` (`:5055`), `commercial-mlops-api` (`:8092`) | Projet Compose dédié (`selia-commercial-mlops`), volumes séparés `selia-comm-*`, clés dédiées + dérivation HMAC par tenant (`COMM_ML_TENANT_KEY_SECRET`). |

### 7.4 CI/CD `GitHub Actions` (`.github/workflows/academic-mlops.yml`)

Le workflow `academic-mlops-ci` est strictement filtré sur `paths: ["mlops/**", ".github/workflows/academic-mlops.yml"]` (plus déclenchement manuel `workflow_dispatch`) avec permissions minimales (`contents: read`). Il garantit deux barrières automatiques à chaque push/PR :
1. **`mlops-pipeline-and-tests`** (`ubuntu-24.04`, timeout 25 min) : installe Poetry `2.1.2`, exécute les 7 suites `pytest` (`poetry run pytest tests/ -v --tb=short`), rejoue `bash scripts/run_pipeline.sh`, et archive `mlops/reports/` en artefact téléchargeable.
2. **`devops-validation`** (`ubuntu-24.04`, timeout 15 min) : valide `docker compose -f mlops/docker-compose.yml config --quiet` (avec variables factices `ci-placeholder-*`), construit l'image Docker `selia-mlops-api:ci`, puis valide `terraform fmt -check`, `terraform init -backend=false` et `terraform validate` (Terraform `1.9.8`).

### 7.5 Répartition des rôles : Docker Compose vs. Kubernetes (`kind`) vs. Terraform

Une question fréquente en soutenance est : *« Pourquoi avoir à la fois Docker Compose, des manifestes Kubernetes et du code Terraform ? »* Voici la séparation exacte implémentée dans SELIA :

- **Docker Compose (`mlops/docker-compose.yml`)** : idéal pour le développement rapide et la démonstration complète multi-services sur un seul hôte (API + MLflow + Prometheus + Grafana reliés en une commande).
- **Kubernetes via `kind` (`mlops/k8s/kind-config.yaml`, `mlops/k8s/*.yaml`)** : démontre l'orchestration de conteneurs orientée production — redémarrage automatique sur échec de `livenessProbe` (`/health`), mise en service uniquement quand le modèle champion est chargé (`readinessProbe` sur `/ready`), initialisation reproductible par `initContainer` (`bootstrap-model-artifacts` qui prépare les données, matérialise Feast et entraîne le champion avant le démarrage de `uvicorn`), limites CPU/RAM (`100m`–`500m`, `256Mi`–`1Gi`), exécution non-root (`runAsUser: 10001`), et exposition sur `NodePort 30890` (`127.0.0.1:8095`) dans le namespace `selia-mlops`.
- **Terraform (`mlops/terraform/main.tf`, `variables.tf`, `outputs.tf`, `versions.tf`)** : introduit l'**Infrastructure-as-Code (IaC)** avec calcul de plan (`terraform plan`), état suivi (`terraform.tfstate`), variables typées et marquées `sensitive = true` (`mlops_api_key`), et provisionnement idempotent dans un **second namespace isolé** `selia-mlops-tf` exposé sur `NodePort 30891` (`127.0.0.1:8096`) afin de pouvoir démontrer `kubectl` et `terraform` côte à côte sur le même cluster `kind` (`selia-mlops-lab`) sans conflit de ressources.

### Diagramme 6 — Topologie CI/CD, Conteneurisation, Kubernetes (`kind`), Terraform & Observabilité

![Topologie CI/CD GitHub Actions, Docker Compose, Kubernetes kind, Terraform et Observabilité](assets/mlops-diagrams/06-infra-cicd-topology.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 6</summary>

```mermaid
flowchart TB
    subgraph CI["1. Code & Intégration Continue"]
        GIT["Git & GitHub (feat/academic-mlops-devops)"]
        GHA["GitHub Actions (academic-mlops.yml)"]
        IMG["Image Docker (selia-mlops-api:1.0.0)"]
    end

    subgraph LOCAL["2. Exécution Locale & Observabilité"]
        COMP["Docker Compose (mlops/docker-compose.yml)"]
        FEASTS["Feast Online Store (SQLite)"]
        PROMG["Prometheus (:9091) + Grafana (:3030)"]
    end

    subgraph IAC["3. Infrastructure-as-Code & Kubernetes"]
        KCTL["Manifestes K8s (mlops/k8s/*.yaml)"]
        TF["Terraform (mlops/terraform/main.tf)"]
        KIND["Cluster kind (selia-mlops-lab)"]
        NS1["Namespace selia-mlops (:8095)"]
        NS2["Namespace selia-mlops-tf (:8096)"]
    end

    GIT --> GHA
    GHA -->|"pytest + docker build + terraform validate"| IMG
    IMG --> COMP
    IMG -->|"kind load docker-image"| KIND
    KCTL --> NS1
    TF --> NS2
    KIND --> NS1
    KIND --> NS2
    COMP --> FEASTS
    COMP --> PROMG

    style CI fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style LOCAL fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
    style IAC fill:#E2EAF6,stroke:#1D4787,stroke-width:1.5px,color:#0B0B0B
```

</details>

---

## 8. Modes de Défaillance & Filets de Sécurité (« Que se passe-t-il si ça casse ? »)

Une architecture MLOps mature ne se juge pas seulement lorsque tout fonctionne, mais sur la façon dont chaque couche échoue proprement (*fail-closed*, message exploitable, zéro corruption silencieuse). Le tableau suivant résume les 10 scénarios de panne réellement codés et testés dans SELIA :

| # | Scénario de défaillance | Garde-fou dans le code | Comportement exact (HTTP / Exception) | Impact & Remédiation |
|---|---|---|---|---|
| 1 | Clé `X-API-Key` absente ou invalide | `authenticate_tenant()` (`app.py`) | HTTP **`401 Unauthorized`** + `PREDICTION_ERRORS_TOTAL{error_type="unauthorized"}` | Aucune donnée exposée ; journalisé dans Prometheus/Grafana. |
| 2 | Tentative d'usurpation d'un autre tenant (`X-Tenant-ID` ≠ tenant lié à la clé) | `authenticate_tenant()` (`app.py`) | HTTP **`403 Forbidden`** + `error_type="tenant_spoofing_blocked"` | Isolation multi-tenant stricte garantie côté serveur. |
| 3 | `MLOPS_ADMIN_API_KEY` non configurée (ex. déploiement Terraform de base) | `require_admin_key()` (`app.py`) | HTTP **`503 Service Unavailable`** (*fail-closed*, zéro repli vers `X-API-Key`) | Empêche toute promotion, rollback ou simulation de dérive non autorisée. |
| 4 | Appel admin via le bridge SELIA sans MFA ou sans rôle `ai:manage` | `_require_mlops_admin_access()` (`mlops_bridge.py`) | HTTP **`403 Forbidden`** avant même tout appel réseau vers l'API MLOps | Défense en profondeur RBAC + step-up MFA. |
| 5 | Payload d'inférence hors contrat (ex. remise > 60 %, canal inconnu) | Pydantic + `validate_inference_dataframe()` (`validation.py`, `app.py`) | HTTP **`422 Unprocessable Entity`** + `error_type="pandera_validation"` | Le modèle ne reçoit jamais de valeurs corrompues ou NaN inattendues. |
| 6 | Fuite de `lead_id` entre `train`, `val` et `test` | `validate_splits()` (`validation.py`) | Lève `ValueError("Data leakage detected...")` et interrompt le pipeline | Empêche tout entraînement sur des splits contaminés. |
| 7 | Modèle candidat sous les seuils qualité (`val_roc_auc < 0.72` ou `val_f1 < 0.65` ou ≤ Dummy) | Porte qualité dans `run_training_and_selection()` (`pipeline.py`) | Retourne `action: "GATE_REJECTED"` ; `@champion` n'est pas modifié | Le modèle actuellement en production reste protégé. |
| 8 | Artefact modèle altéré sur disque après promotion | `load_champion_model()` (`registry.py`) | Compare le SHA-256 calculé au tag `artifact_sha256` → `RuntimeError` → HTTP **`503`** | Empêche le chargement d'un fichier sérialisé corrompu ou falsifié. |
| 9 | Requête dupliquée après timeout client (`Idempotency-Key` identique) | Index unique `uq_pred_tenant_idempotency` (`storage.py`) + check dans `app.py` | HTTP **`200 OK`** renvoyant la prédiction initiale (`"idempotent_replay": true`) | Zéro doublon dans `predictions.db` et métriques cohérentes. |
| 10 | Service MLOps ou MLflow indisponible / timeout | `mlops_bridge.py` (`httpx.TimeoutException` / `HTTPError`) + sonde `/ready` | Bridge renvoie **`504`** / **`502`** ; sonde K8s `/ready` renvoie **`503`** | Le cœur CRM/Voix SELIA reste 100 % disponible ; K8s retire le pod du routage. |

---

## 9. Guide Soutenance : Commandes de Démonstration, 12 Q&A Jury & Glossaire

### 9.1 Commandes de démonstration locales vérifiées (zéro secret en dur)

```bash
# 1. Préparer l'environnement Poetry, DVC local, datasets et Feast online store
bash mlops/scripts/bootstrap.sh

# 2. Exécuter les 7 suites de tests MLOps (Pandera, MLflow, API, SQLite, Drift, Feast, Prefect, Sécurité)
cd mlops && poetry run pytest tests/ -v

# 3. Rejouer la chaîne complète (données -> Pandera -> Feast -> MLflow -> Drift Evidently)
bash mlops/scripts/run_pipeline.sh
# Ou via DVC (ne réexécute que les étapes dont les dépendances ont changé) :
cd mlops && poetry run dvc repro

# 4. Démarrer la pile Docker Compose académique (API :8090, MLflow :5050, Prometheus :9091, Grafana :3030)
export MLOPS_API_KEY="<MLOPS_API_KEY>"
export MLOPS_ADMIN_API_KEY="<MLOPS_ADMIN_API_KEY>"
export GRAFANA_ADMIN_PASSWORD="<GRAFANA_ADMIN_PASSWORD>"
docker compose -f mlops/docker-compose.yml up -d --build

# 5. Vérifier un appel /predict idempotent, un ground truth et l'évaluation différée
curl -s -X POST http://127.0.0.1:8090/predict \
  -H "Content-Type: application/json" -H "X-API-Key: <MLOPS_API_KEY>" -H "Idempotency-Key: soutenance-001" \
  -d '{"lead_id":"LEAD-10000","estimated_amount_mad":95000,"discount_pct":8,"interactions_count":9,"response_time_hours":1.5,"days_in_stage":6,"account_tenure_months":24,"has_voice_contact":1,"channel":"voice","segment":"enterprise","region":"casablanca"}'

curl -s -X POST http://127.0.0.1:8090/ground-truth \
  -H "Content-Type: application/json" -H "X-API-Key: <MLOPS_API_KEY>" \
  -d '{"lead_id":"LEAD-10000","actual_label":1}'

curl -s http://127.0.0.1:8090/evaluation/delayed -H "X-API-Key: <MLOPS_API_KEY>"

# 6. Vérifier le plan Terraform contre le cluster local kind (sans modifier l'état)
cd mlops/terraform && export TF_VAR_mlops_api_key="<MLOPS_API_KEY>" && terraform plan
```

### 9.2 Banque de 12 Questions-Réponses Jury (30–45 s chacune)

#### Thème A — Données, Modélisation & Évaluation

1. **Pourquoi avoir mis en place un split 60/20/20 pour le lead scoring et un split 70/15/15 chronologique pour la prévision de ventes ?**
   Le lead scoring traite des prospects indépendants : un découpage stratifié 60 % train / 20 % validation / 20 % test préserve le ratio de conversion tout en réservant `val` au choix de l'algorithme et `test` à une mesure finale non biaisée. Pour la prévision de chiffre d'affaires (`forecasting.py`), les observations sont corrélées dans le temps (`lag_1`, `lag_7`, `rolling_mean_7`) : un mélange aléatoire provoquerait un *look-ahead bias*, d'où l'assertion stricte `train_df["date"].max() < val_df["date"].min() < test_df["date"].min()`.

2. **Vos modèles de référence (*baselines*) ont-ils réellement changé une décision d'architecture ?**
   Oui, de façon mesurable. Sur le *Customer Churn* (`churn_summary.json`), `baseline_logreg` obtient `val_roc_auc = 0.845` et bat `candidate_rf` (`0.8254`) ; il est donc promu champion automatiquement. Sur le *Sales Forecasting* (`forecasting_summary.json`), `candidate_ridge` (`MAE = 4 740 MAD`) bat `GradientBoostingRegressor` (`7 328 MAD`) et la baseline naïve `J-7` (`8 559 MAD`), car la régression linéaire extrapole la tendance temporelle contrairement aux arbres. Cela prouve qu'un modèle complexe n'est retenu que s'il justifie son coût.

3. **Comment garantissez-vous qu'il n'y a aucune fuite de données (*data leakage*) lors du prétraitement ?**
   Deux verrous se complètent : `validate_splits()` dans `validation.py` échoue immédiatement si un `lead_id` apparaît dans deux splits, et `build_preprocessor()` dans `pipeline.py` encapsule l'imputation, le `StandardScaler` et le `OneHotEncoder` **à l'intérieur** du `Pipeline` scikit-learn. Les paramètres statistiques ne sont donc estimés que sur `X_train` et réutilisés à l'identique en validation, test et production.

#### Thème B — Cycle de Vie MLflow, Drift & Évaluation Différée

4. **Comment fonctionne concrètement un rollback de modèle sans interruption de service ?**
   Lors de toute promotion (`registry.py`), la version remplacée est conservée sous l'alias `@previous-champion`. Sur incident, un appel authentifié `POST /model/rollback` bascule l'alias `@champion` vers `@previous-champion`, journalise l'opération dans `mlops/state/registry_audit.jsonl`, puis déclenche `ModelRuntime.reload()` qui recharge le modèle précédent en mémoire après vérification SHA-256 et met à jour la jauge Prometheus `selia_mlops_active_model_version` sans redémarrer le conteneur.

5. **Quelle différence faites-vous entre dérive statistique (*drift*) et dégradation réelle de performance ?**
   Le *drift* (`drift.py` : Evidently + PSI + KS + Chi-deux) est un **signal précoce sans labels** qui détecte que la population de prospects en production s'écarte de la population d'entraînement (`max_psi = 6.87` sur le lot simulé). L'évaluation différée (`delayed_eval.py`) mesure la **performance métier réelle** (Accuracy, F1, Brier, MAPE) dès que les vraies issues commerciales arrivent via `POST /ground-truth`. Les deux sont complémentaires : le drift alerte vite, le ground truth confirme l'impact réel.

6. **Pourquoi utiliser à la fois Evidently et des contrôles statistiques personnalisés (PSI, KS, Chi-deux) ?**
   Evidently génère rapidement un rapport HTML visuel riche (`drift_evidently.html`) idéal pour l'analyse humaine, mais ses paramètres par défaut peuvent varier d'une version à l'autre. Nos contrôles personnalisés (`compute_psi`, `ks_2samp`, `chisquare`) offrent des seuils explicites, auditables et stables dans `config.py` (`PSI >= 0.20`, `p < 0.05`) qui alimentent directement les jauges Prometheus et le critère de réentraînement Prefect.

#### Thème C — Serving FastAPI, Sécurité & Stockage

7. **Pourquoi utiliser SQLite (`predictions.db`) pour les prédictions alors que SELIA utilise PostgreSQL pour le CRM ?**
   PostgreSQL avec Row-Level Security est la source de vérité critique du CRM, des stocks et des paiements. Le sous-système MLOps académique est conçu comme un composant autonome et portable : SQLite en mode `WAL` (`busy_timeout=5000`, index unique sur `(tenant_id, idempotency_key)`) offre un journal d'audit durable, concurrent en lecture/écriture et zéro-configuration, sans créer de couplage de schéma avec la base commerciale.

8. **Comment protégez-vous l'API de prédiction contre l'usurpation de tenant et l'élévation de privilèges ?**
   L'API ne fait jamais confiance au header client `X-Tenant-ID` : `authenticate_tenant()` résout le tenant autoritatif uniquement à partir de la clé `X-API-Key` comparée en temps constant (`hmac.compare_digest`), et rejette en `403` toute discordance avec `X-Tenant-ID`. Les routes d'administration (`promote`, `rollback`, `drift/simulate`) exigent un header séparé `X-Admin-Key` qui échoue en `503` (*fail-closed*) si `MLOPS_ADMIN_API_KEY` n'est pas configurée — et côté console SELIA, `mlops_bridge.py` exige en plus un JWT RS256, `ai:manage` et un step-up MFA.

9. **À quoi sert le scellement SHA-256 des artefacts dans `registry.py` ?**
   Les modèles `scikit-learn` reposent sur la sérialisation Python (`pickle`/`joblib`). Calculer le SHA-256 de l'artefact au moment de la promotion (`stamp_model_artifact_integrity`) et le revérifier avant chargement (`load_champion_model`) protège l'API contre la corruption de stockage ou l'altération malveillante d'un fichier modèle avant sa désérialisation.

#### Thème D — Orchestration, Feature Store & Infrastructure DevOps

10. **Quel problème concret résout Feast dans votre architecture ?**
    Feast élimine le *training-serving skew* en centralisant la définition des 10 caractéristiques commerciales dans `mlops/feature_repo/features.py`. L'entraînement et l'inférence `POST /predict/by-lead` consomment exactement la même définition, avec un filtre explicite sur `tenant_id` lors de la lecture du store en ligne SQLite afin d'empêcher tout accès inter-locataires.

11. **Pourquoi combiner Docker Compose, Kubernetes (`kind`) et Terraform sur une machine locale ?**
    Chaque outil démontre une compétence DevOps distincte sans duplication : Docker Compose lance la pile complète avec observabilité (`MLflow` + `Prometheus` + `Grafana`), `kind` valide la portabilité cloud-native (`initContainer`, sondes `/health` et `/ready`, quotas CPU/RAM, non-root) dans `selia-mlops` (`:8095`), et Terraform prouve le provisionnement déclaratif et idempotent en Infrastructure-as-Code dans un namespace séparé `selia-mlops-tf` (`:8096`).

12. **Quelles sont les limites actuelles du sous-système académique et comment évoluerait-il en production ?**
    Trois limites sont assumées en toute transparence : (1) les datasets MLOps académiques sont synthétiques (`SYNTHETIC`) ; (2) Prefect 3 tourne en mode éphémère/CLI sans serveur UI permanent dans Compose ; (3) en production réelle à grande échelle, on remplacerait le remote DVC local par S3/MinIO, le store online Feast SQLite par Redis, le stockage `emptyDir` K8s par des `PersistentVolumeClaim`, et l'historique SQLite par un schéma dédié PostgreSQL — sans changer l'architecture des modules Python ni les contrats d'API.

---

### 9.3 Glossaire Technique (FR / EN)

| Terme (EN / FR) | Définition concise dans le contexte de SELIA |
|---|---|
| **Baseline** *(Modèle de référence)* | Modèle volontairement simple (`DummyClassifier`, `LogisticRegression`, `NaiveLag7Baseline`) servant de plancher minimal de performance à dépasser. |
| **Brier Score** | Erreur quadratique moyenne entre probabilités prédites et issues réelles (`0` ou `1`) ; mesure la calibration des probabilités. |
| **Champion / Previous-Champion** | Alias MLflow Model Registry désignant la version actuellement servie (`@champion`) et la version de repli immédiat (`@previous-champion`). |
| **Concept Drift** *(Dérive de concept)* | Modification de la relation réelle $P(Y \mid X)$ entre caractéristiques et résultat métier (ex. impact changeant des remises). |
| **Covariate Shift** *(Dérive des variables)* | Changement de la distribution des entrées $P(X)$ entre l'entraînement et la production. |
| **Data Leakage** *(Fuite de données)* | Intrusion d'informations du jeu de validation/test (ou du futur) dans l'entraînement ou le prétraitement, faussant l'évaluation. |
| **DVC** *(Data Version Control)* | Outil de versionnement des datasets/artefacts par empreinte MD5 et d'exécution reproductible de pipelines (`dvc.yaml`). |
| **Fail-Closed** *(Échec fermé)* | Comportement de sécurité consistant à refuser l'accès (`401`/`403`/`503`) dès qu'une clé ou une configuration est absente ou invalide. |
| **Feature Store** *(Feast)* | Registre unifié stockant et servant les mêmes caractéristiques ML en entraînement (offline) et en inférence (online). |
| **Ground Truth** *(Vérité terrain)* | Véritable résultat métier observé en différé après une prédiction (`deal_won`, chiffre d'affaires réel, churn à 30 jours). |
| **Idempotency-Key** | Clé client garantissant qu'une requête répétée après coupure réseau renvoie la réponse initiale sans dupliquer l'écriture SQLite. |
| **InitContainer** | Conteneur Kubernetes exécuté jusqu'à réussite avant le démarrage du conteneur principal (ici `bootstrap-model-artifacts`). |
| **kind** *(Kubernetes in Docker)* | Outil faisant tourner un véritable cluster Kubernetes local dans des conteneurs Docker (`selia-mlops-lab`). |
| **KS Test** *(Kolmogorov-Smirnov)* | Test non paramétrique mesurant l'écart maximal entre deux distributions cumulées empiriques numériques. |
| **MAPE / MAE / RMSE** | Métriques d'erreur de régression utilisées pour la prévision de CA (`forecasting.py`) : erreur relative (%), absolue (MAD) et quadratique. |
| **Pandera** | Librairie de validation de schémas de DataFrames Pandas (types, bornes, unicité, valeurs autorisées) en mode `lazy=True`. |
| **PSI** *(Population Stability Index)* | Indice mesurant la divergence de distribution d'une variable entre référence et production (`>= 0.10` warning, `>= 0.20` critique). |
| **Rollback** *(Retour arrière)* | Bascule contrôlée et auditée de `@champion` vers `@previous-champion` suite à une dérive ou une dégradation de qualité. |
| **Training-Serving Skew** | Divergence entre les transformations de features appliquées à l'entraînement et celles appliquées en production. |
| **WAL** *(Write-Ahead Logging)* | Mode de journalisation SQLite permettant des lectures concurrentes pendant les écritures multi-requêtes (`PRAGMA journal_mode=WAL`). |
