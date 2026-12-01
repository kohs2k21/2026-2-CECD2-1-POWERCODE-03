import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 앱이 놓이는 경로. 기업 주소(https://aihub.inzent.com/dongguk/)용 빌드는 VITE_BASE_PATH=/dongguk/.
const basePath = (process.env.VITE_BASE_PATH ?? "").trim().replace(/^\/+|\/+$/g, "");

export default defineConfig({
  base: basePath ? `/${basePath}/` : "/",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
