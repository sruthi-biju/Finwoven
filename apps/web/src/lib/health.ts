import type { DependencyStatus } from "../client"

export type HealthState = "ready" | "degraded" | "down" | "unknown"

export interface ReadinessResult {
  ok: boolean
  checks: DependencyStatus[]
}

/** Derive one display state from the readiness checks. */
export function healthState(result: ReadinessResult | undefined, liveOk: boolean | undefined): HealthState {
  if (liveOk === false) return "down"
  if (!result) return "unknown"
  if (result.ok && result.checks.every((c) => c.ok)) return "ready"
  return "degraded"
}

export const HEALTH_LABEL: Record<HealthState, string> = {
  ready: "Ready",
  degraded: "Degraded: a dependency is unavailable",
  down: "API not reachable",
  unknown: "Checking…",
}
