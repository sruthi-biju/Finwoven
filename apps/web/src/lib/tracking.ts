import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  closeWealthCase,
  deferWealthCase,
  downloadWealthSnapshot,
  getTrackingHealth,
  getWealthTracking,
  recordMonthlyReview,
  recordPriceTarget,
  refreshWealthTracking,
  withdrawPriceTarget,
  type CaseCloseIn,
  type DeferIn,
  type TargetIn,
  type TargetOut,
  type Tracking,
  type TrackingCaseOut,
} from "../client"
import { problemMessage } from "./api"

export const TARGET_STATE: Record<TargetOut["state"], string> = {
  not_reached: "Not reached",
  reached: "Reached: review with the customer",
  suppressed_stale: "Price is stale: no alert",
  no_quote: "No price yet",
  not_held: "Not held",
}

export const CASE_STATUS: Record<TrackingCaseOut["status"], string> = {
  open: "Open",
  deferred: "Deferred",
  resolved: "Resolved",
  dismissed: "Dismissed",
  no_action: "No action",
  withdrawn: "Withdrawn by new data",
}

export const CASE_OUTCOMES: { value: CaseCloseIn["outcome"]; label: string }[] = [
  { value: "resolved", label: "Resolved with the customer" },
  { value: "no_action", label: "No action needed" },
  { value: "dismissed", label: "Not a real issue" },
]

export const FEEDBACK_REASONS: { value: NonNullable<CaseCloseIn["feedback_reason"]>; label: string }[] = [
  { value: "accurate", label: "Accurate" },
  { value: "already_known", label: "Already known" },
  { value: "wrong_data", label: "Wrong data" },
  { value: "not_relevant", label: "Not relevant" },
  { value: "bad_timing", label: "Bad timing" },
  { value: "other", label: "Other" },
]

/** True when the totals cannot be read as the whole portfolio value. */
export function totalsCaveat(t: Tracking["totals"]): string | null {
  const parts: string[] = []
  if (t.missing_prices > 0) parts.push(`${String(t.missing_prices)} without a price`)
  if (t.stale_prices > 0) parts.push(`${String(t.stale_prices)} with a stale price`)
  if (parts.length === 0) return t.partial ? "Partial: some holdings are not valued." : null
  return `Partial: ${parts.join(", ")}. Those holdings are left out of the value.`
}

/** First day of the month before `today` (YYYY-MM-01), the latest month that can be reviewed. */
export function lastCompletedMonth(today: Date): string {
  const y = today.getUTCFullYear()
  const m = today.getUTCMonth() // 0-based; the previous month is m - 1
  const prev = new Date(Date.UTC(y, m - 1, 1))
  return prev.toISOString().slice(0, 10)
}

export function useTracking(customerId: string) {
  return useQuery({
    queryKey: ["tracking", customerId],
    queryFn: async () => {
      const r = await getWealthTracking({ path: { customer_id: customerId } })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not load wealth tracking."))
      return r.data
    },
  })
}

export function useTrackingHealth(enabled: boolean) {
  return useQuery({
    queryKey: ["tracking", "health"],
    enabled,
    queryFn: async () => {
      const r = await getTrackingHealth()
      if (!r.data) throw new Error(problemMessage(r.error, "Could not load tracking health."))
      return r.data
    },
  })
}

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: ["tracking"] })
}

export function useRefreshTracking(customerId: string) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (key: string) => {
      const r = await refreshWealthTracking({ path: { customer_id: customerId }, headers: { "Idempotency-Key": key }, body: {} })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not refresh."))
      return r.data
    },
    onSuccess: invalidate,
  })
}

export function useRecordTarget(customerId: string) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (a: { key: string; body: TargetIn }) => {
      const r = await recordPriceTarget({ path: { customer_id: customerId }, headers: { "Idempotency-Key": a.key }, body: a.body })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not record the target."))
      return r.data
    },
    onSuccess: invalidate,
  })
}

export function useWithdrawTarget(customerId: string) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (a: { key: string; targetId: number }) => {
      const r = await withdrawPriceTarget({
        path: { customer_id: customerId, target_id: a.targetId },
        headers: { "Idempotency-Key": a.key },
        body: {},
      })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not withdraw the target."))
      return r.data
    },
    onSuccess: invalidate,
  })
}

export function useMonthlyReview(customerId: string) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (a: { key: string; monthStart: string }) => {
      const r = await recordMonthlyReview({
        path: { customer_id: customerId },
        headers: { "Idempotency-Key": a.key },
        body: { month_start: a.monthStart },
      })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not record the monthly review."))
      return r.data
    },
    onSuccess: invalidate,
  })
}

export function useCloseCase() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (a: { caseId: number; body: CaseCloseIn }) => {
      const r = await closeWealthCase({ path: { case_id: a.caseId }, body: a.body })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not close the case."))
      return r.data
    },
    onSuccess: invalidate,
  })
}

export function useDeferCase() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (a: { caseId: number; body: DeferIn }) => {
      const r = await deferWealthCase({ path: { case_id: a.caseId }, body: a.body })
      if (!r.data) throw new Error(problemMessage(r.error, "Could not defer the case."))
      return r.data
    },
    onSuccess: invalidate,
  })
}

/** Downloads the read-only xlsx snapshot through the API client (so the purpose header is sent). */
export async function downloadSnapshot(customerId: string): Promise<void> {
  const r = await downloadWealthSnapshot({ path: { customer_id: customerId }, parseAs: "blob" })
  if (!(r.data instanceof Blob)) throw new Error(problemMessage(r.error, "Could not build the snapshot."))
  const url = URL.createObjectURL(r.data)
  const a = document.createElement("a")
  a.href = url
  a.download = `${customerId}-wealth-snapshot.xlsx`
  a.click()
  URL.revokeObjectURL(url)
}
