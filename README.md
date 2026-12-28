# SELIA — Plateforme SaaS d'Agent Commercial Vocal IA, CRM Multi-Tenant & MLOps

**SELIA** est une plateforme SaaS multi-tenant unifiée combinant un **agent commercial vocal temps réel multilingue** (FR / EN / AR / Darija / Arabizi), un **cœur CRM & commerce déterministe** (clients, catalogue, inventaire multi-entrepôts, tarification exacte en centimes, devis scellés SHA-256, approbations quatre-yeux, commandes, paiements, facturation, workflows durables) et un **laboratoire MLOps & DevOps complet** couvrant les 15 briques technologiques et les 6 garde-fous d'ingénierie ML de bout en bout.

> **Principe fondateur** — L'IA interprète, synthétise et propose, mais n'a jamais d'autorité directe sur les prix, les stocks, les remises, les paiements ou l'isolation des locataires. Toute vérité commerciale repose sur des services métier déterministes et **PostgreSQL 16 (`FORCE RLS`)**.

---

## 1. Architecture Globale

```mermaid
flowchart TB
    subgraph CORE["SELIA Core Platform (Docker Compose core)"]
        UI["Console Web SELIA (Nginx :8088, non-root, ro, CSP)"]
        API["API Cœur FastAPI (31 routeurs /api/v1, 6 middlewares)"]
        VOICE["Voix & Sales Intel (WebSocket, VAD/Barge-In, ATP Stock)"]
        WF["WorkflowEngine (7 Sagas Durables) + Worker"]
        DATA["PostgreSQL 16 (94 tables, FORCE RLS) + Redis Lua + MinIO"]
        OLLAMA["Ollama Local (:11434 — 4B / 9B Exclusion Mutuelle)"]
    end

    subgraph MLOPS["SELIA MLOps Lab (mlops/ — Pile Isolée)"]
        MLAPI["API Prédictive FastAPI (:8090, X-API-Key, ModelRuntime)"]
        SQLITE["SQLite WAL (predictions.db, Idempotency-Key)"]
        FEAST["Feast Feature Store (Parquet Offline + SQLite Online)"]
        MLFLOW["MLflow Tracking & Model Registry (:5050, SHA-256)"]
        DRIFT["Evidently + PSI/KS/Chi2 + Delayed Ground Truth"]
        OBS["Prometheus (:9091) + Grafana (:3030) + Prefect 3 + kind/Terraform"]
    end

    UI --> API
    API --> VOICE
    API --> WF
    API --> DATA
    VOICE --> OLLAMA
    API -->|"mlops_bridge.py (JWT RS256 + RBAC + MFA)"| MLAPI
    MLAPI --> SQLITE
    MLAPI --> FEAST
    MLAPI --> MLFLOW
    MLAPI --> DRIFT
    OBS -->|"Scrape /metrics (10s)"| MLAPI

    style CORE fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style MLOPS fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
```

### Services et ports locaux (`127.0.0.1` uniquement)

| Pile | Service | Port local | Rôle |
|---|---|---|---|
| **Core** | `selia-frontend` (Nginx `uid 101`, `read_only`) | `:8088` | Console web (`/app/login.html`), reverse-proxy API & WebSocket vocal |
| **Core** | `selia-postgres` / `selia-redis` / `selia-minio` | `:5432` / `:6379` / `:9000` | Données CRM (`FORCE RLS`), rate-limiting Lua Redis, stockage S3 |
| **Core** | Ollama local (optionnel pour LLM voix) | `:11434` | Inférence locale `qwen3.5:4b` (résident) / `qwen3.5:9b-q4_K_M` (à la demande) |
| **MLOps** | `selia-mlops-api` (FastAPI `uid 10001`) | `:8090` | Inférence Lead Scoring, Forecasting & Churn + SQLite WAL + `/metrics` |
| **MLOps** | `selia-mlops-mlflow` | `:5050` | MLflow Tracking & Model Registry (`@champion` / `@previous-champion`) |
| **MLOps** | `selia-mlops-prometheus` / `selia-mlops-grafana` | `:9091` / `:3030` | Collecte métriques (`10s`) & dashboard provisionné à 7 panneaux |
| **K8s Lab** | Cluster `kind` (`selia-mlops-lab`) | `:8095` / `:8096` | `kubectl` (`selia-mlops`) et Terraform (`selia-mlops-tf`) isolés |

