import 'dotenv/config';
import { readFile } from 'node:fs/promises';
import { pool } from './db.ts';
import bcrypt from 'bcryptjs';
try {
  await pool.query(await readFile(new URL('./schema.sql', import.meta.url), 'utf8'));
  const email = process.env.ADMIN_EMAIL, password = process.env.ADMIN_PASSWORD;
  if (email && password && password !== 'change-this-before-first-run') {
    const hash = await bcrypt.hash(password, 12);
    await pool.query('INSERT INTO admins(email,password_hash) VALUES($1,$2) ON CONFLICT(email) DO NOTHING', [email, hash]);
    console.log(`Admin account ready for ${email}; existing credentials were left unchanged.`);
  } else console.log('Schema ready. Set ADMIN_EMAIL and ADMIN_PASSWORD in .env to create the initial admin.');
} finally { await pool.end(); }
