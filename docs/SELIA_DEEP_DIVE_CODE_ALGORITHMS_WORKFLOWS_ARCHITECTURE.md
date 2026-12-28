# SELIA — Deep Dive Technique : Architecture Système, Code Source, Algorithmes et Workflows

> **Portée de ce document** — Ce dossier technique de niveau architecte principal dissèque l'intégralité de la plateforme **SELIA** (Agent Commercial Vocal IA, CRM Multi-Tenant, Workflows Durables et MLOps) selon quatre axes indissociables : **architecture système**, **architecture logicielle du code**, **algorithmes & mathématiques** et **workflows de bout en bout**. Chaque fichier, classe, méthode, table, formule, route HTTP, code WebSocket et invariant cité ci-dessous est vérifié directement sur le dépôt réel (`feat/docker-frontend-container`, commit `c187473`). Pour la matrice complète des 15 outils MLOps et la préparation spécifique à la démonstration académique, se référer au guide complémentaire `docs/SELIA_MLOPS_ARCHITECTURE_ET_CODE_GUIDE.md`.

---

## Chapitre 1 — Architecture Globale & Topologie des Conteneurs

### 1.1 Principes fondateurs et séparation des plans d'exécution

**SELIA** repose sur une règle architecturale absolue : **l'intelligence artificielle interprète, synthétise et propose, mais n'a jamais d'autorité directe sur l'argent, les stocks, les remises, les statuts de paiement ni l'identité des locataires (*tenants*)**. Toute vérité commerciale appartient aux services métier déterministes (`src/backend/domains/`) appuyés sur **PostgreSQL 16 avec Row-Level Security (`FORCE RLS`)**. Redis reste strictement éphémère et reconstructible (compteurs de rate-limiting atomiques en Lua et baux de concurrence WebSocket).

Pour concilier latence vocale temps réel, fiabilité transactionnelle et contraintes matérielles locales (GPU unique 8 Go de VRAM exécutant **Ollama** sur `:11434`), la plateforme sépare les traitements en **trois classes d'exécution** :
1. **Lecture sûre et chemin déterministe (*Direct Safe Read*)** : les questions de stock multi-entrepôt (`STOCK_QUERY`), de prix catalogue (`PRICE_QUERY`), de suivi de commande ou de FAQ contournent totalement le LLM et interrogent directement PostgreSQL en quelques millisecondes.
2. **Tour de raisonnement borné (*Bounded Reasoning Turn*)** : lorsque l'intention nécessite une formulation naturelle ou une analyse complexe, la requête traverse `ModelLifecycleManager` (`src/ai/model_lifecycle.py`, garantissant l'exclusion mutuelle VRAM entre `qwen3.5:4b` et `qwen3.5:9b-q4_K_M`) puis `OutputGuard` / `ClaimVerifier` (`src/ai/output_guard.py`) qui vérifie chaque prix, remise, stock et statut de paiement contre une enveloppe de preuves déterministes (`EvidenceEnvelope`).
3. **Workflow durable (*Durable Saga*) et MLOps asynchrone** : les transactions longues (checkout, réconciliation, analyse post-appel `VOICE_POST_CALL_ANALYSIS`) sont orchestrées par `WorkflowEngine` (`src/backend/workflows/engine.py`) avec persistance PostgreSQL et compensation inverse, tandis que l'intelligence prédictive tabulaire (Lead Scoring, Sales Forecasting, Churn) tourne dans une pile MLOps isolée (`mlops/`, port `:8090` académique ou `:8092` commercial).

### Diagramme 1 — Macro-Architecture Full-Stack de SELIA

