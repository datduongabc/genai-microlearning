/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import { woff2Only } from './woff2Only.ts'

// https://vite.dev/config/
export default defineConfig({
  plugins: [woff2Only(), react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  test: {
    include: ['src/test/{unit,integration}/**/*.test.{ts,tsx}'],
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    // The long page tests take about 1 s alone and passed 5 s when every core started a worker at once.
    testTimeout: 15_000,
    globals: true,
  },
  server: {
    // The source is bind-mounted from Windows, and a change made there never
    // reaches the container as an inotify event. Without polling the dev server
    // keeps serving whatever it transformed first, so edits (and the
    // production-looking page a teacher would test against) go stale silently.
    watch: { usePolling: true, interval: 300 },
    proxy: {
      // BACKEND_URL is set to the docker-compose service name when running
      // in a container (localhost inside the frontend container would not
      // reach the separate backend container); defaults to localhost for
      // running `npm run dev` directly on the host.
      '/api': {
        target: process.env.BACKEND_URL || 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ''),
      },
    },
  },
})
