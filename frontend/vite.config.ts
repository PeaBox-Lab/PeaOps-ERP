import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Default to the backend started by `start-local.sh`. Set VITE_API_PROXY when
// using the Docker demo proxy (:8090) or the production proxy (:8080).
const configured = process.env.VITE_API_PROXY ?? 'http://127.0.0.1:8000';
const target = new URL(configured).origin;
const proxy = { '/api': target, '/metrics': target };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
});