#!/usr/bin/env bash
set -euo pipefail

# Professor demonstration script: API prediction -> Feast lookup -> delayed GT -> drift -> rollback
API_URL="${MLOPS_API_URL:-http://127.0.0.1:8090}"
API_KEY="${MLOPS_API_KEY:-selia-academic-demo-key}"

echo "=== 1. Health & Readiness ==="
curl -fsS "${API_URL}/health" ; echo ""
curl -fsS "${API_URL}/ready" ; echo ""

echo "=== 2. Verify API-key Protection (expect 401 without key) ==="
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "${API_URL}/predict" \
  -H "Content-Type: application/json" \
  -d '{"estimated_amount_mad":85000,"discount_pct":8.0,"interactions_count":9,"response_time_hours":2.0,"days_in_stage":7,"account_tenure_months":18,"has_voice_contact":1,"channel":"voice","segment":"enterprise","region":"casablanca"}')
echo "Unauthenticated /predict HTTP status: ${HTTP_CODE}"

echo "=== 3. Authenticated Prediction (logged to SQLite) ==="
PRED_JSON=$(curl -fsS -X POST "${API_URL}/predict" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: ${API_KEY}" \
  -d '{"lead_id":"LEAD-10000","estimated_amount_mad":85000,"discount_pct":8.0,"interactions_count":9,"response_time_hours":2.0,"days_in_stage":7,"account_tenure_months":18,"has_voice_contact":1,"channel":"voice","segment":"enterprise","region":"casablanca"}')
echo "${PRED_JSON}"

echo "=== 4. Feast Online Feature Prediction ==="
curl -fsS -X POST "${API_URL}/predict/by-lead" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: ${API_KEY}" \
  -d '{"lead_id":"LEAD-10001"}' ; echo ""

echo "=== 5. Record Delayed Ground Truth & Evaluate ==="
curl -fsS -X POST "${API_URL}/ground-truth" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: ${API_KEY}" \
  -d '{"lead_id":"LEAD-10000","actual_label":1}' ; echo ""
curl -fsS "${API_URL}/evaluation/delayed" -H "X-API-Key: ${API_KEY}" ; echo ""

echo "=== 6. Simulate Drift (Evidently + PSI/KS) ==="
curl -fsS -X POST "${API_URL}/monitoring/drift/simulate" -H "X-API-Key: ${API_KEY}" ; echo ""

echo "=== 7. Model Rollback & Re-Promotion ==="
curl -fsS -X POST "${API_URL}/model/rollback" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: ${API_KEY}" \
  -d '{"reason":"Academic demo rollback check"}' ; echo ""
curl -fsS "${API_URL}/model/champion" -H "X-API-Key: ${API_KEY}" ; echo ""

echo "=== 8. Prometheus Metrics Sample ==="
curl -fsS "${API_URL}/metrics" | head -n 25
