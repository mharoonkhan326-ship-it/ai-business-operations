# Deployment

The desk runs as containers: PostgreSQL, Redis, the API, a worker, a scheduler, the dashboard, and Caddy. Live WhatsApp, Instagram, Messenger, Telegram, mail, and card billing stay off until you put those secrets in `.env`.

## This computer

```powershell
docker compose up -d --build
```

Open `http://localhost:8080`. Register, create a business, then add products.

The containers talk to Postgres and Redis by service name. The API does not use the database superuser.

## A public server

1. Copy `.env.example` to `.env` on the server. Replace every `change-me` value. `SECRET_KEY` must be at least 32 characters. Generate `CREDENTIALS_KEY` before saving a live channel token:

```powershell
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

2. Set the public names in `.env`:

```
SITE_ADDRESS=example.com
PUBLIC_APP_URL=https://example.com
```

`SITE_ADDRESS` is the domain only. Point that domain's A record at the server before starting Caddy, or certificate issuance fails.

3. Start the production stack. This forces `APP_ENV=production`, secure cookies, `TRUST_PROXY`, and refuses unpaid plan changes and dev tokens.

```powershell
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Caddy listens on ports 80 and 443 and obtains the certificate. The browser uses the same origin for `/api`.

Leave `META_APP_SECRET`, `META_VERIFY_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `OPENAI_API_KEY`, `SMTP_HOST`, and `BILLING_WEBHOOK_SECRET` empty until those accounts exist. Empty values keep live chats, live model calls, outbound mail, and subscription charges closed.

## After it is up

- Migrations run once, before the API starts.
- Webhook URLs, when you connect them, are `https://example.com/api/webhooks/whatsapp`, `https://example.com/api/webhooks/instagram/{page id}`, and `https://example.com/api/webhooks/telegram/{bot id}`.
- A dump of the shop database:

```sh
sh scripts/backup.sh
```

Store that file off the server. To restore a dump onto a stopped API:

```sh
docker compose stop backend worker beat
RESTORE_CONFIRM=yes sh scripts/restore.sh ./backups/the-dump-file.dump
docker compose start backend worker beat
```

Redis can be rebuilt. It does not hold the shop records.

## Render demo

`render.yaml` is a free blueprint: the dashboard, the API, Postgres, and Redis. Approving it in the Render dashboard does not turn on a card charge for those four. The worker and the scheduler are written in that file as comments. Uncommenting them asks Render for a paid plan. Do not confirm a paid plan unless you mean to pay.

The demo uses the mock assistant. Leave OpenAI, Meta, mail, and billing empty. Render generates `SECRET_KEY`. Database passwords stay in Render, not in git.

The dashboard is `https://mharoon-aiops-web.onrender.com`. The API is `https://mharoon-aiops-web.onrender.com/api` because the dashboard proxies `/api` to the API service. A free web service sleeps after 15 minutes without a visit. The first click after that takes about a minute. The free database expires 30 days after it is created.

CI is `.github/workflows/ci.yml`. CD is `.github/workflows/deploy.yml` plus `autoDeployTrigger: checksPass` in `render.yaml`. Render waits until the test check is green, then updates the demo. If you also set the GitHub secret `RENDER_DEPLOY_HOOK`, turn `autoDeployTrigger` to `off` first so a push does not deploy twice.

## What you still do yourself

- The server, the domain, and DNS.
- A Meta app for WhatsApp, Instagram, and Messenger, or a Telegram bot token.
- A mailbox, if reset links should be emailed.
- An OpenAI key, if replies should use a live model instead of the labeled mock.
- Subscription card billing. Plan prices are unset and no payment provider is connected.
