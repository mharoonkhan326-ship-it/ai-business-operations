# Security

## Controls in this prototype

- Passwords are hashed with Argon2. The API does not return password hashes.
- Sessions are HTTP-only cookies. State-changing requests need the CSRF cookie echoed in `X-CSRF-Token`.
- Cookies are `SameSite=Lax`. Set `COOKIE_SECURE=true` when the site is served over HTTPS.
- The application database role is not a superuser, so row-level security applies.
- Request models forbid extra fields, including `tenant_id`.
- Live channel tokens are encrypted with Fernet (`CREDENTIALS_KEY`) and are not returned in connection payloads.
- Meta webhooks require a matching verify token and a valid `X-Hub-Signature-256`.
- Billing webhooks require `BILLING_WEBHOOK_SECRET`. A browser payment redirect cannot change a subscription.
- Security headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`.
- Statement timeout is set on database connections.

## Secrets

Keep secrets in `.env`, which is gitignored. `.env.example` has placeholders only. Do not put Meta tokens, OpenAI keys, or database passwords in source files or in the dashboard beyond the live-connection form, which posts the token once to the API.

`EXPOSE_DEV_TOKENS` must stay false except when you are debugging password reset locally.

## Webhooks

WhatsApp and Instagram verification uses `hub.mode`, `hub.verify_token`, and `hub.challenge`. POST bodies are accepted only when the signature matches `META_APP_SECRET`. Duplicate external message ids are ignored.

## Known risks

- This has not had an independent security assessment.
- Local Compose publishes Postgres and Redis on localhost. Do not expose those ports on a public host.
- `ALLOW_UNPAID_PLAN_CHANGES=true` skips payment. Turn it off before any shared environment.
- There is no production backup, monitoring, or alerting yet.
- Email verification and password reset do not send mail.
- Rate limiting depends on Redis. If Redis is down, health reports an error and login throttling cannot run.

## Testing

`backend/tests/test_platform.py` checks authentication, CSRF, tenant isolation, order totals, AI refusal to invent prices, webhook signatures, and duplicate events. Run it with `pytest` from `backend` while Postgres and Redis are up.
