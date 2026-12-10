import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  decideWealthErasure,
  listCustomerWealthErasures,
  listWealthErasureQueue,
  requestWealthErasure,
  type ErasureRequestOut,
} from "../client"
import { problemMessage } from "./api"

export type ErasureStatus = ErasureRequestOut["status"]

export const ERASURE_STATUS: Record<ErasureStatus, string> = {
  requested: "Waiting for compliance",
  rejected: "Rejected",
  executed: "Erased",
}

/** Total rows deleted by an executed erasure (0 before it runs). */
export function erasedRows(item: Pick<ErasureRequestOut, "erased">): number {
  return Object.values(item.erased ?? {}).reduce((n, v) => n + v, 0)
}

export function useCustomerErasures(customerId: string) {
  return useQuery({
    queryKey: ["erasure", "customer", customerId],
    queryFn: async () => {
      const result = await listCustomerWealthErasures({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load erasure requests."))
      return result.data
    },
  })
}

export function useErasureQueue(status: ErasureStatus) {
  return useQuery({
    queryKey: ["erasure", "queue", status],
    queryFn: async () => {
      const result = await listWealthErasureQueue({ query: { status } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the erasure queue."))
      return result.data
    },
  })
}

export function useRequestErasure(customerId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (reason: string) => {
      const result = await requestWealthErasure({ path: { customer_id: customerId }, body: { reason } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the request."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["erasure"] }),
  })
}

export function useDecideErasure() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ requestId, decision, note }: { requestId: number; decision: "approve" | "reject"; note: string | null }) => {
      const result = await decideWealthErasure({ path: { request_id: requestId }, body: { decision, note } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the decision."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries(),
  })
}
