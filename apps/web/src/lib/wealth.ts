import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  evaluateWealthReadiness,
  getCurrentQuestionnaire,
  getWealthProfile,
  listWealthReadiness,
  recordInvestorFact,
  recordInvestorGoal,
  recordQuestionnaireResponse,
  recordWealthConsent,
  type ConsentIn,
  type FactIn,
  type GoalIn,
  type QuestionnaireIn,
  type WriteOut,
} from "../client"
import { problemMessage } from "./api"

/** Minor units per currency, from the platform's Intl data (JPY 0, INR 2, ...). */
export function minorDigits(currency: string): number {
  return new Intl.NumberFormat("en-IN", { style: "currency", currency }).resolvedOptions().maximumFractionDigits ?? 2
}

/** "1,234.5" -> 123450 for a two-decimal currency, without floating-point maths. Returns null
 * for anything that is not a plain non-negative amount with at most the currency's decimals. */
export function toMinor(text: string, currency: string): number | null {
  const digits = minorDigits(currency)
  const clean = text.replaceAll(",", "").trim()
  const pattern = digits > 0 ? new RegExp(`^\\d{1,13}(\\.\\d{1,${String(digits)}})?$`) : /^\d{1,15}$/
  if (!pattern.test(clean)) return null
  const [whole = "0", fraction = ""] = clean.split(".")
  return Number(whole) * 10 ** digits + Number(fraction.padEnd(digits, "0") || "0")
}

export function useWealthProfile(customerId: string) {
  return useQuery({
    queryKey: ["wealth", customerId, "profile"],
    queryFn: async () => {
      const result = await getWealthProfile({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the wealth profile."))
      return result.data
    },
  })
}

export function useReadinessHistory(customerId: string) {
  return useQuery({
    queryKey: ["wealth", customerId, "history"],
    queryFn: async () => {
      const result = await listWealthReadiness({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load earlier results."))
      return result.data
    },
  })
}

export function useQuestionnaire(enabled: boolean) {
  return useQuery({
    queryKey: ["wealth", "questionnaire"],
    enabled,
    queryFn: async () => {
      const result = await getCurrentQuestionnaire()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the questionnaire."))
      return result.data
    },
    staleTime: 5 * 60_000,
  })
}

export function useEvaluate(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const result = await evaluateWealthReadiness({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not run the readiness check."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", customerId, "history"] }),
  })
}

type Write =
  | { kind: "consent"; body: ConsentIn }
  | { kind: "fact"; body: FactIn }
  | { kind: "goal"; body: GoalIn }
  | { kind: "questionnaire"; body: QuestionnaireIn }

async function send(customerId: string, w: Write, key: string) {
  const options = { path: { customer_id: customerId }, headers: { "Idempotency-Key": key } }
  switch (w.kind) {
    case "consent":
      return recordWealthConsent({ ...options, body: w.body })
    case "fact":
      return recordInvestorFact({ ...options, body: w.body })
    case "goal":
      return recordInvestorGoal({ ...options, body: w.body })
    case "questionnaire":
      return recordQuestionnaireResponse({ ...options, body: w.body })
  }
}

/** Record a new version (never an overwrite). The key is made once per dialog, so a retried
 * submit returns the first answer instead of writing twice. */
export function useWealthWrite(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ write, key }: { write: Write; key: string }): Promise<WriteOut> => {
      const result = await send(customerId, write, key)
      if (!result.data) throw new Error(problemMessage(result.error, "Could not save."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", customerId, "profile"] }),
  })
}
