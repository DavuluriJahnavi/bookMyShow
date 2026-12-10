# BookMyShow style Django project report

## Submission details

- **Project:** Learn to Build a Real-Time Website Like BookMyShow — Python Django
- **GitHub repository:** Pending new repository creation and account connection.
- **Live website:** Pending Render deployment and secret configuration.
- **Admin password:** Set `ADMIN_PASSWORD` privately for deployment. Do not place the actual credential in this public report or source control; share it only through the private submission channel requested by the instructor.

The current workspace's Git remote points to an unrelated JavaScript practice repository. This project has not been pushed there.

## Overview

The application combines a React and TypeScript movie browser with a Django API, PostgreSQL data store, Django Channels WebSockets, Celery background jobs and Redis. The browser can discover movies, filter by genre and language, inspect showtimes, select seats and complete a Stripe test payment. A staff-only dashboard presents booking analytics.

## Catalog filtering and query performance

Movies reference normalized `Genre` and `Language` tables through many-to-many relations. This provides referential integrity, avoids repeated free-form labels and makes future metadata such as localized genre names straightforward. The trade-off is additional joins compared with denormalized arrays; PostgreSQL indexes the join-table foreign keys. Catalog filtering uses correlated `EXISTS` predicates instead of joining both dimensions into the paginated movie query. This avoids multiplying intermediate rows when a movie has multiple matching genres and languages, and removes the need for a final `DISTINCT`.

The list endpoint applies all selected genres (OR within that facet), all selected languages (OR within that facet), and ANDs the two facets together. Search, sorting, pagination and total counts are processed in the database. A fixed sort allowlist prevents arbitrary ordering expressions, page size is capped at 48, and UUID is a deterministic secondary sort key so rows do not shift randomly across page boundaries.

Case-insensitive substring search uses PostgreSQL `pg_trgm` GIN expression indexes on lowercased titles and synopses. For one- and two-character input, title-prefix matching uses a lowercased B-tree index with `varchar_pattern_ops`, since trigram matching is not useful for such short strings. Composite B-tree indexes on release date, rating, or title followed by the UUID support the allowlisted sort orders and their stable tie-breaker without maintaining redundant single-column indexes. GIN indexes consume storage and add write cost; composite indexes also add write and storage costs, a reasonable trade-off for a read-heavy catalog with stable paginated ordering. At substantially larger scale, query plans should be checked with `EXPLAIN (ANALYZE, BUFFERS)` using representative data before adding more indexes or a separate search service.

Facet counts are computed in SQL, including zero-count options. The genre facet query keeps the language and text-search filters while dropping the selected genre predicate; the language facet query does the inverse. Thus counts respond to the other active filters. This costs two additional aggregate queries per catalog request, but avoids transferring the full filtered catalog to Python and gives useful counts for changing a filter.

The `seed_catalog --scale` command creates a 5,000-title sample catalog to exercise these paths. This is a project-scale demonstration and not a claim of a measured production capacity. Database-side work, bounded page results and indexed predicates prevent a full catalog load in the web process.

## Booking, seats and payments

The database is the source of truth for seat availability. A booking request validates the show and every seat label against the actual row/column capacity, removes expired holds, and creates the pending booking and all seat holds in one transaction. A unique constraint on `(show, seat_number)` arbitrates simultaneous requests for the same seat: only one transaction can commit that seat. Conflicts return HTTP 409. This is stronger and simpler than relying on a client-side check or a cache lock.

Each pending hold expires after two minutes. A Celery beat task periodically marks stale pending bookings expired and removes their holds; the browser does not need to remain open. Django Channels broadcasts current seat availability to connected clients. Confirmed holds remain stored as booked seats.

The browser sends a UUID `Idempotency-Key` for each booking payload. PostgreSQL stores it uniquely with a SHA-256 fingerprint of the normalized show, seats and email. Repeating the same request reuses the same booking and PaymentIntent; reusing the key for a different payload returns HTTP 409. The Stripe PaymentIntent uses a stable key derived from the booking UUID, so a client or server timeout can retry without creating another charge. A transient Stripe error leaves the two-minute hold in place so the same request can be retried safely; otherwise the expiry worker releases the seats.

