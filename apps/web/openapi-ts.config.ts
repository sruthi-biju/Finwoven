import { defineConfig } from "@hey-api/openapi-ts"

// Generated client: never hand-edit src/client (ADR-016). Regenerate with `dev.py gen-client`.
export default defineConfig({
  input: "../../docs/api/openapi.json",
  output: "src/client",
  plugins: ["@hey-api/client-fetch", "@hey-api/typescript", "@hey-api/sdk"],
})
