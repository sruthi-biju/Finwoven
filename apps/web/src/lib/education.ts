import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  getAwareness,
  getEducation,
  recordEducationPreference,
  recordEducationSession,
  recordKnowledgeAttempt,
  recordWealthChoice,
  type AttemptIn,
  type ChoiceIn,
  type PreferenceIn,
  type SessionIn,
  type WriteOut,
} from "../client"
import { problemMessage } from "./api"

export const CHOICE_LABEL: Record<string, string> = {
  no_action: "No action for now",
  keep_saving: "Keep saving as today",
  defer: "Decide later",
  decline: "Not interested in investing",
  discuss_with_adviser: "Discuss with an adviser",
}

export const TOPIC_LABEL: Record<string, string> = {
  inflation: "Inflation",
  compounding: "Compounding",
  diversification: "Diversification",
  volatility: "Volatility",
  liquidity: "Liquidity",
  fees: "Fees",
  loss: "Loss",
}

/** Score in bps of 100 -> "57.14" points, integer maths only; null stays "—". */
export function scoreText(bps: number | null | undefined): string {
  if (bps === null || bps === undefined) return "—"
  return `${String(Math.trunc(bps / 100))}.${String(bps % 100).padStart(2, "0")}`
}

/** A suppressed (null) aggregate cell reads as "fewer than N", never as zero. */
export function cell(value: number | string | null | undefined, minCell: number): string {
  if (value === null || value === undefined) return `<${String(minCell)}`
  return String(value)
}

/** A suppressed average or rate reads as hidden (its group is too small to show). */
export function hidden(value: string | null | undefined): string {
  return value ?? "Hidden"
}

export function useEducation(customerId: string) {
  return useQuery({
    queryKey: ["wealth", customerId, "education"],
    queryFn: async () => {
      const result = await getEducation({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load education."))
      return result.data
    },
  })
}

type Write =
  | { kind: "session"; body: SessionIn }
  | { kind: "attempt"; body: AttemptIn }
  | { kind: "choice"; body: ChoiceIn }
  | { kind: "preference"; body: PreferenceIn }

async function send(customerId: string, w: Write, key: string) {
  const options = { path: { customer_id: customerId }, headers: { "Idempotency-Key": key } }
  switch (w.kind) {
    case "session":
      return recordEducationSession({ ...options, body: w.body })
    case "attempt":
      return recordKnowledgeAttempt({ ...options, body: w.body })
    case "choice":
      return recordWealthChoice({ ...options, body: w.body })
    case "preference":
      return recordEducationPreference({ ...options, body: w.body })
  }
}

export function useEducationWrite(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ write, key }: { write: Write; key: string }): Promise<WriteOut> => {
      const result = await send(customerId, write, key)
      if (!result.data) throw new Error(problemMessage(result.error, "Could not save."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["wealth", customerId, "education"] }),
  })
}

export function useAwareness() {
  return useQuery({
    queryKey: ["wealth", "awareness"],
    queryFn: async () => {
      const result = await getAwareness()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the awareness report."))
      return result.data
    },
  })
}
