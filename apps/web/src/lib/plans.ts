import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  createWealthPlan,
  listPlanReviewQueue,
  listWealthPlans,
  recordPlanOutcome,
  reviewWealthPlan,
  submitWealthPlan,
  withdrawWealthPlan,
  type OutcomeIn,
  type PlanOut,
  type PlanReviewIn,
} from "../client"
import { problemMessage } from "./api"

/** The stored plan body (app/wealth/plans.py `content`). Meeting material, not advice. */
export interface PlanLine {
  instrument_key: string
  name: string
  family: string
  weight_bps: number
  amount_minor: number
}

export interface PlanContent {
  objective: string
  goal: { goal_key: string; label: string; target_date: string; target_amount_minor: number; currency: string }
  scenario: {
    scenario_id: number
    amount_minor: number
    currency: string
    horizon: string
    lines: PlanLine[]
    stress_loss_minor: number | null
    loss_budget_minor: number | null
    no_new_investment: { label: string; value_minor: number; funding_gap_minor: number }
    label: string
  }
  evidence: { scenario_id: number; readiness_result_id: number | null; allocation_policy_id: number | null; suitability_policy_id: number | null }
  questions: string[]
  disclosures: string[]
  blocked: { instrument_key: string; name: string; reasons: string[] }[]
  label: string
}

export function planContent(plan: PlanOut): PlanContent {
  return plan.content as unknown as PlanContent
}

export const PLAN_STATUS_LABEL: Record<string, string> = {
  draft: "Draft",
  submitted: "Waiting for adviser",
  approved: "Approved by adviser",
  rejected: "Rejected by adviser",
  withdrawn: "Withdrawn",
}

export const OUTCOME_LABEL: Record<string, string> = {
  accepted: "Customer accepted",
  declined: "Customer declined",
  no_action: "No action for now",
  cancelled: "Cancelled",
  complaint: "Complaint raised",
}

export const CHECK_LABEL: Record<string, string> = {
  suitability: "Suitability: the split fits the customer's readiness, horizon and loss budget",
  conflicts: "Conflicts: no product is favoured for the bank's or the RM's benefit",
  terms: "Terms: fees, exit rules and liquidity were checked against current terms",
  consent: "Consent: the customer agreed to the fact-find and to this discussion",
}

const STALE_LABEL: Record<string, string> = {
  older_than_policy_window: "older than 30 days",
  "changed:families": "readiness changed",
  "changed:readiness": "fact-find or answers changed",
  "changed:goal_version": "goal changed",
  "changed:allocation_policy_id": "allocation policy changed",
  "changed:terms_versions": "product terms changed",
  "changed:exposure_versions": "product exposures changed",
  "changed:sector_flags": "sector research changed",
}

export function staleText(reasons: string[]): string {
  return reasons.map((r) => STALE_LABEL[r] ?? r).join(", ")
}

/** Which outcomes the RM may record now (mirrors app/wealth/plans.can_record_outcome). */
export function allowedOutcomes(plan: PlanOut): string[] {
  if (plan.status === "draft") return []
  const all = ["declined", "no_action", "cancelled", "complaint"]
  return plan.status === "approved" && plan.stale.length === 0 ? ["accepted", ...all] : all
}

export function usePlans(customerId: string) {
  return useQuery({
    queryKey: ["wealth", customerId, "plans"],
    queryFn: async () => {
      const result = await listWealthPlans({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load plans."))
      return result.data
    },
  })
}

type PlanAction =
  | { kind: "create"; scenarioId: number; followUp: boolean; key: string }
  | { kind: "submit"; planId: number }
  | { kind: "withdraw"; planId: number }
  | { kind: "outcome"; planId: number; body: OutcomeIn; key: string }

async function act(customerId: string, a: PlanAction): Promise<unknown> {
  const path = { customer_id: customerId }
  switch (a.kind) {
    case "create": {
      const r = await createWealthPlan({ path, headers: { "Idempotency-Key": a.key }, body: { scenario_id: a.scenarioId, follow_up_permitted: a.followUp } })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not build the plan."))
      return r.data
    }
    case "submit": {
      const r = await submitWealthPlan({ path: { ...path, plan_id: a.planId } })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not submit the plan."))
      return r.data
    }
    case "withdraw": {
      const r = await withdrawWealthPlan({ path: { ...path, plan_id: a.planId } })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not withdraw the plan."))
      return r.data
    }
    case "outcome": {
      const r = await recordPlanOutcome({ path: { ...path, plan_id: a.planId }, headers: { "Idempotency-Key": a.key }, body: a.body })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not record the outcome."))
      return r.data
    }
  }
}

export function usePlanAction(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (a: PlanAction) => act(customerId, a),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", customerId, "plans"] }),
  })
}

export function useReviewQueue() {
  return useQuery({
    queryKey: ["wealth", "plan-review"],
    queryFn: async () => {
      const result = await listPlanReviewQueue()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the review queue."))
      return result.data
    },
  })
}

export function useReviewPlan() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ planId, body }: { planId: number; body: PlanReviewIn }) => {
      const r = await reviewWealthPlan({ path: { plan_id: planId }, body })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not save the review."))
      return r.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", "plan-review"] }),
  })
}
