import pg from 'pg';
import Redis from 'ioredis';
import 'dotenv/config';
const { Pool } = pg;
export const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 20, idleTimeoutMillis: 30_000, statement_timeout: 8_000 });
export const redis = new Redis(process.env.REDIS_URL ?? 'redis://localhost:6379', { maxRetriesPerRequest: null, enableReadyCheck: true });
export const emailQueueName = 'booking-confirmations';
