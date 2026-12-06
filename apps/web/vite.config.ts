import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

export default defineConfig({
  plugins: [react()],
  server: {
    fs: {
      allow: [".", "../../packages/data", "../../packages/provider-icons"]
        .map((path) => fileURLToPath(new URL(path, import.meta.url))),
    },
  },
});
