import { describe, expect, it } from "vitest"

import { formatMoney, humanize } from "./format"

describe("formatMoney", () => {
  it("formats minor units exactly, without floating point", () => {
    expect(formatMoney(123456789, "INR")).toBe("₹12,34,567.89")
    expect(formatMoney(5, "USD")).toBe("$0.05")
    expect(formatMoney(-150, "USD")).toBe("-$1.50")
    expect(formatMoney(9007199254740991, "INR")).toMatch(/\.91$/)
  })
  it("says unknown instead of zero", () => {
    expect(formatMoney(null, "INR")).toBe("unknown")
  })
})

describe("humanize", () => {
  it("turns codes into words", () => {
    expect(humanize("term_deposit")).toBe("Term deposit")
    expect(humanize(null)).toBe("—")
  })
})
