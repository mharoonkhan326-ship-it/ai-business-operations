# Project status

Updated after the dashboard pages were added. Claims below match code that exists in this repository. Test results are recorded only after a run in this session.

## Completed in code

- Stage 1: Compose file, FastAPI, PostgreSQL, Redis, health endpoints, environment example.
- Stage 2: Registration, login, logout, CSRF cookie, business membership, tenant context, row-level security policies.
- Stage 3: Products, customers, conversations, orders with server-side totals, idempotency key, notifications.
- Stage 4: Provider abstraction with a labeled mock and an OpenAI path. Orders are written by the backend, not by free-form model text.
- Stage 5 and 6: WhatsApp and Instagram webhook verify/signature paths, development simulator, live credential storage and connection check. Live delivery needs your Meta app.
- Stage 7: Dashboard pages for overview, orders, customers, products, integrations, AI settings, notifications, billing, and business settings. Data is loaded from the API.
- Stage 8: Plan catalog (starter, growth, pro), usage counters, billing history. Prices are unset. No card payment is collected. Payment redirects are rejected.

## Customer inbox

WhatsApp, Instagram, Messenger, and Telegram are the connectable inboxes. Daraz, AliExpress, Shopify, and TikTok Shop can sync sales. Alibaba.com stays closed. Marketplace chats, if a message is ever stored on those channels, cannot approve refunds, custom prices, trade terms, or create a local order.

## Deployment notes

`docker compose up -d --build` serves the desk at `http://localhost:8080`. `docker-compose.prod.yml` is the public path: production settings, ports 80 and 443, and Caddy certificates for `SITE_ADDRESS`. `DEPLOYMENT.md` has the commands. A domain, DNS, and the Meta, mail, and OpenAI accounts are still manual. The app does not charge cards.

## Product discovery

The dashboard has a Product discovery page. It accepts captions and CSV files, builds drafts, tracks missing fields, suggests duplicates without merging them, and keeps old or expired promotions from becoming active prices. Approving a complete draft creates a real product. The assistant uses catalog status: it does not claim a price for out-of-stock, discontinued, temporarily unavailable, or unverified products.

Instagram, Facebook, WhatsApp catalog, Shopify, WooCommerce, Daraz, Amazon, Temu, Alibaba, and AliExpress are not connected. The sync action explains that and fetches nothing. PDF, image, and voice extraction are not implemented. There is no live marketplace adapter.

On 20 Nov 2026, `pytest` in `backend` passed 24 tests, including the discovery cases above plus the earlier auth, order, language, and webhook tests.

## Multilingual replies

Customer messages are detected and answered in that language. English catalog facts, including prices, stay unchanged inside the sentence. The owner view keeps the original message and adds an English reading. Voice messages are accepted only as a guarded path: with voice understanding off, the assistant asks the customer to type. It does not invent a transcript. Live speech-to-text still needs `OPENAI_API_KEY` and Meta media permission. WhatsApp and Instagram are not live until your Meta app is connected.

## Current stage

Stage 9, testing, is partly done. On 30 Nov 2026, `pytest` in `backend` passed 45 tests against the live Postgres and Redis from Docker. That includes the earlier auth, order, language, webhook, and discovery cases, plus backup and restore: a custom-format dump of a throwaway database restores the original row, and `scripts/restore.sh` exits unless `RESTORE_CONFIRM=yes`. The shop database is not overwritten by those tests.

Frontend dependencies were already installed (`npm install` reported up to date). `npm run build` completed for Next.js 15.5.29 and includes the dashboard routes.

A browser pass on `http://localhost:3000` registered an account, created a business, saved a product, saved a customer, added a Karachi delivery charge, and created an order. The first order attempt correctly refused Karachi until that charge existed. A full container deployment has not been verified as production.

## Remaining

- Meta app credentials and webhook subscription, which only you can complete.
- A real payment provider, after you choose one and it is eligible.
- Cloud deployment, monitoring, and alerting (stage 10). Backup and restore scripts exist and are tested locally; off-server storage of the dump is still manual.
- Commercial launch work (stage 11) and extra channels (stage 12). Messenger, Telegram, and TikTok are listed as unavailable.
- Marketplace sync, PDF, image, and voice extraction still need your API access or an OpenAI key.

## Known limits

- Mock AI is not a live model. Responses say so through `live_provider: false`.
- Development channel connections do not call Meta.
- `ALLOW_UNPAID_PLAN_CHANGES` must stay off outside local testing.
- The Business page stores each delivery area with its own charge.
- Verification and password reset are emailed when `SMTP_HOST` is set. The API does not return those tokens. `EXPOSE_DEV_TOKENS` stays off.

## Blockers that need you

- Meta developer app, WhatsApp phone number ID, Instagram professional account, app secret, and verify token.
- A payment provider account, if you want real subscriptions later.
- A domain and hosting account before any public deployment.
