import { describe, expect, it } from "vitest"

import { bpsToPercent, groupDecimal, metricValue, unitLabel } from "./research"

describe("bpsToPercent", () => {
  it("formats signed basis points with integer maths", () => {
    expect(bpsToPercent(1234)).toBe("+12.34%")
    expect(bpsToPercent(-5)).toBe("-0.05%")
    expect(bpsToPercent(0)).toBe("0.00%")
    expect(bpsToPercent(9876, false)).toBe("98.76%")
    expect(bpsToPercent(null)).toBe("—")
  })
})

describe("groupDecimal", () => {
  it("groups the whole part without touching the fraction", () => {
    expect(groupDecimal("1234567.891")).toBe("1,234,567.891")
    expect(groupDecimal("-1000")).toBe("-1,000")
    expect(groupDecimal("12")).toBe("12")
    expect(groupDecimal(null)).toBe("—")
  })
})

describe("metricValue", () => {
  it("shows minor-unit money in major units without floating point", () => {
    expect(metricValue("59900000000000", "currency_minor", "INR")).toBe("INR 599,000,000,000")
    expect(metricValue("12345", "currency_minor", "INR")).toBe("INR 123.45")
    expect(metricValue("5", "currency_minor", "INR")).toBe("INR 0.05")
    expect(metricValue("-150", "currency_minor", "JPY")).toBe("JPY -150")
    expect(metricValue("6.8", "percent", null)).toBe("6.8")
    expect(unitLabel("currency_minor", "INR")).toBe("INR")
  })
})
