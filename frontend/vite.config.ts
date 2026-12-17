import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/postcss'

export default defineConfig({
  plugins: [react()],
  css: { postcss: { plugins: [tailwind()] } },
  build: {
    rollupOptions: { input: ['index.html', 'slot.html', 'render-stage.html'] },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
})
