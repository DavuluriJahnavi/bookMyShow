# BookMyShow style ticket booking (Django)

A learning project for movie discovery, show selection, live seat holds and ticket booking. Django and PostgreSQL handle the catalog, bookings and payment verification. React provides the browser interface; Django Channels updates seat availability over WebSockets.

## Start locally

Install Docker Desktop and Node.js 20 or later. Copy `.env.example` to `.env` and replace the placeholder secrets. Stripe test keys and SMTP credentials are needed for real payment and email flows; the catalog and browsing pages can be explored without them.

```powershell
docker compose up --build
```

Open `http://localhost:8000`. The web container runs database migrations and creates the first staff admin from `ADMIN_EMAIL` and `ADMIN_PASSWORD`; the worker sends confirmation emails and the beat process expires abandoned seat holds. Seed the sample movies, theaters and shows from another terminal:

The app's PostgreSQL container is published on `localhost:5433` to avoid conflicts with an existing local PostgreSQL service on port `5432`; app containers connect to the database internally on port `5432`.

```powershell
docker compose exec web python manage.py seed_catalog
```

To add a 5,000-title catalog for the filtering exercise:

```powershell
docker compose exec web python manage.py seed_catalog --scale
```

The scaled seed also creates three upcoming showtimes per generated movie so the complete movie-to-seats booking flow can be explored across the catalog.

Set the Stripe webhook endpoint to `/webhooks/stripe` and put its signing secret in `STRIPE_WEBHOOK_SECRET`. For local development without Docker, install Python dependencies from `requirements.txt`, run PostgreSQL and Redis, build the frontend with `npm install` and `npm run build`, then run `python manage.py migrate`, `python manage.py seed_catalog`, and `daphne -b 127.0.0.1 -p 8000 bookmyshow.asgi:application`. Keep `.env` out of version control.

## Features

- Customer email/password registration and sign-in use Django sessions, CSRF protection, rate limits and password validation. Phone OTP requires a separately configured SMS provider.
- Multi-select genre and language filters, search, stable sorting, pagination and context-aware facet counts.
- PostgreSQL trigram search and relational genre/language indexes for catalog filtering.
- Two-minute seat holds guarded by a unique `(show, seat_number)` constraint; WebSocket updates, explicit cancellation and a scheduled expiry worker.
- Booking-request and Stripe PaymentIntent idempotency, signed webhook verification, amount/currency/metadata checks and idempotent late-payment refunds.
- Background confirmation email with an HTML template, retries and failure records.
- Validated YouTube trailer URLs, privacy-enhanced embeds and lazy-loaded iframe playback.
- Staff-only analytics backed by database aggregation and a short Redis cache.

## Query design

See [REPORT.md](REPORT.md) for the design rationale, data model, lifecycle, security notes and trade-offs. In short, genres and languages are normalized many-to-many dimensions with indexes on both sides of their Django-generated join tables. Trigram GIN indexes support case-insensitive substring search; a lowercased prefix B-tree index handles short searches. Sort choices are allowlisted, pages are capped, and counts/facets run in PostgreSQL instead of loading the catalog into application memory.

## Deploy

`render.yaml` describes the Django ASGI web service, PostgreSQL, Redis, Celery worker and scheduled worker. Connect this repository in Render, create a Blueprint from `render.yaml`, and enter the Stripe, SMTP and admin secrets in the service environment. Django serves the compiled UI and static assets from the same origin. The web service runs migrations at startup; the separate worker and scheduler process queued work.

This workspace has not been published yet. The repository and live URL are recorded as pending in [REPORT.md](REPORT.md) until a new GitHub repository and Render deployment are connected. The existing Git remote points to an unrelated JavaScript practice repository and must not be used for this project.