---

## 2. Démarrage Rapide pour Évaluation (Clone → Exécution)

```bash
git clone https://github.com/soubaibiomar/Sales-agent.git
cd Sales-agent
```

### Parcours A — Laboratoire MLOps (recommandé pour évaluation rapide, sans GPU)

Exécute l'intégralité de la chaîne Python 3.12 (`Poetry`, `DVC`, `Pandera`, `scikit-learn`, `MLflow`, `Feast`, `Evidently`, `Prefect`, `FastAPI`, `SQLite`, `Prometheus`, `Grafana`) sur données synthétiques reproductibles :

```bash
# 1. Environnement Poetry (.venv in-project), DVC local, datasets synthétiques & Feast online store
bash mlops/scripts/bootstrap.sh

# 2. Exécuter les 7 suites pytest MLOps (données, Pandera, MLflow, API, SQLite, drift, Feast, Prefect, sécurité)
cd mlops && poetry run pytest tests/ -v

# 3. Rejouer le pipeline complet de bout en bout (ou `poetry run dvc repro`)
bash scripts/run_pipeline.sh

# 4. Démarrer la pile Docker Compose MLOps (API :8090, MLflow :5050, Prometheus :9091, Grafana :3030)
export MLOPS_API_KEY="CHANGE_ME_LOCAL_API_KEY"
export MLOPS_ADMIN_API_KEY="CHANGE_ME_LOCAL_ADMIN_KEY"
export GRAFANA_ADMIN_PASSWORD="CHANGE_ME_GRAFANA_PASSWORD"
docker compose -f docker-compose.yml up -d --build
```

### Parcours B — Plateforme Complète SELIA (Frontend Nginx + API + PostgreSQL + Redis + MinIO)

Utilise le fichier d'override [`docker-compose.fresh.yml`](docker-compose.fresh.yml) pour créer des volumes Docker locaux neufs sans aucune dépendance externe :

```bash
# 1. Créer le fichier d'environnement local (ignoré par Git) et remplacer les valeurs CHANGE_ME
cp .env.canonical.example .env.canonical

# 2. Construire et démarrer le cœur SELIA (les 35 migrations SQL tournent automatiquement via selia-migrate)
docker compose --env-file .env.canonical \
  -f docker-compose.canonical.yml \
  -f docker-compose.app.yml \
  -f docker-compose.fresh.yml \
  --profile core up -d --build

# 3. (Optionnel) Initialiser le tenant de démonstration "Maison Atlas" (6 produits, stocks, devis, 3 utilisateurs)
#    Les mots de passe et la graine TOTP aléatoires sont écrits HORS du dépôt dans /tmp/selia-demo-seed.json
SEED_DATABASE_URL="postgresql+psycopg://postgres:<POSTGRES_PASSWORD>@127.0.0.1:5432/sales_ai_db" \
  python scripts/c16/seed_ui_stack.py /tmp/selia-demo-seed.json
```

*Sous Windows PowerShell :* remplacer `cp` par `Copy-Item .env.canonical.example .env.canonical` et lancer `$env:SEED_DATABASE_URL="postgresql+psycopg://postgres:<POSTGRES_PASSWORD>@127.0.0.1:5432/sales_ai_db"; python scripts/c16/seed_ui_stack.py "$env:TEMP\selia-demo-seed.json"`.

Ouvrir ensuite **`http://127.0.0.1:8088/app/login.html`** :
- **Sara Idrissi (`rep.*`, rôle `sales_rep`)** : connexion directe sans TOTP pour prise en main immédiate.
- **Claire Bennani (`admin.*`, `tenant_admin`)** & **Youssef Alaoui (`manager.*`, `sales_manager`)** : démonstration complète du second facteur RFC 6238 TOTP (graine générée dans `/tmp/selia-demo-seed.json`).

