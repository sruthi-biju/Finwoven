import { describe, expect, it } from "vitest"

import type { Tracking } from "../client"
import { lastCompletedMonth, totalsCaveat } from "./tracking"

const totals = (missing: number, stale: number, partial: boolean): Tracking["totals"] => ({
  cost_minor: 0,
  value_minor: 0,
  current_share_bps: 0,
  missing_prices: missing,
  stale_prices: stale,
  partial,
})

describe("wealth tracking helpers", () => {
  it("says when the total leaves holdings out", () => {
    expect(totalsCaveat(totals(0, 0, false))).toBeNull()
    expect(totalsCaveat(totals(1, 2, true))).toBe("Partial: 1 without a price, 2 with a stale price. Those holdings are left out of the value.")
  })

  it("offers only completed months for review", () => {
    expect(lastCompletedMonth(new Date(Date.UTC(2026, 11, 10)))).toBe("2026-11-01")
    expect(lastCompletedMonth(new Date(Date.UTC(2027, 0, 3)))).toBe("2026-12-01")
  })
})
