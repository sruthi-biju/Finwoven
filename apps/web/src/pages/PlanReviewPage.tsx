import { useState } from "react"

import type { PlanOut } from "../client"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section } from "../components/common"
import { Button } from "../components/ui/button"
import { formatDateTime } from "../lib/format"
import { CHECK_LABEL, planContent, useReviewPlan, useReviewQueue } from "../lib/plans"
import { PlanBody, PlanStatus } from "./WealthPlans"

const CHECKS = ["suitability", "conflicts", "terms", "consent"] as const
type Checks = Record<(typeof CHECKS)[number], boolean>
const NONE: Checks = { suitability: false, conflicts: false, terms: false, consent: false }

function ReviewForm({ plan }: { plan: PlanOut }) {
  const [checks, setChecks] = useState<Checks>(NONE)
  const [note, setNote] = useState("")
  const review = useReviewPlan()
  const all = CHECKS.every((c) => checks[c])
  const stale = plan.stale.length > 0
  const decide = (decision: "approved" | "rejected") => {
    review.mutate({ planId: plan.plan_id, body: { decision, checks, note: note.trim() || null } })
  }
  return (
    <form className="grid gap-3 border-t pt-3" onSubmit={(e) => { e.preventDefault() }}>
      <fieldset className="grid gap-2 text-sm">
        <legend className="mb-1 font-medium">Checks (all four are needed to approve)</legend>
        {CHECKS.map((c) => (
          <label key={c} className="flex items-start gap-2">
            <input
              type="checkbox"
              className="mt-1"
              checked={checks[c]}
              onChange={(e) => { setChecks({ ...checks, [c]: e.target.checked }) }}
            />
            {CHECK_LABEL[c]}
          </label>
        ))}
      </fieldset>
      <label className="grid gap-1 text-sm">
        Note (required to reject)
        <textarea
          className="min-h-16 rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          maxLength={500}
          value={note}
          onChange={(e) => { setNote(e.target.value) }}
        />
      </label>
      {stale && <p className="text-sm text-warning">This plan is stale and cannot be approved; reject it so the RM rebuilds it.</p>}
      {review.error && <p className="text-sm text-destructive">{review.error.message}</p>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={!all || stale || review.isPending} onClick={() => { decide("approved") }}>
          Approve
        </Button>
        <Button type="button" variant="outline" disabled={!note.trim() || review.isPending} onClick={() => { decide("rejected") }}>
          Reject
        </Button>
      </div>
    </form>
  )
}

export function PlanReviewPage() {
  const queue = useReviewQueue()
  return (
    <div className="grid gap-5">
      <PageHeader
        title="Plan review"
        description="RM meeting plans waiting for an adviser. You cannot review a plan you wrote. Approval records your checks; it places no order and contacts nobody."
      />
      <Section title="Waiting for review" description="Oldest first. Synthetic data only.">
        {queue.isPending ? (
          <LoadingBlock label="Loading the review queue" rows={3} />
        ) : queue.isError ? (
          <ErrorState message={queue.error.message} />
        ) : queue.data.length === 0 ? (
          <EmptyState title="Nothing to review">Submitted plans appear here.</EmptyState>
        ) : (
          <ul className="grid gap-4">
            {queue.data.map((p) => (
              <li key={p.plan_id} className="grid gap-3 rounded-lg border p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span>
                    <span className="font-medium">Plan {p.plan_id}</span> · customer {p.customer_id} · goal {planContent(p).goal.label} · submitted{" "}
                    {p.submitted_at ? formatDateTime(p.submitted_at) : "—"}
                  </span>
                  <PlanStatus plan={p} />
                </div>
                <PlanBody plan={p} />
                {p.authored_by_me ? <p className="text-sm text-muted-foreground">You wrote this plan; another adviser must review it.</p> : <ReviewForm plan={p} />}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  )
}
