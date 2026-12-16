import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发期：Vite 起在 5173，接口代理到后端 8765（与 start.bat / start.sh 的默认端口一致）
// 若后端换了端口，改这里的 BACKEND_PORT 即可。
// 构建期：产物直接输出到 sik-backend/web，由后端同端口托管。
const BACKEND_PORT = '8765'
const BACKEND_HTTP = `http://127.0.0.1:${BACKEND_PORT}`
const BACKEND_WS = `ws://127.0.0.1:${BACKEND_PORT}`

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: BACKEND_HTTP, changeOrigin: true },
      '/static': { target: BACKEND_HTTP, changeOrigin: true },
      '/ws': { target: BACKEND_WS, ws: true },
    },
  },
  build: {
    outDir: '../sik-backend/web',
    emptyOutDir: true,
  },
})
