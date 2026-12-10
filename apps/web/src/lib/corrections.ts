import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  decideRecordCorrection,
  listCorrectableRecords,
  listCorrectionQueue,
  listCustomerCorrections,
  requestRecordCorrection,
  type CorrectableField,
  type CorrectionIn,
  type CorrectionOut,
} from "../client"
import { problemMessage } from "./api"
import { formatMoney, humanize } from "./format"

export type CorrectionStatus = CorrectionOut["status"]

export const CORRECTION_STATUS: Record<CorrectionStatus, string> = {
  requested: "Waiting for compliance",
  rejected: "Rejected",
  approved: "Approved, applying",
  applied: "Applied",
  failed: "Not applied",
}

export const FIELD_LABEL: Record<CorrectionOut["field"], string> = {
  display_name: "Name",
  segment: "Segment",
  status: "Status",
  amount_minor: "Amount",
  verification_status: "Verification",
}

/** A stored value as people read it: amounts are minor units of the record's currency. */
export function correctionValue(field: string, value: string | null | undefined, currency: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—"
  if (field === "amount_minor" && currency) return formatMoney(Number(value), currency)
  if (field === "display_name") return value
  return humanize(value)
}

/** Minor units to the major-unit text the form shows (no floating point). */
export function minorToMajor(minor: string | null | undefined, digits: number | null | undefined): string {
  if (!minor) return ""
  const d = digits ?? 0
  if (d === 0) return minor
  const padded = minor.padStart(d + 1, "0")
  return `${padded.slice(0, -d)}.${padded.slice(-d)}`
}

/** The value the form starts from for a field. */
export function initialValue(field: CorrectableField): string {
  if (field.field === "amount_minor") return minorToMajor(field.value, field.minor_unit)
  return field.value ?? ""
}

export function useCorrectableRecords(customerId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["corrections", "records", customerId],
    enabled,
    queryFn: async () => {
      const result = await listCorrectableRecords({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the customer's records."))
      return result.data
    },
  })
}

export function useCustomerCorrections(customerId: string) {
  return useQuery({
    queryKey: ["corrections", "customer", customerId],
    queryFn: async () => {
      const result = await listCustomerCorrections({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load correction requests."))
      return result.data
    },
    // Approved requests are applied by the background worker: refresh until they settle.
    refetchInterval: (query) => (query.state.data?.some((c) => c.status === "approved") ? 5_000 : false),
  })
}

export function useCorrectionQueue(status: CorrectionStatus) {
  return useQuery({
    queryKey: ["corrections", "queue", status],
    queryFn: async () => {
      const result = await listCorrectionQueue({ query: { status } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the correction queue."))
      return result.data
    },
    refetchInterval: status === "approved" ? 5_000 : false,
  })
}

export function useRequestCorrection(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: CorrectionIn) => {
      const result = await requestRecordCorrection({ path: { customer_id: customerId }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the request."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["corrections"] }),
  })
}

export function useDecideCorrection() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, decision, note }: { id: number; decision: "approve" | "reject"; note: string | null }) => {
      const result = await decideRecordCorrection({ path: { correction_id: id }, body: { decision, note } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the decision."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries(),
  })
}
