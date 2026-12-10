import 'dotenv/config';
import { readFile } from 'node:fs/promises';
import { pool } from './db.ts';
try { await pool.query(await readFile(new URL('./scale.sql', import.meta.url), 'utf8')); console.log('Added 5,000 catalog rows.'); }
finally { await pool.end(); }
