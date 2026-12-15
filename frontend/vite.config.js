import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api/s3': 'http://127.0.0.1:8001',
      '/api/patterns': 'http://127.0.0.1:8002',
      '/api/desk': 'http://127.0.0.1:8003',
    },
  },
})
