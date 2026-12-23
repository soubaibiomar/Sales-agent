# Web chat sessions

Implementation: `src/backend/api/channels.py` (routes), `src/backend/core/webchat_tokens.py` (token),
`src/backend/schemas/webchat.py` (body). Tests: `tests/security/test_webchat_sessions.py`.

## Why a signed session

A visitor has no account, and anything placed in a public page can be read by anyone: a tenant ID, a
widget ID, a shared token. The server therefore issues the credential and never takes the tenant from
the request.

1. `POST /api/v1/channels/webchat/session` with `{"widget_id": "..."}`. The server finds the tenant that
   registered the widget and compares the `Origin` header with that widget's allowlist (exact match, no
   wildcard). It returns `session_token`, `session_id` and `expires_at`.
2. `POST /api/v1/channels/webchat/send` with the token in `X-WebChat-Session-Token`. Tenant, widget and
   session come from the token. Tenant, widget and origin are checked again under Row-Level Security on
   every message, so disabling a widget stops its open sessions at once.

The token is an HMAC-SHA256 over tenant, widget, session, origin, start and expiry. It is signed with
`WEBCHAT_SHARED_TOKEN`, which is a **server-only signing key** despite its name: never put it in a page.
Replacing it ends every open session.

A token lasts one hour (`WEBCHAT_SESSION_TTL_SECONDS`). Calling `/session` with a token that is still valid
renews the same session, for up to 24 hours. After that the visitor starts a new conversation.

## Registering a widget

Like the other channels, a widget is a row in `tenant_channel_integrations`, added by an operator:

```sql
INSERT INTO tenant_channel_integrations (id, tenant_id, channel_type, provider_asset_id, is_active, config_json)
VALUES (gen_random_uuid()::text, '<tenant id>', 'WEB_CHAT', '<public widget id>', true,
        '{"allowed_origins": ["https://www.example.ma"]}');
```

Without `allowed_origins` the widget is refused. Use `https` origins only.

## Message body

Unknown fields are refused, including `tenant_id` and `session_id`.

| Field | Rule |
|---|---|
| `message` | required, 1 to 4,000 characters |
| `message_id` | optional retry key, up to 100 characters; a repeat in the same session is ignored |
| `customer_name` | optional, up to 200 characters |
| `attachments` | up to 5; allowed MIME types, up to 15 MB declared, `https` URL up to 500 characters |

The whole body is limited to 64 KB (`413`), and reading stops at the limit. Attachments are stored with
`is_safe = false`, because the visitor only declares them and nothing has fetched or scanned the file.

Rate limits: see [RATE_LIMIT_POLICY.md](RATE_LIMIT_POLICY.md).

## Known limits

- **A script can forge `Origin`.** The allowlist stops other websites from using a widget through their
  visitors' browsers. Scripted abuse is only bounded by the rate limits.
- **A widget on the tenant's own domain also needs CORS.** `CORS_ALLOWED_ORIGINS` applies to the whole API and
  allows credentials, so do not add customer sites to it. These two routes need their own CORS rule, without
  credentials, before a cross-origin widget ships. No widget exists in this repository yet.
