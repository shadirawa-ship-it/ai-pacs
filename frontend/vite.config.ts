import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, proxy API calls to a locally running stack (docker compose exposes the web on :8080).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:8080",
      "/ohif": "http://localhost:8080",
      "/dicom-web": "http://localhost:8080",
    },
  },
});
