# Web chat sessions

Implementation: `src/backend/api/channels.py` (routes), `src/backend/core/webchat_tokens.py` (token),
`src/backend/schemas/webchat.py` (body), `src/backend/api/webchat_cors.py` (CORS),
`src/frontend/webchat_widget/selia-webchat.js` (widget). Tests: `tests/security/test_webchat_sessions.py`,
`tests/security/test_c16_webchat_cors.py`, `tests/frontend/test_webchat_widget.mjs`.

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

## Putting the widget on a site

```html
<script src="https://<your Selia address>/app/webchat_widget/selia-webchat.js" data-widget-id="<public widget id>" async></script>
```

Optional: `data-lang` (`fr`, `en`, `ar`), `data-title`, `data-position="left"`, `data-api`. The file has no
dependency and runs in a Shadow DOM. It holds no secret: the one-hour token stays in `sessionStorage` for that
tab. If the site has its own Content-Security-Policy, it must allow the Selia address in `script-src` and
`connect-src`.

The widget only collects messages. No API route returns replies to a visitor, so its text asks for an e-mail or
a phone number and says the team will answer that way.

To try it on another origin, add `http://127.0.0.1:8788` to a test widget's `allowed_origins`, then run
`node scripts/c16/webchat_embed_server.mjs --api http://127.0.0.1:8000 --widget <public widget id>`.

## CORS

These two routes have their own rule, separate from `CORS_ALLOWED_ORIGINS`, which covers the whole API and
allows credentials. Never add customer sites to that list.

- A caller on another origin adds `?widget_id=<public widget id>` to the URL, because a preflight has no body.
  It only selects the allowlist to check; the tenant still comes from the server.
- The exact origin is returned in `Access-Control-Allow-Origin` only when it is on the allowlist of that active
  widget. Never `*`, never `Access-Control-Allow-Credentials`.
- An unknown or disabled widget, or an origin that is not listed, gets no `Access-Control-*` header. The browser
  hides the answer from the page, so the widget can only say that the chat does not respond.
- A browser may reuse a preflight answer for 10 minutes. Disabling a widget still takes effect at once, because
  the routes check it on every call.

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
  visitors' browsers. Scripted abuse is only bounded by the rate limits. Possible future hardening: a
  challenge such as Cloudflare Turnstile, verified by the server before `/session` issues a token.
- **No replies in the widget.** The visitor is answered by e-mail or phone, not in the panel.
