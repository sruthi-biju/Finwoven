import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  compareInstruments,
  listAllocationScenarios,
  listInterests,
  recordInterest,
  runAllocationScenario,
  type InterestIn,
  type ScenarioIn,
  type WriteOut,
} from "../client"
import { problemMessage } from "./api"
import { humanize } from "./format"

const REASON: Record<string, string> = {
  research_only: "Research only, never allocated",
  family_unknown: "Product type not covered by suitability",
  family_not_ready: "Suitability says not ready for this product type",
  family_review_required: "Suitability needs review for this product type",
  currency_mismatch: "Different currency from the goal",
  terms_missing: "No product terms on file",
  terms_stale: "Product terms out of date",
  exposure_missing: "No sector and issuer breakdown on file",
  distribution_not_approved: "Not approved for distribution",
  liquidity_horizon_mismatch: "Cannot be sold quickly enough for this horizon",
  lockup_outlasts_goal: "Lock-up ends after the goal date",
  settlement_outlasts_goal: "Settlement takes longer than the time left",
  amount_above_investable_surplus: "Amount is above the verified investable surplus",
  investable_surplus_unknown: "Investable surplus not verified",
  loss_budget_unknown: "Risk capacity (loss budget) not known",
  deposits_not_ready: "Readiness check not passed",
  goal_date_passed: "Goal date has passed",
  caps_prevent_allocation: "Concentration limits cannot be met with these products",
  too_few_eligible_instruments: "Too few eligible products to diversify",
  too_few_holdings_within_caps: "Too few products fit within the limits",
  horizon_keeps_deposits: "Money needed within 6 months stays in deposits",
  loss_budget_applied: "Risky share reduced to fit the loss budget",
  below_minimum_dropped: "Products whose share fell below their minimum investment were left out",
  allocation_policy_missing: "No approved allocation policy",
}

/** Readable text for a gate or scenario reason; "research_stale:energy" -> sector named. */
export function reasonText(code: string, sectorName: (key: string) => string = humanize): string {
  const known = REASON[code]
  if (known) return known
  const [head = code, arg] = code.split(":", 2)
  if (arg !== undefined) {
    if (head === "research_stale") return `Research out of date: ${sectorName(arg)}`
    if (head === "research_blocked") return `Research blocked: ${sectorName(arg)}`
    if (head === "below_minimum_investment") return `Share of ${arg} is below its minimum investment`
  }
  return humanize(code)
}

/** The top sectors of a look-through breakdown, largest first: [["energy", 6000], ...]. */
export function topSectors(sectors: Record<string, number>, n = 3): [string, number][] {
  return Object.entries(sectors)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, n)
}

export function useInterests(customerId: string) {
  return useQuery({
    queryKey: ["wealth", customerId, "interests"],
    queryFn: async () => {
      const result = await listInterests({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load sector interests."))
      return result.data
    },
  })
}

export function useRecordInterest(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ body, key }: { body: InterestIn; key: string }): Promise<WriteOut> => {
      const result = await recordInterest({
        path: { customer_id: customerId },
        headers: { "Idempotency-Key": key },
        body,
      })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the interest."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", customerId] }),
  })
}

export function useCandidates(customerId: string, goalKey: string | null) {
  return useQuery({
    queryKey: ["wealth", customerId, "candidates", goalKey],
    enabled: goalKey !== null,
    queryFn: async () => {
      const result = await compareInstruments({ path: { customer_id: customerId }, query: { goal_key: goalKey ?? "" } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not compare products."))
      return result.data
    },
  })
}

export function useScenarioHistory(customerId: string) {
  return useQuery({
    queryKey: ["wealth", customerId, "scenarios"],
    queryFn: async () => {
      const result = await listAllocationScenarios({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load earlier scenarios."))
      return result.data
    },
  })
}

export function useRunScenario(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: ScenarioIn) => {
      const result = await runAllocationScenario({ path: { customer_id: customerId }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not run the scenario."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", customerId, "scenarios"] }),
  })
}
