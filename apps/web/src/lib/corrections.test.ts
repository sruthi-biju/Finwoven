import { describe, expect, it } from "vitest"

import { correctionValue, initialValue, minorToMajor } from "./corrections"

describe("corrections helpers", () => {
  it("turns minor units into major-unit text without floating point", () => {
    expect(minorToMajor("12345", 2)).toBe("123.45")
    expect(minorToMajor("5", 2)).toBe("0.05")
    expect(minorToMajor("900", 0)).toBe("900")
    expect(minorToMajor(null, 2)).toBe("")
  })

  it("starts the form from the current value", () => {
    expect(initialValue({ field: "amount_minor", label: "Amount", value: "250000", currency: "INR", minor_unit: 2 })).toBe("2500.00")
    expect(initialValue({ field: "segment", label: "Segment", value: "mass", choices: ["mass", "affluent"] })).toBe("mass")
  })

  it("shows stored values the way people read them", () => {
    expect(correctionValue("amount_minor", "250000", "INR")).toContain("2,500.00")
    expect(correctionValue("segment", "affluent", null)).toBe("Affluent")
    expect(correctionValue("display_name", "Asha Rao (synthetic)", null)).toBe("Asha Rao (synthetic)")
    expect(correctionValue("status", null, null)).toBe("—")
  })
})
