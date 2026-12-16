import { defineConfig } from "@neon/config/v1";

export default defineConfig({
  auth: true,
  buckets: {
    pdfs: {
      access: "private",
    },
  },
  preview: {
    realtime: { allowedOrigins: ["*"] },
  },
});
