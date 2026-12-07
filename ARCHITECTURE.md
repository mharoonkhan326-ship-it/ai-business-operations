# Architecture

## System

```
Browser  ->  Next.js dashboard
         ->  FastAPI  /api
                |-- PostgreSQL (tenant data, row-level security)
                |-- Redis (rate limits and Celery)
                |-- Celery worker (webhook processing, subscription expiry)
                '-- OpenAI or mock provider
Caddy on :8080 can serve the dashboard and proxy /api to FastAPI.
```

The API process uses the `aiops_app` database role. That role is not a superuser, so Postgres row-level security is enforced. Migrations and tests use the admin URL.

## Database

Every business-owned table has `tenant_id`. The request body cannot set it. After login, `get_tenant` checks membership and runs `SET app.tenant_id`. Policies allow a row only when `tenant_id` matches that setting.

`channel_routes` maps an external account id to a tenant before the tenant setting exists, so a webhook can find the business and then set the tenant.

Plans live in a catalog table. Subscriptions, usage records, and billing events belong to a tenant. Plan prices are null until a real price is decided.

## Tenant isolation

- Session cookie identifies the user.
- `X-Business-Id` selects one membership when the user has several businesses.
- SQLAlchemy also applies a tenant filter in the session as a second check.
- Cross-tenant ids return not found or forbidden. Tests cover this.

## AI

`app/integrations/provider.py` chooses the provider. `auto` uses OpenAI only when `OPENAI_API_KEY` is set. Otherwise it uses the mock provider and marks the reply as not live.

The model receives business policies and catalog rows. It can request a quote or an order through structured actions. `app/services/orders.py` recalculates prices from the product table and delivery rules. A model cannot set a price or skip stock checks.

`app/services/language.py` detects the customer language and phrases the reply. Product names, prices, stock, and order ids stay in the placeholders. Additional languages are frames in that module, not a separate app. Per-business settings live on `businesses.language_settings`. Original message text is never replaced. `owner_translation` is a separate column.

Human handover is a conversation status. The dashboard can resume the conversation.

## Product discovery

`app/services/discovery.py` turns captions and CSV rows the business supplies into draft products. Each important field keeps an origin (`caption`, `owner`, `unknown`) and a state (`extracted`, `pending`, `confirmed`, `unknown`). A draft becomes a catalog product only after a name, price, and stock are present. Size variants need a stock count per size.

Possible duplicates are suggestions. The service does not merge them. Confirming a match does not replace a price already stored on the product. Offers from old posts stay pending. An offer with a past end date is expired and cannot be activated. The assistant sells only products whose status is `active` and available. Out of stock, discontinued, temporarily unavailable, and unverified products get a status sentence and no invented price.

Instagram, Facebook, WhatsApp catalog, Shopify, WooCommerce, Daraz, Amazon, Temu, Alibaba, and AliExpress are listed as sources that still need official authorization. Sync refuses to fetch until that exists. No scraper is included.

## Integrations

WhatsApp uses the Cloud API message URL on `graph.facebook.com`. Instagram messaging uses `graph.instagram.com` for Instagram Login. Webhooks check `hub.verify_token` and `X-Hub-Signature-256`.

Development mode stores a simulator connection and never calls Meta. Live mode encrypts the access token with `CREDENTIALS_KEY` and checks the account before marking it verified.

Messenger, Telegram, and TikTok are documented as future connectors. They are not implemented.
