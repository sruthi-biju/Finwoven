import { describe, expect, it } from "vitest"

import { HEALTH_LABEL, healthState } from "./health"

describe("health states", () => {
  const up = [
    { name: "postgresql", ok: true },
    { name: "neo4j", ok: true },
  ]

  it("is ready only when every dependency is up", () => {
    expect(healthState({ ok: true, checks: up }, true)).toBe("ready")
  })

  it("is degraded when a dependency is down", () => {
    expect(healthState({ ok: false, checks: [{ name: "postgresql", ok: true }, { name: "neo4j", ok: false }] }, true)).toBe("degraded")
  })

  it("is down when the API itself is unreachable", () => {
    expect(healthState({ ok: true, checks: up }, false)).toBe("down")
  })

  it("is unknown before the first answer", () => {
    expect(healthState(undefined, undefined)).toBe("unknown")
  })

  it("has a label for every state", () => {
    expect(Object.keys(HEALTH_LABEL).sort()).toEqual(["degraded", "down", "ready", "unknown"])
  })
})
