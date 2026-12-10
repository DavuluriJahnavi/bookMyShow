import 'dotenv/config';
import express, { type Request, type Response, type NextFunction } from 'express';
import helmet from 'helmet';
import rateLimit from 'express-rate-limit';
import Stripe from 'stripe';
import bcrypt from 'bcryptjs';
import jwt from 'jsonwebtoken';
import { z } from 'zod';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { Queue } from 'bullmq';
import { pool, redis, emailQueueName } from './db.ts';

const app = express();
const port = Number(process.env.PORT ?? 4000);
const stripe = new Stripe(process.env.STRIPE_SECRET_KEY ?? 'sk_test_not_configured');
const emailQueue = new Queue(emailQueueName, { connection: redis });
const limiter = rateLimit({ windowMs: 60_000, limit: 120, standardHeaders: true, legacyHeaders: false });
app.disable('x-powered-by');
app.use(helmet({ contentSecurityPolicy: { directives: { defaultSrc: ["'self'"], scriptSrc: ["'self'", 'https://js.stripe.com'], styleSrc: ["'self'", "'unsafe-inline'", 'https://fonts.googleapis.com'], fontSrc: ["'self'", 'https://fonts.gstatic.com'], frameSrc: ["'self'", 'https://www.youtube-nocookie.com', 'https://js.stripe.com'], imgSrc: ["'self'", 'https:', 'data:'], connectSrc: ["'self'", 'https://api.stripe.com'] } } }));
app.use(limiter);

// Stripe signatures are calculated over the exact request bytes; this route must precede JSON parsing.
app.post('/webhooks/stripe', express.raw({ type: 'application/json' }), async (req, res) => {
  let event: Stripe.Event;
  try { event = stripe.webhooks.constructEvent(req.body, req.headers['stripe-signature'] ?? '', process.env.STRIPE_WEBHOOK_SECRET ?? ''); }
  catch (e) { console.error(JSON.stringify({ event: 'stripe_signature_invalid', error: String(e) })); return res.status(400).send('Invalid webhook signature'); }
  const client = await pool.connect(); let shouldEmail: string | null = null;
  try {
    await client.query('BEGIN');
    const inserted = await client.query('INSERT INTO webhook_events(id) VALUES($1) ON CONFLICT DO NOTHING RETURNING id', [event.id]);
    if (!inserted.rowCount) {
      await client.query('COMMIT');
      // Recover a mail enqueue if the process stopped after committing the first webhook delivery.
      if (event.type === 'payment_intent.succeeded') {
        const intent = event.data.object as Stripe.PaymentIntent;
        const paid = await pool.query("SELECT id FROM bookings WHERE payment_intent_id=$1 AND status='confirmed'", [intent.id]);
        if (paid.rowCount) await emailQueue.add('send-confirmation', { bookingId: paid.rows[0].id }, { jobId: `booking-${paid.rows[0].id}`, attempts: 5, backoff: { type: 'exponential', delay: 2_000 }, removeOnComplete: 500, removeOnFail: 2000 });
      }
      return res.sendStatus(200);
    }
    if (event.type === 'payment_intent.succeeded' || event.type === 'payment_intent.canceled') {
      const intent = event.data.object as Stripe.PaymentIntent;
      const status = event.type === 'payment_intent.succeeded' ? 'confirmed' : 'cancelled';
      const updated = await client.query(`UPDATE bookings b SET status=$2,payment_id=$3 WHERE b.payment_intent_id=$1 AND b.status='pending' AND ($2 <> 'confirmed' OR (SELECT count(*) FROM seat_holds h WHERE h.booking_id=b.id AND h.expires_at>now())=b.seats_count) RETURNING b.id`, [intent.id, status, intent.latest_charge ? String(intent.latest_charge) : intent.id]);
      if (status !== 'confirmed' && updated.rowCount) await client.query('DELETE FROM seat_holds WHERE booking_id=$1', [updated.rows[0].id]);
      // A paid intent arriving after the hold expired cannot claim seats; refund it after commit.
      if (status === 'confirmed' && !updated.rowCount) await client.query(`UPDATE bookings SET status='expired',payment_id=$2 WHERE payment_intent_id=$1 AND status='pending'`, [intent.id, intent.latest_charge ? String(intent.latest_charge) : intent.id]);
      if (status === 'confirmed' && updated.rowCount) shouldEmail = updated.rows[0].id;
    }
    if (event.type === 'payment_intent.payment_failed') console.info(JSON.stringify({ event: 'stripe_payment_attempt_failed', stripeEvent: event.id }));
    await client.query('COMMIT');
    if (event.type === 'payment_intent.succeeded' && !shouldEmail) {
      const intent = event.data.object as Stripe.PaymentIntent;
      const state = await pool.query('SELECT status FROM bookings WHERE payment_intent_id=$1',[intent.id]);
      if (state.rows[0]?.status === 'expired') {
        try { await stripe.refunds.create({ payment_intent:intent.id }, { idempotencyKey:`refund:${event.id}` }); }
        catch (e) { console.error(JSON.stringify({ event:'late_payment_refund_failed',stripeEvent:event.id,paymentIntent:intent.id,error:String(e) })); }
      }
    }
    if (shouldEmail) await emailQueue.add('send-confirmation', { bookingId: shouldEmail }, { jobId: `booking-${shouldEmail}`, attempts: 5, backoff: { type: 'exponential', delay: 2_000 }, removeOnComplete: 500, removeOnFail: 2000 });
    await redis.del('admin:analytics');
    res.sendStatus(200);
  } catch (e) { await client.query('ROLLBACK').catch(() => {}); console.error(JSON.stringify({ event: 'webhook_processing_failed', stripeEvent: event.id, error: String(e) })); res.sendStatus(500); }
  finally { client.release(); }
});
app.use(express.json({ limit: '40kb' }));
app.use((req, _res, next) => { if (req.path.startsWith('/api')) console.info(JSON.stringify({ method: req.method, path: req.path, at: new Date().toISOString() })); next(); });

