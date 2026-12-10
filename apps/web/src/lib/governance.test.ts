import { describe, expect, it } from "vitest"

import type { RuleSet } from "../client"
import { parseThresholdEdits, thresholdRows } from "./governance"

function rule(id: number, status: RuleSet["status"], thresholds: Record<string, unknown>): RuleSet {
  return {
    rule_set_id: id,
    engine: "churn",
    version: id,
    label: "test",
    status,
    thresholds,
    approval_basis: null,
    created_at: "2026-12-01T00:00:00Z",
    approved_at: null,
    approval_note: null,
    retired_at: null,
  }
}

describe("thresholdRows", () => {
  it("lists an approved version without a comparison", () => {
    const approved = rule(1, "approved", { window_days: 90, families: ["loan", "card"] })
    const rows = thresholdRows(approved, approved)
    expect(rows).toEqual([
      { key: "families", value: "loan, card", approved: null, changed: false },
      { key: "window_days", value: "90", approved: null, changed: false },
    ])
  })

  it("marks what a draft changes, adds and removes against the approved version", () => {
    const approved = rule(1, "approved", { window_days: 90, old: 1, nested: { a: 1 } })
    const draft = rule(2, "draft", { window_days: 60, added: true, nested: { a: 1 } })
    const rows = Object.fromEntries(thresholdRows(draft, approved).map((r) => [r.key, r]))
    expect(rows.window_days).toMatchObject({ value: "60", approved: "90", changed: true })
    expect(rows.added).toMatchObject({ value: "true", approved: "—", changed: true })
    expect(rows.old).toMatchObject({ value: "—", approved: "1", changed: true })
    expect(rows["nested.a"]).toMatchObject({ value: "1", approved: "1", changed: false })
  })
})

describe("parseThresholdEdits", () => {
  it("keeps each threshold's JSON type", () => {
    const base = { days: 30, ratio: "0.5", on: true, list: ["loan", "card"], untouched: 7 }
    expect(parseThresholdEdits(base, { days: "45", ratio: " 0.25 ", on: false, list: "loan, card ,wealth" })).toEqual({
      days: 45,
      ratio: "0.25",
      on: false,
      list: ["loan", "card", "wealth"],
      untouched: 7,
    })
  })
})
