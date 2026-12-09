import { describe, expect, it } from "vitest"

import { reasonText, topSectors } from "./matching"

describe("reasonText", () => {
  it("explains known gate codes", () => {
    expect(reasonText("research_only")).toBe("Research only, never allocated")
    expect(reasonText("lockup_outlasts_goal")).toBe("Lock-up ends after the goal date")
  })
  it("names the sector in research gates", () => {
    const name = (k: string) => (k === "energy" ? "Energy transition" : k)
    expect(reasonText("research_stale:energy", name)).toBe("Research out of date: Energy transition")
    expect(reasonText("research_blocked:energy", name)).toBe("Research blocked: Energy transition")
    expect(reasonText("below_minimum_investment:f1")).toBe("Share of f1 is below its minimum investment")
  })
  it("falls back to a readable label", () => {
    expect(reasonText("something_new")).toBe("Something new")
  })
})

describe("topSectors", () => {
  it("orders by share then key and keeps n", () => {
    expect(topSectors({ b: 2000, a: 2000, c: 6000, d: 10 }, 3)).toEqual([
      ["c", 6000],
      ["a", 2000],
      ["b", 2000],
    ])
  })
})
