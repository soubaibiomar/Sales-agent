# PRODUCTION RUNBOOK: STRIDE SECURITY INCIDENT RESPONSE

**Classification**: Confidential / P0 Launch Protocol  
**Compliance Standards**: Moroccan Law 09-08, GDPR, OWASP Top 10, OWASP LLM Top 10  
**Related Controls**: Baseline Controls 01–70, SAI-01 to SAI-12  

---

## 1. Severity Classification Matrix

| Severity Level | Definition | SLA Response | Escalation Path |
|---|---|---|---|
| **P0 (Critical)** | Active cross-tenant data leak, PostgreSQL RLS bypass, prompt injection financial mutation, compromised master key | Immediate (< 15 min) | Lead Architect, CISO, Legal Counsel |
| **P1 (High)** | Webhook HMAC failure spike, voice spoofing attempt, auth brute force, rate-limit threshold exhaustion | < 1 hour | Security Lead, Backend On-Call |
| **P2 (Medium)** | Non-critical service degradation, localized PII redaction warning, temporary carrier webhook retry backlog | < 4 hours | Backend On-Call Engineer |

---

## 2. Threat Containment Procedures (STRIDE)

> **Drilled on 2026-12-22 (C15).** The steps below replace four that did not work when executed: the SQL that matched no
> connection, a `session_manager.revoke_all_sessions` function that does not exist, an automatic `SILENCED_TAKEOVER` that the
> code never performs, and changing `JWT_SECRET_KEY` alone, which stops the API from starting. Evidence:
> `evidence/commercial/c15_local_production_qualification/incident_drill.json`. Drilled again on 2026-12-26 (C16) in this
> form: `evidence/commercial/c16_final_qualification/incident_drill.json`. The drills ran on the staging stack; the commands
> use the local production container names.

**Nobody is notified automatically.** The alerts `CrossTenantAttempt`, `LoginFailuresBurst` and `LoginLockouts` fire in
Prometheus and Grafana, but no receiver is configured: the owner has to choose one (`infra/observability/README.md`). Until
then someone has to look: `docker logs selia-prod-api`, the `audit_logs` table and Prometheus. Refused requests of a known user,
cross-tenant attempts included, are in `audit_logs` with event type `AUTHZ_REFUSED` *(SQL)*:
```sql
SELECT timestamp, tenant_id, actor_id, action, resource_id FROM audit_logs WHERE event_type = 'AUTHZ_REFUSED' ORDER BY timestamp DESC LIMIT 50;
```
A refusal without a known user (failed login, unsigned webhook) is only in the API log and in `salesai_authz_refusals_total`.
Failed sign-ins are counted by reason in `salesai_login_failures_total`, without the account or the address.

Commands marked *(SQL)* run with `docker exec -i selia-prod-postgres psql -U postgres -d sales_ai_db`.

### Threat 1: Cross-Tenant Data Leakage or RLS Escape (Elevation of Privilege)
1. **Cut off the affected tenant** *(SQL)*. Its access and refresh tokens are refused at once; other tenants keep working.
   ```sql
   UPDATE tenants SET is_active = false WHERE id = '<tenant id>';
   ```
   For a single user: `UPDATE users SET is_active = false WHERE id = '<user id>';`
2. **Make the stolen tokens useless for good.** Suspension alone is not enough: the same token works again once the tenant is
   reactivated. Rotate and revoke the signing key. **This signs out every user of every tenant**, within about 60 seconds.
   ```powershell
   docker exec selia-prod-api python -m src.backend.core.signing_keys status
   docker exec selia-prod-api python -m src.backend.core.signing_keys rotate --now
   docker exec selia-prod-api python -m src.backend.core.signing_keys revoke <old kid>
   ```
   There is no command yet that ends the sessions of one tenant or one user only.
3. **Drop open database connections if a query is still running** *(SQL)*. The application reconnects by itself. This does not
   revoke anybody's access.
   ```sql
   SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'sales_app_user';
   ```
4. **Verify RLS** *(SQL)*. The result must be empty.
   ```sql
   SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped
   WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity);
   ```
5. Reactivate the tenant only after step 2.

### Threat 2: Adversarial Prompt Injection or Jailbreak Attempt (Tampering / Spoofing)
1. **Take the conversation over by hand** in the inbox. The platform refuses known injection phrases, but it does not silence
   the conversation by itself. The caller only gets a generic refusal; the rule that matched is in the API log as `rule_id=`.
2. **Confirm that nothing was changed** *(SQL)*: compare `sales_orders`, `quotes` and `refund_requests` created during the
   conversation with what a person approved.
3. **Keep the transcript** and add the wording to the adversarial tests.

### Threat 3: Compromised Secret or Exposed API Key (Information Disclosure)
Edit `infra/selia-prod.env`, then redeploy the running image. The stack is briefly unavailable.
```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/rollback.ps1 -To selia/sales-ai-platform:<running commit> -Yes
```
1. **Database password** (`APP_DB_PASSWORD`): change it and redeploy. The migration step sets the new password on the role.
2. **`JWT_SECRET_KEY`**: it no longer signs tokens, it encrypts the stored signing keys. Changing it alone stops the API from
   starting, and nobody can log in. Do it in this order:
   1. Change the value in `infra/selia-prod.env` and redeploy. This deployment is expected to fail.
   2. Revoke the unreadable keys *(SQL)*:
      ```sql
      UPDATE identity_signing_keys SET state = 'revoked', private_key_encrypted = NULL, verify_until = NULL, retired_at = now()
      WHERE state IN ('active', 'next');
      ```
   3. Run `docker restart selia-prod-api selia-prod-worker`, then redeploy. A new key is created and everyone logs in again.
3. **Payment and carrier webhook secrets**: replace the secret in the tenant's integration record and at the provider. The
   `PAYMENT_WEBHOOK_SECRET` and `CARRIER_WEBHOOK_SECRET` values in `infra/selia-prod.env` are not used for this in production.
   **Not drilled:** there is no provider account yet.
4. **Check the audit trail** *(SQL)*, for each tenant:
   ```sql
   SET app.current_tenant_id = '<tenant id>'; SELECT * FROM audit_verify_chain();
   ```

---

## 3. Moroccan Law 09-08 & GDPR Breach Notification Protocol
Under Moroccan Law 09-08 and GDPR Article 33:
1. Document the nature of the personal data breach, categories, and approximate number of data subjects.
2. If risk to data subjects exists, notify the CNDP (Commission Nationale de contrôle de la protection des données à caractère personnel) within 72 hours.
3. Provide affected customers with clear mitigation steps (password reset, session revocation).
