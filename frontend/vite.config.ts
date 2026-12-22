import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Plugin } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ command, mode }) => {
  // A production build without the API's URL would ship a bundle that calls localhost
  // (src/api/client.ts falls back to it for `vite dev`), so the build refuses (M7 Task 4).
  // The same for the staff sign-in's Google client ID (M8 Task 4): without it /staff can't sign in.
  if (command === 'build') {
    const env = loadEnv(mode, process.cwd(), '')
    for (const name of ['VITE_API_URL', 'VITE_GOOGLE_CLIENT_ID']) {
      if (!env[name]) throw new Error(`${name} must be set for a production build`)
    }
  }
  // The first health check starts with the HTML, before the script has loaded, so a sleeping
  // server begins to wake sooner (D31). The app's own first check then uses this same request.
  const api = (loadEnv(mode, process.cwd(), '').VITE_API_URL ?? 'http://localhost:8000').replace(/\/$/, '')
  const wakeEarly: Plugin = {
    name: 'wake-early',
    transformIndexHtml: () => [
      { tag: 'link', attrs: { rel: 'preload', as: 'fetch', href: `${api}/api/health`, crossorigin: 'anonymous' }, injectTo: 'head-prepend' },
    ],
  }
  return { plugins: [react(), wakeEarly] }
})
