import { describe, expect, it } from "vitest"

import type { PlanOut } from "../client"
import { allowedOutcomes, staleText } from "./plans"

const plan = (status: PlanOut["status"], stale: string[] = []) => ({ status, stale }) as unknown as PlanOut

describe("plan rules in the UI", () => {
  it("offers acceptance only for an approved, current plan", () => {
    expect(allowedOutcomes(plan("draft"))).toEqual([])
    expect(allowedOutcomes(plan("submitted"))).not.toContain("accepted")
    expect(allowedOutcomes(plan("approved"))).toContain("accepted")
    expect(allowedOutcomes(plan("approved", ["older_than_policy_window"]))).not.toContain("accepted")
    expect(allowedOutcomes(plan("rejected"))).toContain("no_action")
  })

  it("explains staleness in words", () => {
    expect(staleText(["changed:goal_version", "older_than_policy_window"])).toBe("goal changed, older than 30 days")
    expect(staleText(["changed:new_thing"])).toBe("changed:new_thing")
  })
})
