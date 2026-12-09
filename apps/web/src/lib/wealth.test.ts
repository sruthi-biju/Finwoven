import { describe, expect, it } from "vitest"

import { minorDigits, toMinor } from "./wealth"

describe("toMinor", () => {
  it("converts amounts exactly, by the currency's minor units", () => {
    expect(minorDigits("INR")).toBe(2)
    expect(toMinor("25000", "INR")).toBe(2_500_000)
    expect(toMinor("25,000.5", "INR")).toBe(2_500_050)
    expect(toMinor("0.07", "INR")).toBe(7)
    expect(toMinor("1200", "JPY")).toBe(1200)
  })

  it("rejects anything that is not a plain non-negative amount", () => {
    for (const bad of ["", "-5", "1.234", "1e5", "abc", "12.5.1"]) expect(toMinor(bad, "INR")).toBeNull()
    expect(toMinor("1.5", "JPY")).toBeNull()
  })
})
