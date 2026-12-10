import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 页面只与同源 /api、/media 通信，开发时由 Vite 代理到本地部署的语音问答服务（127.0.0.1:8020）。
// 部署静态文件时请用 Nginx 做同样的反向代理，或直接修改 target 为服务地址。
const QA_SERVICE = 'http://127.0.0.1:8020'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: QA_SERVICE, changeOrigin: false },
      '/media': { target: QA_SERVICE, changeOrigin: false },
    },
  },
  preview: {
    port: 4173,
    proxy: {
      '/api': { target: QA_SERVICE, changeOrigin: false },
      '/media': { target: QA_SERVICE, changeOrigin: false },
    },
  },
})