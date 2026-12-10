import { ArrowUpRight, CalendarDays, Check, ChevronRight, FileText, ThumbsDown, ThumbsUp, X } from "lucide-react"
import { useState } from "react"
import { Link, useSearchParams } from "react-router"

import type { ActionOut } from "../client"
import { CloseActionDialog, RejectActionDialog } from "../components/ActionDialogs"
import { Avatar } from "../components/Brand"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section } from "../components/common"
import { EvidenceDialog } from "../components/EvidenceDialog"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { STATUS_LABEL, STATUS_STYLE, useActions, useActionStream, useFeedback, useReview, type ActionQuery } from "../lib/actions"
import { useAuth } from "../lib/auth"
import { formatDate, formatDateTime, humanize } from "../lib/format"
import { cn } from "../lib/utils"

type View = "review" | "open" | "pending" | "closed"

interface ViewDef {
  id: View
  label: string
  query: ActionQuery
  managerOnly?: boolean
}
const OPEN_VIEW: ViewDef = { id: "open", label: "Open", query: { status: ["open"] } }
const VIEWS: ViewDef[] = [
  { id: "review", label: "Needs my approval", query: { needs_my_review: true }, managerOnly: true },
  OPEN_VIEW,
  { id: "pending", label: "Awaiting approval", query: { status: ["pending_approval"] } },
  { id: "closed", label: "Closed", query: { status: ["done", "cancelled", "rejected"] } },
]

const PAGE = 25

function PurposeBadge({ purpose }: { purpose: string }) {
  const style = purpose === "sales" ? "border-primary/40 text-primary" : purpose === "service" ? "border-info/40 text-info" : ""
  return (
    <Badge variant="outline" className={style}>
      {purpose === "none" ? "No action" : humanize(purpose)}
    </Badge>
  )
}

function Feedback({ action }: { action: ActionOut }) {
  const feedback = useFeedback()
  if (action.feedback)
    return <span className="text-xs text-muted-foreground">{action.feedback === "useful" ? "Marked useful" : "Marked not useful"}</span>
  return (
    <span className="inline-flex items-center gap-1">
      <span className="sr-only">Was this suggestion useful?</span>
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={`Useful: ${action.title}`}
        disabled={feedback.isPending}
        onClick={() => { feedback.mutate({ id: action.action_id, body: { feedback: "useful", reason: "accurate" } }) }}
      >
        <ThumbsUp />
      </Button>
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={`Not useful: ${action.title}`}
        disabled={feedback.isPending}
        onClick={() => { feedback.mutate({ id: action.action_id, body: { feedback: "not_useful", reason: "not_relevant" } }) }}
      >
        <ThumbsDown />
      </Button>
    </span>
  )
}