app.get('/api/health', async (_req, res) => {
  try { await pool.query('SELECT 1'); await redis.ping(); res.json({ status: 'ok' }); }
  catch { res.status(503).json({ status: 'unavailable' }); }
});

const parseList = (v: unknown) => (typeof v === 'string' ? v.split(',').map(x => x.trim()).filter(Boolean).slice(0, 20) : []);
app.get('/api/movies', async (req, res, next) => {
  try {
    const genres = parseList(req.query.genres), languages = parseList(req.query.languages);
    const q = String(req.query.q ?? '').trim().slice(0, 100);
    const page = Math.min(Math.max(Number(req.query.page) || 1, 1), 100_000);
    const limit = Math.min(Math.max(Number(req.query.limit) || 12, 1), 48);
    const sortMap: Record<string,string> = { newest: 'release_date DESC NULLS LAST, id', rating: 'rating DESC, id', title: 'title ASC, id' };
    const order = sortMap[String(req.query.sort)] ?? sortMap.newest;
    // Reusable parameterized predicate builder: user values never become SQL identifiers or fragments.
    const makeFilter = (skip: 'genre'|'language'|'none') => {
      const values: unknown[] = []; const where: string[] = [];
      if (skip !== 'genre' && genres.length) { values.push(genres); where.push(`genres && $${values.length}::text[]`); }
      if (skip !== 'language' && languages.length) { values.push(languages); where.push(`languages && $${values.length}::text[]`); }
      if (q.length > 0 && q.length < 3) { values.push(`${q.toLowerCase().replace(/[\\%_]/g, '\\$&')}%`); where.push(`lower(title) LIKE $${values.length} ESCAPE '\\'`); }
      else if (q) { values.push(`%${q.replace(/[\\%_]/g, '\\$&')}%`); where.push(`(title ILIKE $${values.length} ESCAPE '\\' OR synopsis ILIKE $${values.length} ESCAPE '\\')`); }
      return { values, sql: where.length ? `WHERE ${where.join(' AND ')}` : '' };
    };
    const list = makeFilter('none');
    const pageValues = [...list.values, limit, (page - 1) * limit];
    const genreFilter = makeFilter('genre'), languageFilter = makeFilter('language');
    const [movies, totals, genreCounts, languageCounts] = await Promise.all([
      pool.query(`SELECT id,title,synopsis,poster_url,trailer_url,rating,release_date,duration_minutes,genres,languages,featured FROM movies ${list.sql} ORDER BY ${order} LIMIT $${list.values.length+1} OFFSET $${list.values.length+2}`, pageValues),
      pool.query(`SELECT count(*)::int AS total FROM movies ${list.sql}`, list.values),
      pool.query(`SELECT x.value AS name,count(*)::int AS count FROM movies m CROSS JOIN LATERAL unnest(m.genres) x(value) ${genreFilter.sql} GROUP BY x.value ORDER BY count DESC,x.value`, genreFilter.values),
      pool.query(`SELECT x.value AS name,count(*)::int AS count FROM movies m CROSS JOIN LATERAL unnest(m.languages) x(value) ${languageFilter.sql} GROUP BY x.value ORDER BY count DESC,x.value`, languageFilter.values)
    ]);
    res.json({ movies: movies.rows, total: totals.rows[0].total, page, limit, pages: Math.ceil(totals.rows[0].total / limit), facets: { genres: genreCounts.rows, languages: languageCounts.rows } });
  } catch (e) { next(e); }
});
app.get('/api/movies/:id', async (req, res, next) => {
  try { const r = await pool.query('SELECT id,title,synopsis,poster_url,trailer_url,rating,release_date,duration_minutes,genres,languages FROM movies WHERE id=$1', [req.params.id]); if (!r.rowCount) return res.sendStatus(404); res.json(r.rows[0]); }
  catch (e) { next(e); }
});
// Validate IDs before passing them into an iframe URL; browser receives a youtube-nocookie origin only.
app.get('/api/trailers/:movieId', async (req, res, next) => {
  try {
    const r = await pool.query('SELECT trailer_url FROM movies WHERE id=$1', [req.params.movieId]);
    if (!r.rowCount || !r.rows[0].trailer_url) return res.status(404).json({ error: 'Trailer unavailable' });
    const raw = new URL(r.rows[0].trailer_url);
    const validHost = ['youtube.com','www.youtube.com','m.youtube.com','youtu.be','www.youtube-nocookie.com'].includes(raw.hostname.toLowerCase());
    const id = raw.hostname.includes('youtu.be') ? raw.pathname.slice(1) : raw.searchParams.get('v') ?? raw.pathname.match(/\/embed\/([\w-]{11})/)?.[1];
    if (!validHost || !id || !/^[\w-]{11}$/.test(id)) return res.status(404).json({ error: 'Trailer unavailable' });
    const cacheKey = `youtube:availability:${id}`;
    const availability = await redis.get(cacheKey);
    if (availability === 'unavailable') return res.status(404).json({ error: 'Trailer unavailable' });
    if (!availability) {
      const check = await fetch(`https://www.youtube.com/oembed?url=${encodeURIComponent(`https://www.youtube.com/watch?v=${id}`)}&format=json`, { signal: AbortSignal.timeout(3_000) });
      if (!check.ok) { await redis.set(cacheKey, 'unavailable', 'EX', 300); return res.status(404).json({ error: 'Trailer unavailable' }); }
      await redis.set(cacheKey, 'available', 'EX', 3_600);
    }
    res.json({ embedUrl: `https://www.youtube-nocookie.com/embed/${id}`, title: 'Movie trailer' });
  } catch (e) { if (e instanceof TypeError) return res.status(404).json({ error: 'Trailer unavailable' }); next(e); }
});
app.get('/api/shows', async (req, res, next) => {
  try { const r = await pool.query(`SELECT s.id,s.starts_at,s.seat_count,s.seat_price_cents,t.name AS theater,t.address FROM shows s JOIN theaters t ON t.id=s.theater_id WHERE s.movie_id=$1 AND s.starts_at>now() ORDER BY s.starts_at LIMIT 30`, [req.query.movieId]); res.json(r.rows); }
  catch (e) { next(e); }
});

const holdSchema = z.object({ showId: z.string().uuid(), seats: z.array(z.string().regex(/^[A-Z]{1,2}\d{1,3}$/)).min(1).max(8), email: z.email() }).refine(v => new Set(v.seats).size === v.seats.length, 'Seat list must be unique');
app.post('/api/bookings', async (req, res, next) => {
  const parsed = holdSchema.safeParse(req.body); if (!parsed.success) return res.status(400).json({ error: 'Invalid show, seats, or email' });
  const { showId, seats, email } = parsed.data; const client = await pool.connect();
  let bookingId = '', amountCents = 0;
  try {
    await client.query('BEGIN');
    await client.query('DELETE FROM seat_holds WHERE booking_id IS NULL AND expires_at<now()');
    const show = await client.query('SELECT seat_count,seat_price_cents FROM shows WHERE id=$1 AND starts_at>now()', [showId]);
    if (!show.rowCount) { await client.query('ROLLBACK'); return res.status(404).json({ error: 'Show unavailable' }); }
    const n = show.rows[0].seat_count;
    if (seats.some(s => { const row = Number(s.match(/\d+/)?.[0]); return row < 1 || row > Math.ceil(n/10); })) { await client.query('ROLLBACK'); return res.status(400).json({ error: 'Seat number out of range' }); }
    amountCents = seats.length * show.rows[0].seat_price_cents;
    const b = await client.query(`INSERT INTO bookings(show_id,user_id,email,status,amount_cents,seats_count) VALUES($1,$2,$2,'pending',$3,$4) RETURNING id`, [showId, email, amountCents, seats.length]); bookingId = b.rows[0].id;
    await client.query(`INSERT INTO seat_holds(show_id,seat_number,user_id,expires_at,booking_id) SELECT $1,x,$2,now()+interval '2 minutes',$4 FROM unnest($3::text[]) x`, [showId,email,seats,bookingId]);
    await client.query('COMMIT');
  } catch (e: any) {
    await client.query('ROLLBACK').catch(() => {});
    if (e.code === '23505' || e.code === '40001') return res.status(409).json({ error: 'One or more seats were just taken. Choose again.' });
    return next(e);
  } finally { client.release(); }
  try {
    const intent = await stripe.paymentIntents.create({ amount: amountCents, currency: 'inr', automatic_payment_methods: { enabled: true }, receipt_email: email, metadata: { bookingId }, description: `Movie tickets · ${bookingId}` }, { idempotencyKey: `booking:${bookingId}` });
    await pool.query('UPDATE bookings SET payment_intent_id=$2 WHERE id=$1', [bookingId, intent.id]);
    res.status(201).json({ bookingId, clientSecret: intent.client_secret, expiresAt: new Date(Date.now()+120_000).toISOString() });
  } catch (e) { await pool.query("UPDATE bookings SET status='failed' WHERE id=$1", [bookingId]); await pool.query('DELETE FROM seat_holds WHERE booking_id=$1',[bookingId]); next(e); }
});
app.get('/api/bookings/:id', async (req, res, next) => {
  try { const r = await pool.query(`SELECT b.id,b.status,b.amount_cents,b.payment_id,b.created_at,s.starts_at,m.title,t.name AS theater,COALESCE(array_agg(h.seat_number) FILTER(WHERE h.seat_number IS NOT NULL),'{}') AS seats FROM bookings b JOIN shows s ON s.id=b.show_id JOIN movies m ON m.id=s.movie_id JOIN theaters t ON t.id=s.theater_id LEFT JOIN seat_holds h ON h.booking_id=b.id WHERE b.id=$1 GROUP BY b.id,s.starts_at,m.title,t.name`, [req.params.id]); if (!r.rowCount) return res.sendStatus(404); res.json(r.rows[0]); }
  catch (e) { next(e); }
});

function requireAdmin(req: Request, res: Response, next: NextFunction) {
  const token = req.headers.authorization?.replace(/^Bearer /, '');
  try { if (!token || !process.env.JWT_SECRET) throw new Error(); const data = jwt.verify(token, process.env.JWT_SECRET) as { role?: string }; if (data.role !== 'admin') throw new Error(); next(); }
  catch { res.status(401).json({ error: 'Admin authentication required' }); }
}
app.post('/api/admin/login', rateLimit({ windowMs: 15*60_000, limit: 8 }), async (req, res, next) => {
  try {
    const input = z.object({ email: z.email(), password: z.string().min(1).max(200) }).safeParse(req.body);
    if (!input.success) return res.status(401).json({ error: 'Invalid credentials' });
    const { rows } = await pool.query('SELECT id,email,password_hash FROM admins WHERE email=$1',[input.data.email]);
    if (!rows[0] || !await bcrypt.compare(input.data.password,rows[0].password_hash)) return res.status(401).json({ error: 'Invalid credentials' });
    const token = jwt.sign({ sub: rows[0].id, role: 'admin' }, process.env.JWT_SECRET ?? 'missing-secret', { expiresIn: '2h', issuer: 'reel' });
    res.json({ token, expiresIn: 7200 });
  } catch (e) { next(e); }
});
app.get('/api/admin/analytics', requireAdmin, async (_req, res, next) => {
  try {
    const cached = await redis.get('admin:analytics'); if (cached) return res.json(JSON.parse(cached));
    const [revenue, revenueTotals, popular, theaters, hours, cancellations, failures] = await Promise.all([
      pool.query(`SELECT date_trunc('day',created_at AT TIME ZONE 'Asia/Kolkata')::date AS day,COALESCE(sum(amount_cents),0)::bigint AS cents FROM bookings WHERE status='confirmed' AND created_at>=now()-interval '30 days' GROUP BY 1 ORDER BY 1`),
      pool.query(`SELECT COALESCE(sum(amount_cents) FILTER(WHERE created_at>=now()-interval '1 day'),0)::bigint AS daily,COALESCE(sum(amount_cents) FILTER(WHERE created_at>=now()-interval '7 days'),0)::bigint AS weekly,COALESCE(sum(amount_cents) FILTER(WHERE created_at>=now()-interval '30 days'),0)::bigint AS monthly FROM bookings WHERE status='confirmed' AND created_at>=now()-interval '30 days'`),
      pool.query(`SELECT m.title,count(b.id)::int AS bookings FROM bookings b JOIN shows s ON s.id=b.show_id JOIN movies m ON m.id=s.movie_id WHERE b.status='confirmed' AND b.created_at>=now()-interval '30 days' GROUP BY m.id,m.title ORDER BY bookings DESC LIMIT 10`),
      pool.query(`WITH occupancy AS (SELECT s.id,s.theater_id,s.seat_count,count(h.id) FILTER(WHERE b.status='confirmed') AS sold FROM shows s LEFT JOIN seat_holds h ON h.show_id=s.id LEFT JOIN bookings b ON b.id=h.booking_id WHERE s.starts_at>=now()-interval '30 days' GROUP BY s.id) SELECT t.name,round(100.0*sum(o.sold)/NULLIF(sum(o.seat_count),0),1) AS occupancy_pct FROM occupancy o JOIN theaters t ON t.id=o.theater_id GROUP BY t.id,t.name ORDER BY occupancy_pct DESC LIMIT 10`),
      pool.query(`SELECT extract(hour FROM created_at AT TIME ZONE 'Asia/Kolkata')::int AS hour,count(*)::int AS bookings FROM bookings WHERE created_at>=now()-interval '30 days' GROUP BY 1 ORDER BY bookings DESC LIMIT 8`),
      pool.query(`SELECT count(*) FILTER(WHERE status='cancelled')::int AS cancelled,count(*) FILTER(WHERE status IN ('confirmed','cancelled','failed'))::int AS resolved FROM bookings WHERE created_at>=now()-interval '30 days'`),
      pool.query(`SELECT count(*)::int AS failures FROM mail_failures WHERE failed_at>=now()-interval '30 days'`)
    ]);
    const result = { revenue: revenue.rows, revenueTotals: revenueTotals.rows[0], popular: popular.rows, theaters: theaters.rows, peakHours: hours.rows, cancellationRate: cancellations.rows[0].resolved ? Number((100*cancellations.rows[0].cancelled/cancellations.rows[0].resolved).toFixed(1)) : 0, failedEmails: failures.rows[0].failures };
    await redis.set('admin:analytics', JSON.stringify(result), 'EX', 60); res.json(result);
  } catch (e) { next(e); }
});

app.use((err: unknown, _req: Request, res: Response, _next: NextFunction) => {
  console.error(JSON.stringify({ event: 'api_error', error: err instanceof Error ? err.message : 'unknown' }));
  res.status(500).json({ error: 'Something went wrong. Please try again.' });
});
const webDist = fileURLToPath(new URL('../dist/', import.meta.url));
if (existsSync(path.join(webDist, 'index.html'))) {
  app.use(express.static(webDist, { index: false, maxAge: process.env.NODE_ENV === 'production' ? '1h' : 0 }));
  app.get(/^(?!\/api(?:\/|$)|\/webhooks(?:\/|$)).*/, (_req, res) => res.sendFile(path.join(webDist, 'index.html')));
}
app.listen(port, () => console.info(`Reel API listening on :${port}`));
