import { describe, expect, it } from "vitest"

import { assistantMode } from "./assistant"

describe("assistantMode", () => {
  it("is deterministic when disabled or unknown", () => {
    expect(assistantMode(undefined).badge).toBe("Deterministic")
    expect(assistantMode({ state: "disabled", model: null }).description).toContain("No AI model is used")
  })
  it("names the model, never anything else", () => {
    const m = assistantMode({ state: "ready", model: "azure/example-model-mini" })
    expect(m.badge).toBe("AI wording: azure/example-model-mini")
    expect(m.description).toContain("rejected")
  })
  it("says when the spend cap stopped the model", () => {
    expect(assistantMode({ state: "stopped_spend_cap", model: "m" }).badge).toContain("spend cap")
  })
})
