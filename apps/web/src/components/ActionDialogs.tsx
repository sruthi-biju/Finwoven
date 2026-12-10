import { X } from "lucide-react"
import { useEffect, useId, useRef, useState, type ReactNode } from "react"

import type { ActionOut, CloseIn, InsightOut } from "../client"
import { newIdempotencyKey, OUTCOMES, useClose, usePropose, useReview } from "../lib/actions"
import { humanize } from "../lib/format"
import { Button } from "./ui/button"
import { Input } from "./ui/input"

const field = "grid gap-1 text-sm"
const control =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"

export function FormDialog({
  open,
  title,
  onClose,
  children,
}: {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby={id}
      className="m-auto w-full max-w-lg rounded-2xl border bg-card p-0 text-card-foreground shadow-2xl backdrop:bg-black/50 backdrop:backdrop-blur-sm open:animate-fade-up"
    >
      <div className="flex items-center justify-between border-b px-5 py-3">
        <h2 id={id} className="font-semibold">
          {title}
        </h2>
        <Button variant="ghost" size="icon-sm" aria-label="Close" onClick={onClose}>
          <X />
        </Button>
      </div>
      <div className="px-5 py-4">{open && children}</div>
    </dialog>
  )
}

/** Take on a next-best-action as a follow-up. Purpose and title come from the insight; the
 * server decides whether a manager must approve it. Nothing is sent to the customer. */
export function ProposeActionDialog({ insight, onClose }: { insight: InsightOut | null; onClose: () => void }) {
  const detail = (insight?.detail ?? {}) as Record<string, unknown>
  const channels = Array.isArray(detail.channels) ? (detail.channels as string[]) : []
  const sales = detail.purpose === "sales"
  const noAction = insight?.code === "no_action"
  const [key] = useState(newIdempotencyKey)
  const [channel, setChannel] = useState("")
  const [note, setNote] = useState("")
  const [due, setDue] = useState("")
  const propose = usePropose()
  const title = typeof detail.title === "string" ? detail.title : humanize(insight?.code)

  return (
    <FormDialog open={insight !== null} title={noAction ? "Record no action" : "Add follow-up to my queue"} onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!insight) return
          propose.mutate(
            {
              key,
              body: {
                insight_id: insight.insight_id,
                channel: (channel || null) as "email" | "phone" | "sms" | "app" | "branch" | null,
                note: note || null,
                due_on: due || null,
              },
            },
            { onSuccess: onClose },
          )
        }}
      >
        <p className="text-sm">
          <span className="font-medium">{title}</span>
          <span className="block text-muted-foreground">
            {noAction
              ? "Doing nothing is a valid outcome. This is recorded and closed at once."
              : sales
                ? "A sales follow-up waits for a branch manager's approval before you act on it."
                : "A service follow-up goes straight into your queue."}{" "}
            Nothing is sent to the customer by the system.
          </span>
        </p>
        {sales && (
          <label className={field}>
            <span className="text-muted-foreground">Channel (customer consented)</span>
            <select required className={control} value={channel} onChange={(e) => { setChannel(e.target.value) }}>
              <option value="">Choose…</option>
              {channels.map((c) => (
                <option key={c} value={c}>
                  {humanize(c)}
                </option>
              ))}
            </select>
          </label>
        )}
        {!noAction && (
          <label className={field}>
            <span className="text-muted-foreground">Due date (optional)</span>
            <Input type="date" value={due} onChange={(e) => { setDue(e.target.value) }} className="w-44" />
          </label>
        )}
        <label className={field}>
          <span className="text-muted-foreground">Note (optional, no personal data beyond what is needed)</span>
          <textarea
            className={`${control} h-20 py-2`}
            maxLength={1000}
            value={note}
            onChange={(e) => { setNote(e.target.value) }}
          />
        </label>
        {propose.isError && <p className="text-sm text-destructive">{propose.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={propose.isPending}>
            {propose.isPending ? "Saving…" : noAction ? "Record no action" : "Add to queue"}
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

export function CloseActionDialog({ action, onClose }: { action: ActionOut | null; onClose: () => void }) {
  const pending = action?.status === "pending_approval"
  const options = pending ? OUTCOMES.filter((o) => o.value === "no_longer_relevant") : OUTCOMES
  const [outcome, setOutcome] = useState<CloseIn["outcome"] | "">(pending ? "no_longer_relevant" : "")
  const [note, setNote] = useState("")
  const close = useClose()
  return (
    <FormDialog open={action !== null} title={pending ? "Withdraw follow-up" : "Record outcome"} onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!action || !outcome) return
          close.mutate({ id: action.action_id, body: { outcome, note: note || null } }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          <span className="font-medium">{action?.title}</span>
          <span className="block text-muted-foreground">{action?.customer_name}</span>
        </p>
        <label className={field}>
          <span className="text-muted-foreground">What happened</span>
          <select
            required
            className={control}
            value={outcome}
            onChange={(e) => { setOutcome(e.target.value as CloseIn["outcome"]) }}
          >
            <option value="">Choose…</option>
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label className={field}>
          <span className="text-muted-foreground">Note (optional)</span>
          <textarea className={`${control} h-20 py-2`} maxLength={1000} value={note} onChange={(e) => { setNote(e.target.value) }} />
        </label>
        {close.isError && <p className="text-sm text-destructive">{close.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={close.isPending || !outcome}>
            Save
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

export function RejectActionDialog({ action, onClose }: { action: ActionOut | null; onClose: () => void }) {
  const [note, setNote] = useState("")
  const review = useReview()
  return (
    <FormDialog open={action !== null} title="Reject follow-up" onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!action) return
          review.mutate({ id: action.action_id, body: { decision: "reject", note: note || null } }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          <span className="font-medium">{action?.title}</span>
          <span className="block text-muted-foreground">
            Proposed by {action?.created_by_name} for {action?.customer_name}
          </span>
        </p>
        <label className={field}>
          <span className="text-muted-foreground">Reason (shown to the RM)</span>
          <textarea required className={`${control} h-20 py-2`} maxLength={500} value={note} onChange={(e) => { setNote(e.target.value) }} />
        </label>
        {review.isError && <p className="text-sm text-destructive">{review.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="destructive" disabled={review.isPending}>
            Reject
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}
