import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// 开发时把 /api 代理到 NAS 上正在运行的 GameVault 后端，用真实数据调界面
const NAS = process.env.GV_BACKEND || "http://127.0.0.1:18868";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "./",
  build: {
    outDir: "../app/server/static",
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (id.includes("node_modules/echarts") || id.includes("node_modules/zrender")) return "echarts";
          if (/node_modules\/(react|react-dom|scheduler|motion|framer-motion|motion-dom|motion-utils)\//.test(id)) return "vendor";
        },
      },
    },
  },
  server: {
    port: 5188,
    proxy: { "/api": { target: NAS, changeOrigin: true } },
  },
});
