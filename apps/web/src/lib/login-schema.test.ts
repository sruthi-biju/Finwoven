import { describe, expect, it } from "vitest"

import { loginSchema } from "./login-schema"

describe("login form validation (zod)", () => {
  it("accepts a normal login", () => {
    expect(loginSchema.safeParse({ username: "rm.demo", password: "x" }).success).toBe(true)
  })

  it("trims the username", () => {
    const parsed = loginSchema.parse({ username: "  rm.demo  ", password: "x" })
    expect(parsed.username).toBe("rm.demo")
  })

  it.each([
    [{ username: "ab", password: "x" }, "username"],
    [{ username: "rm.demo", password: "" }, "password"],
    [{ username: "a".repeat(65), password: "x" }, "username"],
    [{ username: "rm.demo", password: "p".repeat(257) }, "password"],
  ])("rejects %j on %s", (value, field) => {
    const result = loginSchema.safeParse(value)
    expect(result.success).toBe(false)
    expect(result.error?.issues[0]?.path).toEqual([field])
  })
})
