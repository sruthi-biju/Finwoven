import { describe, expect, it } from "vitest"

import { ERASURE_STATUS, erasedRows } from "./erasure"

describe("erasure helpers", () => {
  it("sums the rows deleted per table", () => {
    expect(erasedRows({ erased: { investor_goal: 2, wealth_plan: 1, plan_review: 0 } })).toBe(3)
    expect(erasedRows({ erased: null })).toBe(0)
  })
  it("labels every status", () => {
    expect(Object.keys(ERASURE_STATUS).sort()).toEqual(["executed", "rejected", "requested"])
  })
})
