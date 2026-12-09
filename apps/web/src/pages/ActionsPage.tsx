import { Check, ThumbsDown, ThumbsUp, X } from "lucide-react"
import { useState } from "react"
import { Link, useSearchParams } from "react-router"

import type { ActionOut } from "../client"
import { CloseActionDialog, RejectActionDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "../components/common"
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

  const go = (next: { view?: View; offset?: number }) => {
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
      <div role="tablist" aria-label="Queue views" className="flex flex-wrap gap-1 border-b">
        {views.map((v) => (
          <button
            key={v.id}
            role="tab"
            type="button"
            aria-selected={v.id === view.id}
            onClick={() => { go({ view: v.id }) }}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm",
              v.id === view.id ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {v.label}
          </button>
        ))}
      </div>
      {actions.isError && <ErrorState message={actions.error.message} />}
      {actions.isPending && <LoadingBlock label="Loading the action queue" rows={5} />}
      {review.isError && <ErrorState message={review.error.message} />}
      {actions.data && actions.data.items.length === 0 && (
        <EmptyState title="Nothing here">
          {view.id === "open" ? "Add follow-ups from a customer's Insights and actions tab." : "No follow-ups in this view."}
        </EmptyState>
      )}
      {actions.data && actions.data.items.length > 0 && (
        <div className="rounded-xl border bg-card">
          <Table data-testid="action-table">
            <TableCaption className="pb-3">
              {actions.data.total} follow-up{actions.data.total === 1 ? "" : "s"}. Updates arrive live; the list also refreshes every 30 seconds.
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Customer</TableHead>
                <TableHead scope="col">Follow-up</TableHead>
                <TableHead scope="col">Purpose</TableHead>
                <TableHead scope="col">Status</TableHead>
                <TableHead scope="col">Due</TableHead>
                <TableHead scope="col">Proposed</TableHead>
                <TableHead scope="col">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {actions.data.items.map((a) => (
                <TableRow key={a.action_id} data-action-id={a.action_id}>
                  <TableCell>
                    <Link to={`/customers/${a.customer_id}/insights`} className="font-medium hover:underline">
                      {a.customer_name}
                    </Link>
                    <span className="block font-mono text-xs text-muted-foreground">{a.customer_id}</span>
                  </TableCell>
                  <TableCell className="max-w-72 whitespace-normal">
                    {a.title}
                    {a.channel && <span className="block text-xs text-muted-foreground">Channel: {humanize(a.channel)}</span>}
                    {a.note && <span className="block text-xs text-muted-foreground">{a.note}</span>}
                    {a.review_note && <span className="block text-xs text-muted-foreground">Review: {a.review_note}</span>}
                    {a.outcome && <span className="block text-xs text-muted-foreground">Outcome: {humanize(a.outcome)}</span>}
                  </TableCell>
                  <TableCell>
                    <PurposeBadge purpose={a.purpose} />
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline" className={STATUS_STYLE[a.status] ?? ""}>
                      {STATUS_LABEL[a.status] ?? a.status}
                    </Badge>
                  </TableCell>
                  <TableCell className="tabular">{a.due_on ? formatDate(a.due_on) : "—"}</TableCell>
                  <TableCell className="text-xs">
                    {a.created_by_name}
                    <span className="block text-muted-foreground">{formatDateTime(a.created_at)}</span>
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-1">
                      {a.can_review && (
                        <>
                          <Button size="sm" disabled={review.isPending} onClick={() => { review.mutate({ id: a.action_id, body: { decision: "approve" } }) }}>
                            <Check /> Approve
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => { setRejecting(a) }}>
                            <X /> Reject
                          </Button>
                        </>
                      )}
                      {a.can_close && canAct && (
                        <Button size="sm" variant="outline" onClick={() => { setClosing(a) }}>
                          {a.status === "pending_approval" ? "Withdraw" : "Record outcome"}
                        </Button>
                      )}
                      {canAct && (a.status === "done" || a.status === "cancelled") && <Feedback action={a} />}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between border-t px-4 py-2 text-sm">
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
        </div>
      )}
      <CloseActionDialog key={`close-${String(closing?.action_id)}`} action={closing} onClose={() => { setClosing(null) }} />
      <RejectActionDialog key={`reject-${String(rejecting?.action_id)}`} action={rejecting} onClose={() => { setRejecting(null) }} />
    </div>
  )
}