![Macro-architecture full-stack de SELIA](assets/deep-dive-diagrams/01-macro-architecture.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 1</summary>

```mermaid
flowchart TB
    subgraph EDGE["1. Couche Edge & Interface Utilisateur"]
        WEB["Console Web SELIA (HTML/JS + GSAP 3.12.7)"]
        NGINX["Conteneur Nginx Dédié (:8088, uid 101, ro, CSP/HSTS)"]
        SIP["Téléphonie Asterisk SIP/RTP (AudioSocket TCP)"]
    end

    subgraph CORE["2. Cœur Backend FastAPI (src/backend/main.py)"]
        MW["Chaîne 6 Middlewares (CORS, Metrics, CSP, RateLimit Redis)"]
        ROUTERS["31 Routeurs /api/v1 (Auth, CRM, Quotes, Orders, Voice, MLOps)"]
        VOICE["Voice & Sales Intel (CustomerVoiceAgent, DialogueStateTracker)"]
        AGENTS["Catalogue 19 Rôles IA + ModelLifecycleManager + OutputGuard"]
        WF["WorkflowEngine (7 Sagas Durables) + Worker Asynchrone"]
    end

    subgraph DATA["3. Persistance & IA Locale"]
        PG["PostgreSQL 16 (94 Tables ORM + FORCE RLS)"]
        REDIS["Redis (Scripts Lua Rate-Limit & Baux WebSocket)"]
        MINIO["MinIO S3 (Documents & Enregistrements Audio)"]
        OLLAMA["Ollama GPU Local (:11434 — 4B / 9B Exclusion Mutuelle)"]
    end

    subgraph MLOPS["4. Sous-système MLOps Lab Isolé"]
        MLAPI["MLOps FastAPI (:8090) + SQLite WAL + Feast"]
        MLOBS["MLflow (:5050) + Prometheus (:9091) + Grafana (:3030) + kind"]
    end

    WEB --> NGINX
    NGINX -->|"proxy_pass + WS"| MW
    SIP --> VOICE
    MW --> ROUTERS
    ROUTERS --> VOICE
    ROUTERS --> AGENTS
    ROUTERS --> WF
    VOICE --> AGENTS
    ROUTERS -->|"mlops_bridge.py"| MLAPI
    ROUTERS --> PG
    MW --> REDIS
    WF --> PG
    WF --> MINIO
    AGENTS --> OLLAMA
    MLAPI --> MLOBS

    style EDGE fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style CORE fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
    style DATA fill:#E2EAF6,stroke:#1D4787,stroke-width:1.5px,color:#0B0B0B
    style MLOPS fill:#FBEBD2,stroke:#6B3C00,stroke-width:1.5px,color:#0B0B0B
```

</details>

### 1.2 Topologie Docker Compose et isolation par couche

L'empilement local suit un découpage en quatre plans réseau et stockage qui ne partagent aucun secret ni volume mutable entre démonstration académique et cœur applicatif :

```text
+--------------------------------------------------------------------------------------+
| TOPOLOGIE EN COUCHES — EXÉCUTION LOCALE (127.0.0.1 UNIQUEMENT)                       |
+--------------------------------------------------------------------------------------+
| [Couche Edge]    selia-frontend (Nginx uid 101, read_only, tmpfs /tmp, :8088->8080)  |
|                    ├─ Sert /app/* (HTML/CSS/JS statiques + GSAP vendored)            |
|                    ├─ Bloque /metrics, /openapi.json, /api/docs -> HTTP 404          |
|                    └─ Relaie /api/* et /api/v1/voice/ws/* vers api:8000 (sans buffer)|
+--------------------------------------------------------------------------------------+
| [Couche App]     selia-api (FastAPI/Uvicorn, uid 10001, read_only, 4 CPU / 3 Go RAM) |
|                  selia-worker (src/backend/worker.py, pool DB 2+3, 1 CPU / 1 Go RAM) |
|                  selia-migrate (one-shot src/backend/migrations/runner.py)           |
+--------------------------------------------------------------------------------------+
| [Couche Data]    selia-postgres (:5432, 94 tables, FORCE RLS, rôle sales_app_user)   |
|                  selia-redis    (:6379, rate-limit Lua + baux WS, éphémère)          |
|                  selia-minio    (:9000/:9001, stockage privé S3 documents & audio)   |
|                  ollama         (:11434, hôte/Docker, 4B résident / 9B à la demande) |
+--------------------------------------------------------------------------------------+
| [Plans MLOps]    Labo Académique (mlops/docker-compose.yml) : :8090 / :5050 / :9091  |
|                  Cluster kind (selia-mlops-lab)             : :8095 / :8096          |
|                  Pile ML Commerciale Isolée                 : :8092 / :5055          |
+--------------------------------------------------------------------------------------+
```

---

## Chapitre 2 — Cartographie Complète du Code (Backend, Frontend, Voix, IA, Infra)

### 2.1 Arborescence structurelle vérifiée

```text
Sales agent/
├── src/
│   ├── backend/
│   │   ├── main.py                      # Point d'entrée FastAPI, lifespan, 6 middlewares, 31 routeurs /api/v1
│   │   ├── worker.py                    # Worker asynchrone de fond (outbox, relances, tâches différées)
│   │   ├── core/                        # Socle transverse : database.py (RLS), auth_middleware.py, security.py,
│   │   │                                # rate_limit.py (Redis Lua), signing_keys.py (RS256), step_up.py, pii.py
│   │   ├── api/                         # 31 routeurs FastAPI (auth, crm, catalog, quotes, approvals, orders,
│   │   │                                # inventory, payments, invoices, voice, workflows, mlops_bridge, ...)
│   │   ├── domains/                     # Services métier déterministes : pricing (money.py, service.py),
│   │   │                                # quotations, orders, inventory, payments, invoicing, crm, logistics, ...
│   │   ├── models/entities.py           # 94 tables SQLAlchemy ORM (multi-tenant avec tenant_id obligatoire)
│   │   ├── migrations/                  # 000..034 SQL migrations + runner.py + rollbacks ciblés
│   │   ├── voice/                       # customer_agent.py, manager_copilot.py, service.py, audio_pipeline.py,
│   │   │                                # audiosocket_bridge.py, speech_engines.py, speech_normalizer.py, ...
│   │   ├── sales_intel/                 # sales_turn.py, dialogue_state.py, strategy.py, qualification.py,
│   │   │                                # language_policy.py, post_call.py, responder.py, next_action.py
│   │   ├── workflows/                   # engine.py (WorkflowEngine durable) + sagas.py (6 sagas commerciales)
│   │   ├── ml/                          # Service ML commercial isolé (client.py, extraction.py, governance.py)
│   │   └── integrations/                # Adaptateurs : whatsapp.py, webchat.py, email.py, carriers/amana.py, n8n.py
│   ├── ai/                              # Écosystème IA partagé : agents/registry.py (19 rôles), model_lifecycle.py,
│   │                                    # model_gateway.py, tool_gateway.py, output_guard.py, router.py, rag/
│   └── frontend/                        # Console web multipage HTML/CSS/JS : login.html, voice_agent.html,
│                                        # quotes.html, mlops_lab.html, js/api_client.js, js/selia-motion.js,
│                                        # js/audio/pcm-capture-worklet.js, js/vendor/gsap.min.js (3.12.7)
├── infra/frontend/                      # Dockerfile multi-stage Alpine Nginx + nginx.conf durci
├── mlops/                               # Sous-système MLOps autonome (Poetry, DVC, Pandera, MLflow, Feast, kind, TF)
└── tests/                               # Pyramide de tests : unit, integration, voice, sales_intel, security, frontend
```

### 2.2 Bootstrap FastAPI, `lifespan` et chaîne de 6 middlewares (`src/backend/main.py`)

Au démarrage d'Uvicorn, le gestionnaire asynchrone `lifespan()` de `src/backend/main.py` exécute une séquence de vérifications défensives avant d'accepter le moindre trafic :
1. **`assert_rls_enforced_connection()`** : vérifie que le rôle PostgreSQL utilisé (`sales_app_user`) n'a ni `SUPERUSER` ni `BYPASSRLS`, empêchant un contournement silencieux de l'isolation multi-tenant.
2. **Chargement du trousseau RS256 (`keyring.load()`)** : lit les clés de signature JWT depuis PostgreSQL et lance une boucle de rafraîchissement périodique (`refresh_loop`) afin que toute rotation ou révocation de clé se propage à tous les workers. En développement uniquement, une clé éphémère en mémoire est tolérée si la table est vide ; hors développement, l'API échoue en *fail-closed* (`RuntimeError`).
3. **Pont téléphonie & reprise post-appel** : si `audiosocket_enabled` est actif, démarre `AudioSocketServer` (TCP vers Asterisk) et pré-chauffe les invites IVR ; lance également `recovery_loop()` (`src/backend/sales_intel/post_call.py`) pour récupérer les appels interrompus sans rapport post-appel.

L'ordre d'enregistrement des middlewares dans FastAPI/Starlette est **inversé** (le dernier ajouté est le plus externe). Voici la pile exacte traversée par chaque requête HTTP :

```text
Requête HTTP entrante
  1. WebChatCorsMiddleware         (règle CORS isolée sans credentials pour le widget embarqué)
  2. CORSMiddleware                (allowlist stricte settings.cors_origins_list)
  3. MetricsMiddleware             (latence HTTP & compteurs Prometheus cœur)
  4. SecurityHeadersMiddleware     (HSTS, nosniff, X-Frame-Options DENY, CSP stricte, X-Correlation-ID)
  5. AuthFailureLimitMiddleware    (protection brute-force distribuée Redis -> 429 avec headers sécurité)
  6. TenantApiRateLimitMiddleware  (quotas par tenant via scripts Lua Redis -> 429 + Retry-After)
  7. Routeur /api/v1/* + Depends(get_security_context) + Depends(get_db_session)
  8. RefusalAudit (install_refusal_audit : chaque HTTP 403 est écrit dans audit_events du tenant)
```

### 2.3 Architecture Frontend, Reverse-Proxy Nginx et Motion GSAP

Le frontend SELIA adopte volontairement une architecture **zéro-bundler, zéro-CDN externe, 100 % CSP-stricte** (`script-src 'self'`, aucun script inline, aucun `eval`, aucun `innerHTML` sur texte utilisateur). Le conteneur dédié (`infra/frontend/Dockerfile` + `infra/frontend/nginx.conf`) sépare totalement le service des fichiers statiques de l'API Python :
- **Durcissement Nginx** : exécution non-root (`uid 101`), filesystem `read_only: true` (seul `/tmp` est monté en `tmpfs`), résolution DNS dynamique Docker (`resolver 127.0.0.11 valid=10s` avec `set $api_upstream api:8000` afin qu'un redémarrage du conteneur `api` soit détecté automatiquement sans redémarrer Nginx), `proxy_buffering off` pour le streaming vocal, et `log_format path_only` qui omet volontairement la *query string* dans les logs d'accès pour que les jetons WebSocket signés (`?token=...`) ne soient jamais écrits dans stdout.
- **Motion accessible (`src/frontend/js/selia-motion.js`)** : encapsule GSAP vendored (`src/frontend/js/vendor/gsap.min.js`, v3.12.7) dans un `gsap.context()` filtré par `gsap.matchMedia()` sur `(prefers-reduced-motion: no-preference)`. Sous `prefers-reduced-motion: reduce`, aucun tween n'est créé et l'état final s'applique instantanément ; seuls `transform` et `opacity` sont animés (`clearProps` en fin d'animation) et `revert()` nettoie tous les tweens sur `pagehide`.

---

## Chapitre 3 — Modèle de Données, Multi-Tenancy (RLS) & Sécurité Authentification

### 3.1 Schéma relationnel cœur (`src/backend/models/entities.py` — 94 tables ORM)

Le schéma SQLAlchemy couvre **94 tables** déployées par 35 migrations SQL séquentielles (`src/backend/migrations/000_extensions.sql` à `034_order_idempotency_unique.sql`). Chaque table métier porte une colonne `tenant_id` non nulle protégée par une politique PostgreSQL `FORCE ROW LEVEL SECURITY` vérifiant `tenant_id = current_setting('app.current_tenant_id', true)`.

### Diagramme 2 — Modèle Entité-Association des Tables Clés de SELIA

![Modèle entité-association des tables clés de SELIA](assets/deep-dive-diagrams/02-core-data-model-er.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 2</summary>

```mermaid
erDiagram
    TENANTS ||--o{ USERS : "cloisonne (RLS)"
    TENANTS ||--o{ ACCOUNTS : "possede"
    TENANTS ||--o{ PRODUCTS : "catalogue"
    TENANTS ||--o{ WAREHOUSES : "exploite"
    TENANTS ||--o{ VOICE_SESSIONS : "enregistre"
    TENANTS ||--o{ WORKFLOW_EXECUTIONS : "orchestre"
    USERS ||--o{ USER_ROLES : "detient"
    ROLES ||--o{ USER_ROLES : "attribue"
    ACCOUNTS ||--o{ CONTACTS : "emploie"
    ACCOUNTS ||--o{ QUOTES : "recoit"
    PRODUCTS ||--o{ INVENTORY_ITEMS : "stocke"
    WAREHOUSES ||--o{ INVENTORY_ITEMS : "heberge"
    QUOTES ||--o{ QUOTE_ITEMS : "contient"
    QUOTES ||--o{ QUOTE_APPROVALS : "valide"
    VOICE_SESSIONS ||--o{ VOICE_TRANSCRIPTS : "archive"
    WORKFLOW_EXECUTIONS ||--o{ WORKFLOW_STEP_LOGS : "trace"
```

</details>

### 3.2 Algorithme d'isolation multi-tenant PostgreSQL RLS (`src/backend/core/database.py`)

Un piège classique des applications asynchrones avec pool de connexions SQLAlchemy est la **fuite de contexte locataire entre deux requêtes** réutilisant la même connexion physique PostgreSQL. SELIA neutralise ce risque par **quatre couches cumulatives** dans `src/backend/core/database.py` :

1. **Portée transactionnelle locale (`is_local = true`)** : `bind_tenant_context()` exécute `SELECT set_config('app.current_tenant_id', :tenant_id, true)`. Le troisième paramètre `true` attache la variable GUC uniquement à la transaction en cours (elle disparaît automatiquement au `COMMIT`/`ROLLBACK`).
2. **Filet de sécurité au retour dans le pool (`checkin` event)** : un listener SQLAlchemy `@event.listens_for(eng.sync_engine, "checkin")` exécute systématiquement `RESET app.current_tenant_id;` puis `commit()` avant qu'une connexion recyclée ne redevienne disponible dans le pool.
3. **Libération de connexion pendant les appels lents (`bind_tenant_per_transaction` + `release_connection`)** : pour les sessions vocales WebSocket longue durée, un listener `after_begin` réinjecte automatiquement le `tenant_id` au début de chaque micro-transaction, permettant à `release_connection()` de rendre la connexion au pool pendant la reconnaissance vocale (ASR), l'inférence LLM ou la synthèse TTS.
4. **Résolution pré-authentification sécurisée (`resolve_login_tenants`)** : sous `FORCE RLS`, le rôle applicatif ne peut pas lire la table `users` avant de connaître le `tenant_id`. La connexion appelle donc la fonction PostgreSQL étroitement bornée `auth_resolve_login_tenants` (`SECURITY DEFINER`, migration 011), qui ne renvoie que les identifiants de tenants actifs pour cet email.

### 3.3 Algorithme d'authentification, MFA TOTP et défense anti-énumération (`security.py` & `auth_middleware.py`)

#### Fiche Algorithme 1 — Authentification Zéro-Confiance, PBKDF2-600k, TOTP Anti-Rejeu & Vérification JWT RS256

- **Objectif** : authentifier un utilisateur sans canal auxiliaire temporel, imposer le second facteur TOTP sur les rôles privilégiés, bloquer le rejeu de code TOTP et empêcher toute usurpation de tenant.
- **Entrées / Sorties** : `(email, password)` → `TokenResponse(mfa_required=True, temp_token)` → `(temp_token, mfa_code)` → `(access_token RS256, refresh_token)` ; puis sur chaque requête API : `Authorization: Bearer <access_token>` → `SecurityContext`.
- **Logique étape par étape (`src/backend/api/auth.py`, `src/backend/core/security.py`, `src/backend/core/auth_middleware.py`)** :
  1. `resolve_login_tenants(db, email, tenant_id)` renvoie les tenants candidats. Si `len != 1` ou utilisateur inactif, exécute `SecurityService.verify_dummy_password()` (**PBKDF2-HMAC-SHA256 à `600 000` itérations** sur un sel factice de 32 octets) pour égaliser le temps de réponse et empêcher l'énumération de comptes.
  2. Vérifie `locked_until` (verrouillage 15 min après `5` échecs consécutifs), puis compare le hash via `hmac.compare_digest`.
  3. Pour tout rôle privilégié (`tenant_admin`, `sales_manager`, etc.) ou compte `mfa_enabled=True`, émet un jeton temporaire signé RS256 de type `"mfa_pending"` (TTL 5 min, `permissions=[]`) **refusé sur toutes les routes API** (`if payload.get("type") != "access": raise 401`).
  4. Sur `POST /api/v1/auth/mfa/verify`, déchiffre `user.mfa_secret` (**AES-256-GCM**, format `v1:<nonce_12B>:<ciphertext>`), vérifie le code à 6 chiffres via `match_totp_step()` (RFC 6238, tolérance `±1` fenêtre de 30 s) et compare le `step` à `user.mfa_last_used_step` : un code déjà consommé dans la même fenêtre de 30 s est refusé (anti-rejeu).
  5. Sur chaque route protégée, `get_security_context()` valide la signature RS256, rejette tout header `X-Tenant-ID` discordant (`403 TENANT_MISMATCH`), vérifie la table `SessionRevocation` sur le `jti` **et** sur la famille de session `family:<fam>` (révocation immédiate de toute la chaîne en cas de logout ou réutilisation d'un refresh token), puis contrôle l'état actif de l'utilisateur et du tenant sous RLS.
- **Complexité & compromis** : PBKDF2-600k coûte ~120–250 ms CPU par login (frein volontaire au brute-force hors ligne), tandis que la vérification RS256 par requête coûte < 1 ms ; la vérification DB de révocation ajoute un aller-retour indexé minimal en échange d'une révocation instantanée (zéro fenêtre de grâce après logout).

### Diagramme 3 — Séquence Authentification, MFA TOTP et Binding PostgreSQL RLS

![Séquence d'authentification, MFA TOTP et binding PostgreSQL RLS](assets/deep-dive-diagrams/03-auth-mfa-rls-sequence.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 3</summary>

```mermaid
sequenceDiagram
    actor User as Utilisateur (ex. Claire Bennani)
    participant Auth as auth.py (/api/v1/auth)
    participant Sec as SecurityService (security.py)
    participant PG as PostgreSQL 16 (FORCE RLS)
    participant MW as get_security_context()

    User->>Auth: POST /auth/login (email, password)
    Auth->>PG: auth_resolve_login_tenants(email) [SECURITY DEFINER]
    PG-->>Auth: [tenant_id] unique
    Auth->>PG: set_config('app.current_tenant_id', tenant_id, true)
    Auth->>Sec: verify_password() [PBKDF2-SHA256 600k] ou verify_dummy_password()
    Sec-->>Auth: Mot de passe valide (lockout=0)
    Auth-->>User: 200 mfa_required=true + temp_token (type=mfa_pending, 5 min)
    User->>Auth: POST /auth/mfa/verify (temp_token, mfa_code 6 chiffres)
    Auth->>Sec: decrypt_mfa_secret (AES-256-GCM) + match_totp_step (RFC 6238)
    Auth->>PG: Verifie anti-rejeu (mfa_last_used_step) + MAJ step
    Auth-->>User: 200 RS256 access_token + refresh_token (mfa_verified=true)
    User->>MW: GET /api/v1/quotes (Bearer access_token)
    MW->>MW: Verifie signature RS256 + type=access + X-Tenant-ID anti-spoofing
    MW->>PG: Verifie SessionRevocation (jti & family) + bind_tenant_context()
    PG-->>MW: Lignes filtrees par FORCE RLS -> RESET sur pool checkin
```

</details>

---

## Chapitre 4 — Plongée dans les Algorithmes Voix & Sales Intelligence

La chaîne vocale de SELIA (`src/backend/sales_intel/sales_turn.py` + `src/backend/voice/customer_agent.py`) est conçue autour d'un objectif exigeant : **répondre en quelques dizaines de millisecondes aux requêtes factuelles (stock, prix, devis, commande, transfert humain) avec 0 % d'hallucination**, tout en conduisant une véritable conversation commerciale multilingue (français `fr-FR`, anglais `en-US`, arabe `ar-MA`, darija arabe `ary-Arab`, arabizi `ary-Latn`).

### 4.1 Algorithme 2 — Cascade de Routage d'Intention Déterministe (`sales_turn.py` + `customer_agent.py`)

- **Objectif** : arbitrer à chaque tour entre sécurité, stratégie commerciale déterministe (OARS/SPIN/LAER/JOLT), outils domaine autoritatifs (stock, prix, devis, commande) et repli LLM borné.
- **Entrées / Sorties** : `(session_id, user_utterance, is_caller_verified, language, caller_id)` → dictionnaire structuré `{agent_response, redacted_transcript, executed_tools, verified_prices?, inventory?, handoff_triggered, sales_intelligence}`.
- **Logique étape par étape (ordre de priorité strict)** :
  1. **Garde injection & reprise humaine** : `VoicePromptInjectionGuard.refuse_injection()` bloque toute tentative de détournement de prompt avant tout traitement ; si `supervisor.is_human_owned(session_id)` est vrai, l'IA reste silencieuse.
  2. **Rédaction PII & politique de langue stable** : `VoicePIIRedactor.redact_transcript()` masque CB/CIN/PIN ; `LP.resolve()` maintient la langue établie de la session (évite qu'un nom de produit français dans une phrase arabe ou anglaise ne fasse basculer la langue par erreur).
  3. **Mise à jour de l'état et sélection stratégique** : `DialogueStateTracker.update()` met à jour les slots bornés, puis `SalesStrategyEngine.select()` choisit la stratégie (`TERMINATE_OPT_OUT`, `PRICE_OBJECTION`, `DISCOUNT_POLICY`, `CLOSE`, `RECOMMEND`, `COMPARE`, `DEFERRED_WITH_QUESTION`).
  4. **Protection `CORE_OWNED`** : lorsque l'énoncé contient une demande de stock, prix, commande, devis, rendez-vous ou support, la regex `CORE_OWNED` (`sales_turn.py`) empêche `S.RECOMMEND` et `S.COMPARE` de capturer le tour, afin que `_process_turn_core()` traite la requête sur la source de vérité DB.
  5. **Cascade interne `_process_turn_core()` (`customer_agent.py`)** :
     - **Priorité 1 — Transfert humain (`HUMAN_REQUEST`)** : préempte toute autre logique et bascule vers un conseiller.
     - **Priorité 2 — Suivi commande (`ORD-`/`TRK-`)** : exige `is_caller_verified=True` (vérification OTP préalable, contrôle SAI-01).
     - **Priorité 3 — Confirmation ou proposition de devis** : `PricingService.calculate_quote_pricing()` (centimes + TVA) puis persistance d'un `pending_quote` dans `VoiceSession.metadata_json` avec TTL et confirmation explicite obligatoire avant création `QuotationService`.
     - **Priorité 4 (`# 5a`) — Stock & Disponibilité (`STOCK_QUERY`, motif multilingue de 499 caractères)** : route avant le catalogue/prix vers `_handle_stock_query()` (inclut `"en stock"`, `"disponible"`, `"combien ... restent?"`, `"how many ... left/remaining"`, `"متوفر"`, `"المخزون"`, `"wach kayn"`, `"ch7al ba9i"`). Si `PRICE_QUERY` matche aussi, ajoute le prix vérifié dans la même réponse.
     - **Priorité 5 (`# 5b`) — Prix & Catalogue** : répond sur le seul produit nommé (prix HT exact + `verified_prices`) ou liste jusqu'à 3 articles.
     - **Priorité 6 — Rendez-vous, Support, puis repli LLM borné** : si aucune règle ne couvre le tour, appelle le LLM guidé par `decision.guidance` et filtré par `OutputGuard`.

```python
# src/backend/voice/customer_agent.py (extrait vérifié — STOCK_QUERY 499 caractères)
STOCK_QUERY = re.compile(
    r"\b(?:en\s+stock|stock|disponibilit[ée]s?|disponibles?|dispo|rupture(?:\s+de\s+stock)?|"
    r"en\s+reste|reste[- ]t[- ]il|il\s+(?:vous\s+|en\s+)?reste|"
    r"combien\b[^.?!]{0,60}\b(?:restent?|en\s+stock|disponibles?)|"
    r"in\s+stock|out\s+of\s+stock|availability|available|"
    r"how\s+many\b[^.?!]{0,60}\b(?:left|remaining|available|in\s+stock)|units?\s+left|"
    r"wach\s+kay[en]+|kay[en]+\s+(?:f\s*)?stock|ch[7h]al\s+ba[9q]i|ba[9q]i\s+f\s*stock|f\s*stock)\b"
    r"|المخزون|مخزون|متوفر(?:ة|ين)?|نفد|نفذ|الستوك|ستوك|شحال\s+باقي|واش\s+كاين",
    re.IGNORECASE,
)
```

- **Complexité & cas limites** : temps d'exécution $O(L)$ sur la longueur $L$ de l'énoncé (< 1 ms) ; la regex `CORE_OWNED` utilise strictement des frontières de mots `\b` pour qu'un mot comme `"panneau"` ne déclenche jamais `"panne"` (support).

### 4.2 Algorithme 3 — `DialogueStateTracker` & Résolution Produit Tolérante aux Accents/Pluriels (`_named_products`)

- **Objectif** : maintenir une mémoire structurée bornée de l'appel (10 slots scalaires, 7 listes) et identifier précisément le produit visé même malgré les erreurs ASR, l'absence d'accents ou les pluriels français.
- **Structure de données (`src/backend/sales_intel/dialogue_state.py`)** : chaque slot scalaire stocke `{value, status ∈ {EXPLICIT, INFERRED, UNKNOWN}, evidence (≤ 3 extraits ≤ 120 car. rédigés PII), history, contradiction}`. Les corrections explicites (`"en fait"`, `"pardon"`, `"walakin"`, `"بالأحرى"`) remplacent la valeur en archivant l'ancienne ; un changement contradictoire sans marqueur de correction active `contradiction = True`.
- **Résolution produit en deux passes (`CustomerVoiceAgent._named_products`)** :
  1. Passe 1 : `DialogueStateTracker.match_products(utterance)` (correspondance exacte SKU/tokens et gestion des erreurs phonétiques courantes).
  2. Passe 2 (repli normalisé ASCII + pluriels `-s`/`-x`) : `_fold_ascii()` décompose Unicode (`NFKD`) et retire les diacritiques (`"Écran"` → `"ecran"`), accorde un score `100` à une correspondance SKU exacte, sinon pondère chaque token du nom produit (`+3` si alphanumérique comme `"27"` ou `"400w"`, `+1` sinon, avec tolérance `[sx]?` permettant de relier `"bureaux"` à `"Bureau"`), puis ne renvoie que les ex æquo du score maximal.
- **Gestion des suivis multi-tours et produits inconnus** : si aucun produit n'est nommé dans `"Combien il en reste ?"`, `_has_unknown_product_mention()` vérifie via `_STOCK_STOPWORDS` si l'appelant a mentionné un produit inconnu (`"climatiseur X900"` → réponse honnête *"Je n'ai pas trouvé ce produit..."* + liste des articles en stock) ; sinon, le système récupère automatiquement le dernier produit en focus depuis `_sales_ctx["state"]["lists"]["product_interests"]`.

### 4.3 Algorithme 4 — Calcul d'Inventaire ATP Multi-Entrepôts (`_compute_inventory_snapshot`)

- **Objectif** : calculer la quantité réellement disponible à la vente (**ATP — Available To Promise**) d'un produit à travers 0, 1 ou $W$ entrepôts actifs sans jamais provoquer d'erreur `MultipleResultsFound` ni HTTP `500`.
- **Formule mathématique** : pour chaque produit actif $p$ et ensemble d'entrepôts actifs $\mathcal{W}_{\text{actifs}}$ du locataire :
  $$\mathrm{ATP}(p, w) = \max\!\bigl(0,\;\mathrm{on\_hand}_{p,w} - \mathrm{reserved}_{p,w} - \mathrm{allocated}_{p,w}\bigr), \qquad \mathrm{ATP}_{\text{total}}(p) = \sum_{w \in \mathcal{W}_{\text{actifs}}} \mathrm{ATP}(p, w)$$

```python
# src/backend/voice/customer_agent.py (extrait vérifié)
async def _compute_inventory_snapshot(self, products) -> Dict[str, Dict[str, Any]]:
    warehouses = await self.inventory_service.list_warehouses(self.tenant_id)
    wh_by_id = {w.id: w for w in warehouses}
    items = await self.inventory_service.get_inventory_items(self.tenant_id)
    by_product_id = {p.id: p for p in products}
    by_sku = {(p.sku or "").upper(): p for p in products if p.sku}

    snap = {p.id: {"product": p, "total_atp": 0, "backorder_allowed": False, "by_warehouse": {}, "row_count": 0} for p in products}
    seen_item_ids = set()
    for it in items:
        if it.id in seen_item_ids:
            continue
        seen_item_ids.add(it.id)
        prod = by_product_id.get(it.product_id) or (by_sku.get(it.sku.upper()) if it.sku else None)
        if prod is None:
            continue
        wh = wh_by_id.get(it.warehouse_id) if it.warehouse_id else None
        if wh is not None and not wh.is_active:           # Exclut les entrepôts fermés/inactifs
            continue
        atp = max(0, int(it.on_hand_quantity or 0) - int(it.reserved_quantity or 0) - int(it.allocated_quantity or 0))
        entry = snap[prod.id]
        entry["total_atp"] += atp
        entry["backorder_allowed"] = entry["backorder_allowed"] or bool(it.backorder_allowed)
        if atp > 0:
            wh_label = (wh.name or wh.code) if wh is not None else ""
            entry["by_warehouse"][wh_label] = entry["by_warehouse"].get(wh_label, 0) + atp
    return snap
```

- **Complexité & cas limites gérés** : complexité $O(P + W + I)$ en deux requêtes DB seulement (zéro problème N+1). Gère proprement : (a) **entrepôt unique** (`"44 unités disponibles (Casablanca)"`) ; (b) **multi-entrepôts** (détail trié décroissant `"25 unités disponibles (Casablanca : 16, Rabat : 9)"`, sans bruit pour les entrepôts à 0) ; (c) **rupture stricte** (`ATP = 0`, `backorder_allowed = False`) ; (d) **disponible sur commande** (`ATP = 0`, `backorder_allowed = True`) ; (e) **ligne `inventory_items` absente** (traitée comme `0` sans erreur) ; (f) **catalogue vide** (repli vers `catalog_empty`).

### 4.4 Algorithme 5 — `OutputGuard` / `ClaimVerifier` (Anti-Hallucination *Fail-Closed*)

- **Objectif** : intercepter toute réponse générée avant livraison au client dès qu'elle affirme un prix, une remise, un stock ou un paiement non prouvé par le tour courant.
- **Logique (`src/ai/output_guard.py`)** : `ClaimVerifier.verify(text, EvidenceEnvelope)` échoue en mode **fermé** (une enveloppe absente équivaut à zéro preuve autorisée) et applique 4 analyseurs :
  1. **Prix (`PRICE_PATTERN` & `PRICE_PREFIX_PATTERN`)** : extrait les montants avec devise avant ou après (`"1 890,00 MAD"`, `"MAD 999"`, `"450 dirhams"`), normalise les séparateurs de milliers/décimales via `_parse_amount()`, et vérifie `any(abs(claimed - v) < 0.01 for v in evidence.verified_prices.values())`. Sinon → violation `UNGROUNDED_PRICE`.
  2. **Remises (`DISCOUNT_PATTERN`)** : toute remise $> 0\%$ absente de `evidence.approved_discounts_percent` → `UNAUTHORIZED_DISCOUNT`.
  3. **Stocks (`STOCK_CLAIM_PATTERN`)** : toute quantité affirmée supérieure à `evidence.verified_stock_atp` → `UNVERIFIED_STOCK`.
  4. **Paiements (`PAID_ASSERTION_PATTERN`)** : toute mention *"commande payée/confirmée"* si `verified_order_status != "PAID"` → `UNVERIFIED_PAYMENT`.
  En cas de violation, `OutputGuard` supprime le texte halluciné et retourne un message de clarification sûr (`UNVERIFIED_CLAIMS_FALLBACK`).

### 4.5 Algorithme 6 — Normalisation Vocale, VAD et Barge-In Full-Duplex (`speech_normalizer.py`, `audio_pipeline.py`, `voice.py`)

- **Normalisation TTS (`src/backend/voice/speech_normalizer.py`)** : exécutée **strictement après `OutputGuard`** pour ne jamais fausser la vérification numérique. Transforme `"1890.00 MAD"` → `"1890 dirhams"` (FR) / `"1890 Moroccan dirhams"` (EN) / `"1890 درهم"` (AR), `"TTC"` → `"toutes taxes comprises"`, `"QT-202612-1E8AFD"` → `"Q T, 20 26 12, 1 E 8 A F D"` (groupement par paires sur `YYYYMM` pour éviter que Piper ne lise *"deux cent deux mille six cent douze"*), et supprime le Markdown (`*_`#`).
- **Détection d'activité vocale (`VoiceActivityDetector`, `audio_pipeline.py`)** : calcule l'énergie quadratique moyenne (**RMS**) sur des trames PCM 16-bit 16 kHz mono :
  $$E_{\mathrm{RMS}} = \sqrt{\frac{1}{N}\sum_{i=1}^{N} s_i^2}$$
  Une trame est classée parole si $E_{\mathrm{RMS}} \ge 400.0$ ; le tour démarre après `120 ms` de parole continue et se clôt après `500 ms` de silence continu (dans `voice.py`).
- **Barge-In anti-faux-positifs (`BargeInManager` + `voice.py` + `voice_agent.js`)** :
  - Côté serveur (`voice.py`), le WebSocket lance deux tâches concurrentes : `read_client()` (ne bloque jamais sur l'ASR/LLM, traite immédiatement les keep-alives et interruptions) et `run_jobs()` (consomme `asyncio.Queue(maxsize=8)` un job à la fois en relâchant la connexion DB entre chaque étape).
  - Un barge-in n'est déclenché que si le client a signalé `PLAYBACK_STARTED` (réponse audio réellement en cours de lecture) **et** que `BargeInManager` observe **`6` trames consécutives de 20 ms (`120 ms`)** au-dessus du seuil d'énergie (`600.0 RMS`), évitant qu'un clic micro ou un bruit bref ne coupe la réponse.
  - Côté navigateur (`voice_agent.js`), le micro (`AudioWorklet` `pcm-capture-worklet.js`) ne s'ouvre qu'**après la fin de l'annonce légale vocale** (`DISCLOSURE_AUDIO`), garantissant le consentement RGPD / Loi 09-08 avant toute capture audio.


---

## Chapitre 5 — Écosystème Multi-Agents, Exclusion Mutuelle VRAM & `WorkflowEngine`

### 5.1 Inventaire vérifié du catalogue d'agents (`src/ai/agents/registry.py`)

Un point de précision important pour la soutenance : l'architecture conceptuelle parle d'un *« catalogue 18 rôles »*, mais l'inspection directe de `AGENT_CATALOG` dans `src/ai/agents/registry.py` montre **19 entrées logiques enregistrées** car la supervision est scindée en deux rôles distincts (`conversation_supervisor` pour le temps réel interactif et `operations_supervisor` pour les pipelines de fond). Tous ces rôles sont des **définitions déclaratives de capacités** (`AgentRoleDefinition` : outils autorisés, rôles RAG, plafond `context_token_cap = 4096`, `model_tier` et `failure_policy`) partageant le même moteur Ollama local — jamais 19 processus LLM concurrents.

| Groupe (`role_group`) | Codes & `role_id` vérifiés | Implémentation disque | Tier Modèle | Statut |
|---|---|---|---|---|
| `FRONT_DOOR` (1) | `R00` `router_classifier` | `src/ai/router.py` + `src/ai/agents/registry.py` | `PRIMARY_4B` (cap 1024) | **VERIFIED** |
| `SUPERVISOR` (2) | `S00_CONV` `conversation_supervisor`, `S00_OPS` `operations_supervisor` | `src/ai/agents/supervisors/conversation_supervisor.py`, `operations_supervisor.py` | `PRIMARY_4B` | **VERIFIED** |
| `INTERACTIVE_SPECIALIST` (9) | `A01` `qualification_crm`, `A02` `product_knowledge`, `A03` `quote_pricing`, `A04` `order_payment`, `A05` `scheduling`, `A06` `negotiation_objections`, `A07` `support_returns`, `A08` `account_management`, `A09` `documents` | 9 modules dédiés dans `src/ai/agents/interactive/` (`qualification.py`, `product.py`, `quote.py`, `order.py`, `scheduling.py`, `negotiation.py`, `support.py`, `account_management.py`, `documents.py`) | `PRIMARY_4B` | **VERIFIED** *(orchestrés via `ToolGateway` + `OutputGuard` ; en voix temps réel, `CustomerVoiceAgent` court-circuite vers le chemin déterministe pour stock/prix/devis)* |
| `BACKGROUND_AGENT` (6) | `B01` `outreach`, `B02` `research`, `B03` `pipeline_coach`, `B04` `analyst`, `B05` `knowledge_curator`, `B06` `incident_responder` | 6 modules dans `src/ai/agents/background/` (`outreach.py`, `research.py`, `pipeline_coach.py`, `analyst.py`, `knowledge_curator.py`, `incident_responder.py`) | `PRIMARY_4B` *(sauf `B04 analyst` → **`REASONING_9B`**)* | **VERIFIED** *(gouvernés en mode `HOLD_FOR_OPERATOR_REVIEW`, aucune auto-publication)* |
| `COPILOT` (1) | `I01` `sales_copilot` | `src/ai/agents/copilot/sales_copilot.py` + `src/backend/voice/manager_copilot.py` | `PRIMARY_4B` | **VERIFIED** *(actions à risque soumises à step-up MFA + confirmation UI)* |

### 5.2 Algorithme 7 — Exclusion Mutuelle VRAM 4B / 9B & Priorité Interactive (`src/ai/model_lifecycle.py`)

- **Objectif** : empêcher la saturation OOM d'un GPU Laptop RTX 4060 (8 Go VRAM) en garantissant que `qwen3.5:4b` (résident interactif) et `qwen3.5:9b-q4_K_M` (raisonnement `B04 analyst`) ne soient **jamais chargés simultanément**, même avec plusieurs workers ou processus Python concurrents.
- **Mécanisme (`ModelLifecycleManager`)** :
  1. **Verrou inter-processus (`FileLock`)** : protège toute transition de modèle via `sales_ai_ollama_vram.lock` (`timeout=20.0s`) et un `RLock` intra-processus.
  2. **Baux d'inférence atomiques (`sales_ai_inference_leases.json`)** : avant toute génération, `acquire_inference_lease()` écrit un bail horodaté avec expiration explicite (`ttl_s` couvrant le timeout 9B de 300 s + `LEASE_MARGIN_S = 30.0s`) via écriture temporaire + `os.replace()` atomique. Toute tentative d'éviction pendant un bail actif lève `VRAMEvictionConflictError`.
  3. **Priorité stricte à l'interactif** : chaque tour interactif met à jour `sales_ai_interactive_activity` (`mark_interactive_activity()`). Une tâche de fond 9B (`BACKGROUND_CHANNELS = {"background", "batch"}`) n'est admise que si `seconds_since_interactive() >= interactive_grace_s` (20 s par défaut) ; sinon elle lève `ReasoningDeferredError` afin que le workflow durable réessaie plus tard sans jamais évincer le 4B sous les pieds d'un client.
  4. **Garde vocale synchrone (`VoiceModelSafetyError`)** : interdit structurellement d'invoquer le modèle 9B de manière synchrone pendant un appel vocal actif.

### 5.3 Algorithme 8 — `WorkflowEngine` : Sagas Durables, Compensation Inverse & Reprise après Crash (`src/backend/workflows/engine.py`)

- **Objectif** : exécuter des transactions distribuées multi-étapes (stock, paiement, facture, analyse post-appel) avec idempotence stricte, journalisation étape par étape dans PostgreSQL et annulation compensatoire automatique en cas d'échec ou de redémarrage brutal du processus.
- **Les 7 sagas enregistrées vérifiées** :
  - Dans `src/backend/workflows/sagas.py` : `CHECKOUT_SAGA`, `STOCK_EXPIRY`, `QUOTE_APPROVAL_ESCALATION`, `FULFILLMENT_DISPATCH`, `RMA_TRIAGE`, `DAILY_RECONCILIATION`.
  - Dans `src/backend/sales_intel/post_call.py` : `VOICE_POST_CALL_ANALYSIS` (clé d'idempotence `postcall:<session_id>` par tenant).
- **Logique étape par étape (`WorkflowEngine.execute_workflow` et `resume_interrupted_workflows`)** :
  1. **Idempotence** : recherche `(tenant_id, idempotency_key)` dans `workflow_executions`. Si trouvé, retourne l'exécution existante sans rejouer aucun effet de bord.
  2. **Exécution avant (*Forward Actions*)** : crée la ligne `WorkflowExecution(status="RUNNING")`, puis pour chaque `WorkflowStep`, insère un `WorkflowStepLog(step_type="ACTION", status="STARTED")`, exécute `await step.action(ctx, db)`, mesure `duration_ms` et stocke `output_json`.
  3. **Compensation inverse (*Reverse Saga*)** : si une étape lève une exception, la boucle s'interrompt, `execution.status` passe à `COMPENSATING`, et le moteur parcourt `reversed(ctx["steps_completed"])` pour exécuter chaque `comp_step.compensate(ctx, db)` (journalisé en `step_type="COMPENSATION"`), puis marque l'exécution `COMPENSATED`.
  4. **Reprise après crash (`resume_interrupted_workflows`)** : au redémarrage d'un worker, scanne toutes les exécutions restées bloquées en `RUNNING` ou `COMPENSATING`, reconstruit `ctx` depuis `WorkflowStepLog`, compense en ordre inverse toutes les étapes `ACTION` déjà `COMPLETED` et rétablit un état métier cohérent.

```python
# src/backend/workflows/engine.py (extrait vérifié — boucle de compensation inverse)
if failed_step:
    execution.status = WorkflowExecutionStatus.COMPENSATING.value
    execution.error_details = f"Step '{failed_step}' failed: {error_message}"
    await self.db.flush()

    for comp_name in reversed(ctx["steps_completed"]):
        comp_step = saga.step_map.get(comp_name)
        if comp_step and comp_step.compensate:
            c_log = WorkflowStepLog(
                id=str(uuid.uuid4()), workflow_id=execution.id, tenant_id=effective_tenant,
                step_name=comp_name, step_type="COMPENSATION", status=WorkflowStepStatus.STARTED.value,
                created_at=utc_now(),
            )
            self.db.add(c_log)
            await self.db.flush()
            try:
                await comp_step.compensate(ctx, self.db)
                c_log.status = WorkflowStepStatus.COMPLETED.value
            except Exception as c_exc:
                c_log.status = WorkflowStepStatus.FAILED.value
                c_log.error_message = str(c_exc)
    execution.status = WorkflowExecutionStatus.COMPENSATED.value
```

### Diagramme 4 — Machine à États du `WorkflowEngine` (Sagas & Compensation)

![Machine à états du WorkflowEngine durable avec compensation inverse](assets/deep-dive-diagrams/04-workflow-saga-state.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 4</summary>

```mermaid
stateDiagram-v2
    [*] --> PENDING : Soumission saga + idempotency_key
    PENDING --> RUNNING : Creation WorkflowExecution (PostgreSQL)
    RUNNING --> RUNNING : Etape ACTION reussie -> WorkflowStepLog (COMPLETED)
    RUNNING --> COMPLETED : Toutes les etapes terminees -> result_json
    RUNNING --> COMPENSATING : Echec etape ACTION ou resume_interrupted_workflows()
    COMPENSATING --> COMPENSATING : Execution compensate() en ordre inverse
    COMPENSATING --> COMPENSATED : Etat metier restaure + error_details
    COMPLETED --> [*]
    COMPENSATED --> [*]
```

</details>

---

## Chapitre 6 — Algorithmes ML, Statistiques de Dérive & Cycle de Vie MLOps

*(Synthèse algorithmique de la couche prédictive ; l'analyse complète des 15 outils MLOps, des manifestes `kind`/Terraform et des 12 Q&A MLOps se trouve dans `docs/SELIA_MLOPS_ARCHITECTURE_ET_CODE_GUIDE.md`.)*

### 6.1 Synthèse algorithmique des 3 pipelines prédictifs (`SYNTHETIC`)

| Pipeline & Fichier | Split & Anti-Fuite | Algorithmes & Baselines | Résultat vérifié (`mlops/reports/*.json`) |
|---|---|---|---|
| **Lead Scoring** (`mlops/src/selia_mlops/training/pipeline.py`) | Stratifié 60/20/20 + `validate_splits()` (Pandera + disjonction `lead_id`) + `ColumnTransformer` dans `Pipeline` | `DummyClassifier(stratified)`, `LogisticRegression`, `RandomForestClassifier`, `GradientBoostingClassifier` | Champion `candidate_random_forest` (`val_roc_auc = 0.9169`, `test_roc_auc = 0.8391`, lift `+0.3919` vs Dummy) |
| **Sales Forecasting** (`mlops/src/selia_mlops/training/forecasting.py`) | Chronologique strict 70/15/15 (`assert train.max < val.min < test.min`) | `NaiveLag7Baseline` ($\hat{y}_t = y_{t-7}$), `Ridge(alpha=10.0)`, `GradientBoostingRegressor` | Champion `candidate_ridge` (`val_mae = 4 740.03 MAD`, `test_mape = 6.83 %`, bat GBR et NaiveLag7 grâce à l'extrapolation de tendance) |
| **Customer Churn** (`mlops/src/selia_mlops/training/churn.py`) | Stratifié 60/20/20 + fenêtre d'observation `90j` + maturité label `30j` | `DummyClassifier`, `Pipeline(StandardScaler, LogisticRegression)`, `RandomForestClassifier` | Champion `baseline_logreg` (`val_roc_auc = 0.8450`, `test_roc_auc = 0.8156`, bat `candidate_rf` `0.8254`) |

### 6.2 Fiche Algorithme 9 — Contrôle Double de Dérive, Évaluation Différée & Registre SHA-256

- **Contrôle de dérive (`mlops/src/selia_mlops/monitoring/drift.py`)** : combine `DataDriftPreset` (Evidently → `mlops/reports/drift_evidently.html`) et trois tests personnalisés :
  1. **PSI** sur 10 déciles avec plancher `eps = 1e-6` : $\mathrm{PSI} = \sum_b (q_b - p_b)\ln(q_b/p_b)$ (`WARNING >= 0.10`, `CRITICAL >= 0.20`).
  2. **KS bilatéral (`ks_2samp`)** sur variables numériques et sur les probabilités prédites (*prediction shift*, `p < 0.05`).
  3. **Chi-deux (`chisquare`)** sur `channel`, `segment`, `region` (`p < 0.05`).
  Sur le lot dérivé simulé (`mlops/reports/drift_summary.json`), `10/10` colonnes dérivent (`max_psi = 6.8733` sur `response_time_hours`, `prediction_shift.psi = 7.1672`).
- **Évaluation différée (`mlops/src/selia_mlops/monitoring/delayed_eval.py`)** : dès que `POST /ground-truth` attache `actual_label` ou `actual_value` dans `PredictionStore` (`mlops/state/predictions.db`, SQLite `WAL` + index unique `(tenant_id, idempotency_key)`), recalcule Accuracy/F1/ROC-AUC/Brier ou MAE/RMSE/MAPE et lève `degradation_alert` si `accuracy < 0.65` ou `mape > 0.20`.
- **Promotion, Rollback & Intégrité (`mlops/src/selia_mlops/training/registry.py`)** : porte qualité (`val_roc_auc >= 0.72` et `val_f1 >= 0.65`), alias `@champion` / `@previous-champion`, empreinte SHA-256 calculée sur l'ensemble des fichiers d'artefacts (`stamp_model_artifact_integrity()`) et revérifiée à chaque chargement (`load_champion_model()`), journal d'audit `mlops/state/registry_audit.jsonl`, et rechargement en mémoire sans redémarrage (`ModelRuntime.reload()`).

---

## Chapitre 7 — Les 6 Workflows Critiques de Bout en Bout (Traces Concrètes)

### Workflow 1 — Login, MFA TOTP et Résolution Multi-Tenant RLS
1. `src/frontend/login.html` + `src/frontend/js/pages/login.js` envoie `POST /api/v1/auth/login` via Nginx `:8088` → `src/backend/api/auth.py`.
2. `resolve_login_tenants()` exécute `auth_resolve_login_tenants(email)` (`SECURITY DEFINER`) → `bind_tenant_context()` lie `app.current_tenant_id`.
3. `SecurityService.verify_password()` (PBKDF2-600k) valide le mot de passe ; pour un compte admin/manager (ex. compte démo Maison Atlas `Claire Bennani`, rôle `tenant_admin`), émet un jeton `mfa_pending` (5 min) → le frontend affiche `#mfaForm` (animation GSAP `motion.shift()`).
4. `POST /api/v1/auth/mfa/verify` déchiffre `mfa_secret` (AES-256-GCM), vérifie le code 6 chiffres (`match_totp_step()`), empêche le rejeu (`mfa_last_used_step`), puis délivre le couple RS256 `(access_token, refresh_token)`.

### Workflow 2 — Tour Vocal Temps Réel (Stock, Prix, Devis, Escalade Humaine)

### Diagramme 5 — Séquence Complète d'un Tour Vocal WebSocket & Post-Call

![Séquence complète d'un tour vocal WebSocket jusqu'à l'analyse post-appel](assets/deep-dive-diagrams/05-voice-turn-e2e-sequence.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 5</summary>

```mermaid
sequenceDiagram
    actor Caller as Client (Navigateur voice_agent.js)
    participant WS as WebSocket (/api/v1/voice/ws)
    participant Audio as VAD + BargeInManager
    participant Agent as CustomerVoiceAgent + sales_turn
    participant Domain as InventoryService / PricingService
    participant Guard as OutputGuard + Normalizer + Piper
    participant Saga as WorkflowEngine (Post-Call)

    Caller->>WS: Connexion + X-Voice-Session-Token signe
    WS-->>Caller: SESSION_INITIALIZED + DISCLOSURE_AUDIO (annonce legale)
    Caller->>WS: Flux PCM16 16kHz (AudioWorklet apres annonce)
    WS->>Audio: VoiceActivityDetector (seuil 400 RMS, silence 500ms)
    Audio-->>WS: Fin de tour detectee -> ASR + job asynchrone
    WS->>Agent: process_turn() (release_connection pendant calculs)
    Agent->>Domain: Cascade deterministe (STOCK_QUERY / PRICE / QUOTE / LLM)
    Domain-->>Agent: ATP multi-entrepot ou Prix HT/TTC + terms_hash
    Agent->>Guard: Verification anti-hallucination + normalize_for_speech() + TTS
    Guard-->>WS: Texte verifie + WAV base64 (coupe si barge-in 6 frames)
    WS-->>Caller: TURN_COMPLETED (texte + audio WAV)
    Caller->>WS: Fin d'appel -> schedule_post_call()
    WS->>Saga: VOICE_POST_CALL_ANALYSIS (idempotent postcall:session_id)
```

</details>

Trace concrète vérifiée sur la base démo Maison Atlas :
```text
Entrée : "La chaise ergonomique Atlas est-elle en stock ?"
  → POST /api/v1/voice/sessions/{sid}/turn (ou trame WS TEXT_TURN / PCM16 -> Faster-Whisper)
  → sales_turn.py : VoicePIIRedactor -> LP.resolve("fr-FR") -> DialogueStateTracker.update()
                    CORE_OWNED matche "en stock" -> délègue à _process_turn_core()
  → customer_agent.py (# 5a STOCK_QUERY) :
      CatalogService.list_products() + _compute_inventory_snapshot() (InventoryService)
      Chaise ergonomique Atlas (CH-ERG-01) : on_hand=44, reserved=0, allocated=0 -> ATP=44 (Casablanca)
  → Réponse vérifiée (HTTP 200, tool: check_inventory_stock) :
      "Chaise ergonomique Atlas est en stock : 44 unités disponibles (Casablanca). Souhaitez-vous un devis officiel ?"
  → Si rupture ("Caisson mobile 3 tiroirs", ATP=0, backorder=False) :
      "Caisson mobile 3 tiroirs est actuellement en rupture de stock (0 unité disponible)..."
  → Si prix ("Quel est le prix de la chaise ergonomique Atlas ?") : # 5b list_catalog_products :
      "Chaise ergonomique Atlas : 1890.00 MAD hors taxes. Souhaitez-vous un devis officiel ?"
  → Si audio activé : normalize_for_speech() -> Piper TTS -> WAV base64 -> PLAYBACK_STARTED / ENDED
```

### Workflow 3 — Analyse Post-Appel & Persistance CRM (`VOICE_POST_CALL_ANALYSIS`)
1. À la fin d'un appel WebSocket ou AudioSocket (ou via `recovery_loop()` après crash), `schedule_post_call()` (`src/backend/sales_intel/post_call.py`) soumet la saga `VOICE_POST_CALL_ANALYSIS` sur `WorkflowEngine` avec clé d'idempotence `postcall:<session_id>`.
2. **`step_analyze`** : relit `VoiceSession.metadata_json["sales_state"]`, vérifie l'appartenance `tenant_id`, re-vérifie tout devis annoncé directement dans la table `quotes` (`_verified_quotes` — ne croit jamais l'état conversationnel seul), finalise la qualification et produit un rapport déterministe `build_report()` (`summary_method = "DETERMINISTIC_FROM_STATE"`).
3. **`step_persist_crm`** : enregistre `post_call_report` sur `VoiceSession`, déduplique le `Lead` par `(tenant_id, caller_identifier)` via `CrmService`, crée au plus une tâche de suivi (`[voice:<session_id>]`), et sur opt-out marque `DISQUALIFIED` + `do_not_contact` sans jamais créer de relance ni passer d'opportunité en `CLOSED_WON`.

### Workflow 4 — Création de Devis, Tarification, Approbation Quatre-Yeux & `CHECKOUT_SAGA`

### Diagramme 6 — Workflow Commercial : Devis → Approbation → Commande (`CHECKOUT_SAGA`)

![Workflow commercial de bout en bout : devis, approbation quatre-yeux et Checkout Saga](assets/deep-dive-diagrams/06-quote-order-approval-flow.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 6</summary>

```mermaid
flowchart LR
    subgraph QUOTE["1. Devis & Tarification Déterministe"]
        DRAFT["Brouillon DRAFT (QuotationService)"]
        PRICE["PricingService (Centimes + Decimal + terms_hash SHA-256)"]
        GATE{"Remise > 20% ou Marge faible ?"}
    end

    subgraph APPROVE["2. Gouvernance Quatre Yeux"]
        PEND["PENDING_APPROVAL (QuoteApproval)"]
        DECIDE["Décision Manager (4-Eyes + Step-Up MFA)"]
        PRICED["PRICED -> ISSUED / SENT (Lien Signé)"]
    end

    subgraph SAGA["3. Exécution Commande (CHECKOUT_SAGA)"]
        RES["1. Réserver Stock (InventoryService)"]
        PAY["2. PaymentIntent (PaymentService)"]
        COMMIT["3. Confirmer Commande & Ledger"]
        COMP["Compensation Inverse (Libérer Stock + Annuler Intent)"]
    end

    DRAFT --> PRICE
    PRICE --> GATE
    GATE -->|"Oui"| PEND
    GATE -->|"Non"| PRICED
    PEND -->|"Approuvé (même terms_hash)"| PRICED
    PRICED --> RES
    RES --> PAY
    PAY -->|"Succès"| COMMIT
    PAY -->|"Échec / Timeout"| COMP

    style QUOTE fill:#F5F6F2,stroke:#292929,stroke-width:1.5px,color:#0B0B0B
    style APPROVE fill:#FBEBD2,stroke:#6B3C00,stroke-width:1.5px,color:#0B0B0B
    style SAGA fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
```

</details>

1. `QuotationService.create_draft_quote()` (`src/backend/domains/quotations/service.py`) crée un devis `DRAFT` (`QT-YYYYMM-XXXXXX`, `version = 1`).
2. `update_and_price_quote()` vérifie le verrou optimiste (`expected_version` → `StaleQuoteError` en cas de modification concurrente), appelle `PricingService.calculate_quote_pricing()` (calculs stricts en centimes entiers et `Decimal`, TVA, marge, plafond remise commercial `MAX_REP_DISCOUNT_PERCENT = 20.00`), et calcule un condensat canonique **SHA-256 `terms_hash`**.
3. Si `old_terms_hash != new_terms_hash`, toute approbation antérieure (`PENDING`/`APPROVED`) est **automatiquement invalidée** : impossible de modifier une quantité ou une remise après signature managériale.
4. En cas d'approbation requise (`PENDING_APPROVAL`), un second acteur distinct (règle quatre-yeux, interdit à l'auteur du devis) valide via `POST /api/v1/approvals/{id}/decide` avec step-up MFA, permettant l'émission (`ISSUED`/`SENT` avec lien signé `quote_view.html`) puis la conversion en commande via `CHECKOUT_SAGA` (`reserve_stock` → `create_payment_intent` → `commit_order_and_ledger`, avec libération automatique du stock en cas d'échec paiement).

### Workflow 5 — Frontend Nginx, Login GSAP & Streaming Vocal WebSocket
1. Le navigateur charge `http://127.0.0.1:8088/app/login.html` depuis Nginx (`infra/frontend/nginx.conf`, CSP stricte sans script inline, favicon S-ribbon `src/frontend/assets/selia-mark.svg`, `Cache-Control: no-cache` + ETag).
2. `selia-motion.js` pose `.motion-pending` dans `<head>`, teste `prefers-reduced-motion`, et anime l'entrée étagée (`enter()`, 460 ms) + la vague décorative `login_wave.js`.
3. Sur `voice_agent.html`, `voice_agent.js` appelle `POST /api/v1/voice/sessions`, ouvre `wss://.../api/v1/voice/ws/{session_id}?token=...`, lit `DISCLOSURE_AUDIO` avant d'ouvrir le micro `AudioWorklet` (`pcm-capture-worklet.js`), pilote la sphère IA (`ai_sphere.js` + `sphere_renderer.js` WebGL avec repli Canvas 2D et arrêt de boucle lorsque l'onglet est caché) uniquement à partir d'événements réels, et notifie `PLAYBACK_STARTED`/`PLAYBACK_ENDED` pour activer la détection de barge-in.

### Workflow 6 — Cycle MLOps Complet (Train → Validate → Promote → Drift → Rollback)
1. `bash mlops/scripts/run_pipeline.sh` (ou `dvc repro` / `training_and_promotion_flow()`) exécute `generator.py` → `validation.py` (Pandera) → `features/store.py` (Feast) → `training/pipeline.py` (MLflow Tracking + Registry + porte qualité + SHA-256) → `monitoring/drift.py` (Evidently + PSI/KS/Chi-deux).
2. `src/frontend/mlops_lab.html` → `src/backend/api/mlops_bridge.py` (JWT RS256 + RBAC + MFA) → `mlops/src/selia_mlops/serving/app.py` (`X-API-Key` liée au tenant, `ModelRuntime`, `PredictionStore` SQLite WAL idempotent, `/metrics` Prometheus).
3. Sur dérive critique (`POST /monitoring/drift/simulate`) ou dégradation confirmée (`POST /ground-truth` → `GET /evaluation/delayed`), `POST /model/rollback` (`X-Admin-Key`) bascule `@champion` vers `@previous-champion`, écrit dans `mlops/state/registry_audit.jsonl` et recharge en mémoire sans coupure.

---

## Chapitre 8 — Qualité, Stratégie de Tests, Performance & Modes de Défaillance

### 8.1 Pyramide de tests vérifiée sur le dépôt

| Niveau de test | Emplacement & Exécution | Couverture vérifiée |
|---|---|---|
| **Voix, Stock & Sales Intelligence** | `tests/voice/` + `tests/sales_intel/` (`python -m pytest -p no:deepeval ...`) | `90/90` PASS sur les suites ciblées : `test_inventory_stock_answers.py` (8/8 ATP multi-entrepôts FR/EN/AR/Darija/OOS/isolation), `test_named_product_answers.py` (6/6), `test_customer_voice_security.py` (5/5), `test_voice_agent_ecosystem_integration.py` (3/3), `test_c16_web_voice_interruption.py` (10/10), `test_ssi_agent_scenarios.py` + `test_ssi_conversation_quality.py` (58/58). |
| **Sécurité Conteneur Frontend** | `tests/security/test_frontend_container.py` | `5/5` PASS : alignement exact des 7 en-têtes sécurité Nginx vs `SecurityHeadersMiddleware`, non-root `uid 101`, `read_only`, masquage `/metrics` & `/api/docs`. |
| **Frontend comportemental Node.js** | `node --test tests/frontend/test_*.mjs` | **`178/178` PASS** sur 15 fichiers (`test_login_page.mjs`, `test_motion_gating.mjs`, `test_shell_nav.mjs`, `test_voice_playback_reports.mjs`, `test_rbac_visibility.mjs`, `test_sphere_renderer.mjs`, `test_c16_phase_a/b.mjs`, `test_webchat_widget.mjs`, `test_native_bridge_behavior.mjs`, etc.). |
| **Chaîne MLOps isolée** | `mlops/tests/` (`poetry run pytest tests/ -v`) | 7 modules couvrant Pandera, MLflow Registry, rollback, SHA-256, FastAPI/SQLite WAL, isolation multi-tenant, drift Evidently/PSI, delayed eval, Feast et Prefect. |

### 8.2 Rate-Limiting distribué Redis Lua & Budgets de latence (`src/backend/core/rate_limit.py`)

Pour éviter que $N$ workers Uvicorn ne multiplient les quotas par $N$, `RateLimiter` exécute des **scripts Lua atomiques dans Redis** (`_HIT` pour les fenêtres glissantes, `_ACQUIRE`/`_RELEASE` pour les slots, et `_LEASE` basé sur un `ZSET` dont chaque score est `now + ttl` afin qu'un bail détenu par un worker planté expire tout seul). Aucune PII n'est stockée dans Redis : chaque identifiant (IP, email, téléphone) est réduit à un SHA-256 tronqué (`_digest`, 24 hex). En cas de panne Redis, la politique est explicite (jamais un *fail-open* silencieux) : `fail_closed` hors développement (HTTP `503 + Retry-After`) ou `local_strict` (`floor(limit / P)` par processus).

Côté latence vocale, le chemin déterministe (`STOCK_QUERY`, `PRICE_QUERY`, `QUOTE`) s'exécute en **quelques dizaines de millisecondes** (hors synthèse TTS), alors qu'un tour passant par Ollama `qwen3.5:4b` en streaming coûte plusieurs secondes (surtout au chargement à froid du modèle ou de Faster-Whisper — d'où le pré-chauffage asynchrone `SpeechToTextEngine.warm_up_once` lancé après `DISCLOSURE_AUDIO` dans `voice.py` afin d'éviter un pic RAM double ASR + TTS).

### 8.3 Matrice des Modes de Défaillance (Système Complet)

| # | Panne ou Attaque | Mécanisme de défense | Effet exact observé |
|---|---|---|---|
| 1 | Usurpation `X-Tenant-ID` sur API cœur ou MLOps | `get_security_context()` (`auth_middleware.py`) & `authenticate_tenant()` (`app.py`) | HTTP **`403`** + audit `audit_events` / compteur Prometheus `tenant_spoofing_blocked` |
| 2 | Utilisation d'un `refresh_token` ou `mfa_pending` comme `Bearer` | Contrôle `payload.get("type") != "access"` (`auth_middleware.py`) | HTTP **`401 Unauthorized`** |
| 3 | Rejeu d'un code TOTP dans la même fenêtre de 30 s | Comparaison `step <= user.mfa_last_used_step` (`step_up.py` / `auth.py`) | Rejet authentification MFA |
| 4 | Modification concurrente d'un devis ou changement post-approbation | `expected_version` (`StaleQuoteError`) + comparaison `terms_hash` SHA-256 | Conflit rejeté ou invalidation automatique des `QuoteApproval` |
| 5 | Échec passerelle paiement en milieu de `CHECKOUT_SAGA` | Boucle compensation inverse `WorkflowEngine` (`engine.py`) | `release_reservation()` + `PaymentIntent.status = CANCELLED` → `COMPENSATED` |
| 6 | LLM invente un prix, une remise ou un statut payé | `ClaimVerifier.verify()` (`output_guard.py`, *fail-closed*) | Réponse remplacée par `UNVERIFIED_CLAIMS_FALLBACK` |
| 7 | Tâche 9B de fond demandée pendant un appel vocal 4B | `ModelLifecycleManager` (`VoiceModelSafetyError` / `ReasoningDeferredError`) | Appel vocal prioritaire ; tâche de fond différée sans éviction VRAM |
| 8 | Coupure Redis en production | `RateLimiter._degraded()` (`rate_limit.py`, politique `fail_closed`) | `RateLimitUnavailable` → HTTP **`503 + Retry-After`**, WS fermé `1013` |
| 9 | Artefact modèle MLflow corrompu ou `MLOPS_ADMIN_API_KEY` absente | `load_champion_model()` SHA-256 (`registry.py`) & `require_admin_key()` (`app.py`) | `RuntimeError` / HTTP **`503 Service Unavailable`** |
| 10 | Crash serveur pendant un appel vocal ou un workflow | `recovery_loop()` (`post_call.py`) & `resume_interrupted_workflows()` (`engine.py`) | Reprise idempotente (`postcall:<sid>`) ou compensation propre des sagas `RUNNING` |

---

## Chapitre 9 — Synthèse d'Architecture & 10 Arbitrages Techniques de Soutenance

### Diagramme 7 — Architecture de Décision (3 Classes d'Exécution & Chaîne de Vérification)

![Architecture de décision en trois classes d'exécution et chaîne de vérification](assets/deep-dive-diagrams/07-decision-verification-arch.svg)

<details>
<summary>Voir la source Mermaid du Diagramme 7</summary>

```mermaid
flowchart TB
    REQ["Requête Entrante (HTTP / WebSocket / SIP)"]

    subgraph C1["Classe 1 : Lecture Sûre & Chemin Déterministe (< 50 ms)"]
        D1["STOCK_QUERY (ATP DB), PRICE_QUERY, Tracking, FAQ"]
        D2["Zéro appel LLM — Vérité PostgreSQL directe"]
    end

    subgraph C2["Classe 2 : Tour de Raisonnement Borné (LLM + Gardes)"]
        L1["ModelLifecycleManager (FileLock + Bail + 4B/9B Exclusion)"]
        L2["OutputGuard / ClaimVerifier (EvidenceEnvelope fail-closed)"]
    end

    subgraph C3["Classe 3 : Workflows Durables & Gouvernance MLOps"]
        W1["WorkflowEngine (7 Sagas PostgreSQL + Compensation)"]
        W2["MLOps Lab (Pandera, MLflow SHA-256, PSI/KS, Rollback)"]
    end

    REQ --> D1
    REQ --> L1
    REQ --> W1
    D1 --> D2
    L1 --> L2
    W1 --> W2

    style C1 fill:#E4F2E1,stroke:#18501C,stroke-width:1.5px,color:#0B0B0B
    style C2 fill:#E2EAF6,stroke:#1D4787,stroke-width:1.5px,color:#0B0B0B
    style C3 fill:#FBEBD2,stroke:#6B3C00,stroke-width:1.5px,color:#0B0B0B
```

</details>

### Les 10 arbitrages techniques clés (Pourquoi ce choix plutôt que l'alternative ?)

| # | Décision retenue dans SELIA | Alternative écartée | Justification d'ingénierie défendable devant un jury |
|---|---|---|---|
| 1 | **Autorité commerciale 100 % déterministe (`domains/`)** | Laisser le LLM calculer prix/stocks/remises par prompt | Un LLM est probabiliste ; seule une couche déterministe (centimes entiers, `Decimal`, SQL transactionnel) garantit 0 € d'erreur comptable et l'auditabilité. |
| 2 | **PostgreSQL `FORCE RLS` + `RESET` au pool `checkin`** | Filtrage uniquement par `WHERE tenant_id = ?` dans l'ORM | Un oubli de clause `WHERE` dans une requête complexe exposerait un autre tenant ; `FORCE RLS` applique la barrière directement dans le moteur SQL. |
| 3 | **Libération de connexion DB (`release_connection`) sur WebSocket vocal** | Garder une transaction SQL ouverte pendant ASR + LLM + TTS | Un appel vocal dure plusieurs minutes ; retenir une connexion DB pendant l'inférence épuiserait le pool dès quelques appels simultanés. |
| 4 | **Cascade d'intention déterministe (`STOCK_QUERY`, `PRICE_QUERY`) avant LLM** | Tout envoyer au LLM avec function-calling | Divise la latence par 100× sur les questions fréquentes, réduit la charge GPU, et garantit un résultat ATP multi-entrepôt exact sans hallucination. |
| 5 | **Exclusion mutuelle VRAM (`FileLock` + baux) entre 4B et 9B** | Charger 4B et 9B en parallèle sur GPU 8 Go | Évite les OOM CUDA et les swaps PCIe catastrophiques tout en préservant une priorité stricte aux appels interactifs (grâce de 20 s). |
| 6 | **Conteneur Nginx dédié (`read_only`, `uid 101`, CSP stricte)** | Servir HTML/JS directement depuis FastAPI/Uvicorn | Décharge Python des fichiers statiques, durcit la surface d'exposition (bloque `/metrics` et `/api/docs`), et filtre les tokens de query string des logs. |
| 7 | **Scripts Lua atomiques Redis + politique `fail_closed` explicite** | Compteurs Python en mémoire par worker ou fail-open silencieux | Garantit un quota global exact sur $N$ workers sans race condition, sans PII dans Redis (SHA-256 tronqué), et sans admission non mesurée en panne. |
| 8 | **Devis scellés par `terms_hash` SHA-256 + 4-Eyes MFA** | Booléen simple `is_approved = True` sur la ligne devis | Empêche la fraude par modification post-approbation : le moindre changement de prix, remise ou quantité invalide automatiquement l'approbation précédente. |
| 9 | **Sagas durables PostgreSQL (`WorkflowEngine`) + compensation inverse** | Tâches asynchrones *fire-and-forget* sans état persisté | Garantit la survie aux redémarrages (`resume_interrupted_workflows`) et évite les stocks réservés fantômes si le paiement échoue. |
| 10 | **Sous-système MLOps isolé (`mlops/` + SQLite WAL + `kind`/Terraform)** | Mélanger MLflow/Feast/expériences dans le cœur CRM | Offre un bac à sable reproductible, portable en CI GitHub Actions et démontrable de bout en bout sans jamais menacer l'intégrité du cœur commercial. |
