import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useEffect } from "react"

import {
  actionFeedback,
  closeAction,
  listActions,
  proposeAction,
  reviewAction,
  type ActionIn,
  type CloseIn,
  type FeedbackIn,
  type ListActionsData,
  type ActionReviewIn,
} from "../client"
import { getPurpose, problemMessage } from "./api"

export type ActionQuery = NonNullable<ListActionsData["query"]>

/** Polling is the fallback (handbook §10); the stream below only makes updates arrive sooner. */
const POLL_MS = 30_000

export function useActions(query: ActionQuery, enabled = true) {
  return useQuery({
    queryKey: ["actions", query],
    enabled,
    queryFn: async () => {
      const result = await listActions({ query })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the action queue."))
      return result.data
    },
    placeholderData: keepPreviousData,
    refetchInterval: POLL_MS,
  })
}

/** One EventSource per page for the queue's live updates. The server checks scope on every poll
 * and closes the stream within a minute, so the browser reconnects with its session checked. */
export function useActionStream(enabled: boolean) {
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") return
    const purpose = getPurpose()
    const url = purpose ? `/api/v1/actions/stream?purpose=${encodeURIComponent(purpose)}` : "/api/v1/actions/stream"
    const source = new EventSource(url, { withCredentials: true })
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: ["actions"] })
    }
    source.addEventListener("action", refresh)
    return () => {
      source.removeEventListener("action", refresh)
      source.close()
    }
  }, [enabled, queryClient])
}

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: ["actions"] })
}

export function usePropose() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async ({ body, key }: { body: ActionIn; key: string }) => {
      const result = await proposeAction({ body, headers: { "Idempotency-Key": key } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not add the follow-up."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

export function useReview() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async ({ id, body }: { id: number; body: ActionReviewIn }) => {
      const result = await reviewAction({ path: { action_id: id }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not save the review."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

export function useClose() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async ({ id, body }: { id: number; body: CloseIn }) => {
      const result = await closeAction({ path: { action_id: id }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the outcome."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

export function useFeedback() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async ({ id, body }: { id: number; body: FeedbackIn }) => {
      const result = await actionFeedback({ path: { action_id: id }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not save feedback."))
      return result.data
    },
    onSuccess: invalidate,
  })
}

export const OUTCOMES: { value: CloseIn["outcome"]; label: string }[] = [
  { value: "completed", label: "Done: spoke with the customer" },
  { value: "customer_declined", label: "Customer declined" },
  { value: "no_action_chosen", label: "Decided no action is needed" },
  { value: "not_reachable", label: "Could not reach the customer" },
  { value: "no_longer_relevant", label: "Withdraw: no longer relevant" },
]

export const STATUS_LABEL: Record<string, string> = {
  pending_approval: "Awaiting approval",
  open: "Open",
  rejected: "Rejected",
  done: "Done",
  cancelled: "Withdrawn",
}

export const STATUS_STYLE: Record<string, string> = {
  pending_approval: "border-warning/40 text-warning",
  open: "border-info/40 text-info",
  rejected: "border-destructive/40 text-destructive",
  done: "border-success/40 text-success",
  cancelled: "text-muted-foreground",
}

/** A fresh idempotency key: one per dialog opening, so a double click or a retry after a network
 * error cannot create two tasks. */
export function newIdempotencyKey(): string {
  return `web-${crypto.randomUUID()}`
}
