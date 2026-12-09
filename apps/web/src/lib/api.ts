import { client } from "../client/client.gen"

// Same-origin API (demo mode) or Vite proxy (dev). Cookies are HttpOnly; the CSRF token from
// login/me is kept in memory only and sent on unsafe methods (ADR-013).
let csrfToken: string | null = null

export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

export function getCsrfToken(): string | null {
  return csrfToken
}

// Compliance users state why they open customer data (X-Finwoven-Purpose, audited server-side).
// Held in memory for the session only.
let purpose: string | null = null

export function setPurpose(value: string | null): void {
  purpose = value
}

export function getPurpose(): string | null {
  return purpose
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"])

export function needsCsrf(method: string): boolean {
  return UNSAFE.has(method.toUpperCase())
}

client.setConfig({ baseUrl: "", credentials: "same-origin" })
client.interceptors.request.use((request) => {
  if (needsCsrf(request.method) && csrfToken) {
    request.headers.set("X-CSRF-Token", csrfToken)
  }
  if (purpose) request.headers.set("X-Finwoven-Purpose", purpose)
  return request
})

export interface Problem {
  title?: string
  detail?: string
  status?: number
}

export function problemMessage(error: unknown, fallback: string): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as Problem).detail
    if (typeof detail === "string" && detail) return detail
  }
  return fallback
}
