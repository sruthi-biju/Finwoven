import { describe, expect, it } from "vitest"

import { cell, hidden, scoreText } from "./education"

describe("scoreText", () => {
  it("formats bps of 100 without floats and keeps unknown as a dash", () => {
    expect(scoreText(5714)).toBe("57.14")
    expect(scoreText(10000)).toBe("100.00")
    expect(scoreText(0)).toBe("0.00")
    expect(scoreText(null)).toBe("—")
  })
})

describe("cell", () => {
  it("shows suppressed cells as fewer than the minimum, not zero", () => {
    expect(cell(null, 5)).toBe("<5")
    expect(cell(0, 5)).toBe("0")
    expect(cell(12, 5)).toBe("12")
  })
})

describe("hidden", () => {
  it("names suppressed averages instead of inventing a number", () => {
    expect(hidden(null)).toBe("Hidden")
    expect(hidden("12.50")).toBe("12.50")
  })
})
