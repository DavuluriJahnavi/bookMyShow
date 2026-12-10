import 'dotenv/config';
import { readFile } from 'node:fs/promises';
import { pool } from './db.ts';
try { await pool.query(await readFile(new URL('./seed.sql', import.meta.url), 'utf8')); console.log('Demo catalog and upcoming shows are ready.'); }
finally { await pool.end(); }
