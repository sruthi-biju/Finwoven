import { useMutation, useQueryClient } from "@tanstack/react-query"
import { FileSearch, ListPlus } from "lucide-react"
import { useState } from "react"

import { type InsightOut, reviewInsight } from "../client"
import { ProposeActionDialog } from "../components/ActionDialogs"
import { EvidenceDialog } from "../components/EvidenceDialog"
import { AttentionBadge, EmptyState, ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { STATUS_LABEL, STATUS_STYLE, useActions } from "../lib/actions"
import { problemMessage } from "../lib/api"
import { useAuth } from "../lib/auth"
import { formatDate, formatDateTime, humanize } from "../lib/format"
import { useInsights } from "../lib/queries"
import { useCustomerId } from "./CustomerPage"

interface Reason {
  code: string
  text: string
  evidence: string[]
}

function reasons(detail: Record<string, unknown>, key: string): Reason[] {
  const v = detail[key]
  return Array.isArray(v) ? (v as Reason[]) : []
}

function ReasonList({ items, tone }: { items: Reason[]; tone?: "block" | "muted" }) {
  if (!items.length) return null
  return (
    <ul className="grid gap-1 text-sm">
      {items.map((r, i) => (
        <li key={`${r.code}-${i}`} className={tone === "block" ? "text-destructive" : tone === "muted" ? "text-muted-foreground" : ""}>
          <span className="font-medium">{humanize(r.code)}</span>
          {r.text && <span className="text-muted-foreground">: {r.text}</span>}
        </li>
      ))}
    </ul>
  )
}

function EvidenceButton({ insight, onOpen }: { insight: InsightOut; onOpen: (id: number) => void }) {
  return (
    <Button variant="ghost" size="sm" onClick={() => { onOpen(insight.insight_id); }}>
      <FileSearch />
      Evidence
    </Button>
  )
}

const PURPOSE_STYLE: Record<string, string> = {
  service: "border-info/40 text-info",
  sales: "border-primary/40 text-primary",
  none: "",
}

export function CustomerInsightsTab() {
  const customerId = useCustomerId()
  const insights = useInsights(customerId)
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState<number | null>(null)
  const [proposing, setProposing] = useState<InsightOut | null>(null)
  const canReview = user?.role === "rm" || user?.role === "manager"
  const canPropose = user?.permissions.includes("action:propose") ?? false
  const queued = useActions({ customer_id: customerId, status: ["pending_approval", "open"], limit: 100 })
  const review = useMutation({
    mutationFn: async ({ id, decision }: { id: number; decision: "confirm" | "dismiss" }) => {
      const result = await reviewInsight({ path: { insight_id: id }, body: { decision } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not save the review."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["insights", customerId] }),
  })

  if (insights.isError) return <ErrorState message={insights.error.message} />
  if (insights.isPending) return <LoadingBlock label="Loading insights" />
  const d = insights.data
  if (!d)
    return (
      <EmptyState title="No insights computed yet">
        The worker computes insights after data loads and once a day. Start it with{" "}
        <code>python scripts/dev.py demo</code>.
      </EmptyState>
    )
  const flag = d.churn
  const detail = (flag?.detail ?? {}) as Record<string, unknown>
  return (
    <div className="grid gap-5">
      <p className="rounded-lg border border-warning/30 bg-warning/5 px-4 py-2 text-sm">{d.disclaimer}</p>
      <div className="grid gap-5 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section
            title="Next best actions"
            description={`Ranked by fixed, approved priorities. Snapshot of ${formatDateTime(d.snapshot.computed_at)}.`}
          >
            <ol className="grid gap-3">
              {d.actions.map((a, i) => {
                const ad = a.detail as Record<string, unknown>
                const channels = Array.isArray(ad.channels) ? (ad.channels as string[]) : []
                return (
                  <li key={a.insight_id} className="flex items-start gap-3 rounded-lg border p-3">
                    <span className="tabular flex size-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold">
                      {i + 1}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="flex flex-wrap items-center gap-2 font-medium">
                        {typeof ad.title === "string" ? ad.title : humanize(a.code)}
                        <Badge variant="outline" className={PURPOSE_STYLE[typeof ad.purpose === "string" ? ad.purpose : ""] ?? ""}>
                          {humanize(typeof ad.purpose === "string" ? ad.purpose : "")}
                        </Badge>
                      </p>
                      <ReasonList items={reasons(ad, "reasons")} tone="muted" />
                      {channels.length > 0 && (
                        <p className="mt-1 text-xs text-muted-foreground">Permitted channels: {channels.join(", ")}</p>
                      )}
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      {a.code !== "no_action" && <EvidenceButton insight={a} onOpen={setOpen} />}
                      {(() => {
                        const title = typeof ad.title === "string" ? ad.title : a.code
                        const task = queued.data?.items.find((t) => t.action_kind === a.code && t.title === title)
                        if (task)
                          return (
                            <Badge variant="outline" className={STATUS_STYLE[task.status] ?? ""}>
                              In queue: {STATUS_LABEL[task.status] ?? task.status}
                            </Badge>
                          )
                        if (!canPropose || d.snapshot.status !== "current") return null
                        return (
                          <Button size="sm" variant={a.code === "no_action" ? "ghost" : "outline"} onClick={() => { setProposing(a) }}>
                            <ListPlus />
                            {a.code === "no_action" ? "Record no action" : "Add to queue"}
                          </Button>
                        )
                      })()}
                    </div>
                  </li>
                )
              })}
            </ol>
          </Section>
        </div>
        <Section
          title="Attention flag"
          description="A prompt for review, not a probability or a diagnosis."
          actions={flag && <EvidenceButton insight={flag} onOpen={setOpen} />}
        >
          <AttentionBadge tier={flag?.code} />
          <div className="mt-3 grid gap-3">
            {reasons(detail, "signals").length > 0 && (
              <div>
                <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Signals</h3>
                <ReasonList items={reasons(detail, "signals")} />
              </div>
            )}
            {reasons(detail, "alternatives").length > 0 && (
              <div>
                <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Other explanations</h3>
                <ReasonList items={reasons(detail, "alternatives")} tone="muted" />
              </div>
            )}
            {reasons(detail, "unknowns").length > 0 && (
              <div>
                <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Unknown</h3>
                <ReasonList items={reasons(detail, "unknowns")} tone="muted" />
              </div>
            )}
          </div>
        </Section>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Needs" description="Stated needs and inferred ones are kept apart; inferred needs are confirmed with the customer.">
          {d.needs.length ? (
            <ul className="grid gap-3">
              {d.needs.map((n) => {
                const nd = n.detail as Record<string, unknown>
                const reason = nd.reason as Reason | undefined
                return (
                  <li key={n.insight_id} className="rounded-lg border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{humanize(n.code)}</span>
                      <Badge variant="outline">{humanize(typeof nd.kind === "string" ? nd.kind : "")}</Badge>
                      {n.review_status && n.review_status !== "open" && (
                        <Badge variant="secondary">{humanize(n.review_status)}</Badge>
                      )}
                      <span className="ml-auto">
                        <EvidenceButton insight={n} onOpen={setOpen} />
                      </span>
                    </div>
                    {reason && <p className="mt-1 text-sm text-muted-foreground">{reason.text || humanize(reason.code)}</p>}
                    {canReview && nd.kind !== "unknown" && n.review_status === "open" && d.snapshot.status === "current" && (
                      <div className="mt-2 flex gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={review.isPending}
                          onClick={() => { review.mutate({ id: n.insight_id, decision: "confirm" }); }}
                        >
                          Confirm
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={review.isPending}
                          onClick={() => { review.mutate({ id: n.insight_id, decision: "dismiss" }); }}
                        >
                          Dismiss
                        </Button>
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          ) : (
            <EmptyState title="No needs found" />
          )}
          {review.isError && <ErrorState message={review.error.message} />}
        </Section>
        <Section title="Product ideas" description="Eligibility is checked by fixed rules: consent, complaints and financial stress.">
          {d.candidates.length ? (
            <ul className="grid gap-3">
              {d.candidates.map((c) => {
                const cd = c.detail as Record<string, unknown>
                const eligible = cd.eligibility === "eligible"
                return (
                  <li key={c.insight_id} className="rounded-lg border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{humanize(c.code)}</span>
                      <Badge
                        variant="outline"
                        className={eligible ? "border-success/40 text-success" : "border-destructive/40 text-destructive"}
                      >
                        {eligible ? "Eligible" : "Blocked"}
                      </Badge>
                      <span className="ml-auto">
                        <EvidenceButton insight={c} onOpen={setOpen} />
                      </span>
                    </div>
                    <ReasonList items={reasons(cd, "reasons")} tone="muted" />
                    <ReasonList items={reasons(cd, "blocks")} tone="block" />
                  </li>
                )
              })}
            </ul>
          ) : (
            <EmptyState title="No product ideas" />
          )}
        </Section>
      </div>
      <p className="text-xs text-muted-foreground">
        Business date {formatDate(d.snapshot.valid_at)}; rules{" "}
        {Object.entries(d.snapshot.rule_labels)
          .map(([k, v]) => `${humanize(k)}: ${v}`)
          .join("; ")}
        .
      </p>
      <EvidenceDialog insightId={open} onClose={() => { setOpen(null); }} />
      <ProposeActionDialog key={`propose-${String(proposing?.insight_id)}`} insight={proposing} onClose={() => { setProposing(null) }} />
    </div>
  )
}