export function ActionsPage() {
  const { user } = useAuth()
  const isManager = user?.permissions.includes("action:approve") ?? false
  const canAct = user?.permissions.includes("action:propose") ?? false
  const [params, setParams] = useSearchParams()
  const views = VIEWS.filter((v) => !v.managerOnly || isManager)
  const view = views.find((v) => v.id === params.get("view")) ?? views.at(0) ?? OPEN_VIEW
  const offset = Math.max(0, Number(params.get("offset") ?? 0) || 0)
  const actions = useActions({ ...view.query, limit: PAGE, offset })
  useActionStream(true)
  const review = useReview()
  const [closing, setClosing] = useState<ActionOut | null>(null)
  const [rejecting, setRejecting] = useState<ActionOut | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [evidenceId, setEvidenceId] = useState<number | null>(null)
  const selected = actions.data?.items.find((action) => action.action_id === selectedId) ?? actions.data?.items[0]
  const loading = actions.isPending || actions.isPlaceholderData

  function selectAction(id: number) {
    setSelectedId(id)
    if (window.matchMedia("(min-width: 1280px)").matches) return
    const heading = document.getElementById("section-follow-up-details")
    heading?.focus({ preventScroll: true })
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    heading?.scrollIntoView({ behavior: reduceMotion ? "instant" : "smooth" })
  }

  const go = (next: { view?: View; offset?: number }) => {
    setSelectedId(null)
    const p = new URLSearchParams(params)
    if (next.view) p.set("view", next.view)
    p.set("offset", String(next.offset ?? 0))
    setParams(p, { replace: true })
  }

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Action queue"
        description="Follow-ups taken on from customer insights. Service follow-ups start open; sales follow-ups need a branch manager's approval. Nothing here contacts a customer."
      />
      <div role="tablist" aria-label="Queue views" className="flex w-fit max-w-full flex-wrap gap-1 rounded-xl border bg-card p-1 shadow-card">
        {views.map((v) => (
          <button
            key={v.id}
            role="tab"
            type="button"
            aria-selected={v.id === view.id}
            onClick={() => { go({ view: v.id }) }}
            className={cn(
              "rounded-lg px-3 py-2 text-sm outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring",
              v.id === view.id ? "bg-accent font-semibold text-accent-foreground" : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
            )}
          >
            {v.label}
          </button>
        ))}
      </div>
      {actions.isError && <ErrorState message={actions.error.message} />}
      {loading && <LoadingBlock label="Loading the action queue" rows={5} />}
      {review.isError && <ErrorState message={review.error.message} />}
      {!loading && actions.data && actions.data.items.length === 0 && (
        <EmptyState title="Nothing here">
          {view.id === "open" ? "Add follow-ups from a customer's Insights and actions tab." : "No follow-ups in this view."}
        </EmptyState>
      )}
      {!loading && actions.data && selected && (
        <div className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
          <Section title="Follow-ups" description={`${actions.data.total} in this view · Updates live`}>
            <Table data-testid="action-table" aria-label="Follow-ups">
              <TableCaption className="sr-only">
                Select a follow-up to see its details, evidence and available actions.
              </TableCaption>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Follow-up</TableHead>
                  <TableHead scope="col">Status</TableHead>
                  <TableHead scope="col">Due</TableHead>
                  {view.id === "closed" && canAct && <TableHead scope="col">Feedback</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {actions.data.items.map((a) => (
                  <TableRow key={a.action_id} data-action-id={a.action_id} data-state={selected.action_id === a.action_id ? "selected" : undefined}>
                    <TableCell className="min-w-48 whitespace-normal">
                      <button
                        type="button"
                        className="group flex w-full items-center gap-2 rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        aria-pressed={selected.action_id === a.action_id}
                        onClick={() => { selectAction(a.action_id) }}
                      >
                        <span className="min-w-0 flex-1">
                          <span className="block font-semibold group-hover:text-primary">{a.title}</span>
                          <span className="block text-xs text-muted-foreground">{a.customer_name} · <span>{a.customer_id}</span></span>
                        </span>
                        <ChevronRight aria-hidden className="size-4 shrink-0 text-primary" />
                      </button>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline" className={STATUS_STYLE[a.status] ?? ""}>
                        {STATUS_LABEL[a.status] ?? a.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="tabular">{a.due_on ? formatDate(a.due_on) : "—"}</TableCell>
                    {view.id === "closed" && canAct && (
                      <TableCell>{(a.status === "done" || a.status === "cancelled") && <Feedback key={a.action_id} action={a} />}</TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t pt-3 text-sm">
              <span className="text-muted-foreground">
                {offset + 1}–{offset + actions.data.items.length} of {actions.data.total}
              </span>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => { go({ view: view.id, offset: Math.max(0, offset - PAGE) }) }}>
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={offset + PAGE >= actions.data.total}
                  onClick={() => { go({ view: view.id, offset: offset + PAGE }) }}
                >
                  Next
                </Button>
              </div>
            </div>
          </Section>
          <Section title="Follow-up details" className="xl:sticky xl:top-24">
            <div className="grid gap-4" aria-live="polite">
              <div className="rounded-xl border border-primary/15 bg-accent/35 p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <PurposeBadge purpose={selected.purpose} />
                  <Badge variant="outline" className={STATUS_STYLE[selected.status]}>{STATUS_LABEL[selected.status]}</Badge>
                </div>
                <h3 className="mt-2 text-xl font-semibold">{selected.title}</h3>
                <Link to={`/customers/${encodeURIComponent(selected.customer_id)}/insights`} className="mt-3 inline-flex items-center gap-2 rounded-md text-sm font-semibold hover:text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring">
                  <Avatar name={selected.customer_name} className="size-8 text-xs" /> {selected.customer_name} <ArrowUpRight aria-hidden className="size-4" />
                </Link>
              </div>
              <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Due</dt>
                <dd className="flex items-center gap-1.5"><CalendarDays aria-hidden className="size-4 text-primary" />{selected.due_on ? formatDate(selected.due_on) : "No due date"}</dd>
                <dt className="text-muted-foreground">Assigned to</dt><dd>{selected.assigned_to_name}</dd>
                <dt className="text-muted-foreground">Proposed by</dt><dd>{selected.created_by_name} · {formatDateTime(selected.created_at)}</dd>
                {selected.channel && <><dt className="text-muted-foreground">Channel</dt><dd>{humanize(selected.channel)}</dd></>}
                {selected.note && <><dt className="text-muted-foreground">Note</dt><dd className="break-words">{selected.note}</dd></>}
                {selected.review_note && <><dt className="text-muted-foreground">Review</dt><dd className="break-words">{selected.review_note}</dd></>}
                {selected.outcome && <><dt className="text-muted-foreground">Outcome</dt><dd className="break-words">{humanize(selected.outcome)}{selected.outcome_note && ` · ${selected.outcome_note}`}</dd></>}
              </dl>
              <Button variant="outline" className="justify-self-start" onClick={() => { setEvidenceId(selected.insight_id) }}>
                <FileText /> View evidence
              </Button>
              {(selected.can_review || (selected.can_close && canAct)) && (
                <div className="flex flex-wrap gap-2 border-t pt-4">
                  {selected.can_review && (
                    <>
                      <Button disabled={review.isPending} onClick={() => { review.mutate({ id: selected.action_id, body: { decision: "approve" } }) }}>
                        <Check /> Approve
                      </Button>
                      <Button variant="outline" onClick={() => { setRejecting(selected) }}><X /> Reject</Button>
                    </>
                  )}
                  {selected.can_close && canAct && (
                    <Button variant={selected.status === "pending_approval" ? "outline" : "default"} onClick={() => { setClosing(selected) }}>
                      {selected.status === "pending_approval" ? "Withdraw" : "Record outcome"}
                    </Button>
                  )}
                </div>
              )}
            </div>
          </Section>
        </div>
      )}
      <CloseActionDialog key={`close-${String(closing?.action_id)}`} action={closing} onClose={() => { setClosing(null) }} />
      <RejectActionDialog key={`reject-${String(rejecting?.action_id)}`} action={rejecting} onClose={() => { setRejecting(null) }} />
      <EvidenceDialog insightId={evidenceId} onClose={() => { setEvidenceId(null) }} />
    </div>
  )
}
