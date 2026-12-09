import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const proxy = {
  '/api/admin': { target: process.env.MERCURY_ADMIN_WEB_PROXY ?? 'http://127.0.0.1:19090' },
}

export default defineConfig({
  plugins: [vue()],
  server: { host: '127.0.0.1', proxy },
  preview: { host: '127.0.0.1', proxy },
})