### Parcours C — Exécution des Suites de Tests

```bash
# 1. Tests Backend Voix, Stock Multi-Entrepôts, Sales Intelligence & Sécurité Conteneur Nginx (95 tests)
python -m pytest -p no:deepeval \
  tests/voice/test_inventory_stock_answers.py \
  tests/voice/test_named_product_answers.py \
  tests/voice/test_customer_voice_security.py \
  tests/voice/test_voice_agent_ecosystem_integration.py \
  tests/voice/test_c16_web_voice_interruption.py \
  tests/sales_intel/test_ssi_agent_scenarios.py \
  tests/sales_intel/test_ssi_conversation_quality.py \
  tests/security/test_frontend_container.py -q --timeout=60

# 2. Tests Comportementaux Frontend Node.js (178 tests sur 15 fichiers test_*.mjs)
node --test tests/frontend/test_*.mjs

# 3. Tests du Sous-Système MLOps (7 suites)
cd mlops && poetry run pytest tests/ -v
```

---

## 3. Couverture Complète de la Stack MLOps (15 Outils & 6 Mécanismes Clés)

### Les 15 briques technologiques

| # | Couche | Outils | Implémentation vérifiée dans le dépôt |
|---|---|---|---|
| 1 | Programmation & ML | `Python`, `Pandas`, `scikit-learn` | [`mlops/pyproject.toml`](mlops/pyproject.toml), [`pipeline.py`](mlops/src/selia_mlops/training/pipeline.py), [`forecasting.py`](mlops/src/selia_mlops/training/forecasting.py), [`churn.py`](mlops/src/selia_mlops/training/churn.py) |
| 2 | Environnements & CLI | `Bash`, `venv`, `Poetry` | [`bootstrap.sh`](mlops/scripts/bootstrap.sh), [`run_pipeline.sh`](mlops/scripts/run_pipeline.sh), [`poetry.toml`](mlops/poetry.toml), [`poetry.lock`](mlops/poetry.lock) |
| 3 | Versionnement code | `Git`, `GitHub` | [`.gitignore`](.gitignore), [`.github/workflows/academic-mlops.yml`](.github/workflows/academic-mlops.yml), [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| 4 | Tests code & données | `pytest`, `Pandera` | [`validation.py`](mlops/src/selia_mlops/data/validation.py), [`mlops/tests/`](mlops/tests) (7 suites) |
| 5 | Suivi d'expériences | `MLflow Tracking` | [`pipeline.py`](mlops/src/selia_mlops/training/pipeline.py), [`mlops/docker-compose.yml`](mlops/docker-compose.yml) (`:5050`) |
| 6 | Registre de modèles | `MLflow Model Registry` | [`registry.py`](mlops/src/selia_mlops/training/registry.py) (`@champion` / `@previous-champion` + SHA-256) |
| 7 | Données & artefacts | `DVC` (stockage local) | [`mlops/dvc.yaml`](mlops/dvc.yaml), [`mlops/dvc.lock`](mlops/dvc.lock), [`mlops/.dvc/config`](mlops/.dvc/config) |
| 8 | Exposition prédictions | `FastAPI` | [`app.py`](mlops/src/selia_mlops/serving/app.py) (`:8090`), [`mlops_bridge.py`](src/backend/api/mlops_bridge.py), [`mlops_lab.html`](src/frontend/mlops_lab.html) |
| 9 | Conteneurisation | `Docker`, `Docker Compose` | [`mlops/Dockerfile`](mlops/Dockerfile), [`mlops/docker-compose.yml`](mlops/docker-compose.yml), [`docker-compose.app.yml`](docker-compose.app.yml), [`infra/frontend/Dockerfile`](infra/frontend/Dockerfile) |
| 10 | Automatisation CI/CD | `GitHub Actions` | [`.github/workflows/academic-mlops.yml`](.github/workflows/academic-mlops.yml) (`pytest` + pipeline + Docker + Terraform) |
| 11 | Qualité ML & Dérive | `Evidently`, contrôles stats | [`drift.py`](mlops/src/selia_mlops/monitoring/drift.py) (`DataDriftPreset` + PSI, KS, Chi-deux, *prediction shift*) |
| 12 | Observabilité services | `Prometheus`, `Grafana` | [`metrics.py`](mlops/src/selia_mlops/serving/metrics.py), [`prometheus.yml`](mlops/infra/prometheus.yml), [`selia-mlops-dashboard.json`](mlops/infra/grafana/provisioning/dashboards/selia-mlops-dashboard.json) |
| 13 | Orchestration | `Prefect 3` | [`flows.py`](mlops/src/selia_mlops/orchestration/flows.py) (`training_and_promotion_flow`, `monitoring_and_retraining_flow`) |
| 14 | Infrastructure & IaC | `Kubernetes`, `Terraform`, `kind` | [`kind-config.yaml`](mlops/k8s/kind-config.yaml), [`deployment.yaml`](mlops/k8s/deployment.yaml), [`main.tf`](mlops/terraform/main.tf), [`variables.tf`](mlops/terraform/variables.tf) |
| 15 | Feature Store | `Feast` (complémentaire) | [`feature_store.yaml`](mlops/feature_repo/feature_store.yaml), [`features.py`](mlops/feature_repo/features.py), [`store.py`](mlops/src/selia_mlops/features/store.py) |

### Les 6 garde-fous d'ingénierie ML vérifiés

1. **Journalisation SQLite WAL + version du modèle** — [`storage.py`](mlops/src/selia_mlops/serving/storage.py) (`PredictionStore`, table `prediction_history`, idempotence par `(tenant_id, idempotency_key)`).
2. **Protection par clé API liée au tenant + admin *fail-closed*** — [`app.py`](mlops/src/selia_mlops/serving/app.py) (`authenticate_tenant()` via `hmac.compare_digest` + blocage `403` anti-spoofing, `require_admin_key()` séparée en `503`/`403`).
3. **Modèles de référence simples (*baselines*)** — `DummyClassifier` + `LogisticRegression` ([`pipeline.py`](mlops/src/selia_mlops/training/pipeline.py), [`churn.py`](mlops/src/selia_mlops/training/churn.py)) et `NaiveLag7Baseline` ([`forecasting.py`](mlops/src/selia_mlops/training/forecasting.py)).
4. **Séparation stricte entraînement / validation / test** — Split stratifié 60/20/20 ([`generator.py`](mlops/src/selia_mlops/data/generator.py)), disjonction `lead_id` vérifiée par Pandera ([`validation.py`](mlops/src/selia_mlops/data/validation.py)), split chronologique 70/15/15 sur séries temporelles.
5. **Promotion explicite & rollback audité** — Porte qualité (`val_roc_auc >= 0.72`, `val_f1 >= 0.65`), alias `@champion` / `@previous-champion`, scellement SHA-256 et rechargement à chaud `ModelRuntime.reload()` ([`registry.py`](mlops/src/selia_mlops/training/registry.py)).
6. **Simulation de dérive & évaluation différée (*ground truth*)** — Générateur `drift=True`, Evidently + PSI/KS/Chi-deux (`POST /monitoring/drift/simulate`), puis réconciliation via `POST /ground-truth` et `GET /evaluation/delayed` ([`delayed_eval.py`](mlops/src/selia_mlops/monitoring/delayed_eval.py)).

---

## 4. Structure du Dépôt & Index de Documentation

```text
Sales-agent/
├── docker-compose.canonical.yml        # Services infra (PostgreSQL 16, Redis, MinIO, profils telephony & mlops)
├── docker-compose.app.yml              # Application SELIA (migrate, api, worker, frontend Nginx :8088)
├── docker-compose.fresh.yml            # Override volumes locaux pour démarrage sur machine vierge
├── .env.canonical.example              # Modèle de variables d'environnement (placeholders CHANGE_ME uniquement)
├── .github/workflows/                  # CI plateforme cœur (ci.yml) + CI MLOps isolé (academic-mlops.yml)
├── docs/                               # Guides techniques détaillés, schémas SVG et spécification UI/UX
├── infra/                              # Conteneur frontend Nginx durci, stack ML commerciale isolée, observabilité
├── mlops/                              # Laboratoire MLOps & DevOps autonome (package selia_mlops)
├── security/                           # Matrice de contrôles (70 baseline + 12 extensions SAI)
├── src/
│   ├── ai/                             # Catalogue 19 rôles agents, ModelLifecycleManager (4B/9B), OutputGuard, RAG
│   ├── backend/                        # FastAPI (31 routeurs, 94 tables ORM, 35 migrations, voix, sales_intel, sagas)
│   └── frontend/                       # Console web CSP-stricte (33 pages HTML, GSAP vendored, AudioWorklet vocal)
└── tests/                              # Suites pytest (unit, integration, voice, sales_intel, security) & Node.js
```

### Guides techniques recommandés (lecture approfondie)

- **[Guide Complet d'Architecture & Code MLOps (avec 6 schémas SVG & 12 Q&A Jury)](docs/SELIA_MLOPS_ARCHITECTURE_ET_CODE_GUIDE.md)** — Walkthrough pas à pas des 15 outils, des 6 garde-fous, des mathématiques de dérive et des 3 traces de bout en bout.
- **[Deep Dive Technique Complet : Architecture, Code, Algorithmes & Workflows (7 schémas SVG)](docs/SELIA_DEEP_DIVE_CODE_ALGORITHMS_WORKFLOWS_ARCHITECTURE.md)** — Dissection du cœur FastAPI, PostgreSQL RLS, PBKDF2/TOTP MFA, algorithmes voix/ATP, catalogue 19 agents, `WorkflowEngine` et 10 arbitrages d'architecture.
- **[Synthèse du Module MLOps](mlops/README.md)** · **[Design System SELIA](docs/ui-ux/DESIGN_SYSTEM.md)** · **[Index Sécurité (70 contrôles)](security/CONTROL_INDEX.md)** · **[Extensions Sécurité IA & Voix (SAI-01..12)](security/SAI_EXTENSION.md)**

---

## 5. Sécurité, Gouvernance & Transparence Académique

- **Sécurité cœur & isolation** : `FORCE ROW LEVEL SECURITY` PostgreSQL avec `RESET app.current_tenant_id` au retour pool, mots de passe PBKDF2-HMAC-SHA256 (`600 000` itérations), secrets TOTP chiffrés AES-256-GCM avec anti-rejeu, jetons JWT RS256 à rotation et révocation par famille de session, rate-limiting distribué par scripts Lua Redis (`fail_closed`), conteneur Nginx non-root en lecture seule avec CSP stricte.
- **Portée du manifeste de release (`RELEASE_MANIFEST.json`)** : le manifeste signé `40/40` certifie la baseline scellée **`e2b696f`** conservée intacte sur la branche `feat/selia-commercial-production`. La branche `main` y ajoute le conteneur frontend Nginx dédié, la refonte login/GSAP, le favicon S-ribbon, les corrections vocales (interruption, annonce légale, lookup inventaire ATP multi-entrepôts) et les guides techniques de soutenance.
- **Limites assumées du laboratoire académique** :
  1. Les jeux de données de `mlops/` sont **synthétiques (`SYNTHETIC`)** afin de garantir une reproductibilité totale sans données clients réelles.
  2. Les flows **Prefect 3** s'exécutent en mode programmatique/CLI (sans conteneur serveur UI permanent `:4200` dans `mlops/docker-compose.yml`).
  3. Le manifeste **Terraform** (`mlops/terraform/main.tf`) n'injecte que `MLOPS_API_KEY` par défaut, laissant volontairement les routes admin MLOps en *fail-closed* (`503`) tant que `MLOPS_ADMIN_API_KEY` n'est pas provisionnée.

---

## 6. Auteur & Contexte Académique

- **Auteur :** Omar Soubaibi
- **Formation :** 5e année Ingénierie IA & Data — EMSI Casablanca / Université Côte d'Azur
- **Dépôt officiel :** https://github.com/soubaibiomar/Sales-agent
