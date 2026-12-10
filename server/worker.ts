import 'dotenv/config';
import { Worker, Queue } from 'bullmq';
import { redis, pool, emailQueueName } from './db.ts';
import { sendBookingEmail } from './mail.ts';
const worker = new Worker(emailQueueName, async (job) => sendBookingEmail(job.data.bookingId), { connection: redis, concurrency: 5 });
worker.on('failed', async (job, error) => {
  console.error(JSON.stringify({ event: 'email_delivery_failed', jobId: job?.id, bookingId: job?.data?.bookingId, attemptsMade: job?.attemptsMade, error: error.message }));
  if (job && job.attemptsMade >= (job.opts.attempts ?? 4)) {
    await pool.query('INSERT INTO mail_failures(booking_id,recipient,error) SELECT id,email,$2 FROM bookings WHERE id=$1', [job.data.bookingId, error.message.slice(0, 1000)]).catch(console.error);
  }
});
const queue = new Queue(emailQueueName, { connection: redis });
// Server-side expiry means holds are released even if the customer closes their app.
const reaper = setInterval(async () => {
  try {
    await pool.query(`WITH expired AS (SELECT DISTINCT booking_id FROM seat_holds WHERE booking_id IS NOT NULL AND expires_at<now()) UPDATE bookings b SET status='expired' FROM expired e WHERE b.id=e.booking_id AND b.status='pending'`);
    await pool.query('DELETE FROM seat_holds WHERE expires_at < now() AND (booking_id IS NULL OR booking_id IN (SELECT id FROM bookings WHERE status <> \'confirmed\'))');
  }
  catch (error) { console.error(JSON.stringify({ event: 'seat_hold_reaper_failed', error: String(error) })); }
}, 15_000);
console.info('Booking email worker and seat-hold reaper started');
for (const signal of ['SIGINT', 'SIGTERM'] as const) process.on(signal, async () => { clearInterval(reaper); await worker.close(); await queue.close(); await redis.quit(); await pool.end(); process.exit(0); });
