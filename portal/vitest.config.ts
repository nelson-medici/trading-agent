import { defineConfig } from "vitest/config";
import path from "node:path";

// Tests determinísticos de la lógica del portal (lib/) y del arnés de medición (research/e23).
export default defineConfig({
  resolve: {
    alias: [
      { find: /^@\//, replacement: path.resolve(__dirname) + "/" },
      // research/e23/frozen/utils.ts importa clsx/tailwind-merge solo para cn(); fuera de portal/ no hay node_modules.
      { find: /^(clsx|tailwind-merge)$/, replacement: path.resolve(__dirname, "../research/e23/stub.js") },
    ],
  },
  test: { include: ["tests/**/*.test.ts"], testTimeout: 60000 },
  server: { fs: { allow: [".."] } },
});
