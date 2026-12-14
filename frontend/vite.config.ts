import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: '/studio/',
  build: {
    outDir: 'dist',
    // Keep legacy operational Studio files in ../ui isolated from UI B builds.
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    proxy: {
      // Production mounts QCG under /qcg. Keep local Studio development
      // same-origin so browser CORS does not hide a healthy remote gateway.
      '/qcg': {
        target: 'https://bhiv-qcg.onrender.com',
        changeOrigin: true,
      },
      '/quantum': 'http://localhost:8080',
      '/hybrid': 'http://localhost:8080',
      '/evidence': 'http://localhost:8080',
      '/replay': 'http://localhost:8080',
      '/providers': 'http://localhost:8080',
      '/health': 'http://localhost:8080',
    },
  },
});
