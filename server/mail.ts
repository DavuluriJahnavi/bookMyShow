import Handlebars from 'handlebars';
import nodemailer from 'nodemailer';
import { pool } from './db.ts';
export const confirmationTemplate = Handlebars.compile(`
<div style="font-family:Arial,sans-serif;color:#191923;max-width:560px;margin:auto">
<p style="color:#f05b48;font-weight:bold;letter-spacing:3px">REEL / YOUR TICKETS</p><h1>Your night is booked.</h1>
<p>Hi {{name}}, your payment is confirmed. Here are your booking details.</p>
<table style="width:100%;border-collapse:collapse"><tr><td>Movie</td><td><b>{{movie}}</b></td></tr><tr><td>When</td><td>{{showTime}}</td></tr><tr><td>Theater</td><td>{{theater}}</td></tr><tr><td>Seats</td><td>{{seats}}</td></tr><tr><td>Payment ID</td><td>{{paymentId}}</td></tr><tr><td>Booking</td><td>{{bookingId}}</td></tr></table>
<p>Show this booking ID at the theater. Enjoy the show!</p></div>`);
export function createTransport() {
  if (!process.env.SMTP_HOST) throw new Error('SMTP_HOST is not configured');
  return nodemailer.createTransport({ host: process.env.SMTP_HOST, port: Number(process.env.SMTP_PORT ?? 587), secure: Number(process.env.SMTP_PORT) === 465, auth: { user: process.env.SMTP_USER, pass: process.env.SMTP_PASS }, tls: { minVersion: 'TLSv1.2' } });
}
export async function sendBookingEmail(bookingId: string) {
  const { rows } = await pool.query(`SELECT b.id,b.email,b.payment_id,b.user_id,m.title, s.starts_at,t.name AS theater,
    COALESCE(string_agg(h.seat_number, ', ' ORDER BY h.seat_number),'') AS seats
    FROM bookings b JOIN shows s ON s.id=b.show_id JOIN movies m ON m.id=s.movie_id JOIN theaters t ON t.id=s.theater_id
    LEFT JOIN seat_holds h ON h.booking_id=b.id WHERE b.id=$1 GROUP BY b.id,m.title,s.starts_at,t.name`, [bookingId]);
  const b = rows[0]; if (!b || !b.email) throw new Error('Booking or recipient not found');
  await createTransport().sendMail({ from: process.env.EMAIL_FROM, to: b.email, subject: `Tickets confirmed · ${b.title}`, html: confirmationTemplate({ name: String(b.user_id).split('@')[0], movie: b.title, showTime: new Date(b.starts_at).toLocaleString('en-IN', { dateStyle: 'full', timeStyle: 'short', timeZone: 'Asia/Kolkata' }), theater: b.theater, seats: b.seats, paymentId: b.payment_id, bookingId: b.id }) });
}
