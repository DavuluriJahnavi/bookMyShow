CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE TABLE IF NOT EXISTS movies (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), title text NOT NULL, synopsis text NOT NULL DEFAULT '',
  poster_url text NOT NULL DEFAULT '', trailer_url text, rating numeric(2,1) NOT NULL DEFAULT 0,
  release_date date, duration_minutes integer NOT NULL DEFAULT 120,
  genres text[] NOT NULL DEFAULT '{}', languages text[] NOT NULL DEFAULT '{}', featured boolean NOT NULL DEFAULT false
);
-- GIN indexes accelerate array overlap and containment predicates without scanning the catalogue.
CREATE INDEX IF NOT EXISTS movies_genres_gin ON movies USING GIN (genres);
CREATE INDEX IF NOT EXISTS movies_languages_gin ON movies USING GIN (languages);
CREATE INDEX IF NOT EXISTS movies_release_id ON movies (release_date DESC, id);
CREATE INDEX IF NOT EXISTS movies_rating_id ON movies (rating DESC, id);
CREATE INDEX IF NOT EXISTS movies_title_id ON movies (title, id);
CREATE INDEX IF NOT EXISTS movies_title_prefix ON movies (lower(title) text_pattern_ops);
CREATE INDEX IF NOT EXISTS movies_title_trgm ON movies USING GIN (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS movies_synopsis_trgm ON movies USING GIN (synopsis gin_trgm_ops);
CREATE TABLE IF NOT EXISTS theaters (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL, address text NOT NULL);
CREATE TABLE IF NOT EXISTS shows (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), movie_id uuid NOT NULL REFERENCES movies(id), theater_id uuid NOT NULL REFERENCES theaters(id),
  starts_at timestamptz NOT NULL, seat_count integer NOT NULL DEFAULT 80, seat_price_cents integer NOT NULL DEFAULT 1200
);
CREATE INDEX IF NOT EXISTS shows_movie_time ON shows (movie_id, starts_at);
CREATE TABLE IF NOT EXISTS seat_holds (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), show_id uuid NOT NULL REFERENCES shows(id), seat_number text NOT NULL,
  user_id text NOT NULL, expires_at timestamptz NOT NULL, booking_id uuid,
  UNIQUE (show_id, seat_number)
);
CREATE INDEX IF NOT EXISTS seat_holds_expiry ON seat_holds (expires_at) WHERE booking_id IS NULL;
CREATE TABLE IF NOT EXISTS bookings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), show_id uuid NOT NULL REFERENCES shows(id), user_id text NOT NULL, email text NOT NULL,
  status text NOT NULL CHECK (status IN ('pending','confirmed','failed','cancelled','expired')),
  payment_intent_id text UNIQUE, payment_id text, amount_cents integer NOT NULL, seats_count integer NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bookings_created_status ON bookings (created_at, status);
CREATE INDEX IF NOT EXISTS bookings_show_status ON bookings (show_id, status);
ALTER TABLE seat_holds DROP CONSTRAINT IF EXISTS seat_holds_booking_fk;
ALTER TABLE seat_holds ADD CONSTRAINT seat_holds_booking_fk FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE;
CREATE TABLE IF NOT EXISTS webhook_events (id text PRIMARY KEY, received_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS admins (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), email text UNIQUE NOT NULL, password_hash text NOT NULL);
CREATE TABLE IF NOT EXISTS mail_failures (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), booking_id uuid, recipient text NOT NULL, error text NOT NULL, failed_at timestamptz NOT NULL DEFAULT now());