The webhook verifies the provider signature over the raw request body and records provider event IDs under a unique key. Before confirming, it checks that the PaymentIntent metadata identifies the same booking and that the received amount and currency match the server-side booking. Repeated success events cannot confirm or queue a second email again. Failed card attempts leave a pending hold available for another payment method until its normal expiry. An explicit cancellation endpoint requires the booking UUID and matching email, marks the booking cancelled, and releases seats before asking Stripe to cancel the PaymentIntent; any successful payment arriving after cancellation or expiry is refunded. Refund requests use a PaymentIntent-specific Stripe idempotency key, so retrying the Celery task cannot create multiple refunds. The frontend callback is for user experience only; booking confirmation comes from the signed server webhook. Stripe and email credentials remain server-side.

## Confirmation email

After payment confirmation, Django queues a Celery task instead of waiting for SMTP in the booking response. The task renders a Django HTML template containing the booking reference, movie/show time, seat numbers, payment reference and theater details. Transient mail errors are retried with backoff; exhausted failures are logged and stored in `MailFailure` for analytics. SMTP TLS settings and credentials are configured through environment variables.

## Trailer security and performance

Trailer URLs are validated server-side against an explicit set of HTTPS YouTube hosts and reduced to an 11-character ASCII video ID. The API returns a fixed `youtube-nocookie.com` embed URL rather than reflecting arbitrary input into an iframe. An oEmbed availability check is cached for five minutes so removed videos are rechecked promptly; unavailable videos return a controlled fallback response. The UI only creates the iframe after the user requests playback, reducing initial media work. React escapes text by default, and Django's content security policy limits script and frame sources.

## Admin analytics and access control

Admin login authenticates against Django's user table, where passwords use Django's password hashing. Staff status is required to receive a short-lived signed token, and the analytics endpoint rechecks that the user is active and still staff. Login attempts are rate limited. Analytics use database aggregates for revenue, popular movies, peak booking hours, cancellation rate and theater occupancy; they do not load all bookings into Python. Revenue windows are rolling: daily is the last 24 hours, weekly is the last 7 days, and monthly is the last 30 days. Cancellation rate is explicit cancellations divided by confirmed, cancelled and failed bookings; unpaid expirations are excluded. Theater occupancy uses completed shows in the past 30 days and is calculated per show in a SQL CTE to avoid counting a show's capacity once for every seat row. Peak hours are localized to the configured Asia/Kolkata timezone. Booking status/creation-time indexes support the date-bounded aggregates; the current query shape keeps work in PostgreSQL for catalogs and booking volumes such as 50,000+ records. Redis caches the dashboard result for 60 seconds, trading a small freshness delay for lower repeated aggregation load.

## Run and deploy

For local startup and sample-data commands, see [README.md](README.md). The Docker Compose setup starts PostgreSQL, Redis, the Django ASGI web service, Celery worker and scheduler. `render.yaml` provides a Render Blueprint for the same service roles. A deployment requires creating a new GitHub repository, connecting it to Render, and supplying private admin, Stripe and SMTP environment values. The current environment does not have a GitHub CLI or connected publishing account, so those external links remain pending.

## Key trade-offs

- **Normalized dimensions vs arrays:** normalized genre/language tables add joins but preserve clean metadata and support future extensions; indexes and modest catalog size keep this practical.
- **GIN search vs write cost:** trigram indexes speed substring searches but increase storage and update overhead; short searches use a prefix B-tree.
- **Dynamic facet counts vs fewer queries:** two extra database aggregates give context-sensitive counts without loading movie rows into application memory.
- **Strong seat consistency vs availability:** a unique database constraint serializes only competing requests for the same show/seat. Redis is used for jobs and cache, not seat ownership.
- **Analytics cache vs freshness:** a 60-second Redis TTL reduces repeated expensive aggregation while allowing brief staleness.
