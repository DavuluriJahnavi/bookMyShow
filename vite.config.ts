import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({ plugins: [react()], server: { proxy: { '/api': 'http://localhost:8000', '/webhooks': 'http://localhost:8000', '/runtime-config.js': 'http://localhost:8000', '/ws': { target: 'ws://localhost:8000', ws: true } } } });
