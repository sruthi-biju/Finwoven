import { ClipboardCheck, TriangleAlert } from "lucide-react"
import { useState } from "react"

import type { PlanOut } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { newIdempotencyKey } from "../lib/actions"
import { formatDate, formatDateTime, formatMoney, humanize } from "../lib/format"
import { useScenarioHistory } from "../lib/matching"
import { OUTCOME_LABEL, PLAN_STATUS_LABEL, allowedOutcomes, planContent, staleText, usePlanAction, usePlans } from "../lib/plans"

const control =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"

const STATUS_STYLE: Record<string, string> = {
  draft: "text-muted-foreground",
  submitted: "border-warning/40 text-warning",
  approved: "border-success/40 text-success",
  rejected: "border-destructive/40 text-destructive",
  withdrawn: "text-muted-foreground",
}

function percent(bps: number): string {
  return `${String(Math.trunc(bps / 100))}.${String(bps % 100).padStart(2, "0")}%`
}

/** The plan body: objective, split next to "no new investment", questions, disclosures and what
 * stays blocked. Shared by the RM view and the adviser queue. */
export function PlanBody({ plan }: { plan: PlanOut }) {
  const c = planContent(plan)
  const s = c.scenario
  return (
    <div className="grid gap-4 text-sm">
      <p>{c.objective}</p>
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <h4 className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">Illustrative split ({humanize(s.horizon)} horizon)</h4>
          <table className="w-full text-sm">
            <caption className="sr-only">Illustrative split</caption>
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th scope="col" className="py-1 font-medium">Product</th>
                <th scope="col" className="py-1 text-right font-medium">Share</th>
                <th scope="col" className="py-1 text-right font-medium">Amount</th>
              </tr>
            </thead>
            <tbody>
              {s.lines.map((l) => (
                <tr key={l.instrument_key} className="border-t">
                  <td className="py-1">{l.name}</td>
                  <td className="tabular py-1 text-right">{percent(l.weight_bps)}</td>
                  <td className="tabular py-1 text-right">{formatMoney(l.amount_minor, s.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {s.stress_loss_minor !== null && (
            <p className="mt-2 text-xs text-muted-foreground">
              Stress loss {formatMoney(s.stress_loss_minor, s.currency)}
              {s.loss_budget_minor !== null && <> within a loss budget of {formatMoney(s.loss_budget_minor, s.currency)}</>}.
            </p>
          )}
        </div>
        <div className="rounded-lg border bg-muted/40 p-3">
          <h4 className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">No new investment</h4>
          <p>{s.no_new_investment.label}</p>
          <p className="tabular mt-1">
            {formatMoney(s.no_new_investment.value_minor, s.currency)} stays where it is; gap to the goal{" "}
            {formatMoney(s.no_new_investment.funding_gap_minor, s.currency)}.
          </p>
        </div>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <h4 className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">Questions for the meeting</h4>
          <ol className="list-decimal space-y-1 pl-5">
            {c.questions.map((q) => (
              <li key={q}>{q}</li>
            ))}
          </ol>
        </div>
        <div>
          <h4 className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">Disclosures</h4>
          <ul className="list-disc space-y-1 pl-5">
            {c.disclosures.map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        </div>
      </div>
      {c.blocked.length > 0 && (
        <details>
          <summary className="cursor-pointer text-muted-foreground">Products that stay blocked ({c.blocked.length})</summary>
          <ul className="mt-2 grid gap-1">
            {c.blocked.map((b) => (
              <li key={b.instrument_key}>
                <span className="font-medium">{b.name}</span>: {b.reasons.map(humanize).join(", ")}
              </li>
            ))}
          </ul>
        </details>
      )}
      <p className="text-xs text-muted-foreground">
        {c.label} Evidence: scenario {c.evidence.scenario_id}
        {c.evidence.readiness_result_id !== null && <>, readiness result {c.evidence.readiness_result_id}</>}
        {c.evidence.allocation_policy_id !== null && <>, allocation policy {c.evidence.allocation_policy_id}</>}.
      </p>
    </div>
  )
}

export function PlanStatus({ plan }: { plan: PlanOut }) {
  return (
    <span className="flex flex-wrap items-center gap-2">
      <Badge variant="outline" className={STATUS_STYLE[plan.status]}>
        {PLAN_STATUS_LABEL[plan.status] ?? humanize(plan.status)}
      </Badge>
      {plan.stale.length > 0 && (
        <Badge variant="outline" className="border-warning/40 text-warning">
          <TriangleAlert aria-hidden className="size-3" /> Stale: {staleText(plan.stale)}
        </Badge>
      )}
    </span>
  )
}

function BuildDialog({ customerId, onClose }: { customerId: string; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const history = useScenarioHistory(customerId)
  const feasible = (history.data ?? []).filter((h) => h.status === "feasible")
  const [scenarioId, setScenarioId] = useState<number | null>(null)
  const [followUp, setFollowUp] = useState(false)
  const action = usePlanAction(customerId)
  const picked = scenarioId ?? feasible[0]?.scenario_id ?? null
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        if (picked !== null) action.mutate({ kind: "create", scenarioId: picked, followUp, key }, { onSuccess: onClose })
      }}
    >
      {feasible.length === 0 ? (
        <p className="text-sm">Run a feasible scenario first. A plan is built from a stored scenario whose inputs are still current.</p>
      ) : (
        <label className="grid gap-1 text-sm">
          Scenario
          <select className={control} value={picked ?? ""} onChange={(e) => { setScenarioId(Number(e.target.value)) }}>
            {feasible.map((h) => (
              <option key={h.scenario_id} value={h.scenario_id}>
                {formatDateTime(h.computed_at)} · {formatMoney(h.amount_minor, h.currency)}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1" checked={followUp} onChange={(e) => { setFollowUp(e.target.checked) }} />
        The customer agreed to a follow-up. Leave unticked if they did not; no follow-up is planned then.
      </label>
      <p className="text-xs text-muted-foreground">The plan is meeting material, not advice. An adviser must approve it before any recommendation.</p>
      {action.error && <p className="text-sm text-destructive">{action.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={picked === null || action.isPending}>
          {action.isPending ? "Building…" : "Build plan"}
        </Button>
      </div>
    </form>
  )
}

function OutcomeDialog({ customerId, plan, onClose }: { customerId: string; plan: PlanOut; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const options = allowedOutcomes(plan)
  const [outcome, setOutcome] = useState(options[0] ?? "")
  const [note, setNote] = useState("")
  const action = usePlanAction(customerId)
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        action.mutate(
          { kind: "outcome", planId: plan.plan_id, key, body: { outcome: outcome as "declined", note: note.trim() || null } },
          { onSuccess: onClose },
        )
      }}
    >
      <label className="grid gap-1 text-sm">
        What the customer decided
        <select className={control} value={outcome} onChange={(e) => { setOutcome(e.target.value) }}>
          {options.map((o) => (
            <option key={o} value={o}>
              {OUTCOME_LABEL[o]}
            </option>
          ))}
        </select>
      </label>
      <label className="grid gap-1 text-sm">
        Note (optional)
        <input className={control} maxLength={300} value={note} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      <p className="text-xs text-muted-foreground">Recording an outcome places no order and contacts nobody.</p>
      {action.error && <p className="text-sm text-destructive">{action.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={!outcome || action.isPending}>
          {action.isPending ? "Saving…" : "Record outcome"}
        </Button>
      </div>
    </form>
  )
}

function PlanItem({ customerId, plan, canWrite }: { customerId: string; plan: PlanOut; canWrite: boolean }) {
  const action = usePlanAction(customerId)
  const [outcomeOpen, setOutcomeOpen] = useState(false)
  const c = planContent(plan)
  const open = plan.status === "draft" || plan.status === "submitted"
  return (
    <li className="rounded-lg border">
      <details open={plan.status !== "withdrawn"}>
        <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 px-3 py-2">
          <span className="text-sm">
            <span className="font-medium">Plan {plan.plan_id}</span> for {c.goal.label} · {formatMoney(c.scenario.amount_minor, c.scenario.currency)} ·{" "}
            {formatDate(plan.created_at)}
          </span>
          <PlanStatus plan={plan} />
        </summary>
        <div className="grid gap-4 border-t p-3">
          <PlanBody plan={plan} />
          {plan.review && (
            <p className="text-sm">
              <ClipboardCheck aria-hidden className="mr-1 inline size-4" />
              Adviser {plan.review.decision} on {formatDateTime(plan.review.reviewed_at)}
              {plan.review.note && <>: “{plan.review.note}”</>}
            </p>
          )}
          {plan.outcomes.length > 0 && (
            <ul className="grid gap-1 text-sm">
              {plan.outcomes.map((o) => (
                <li key={o.outcome_id}>
                  {OUTCOME_LABEL[o.outcome] ?? o.outcome} · {formatDateTime(o.recorded_at)}
                  {o.note && <span className="text-muted-foreground"> · {o.note}</span>}
                </li>
              ))}
            </ul>
          )}
          {canWrite && (
            <div className="flex flex-wrap gap-2">
              {plan.status === "draft" && (
                <Button size="sm" disabled={action.isPending || plan.stale.length > 0} onClick={() => { action.mutate({ kind: "submit", planId: plan.plan_id }) }}>
                  Submit for adviser review
                </Button>
              )}
              {open && (
                <Button size="sm" variant="outline" disabled={action.isPending} onClick={() => { action.mutate({ kind: "withdraw", planId: plan.plan_id }) }}>
                  Withdraw
                </Button>
              )}
              {allowedOutcomes(plan).length > 0 && (
                <Button size="sm" variant="outline" onClick={() => { setOutcomeOpen(true) }}>
                  Record outcome
                </Button>
              )}
            </div>
          )}
          {action.error && <p className="text-sm text-destructive">{action.error.message}</p>}
        </div>
      </details>
      <FormDialog open={outcomeOpen} title="Record the customer's decision" onClose={() => { setOutcomeOpen(false) }}>
        <OutcomeDialog customerId={customerId} plan={plan} onClose={() => { setOutcomeOpen(false) }} />
      </FormDialog>
    </li>
  )
}

export function PlansSection({ customerId, canWrite }: { customerId: string; canWrite: boolean }) {
  const plans = usePlans(customerId)
  const [building, setBuilding] = useState(false)
  return (
    <Section
      title="Meeting plans"
      description="A plan is built from a stored scenario, reviewed by an adviser (suitability, conflicts, terms, consent) and goes stale when its inputs change or after 30 days. Not advice."
      actions={
        canWrite ? (
          <Button size="sm" onClick={() => { setBuilding(true) }}>
            Build plan
          </Button>
        ) : undefined
      }
    >
      {plans.isPending ? (
        <LoadingBlock label="Loading plans" rows={2} />
      ) : plans.isError ? (
        <ErrorState message={plans.error.message} />
      ) : plans.data.length === 0 ? (
        <EmptyState title="No plans yet">Run a feasible scenario, then build a plan from it.</EmptyState>
      ) : (
        <ul className="grid gap-3">
          {plans.data.map((p) => (
            <PlanItem key={p.plan_id} customerId={customerId} plan={p} canWrite={canWrite} />
          ))}
        </ul>
      )}
      <FormDialog open={building} title="Build a meeting plan" onClose={() => { setBuilding(false) }}>
        <BuildDialog customerId={customerId} onClose={() => { setBuilding(false) }} />
      </FormDialog>
    </Section>
  )
}
