import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

function prometheusTokenPath() {
  const next = path.resolve(__dirname, '..', 'user_data', 'secrets', 'prometheus-api-token')
  const legacy = path.resolve(__dirname, '..', '.secrets', 'prometheus-api-token')
  if (fs.existsSync(next)) return next
  if (fs.existsSync(legacy)) return legacy
  return next
}

function isStrongPrometheusToken(token) {
  const t = String(token || '').trim()
  if (t.length < 32 || t.length > 4096) return false
  if (/\s/.test(t)) return false
  return new Set(t).size >= 8
}

function ensurePrometheusToken() {
  const p = prometheusTokenPath()
  try {
    if (fs.existsSync(p)) {
      const t = fs.readFileSync(p, 'utf8').trim()
      // Reject empty/weak files the same way as auth/local_token.py — remint.
      if (isStrongPrometheusToken(t)) return t
    }
    fs.mkdirSync(path.dirname(p), { recursive: true })
    const t = crypto.randomBytes(32).toString('hex')
    fs.writeFileSync(p, t, { mode: 0o600 })
    return t
  } catch {
    return ''
  }
}

function injectPrometheusToken(proxyReq) {
  const t = ensurePrometheusToken()
  if (t) proxyReq.setHeader('X-Prometheus-Token', t)
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    chunkSizeWarningLimit: 2000,
    reportCompressedSize: false,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ''),
        configure: (proxy) => {
          proxy.on('proxyReq', injectPrometheusToken)
        },
      },
      '/ws': {
        target: 'http://127.0.0.1:8000',
        ws: true,
        configure: (proxy) => {
          proxy.on('proxyReq', injectPrometheusToken)
          proxy.on('proxyReqWs', injectPrometheusToken)
        },
      },
    },
  },
})
