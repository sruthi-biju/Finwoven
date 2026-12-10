import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  approveRuleSet,
  createRuleSetDraft,
  decideIdentityCase,
  getPipelineHealth,
  getTeamSummary,
  listAssistantGaps,
  listIdentityCases,
  listMerges,
  listRuleSets,
  splitMerge,
  type Decision,
  type RuleSet,
} from "../client"
import { problemMessage } from "./api"

export type CaseStatus = "open" | "approved" | "rejected" | "applied"

export function useTeamSummary(windowDays: number) {
  return useQuery({
    queryKey: ["team", windowDays],
    queryFn: async () => {
      const result = await getTeamSummary({ query: { window_days: windowDays } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the team summary."))
      return result.data
    },
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  })
}

export function useIdentityCases(status: CaseStatus) {
  return useQuery({
    queryKey: ["identity", "cases", status],
    queryFn: async () => {
      const result = await listIdentityCases({ query: { status, limit: 200 } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load identity cases."))
      return result.data
    },
    placeholderData: keepPreviousData,
  })
}

export function useMerges(enabled: boolean) {
  return useQuery({
    queryKey: ["identity", "merges"],
    enabled,
    queryFn: async () => {
      const result = await listMerges()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load merges."))
      return result.data
    },
  })
}

function useInvalidate(key: string) {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: [key] })
}

export function useDecideCase() {
  const invalidate = useInvalidate("identity")
  return useMutation({
    mutationFn: async ({ id, body }: { id: number; body: Decision }) => {
      const result = await decideIdentityCase({ path: { case_id: id }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the decision."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

export function useSplitMerge() {
  const invalidate = useInvalidate("identity")
  return useMutation({
    mutationFn: async (id: number) => {
      const result = await splitMerge({ path: { merge_id: id } })
      if (result.error !== undefined || !result.response?.ok)
        throw new Error(problemMessage(result.error, "Could not request the split."))
      return true
    },
    onSuccess: invalidate,
  })
}

export function useRuleSets() {
  return useQuery({
    queryKey: ["rules"],
    queryFn: async () => {
      const result = await listRuleSets()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load rule sets."))
      return result.data
    },
  })
}

export function useApproveRuleSet() {
  const invalidate = useInvalidate("rules")
  return useMutation({
    mutationFn: async ({ id, note }: { id: number; note: string | null }) => {
      const result = await approveRuleSet({ path: { rule_set_id: id }, body: { note } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not approve the rule set."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

export function useCreateRuleSetDraft() {
  const invalidate = useInvalidate("rules")
  return useMutation({
    mutationFn: async (body: { engine: RuleSet["engine"]; label: string; thresholds: Record<string, unknown> }) => {
      const result = await createRuleSetDraft({ body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not save the draft."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

/** Turn edited form strings back into the JSON types the engine's threshold model expects. */
export function parseThresholdEdits(
  base: Record<string, unknown>,
  edits: Record<string, string | boolean>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [key, was] of Object.entries(base)) {
    const v = edits[key]
    if (v === undefined) out[key] = was
    else if (typeof was === "boolean") out[key] = Boolean(v)
    else if (typeof was === "number") out[key] = Number(v)
    else if (Array.isArray(was))
      out[key] = String(v)
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean)
    else out[key] = String(v).trim()
  }
  return out
}

export function usePipelineHealth(enabled: boolean) {
  return useQuery({
    queryKey: ["pipeline-health"],
    enabled,
    queryFn: async () => {
      const result = await getPipelineHealth()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load pipeline health."))
      return result.data
    },
    refetchInterval: 15_000,
  })
}

export const ENGINE_LABEL: Record<RuleSet["engine"], string> = {
  opportunity: "Opportunities",
  churn: "Churn attention",
  needs: "Needs",
  next_best_action: "Next best action",
}

export interface ThresholdRow {
  key: string
  value: string
  approved: string | null
  changed: boolean
}

function show(value: unknown): string {
  if (value === null || value === undefined) return "—"
  if (typeof value === "string") return value
  if (Array.isArray(value)) return value.map(show).join(", ")
  if (typeof value === "number" || typeof value === "boolean") return String(value)
  return JSON.stringify(value)
}

/** Flatten a rule set's thresholds (one level of nesting) and compare each with the engine's
 * approved version, so a reviewer sees exactly what a draft would change. */
export function thresholdRows(rule: RuleSet, approved: RuleSet | undefined): ThresholdRow[] {
  const flat = (t: Record<string, unknown>) => {
    const out = new Map<string, string>()
    for (const [k, v] of Object.entries(t)) {
      if (v && typeof v === "object" && !Array.isArray(v)) {
        for (const [k2, v2] of Object.entries(v as Record<string, unknown>)) out.set(`${k}.${k2}`, show(v2))
      } else out.set(k, show(v))
    }
    return out
  }
  const mine = flat(rule.thresholds)
  const base = approved && approved.rule_set_id !== rule.rule_set_id ? flat(approved.thresholds) : null
  const keys = [...new Set([...mine.keys(), ...(base?.keys() ?? [])])].sort()
  return keys.map((key) => {
    const value = mine.get(key) ?? "—"
    const was = base ? (base.get(key) ?? "—") : null
    return { key, value, approved: was, changed: was !== null && was !== value }
  })
}

export function useAssistantGaps(windowDays: number) {
  return useQuery({
    queryKey: ["assistant-gaps", windowDays],
    queryFn: async () => {
      const result = await listAssistantGaps({ query: { window_days: windowDays } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the gap log."))
      return result.data
    },
    placeholderData: keepPreviousData,
  })
}
