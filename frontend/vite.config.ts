import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ command, mode }) => {
  // A production build without the API's URL would ship a bundle that calls localhost
  // (src/api/client.ts falls back to it for `vite dev`), so the build refuses (M7 Task 4).
  if (command === 'build' && !loadEnv(mode, process.cwd(), '').VITE_API_URL) {
    throw new Error('VITE_API_URL must be set for a production build')
  }
  return { plugins: [react()] }
})
