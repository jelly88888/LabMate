import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (req, source) => {
            if (source.headers.origin === "http://127.0.0.1:5173")
              req.setHeader("origin", "http://127.0.0.1:8000");
          });
        },
      },
    },
  },
});
