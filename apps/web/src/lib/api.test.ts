import { describe, expect, it } from "vitest"

import { needsCsrf, problemMessage } from "./api"

describe("api helpers", () => {
  it("sends CSRF only on unsafe methods", () => {
    for (const m of ["POST", "put", "PATCH", "DELETE"]) expect(needsCsrf(m)).toBe(true)
    for (const m of ["GET", "HEAD", "OPTIONS"]) expect(needsCsrf(m)).toBe(false)
  })

  it("reads problem+json detail", () => {
    expect(problemMessage({ detail: "Invalid username or password." }, "x")).toBe("Invalid username or password.")
    expect(problemMessage(undefined, "fallback")).toBe("fallback")
    expect(problemMessage({ detail: "" }, "fallback")).toBe("fallback")
  })
})
