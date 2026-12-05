import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const apiOrigin = process.env.FINANCE_API_ORIGIN ?? 'http://127.0.0.1:8000'

const proxy = { '/api': apiOrigin, '/.well-known/oauth-authorization-server': apiOrigin }

export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        // Long-lived vendor code in its own cacheable chunks; keeps the app chunk under the 500 kB warning.
        codeSplitting: {
          groups: [
            { name: 'react', test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/ },
            { name: 'motion', test: /node_modules[\\/](motion|motion-dom|motion-utils|framer-motion)[\\/]/ },
            { name: 'rive', test: /node_modules[\\/]@rive-app[\\/]/ },
          ],
        },
      },
    },
  },
  server: { proxy },
  preview: { proxy },
})
