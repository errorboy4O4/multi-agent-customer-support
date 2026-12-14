import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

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
  return { plugins: [react()] }
})
