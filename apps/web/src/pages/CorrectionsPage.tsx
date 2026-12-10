import { Check, X } from "lucide-react"
import { useState } from "react"

import type { CorrectionOut } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { Donut } from "../components/charts"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { CorrectionHistory } from "../components/RecordCorrections"
import { Button } from "../components/ui/button"
import { correctionValue, FIELD_LABEL, useCorrectionQueue, useDecideCorrection } from "../lib/corrections"

type Decision = "approve" | "reject"

function DecisionDialog({ item, decision, onClose }: { item: CorrectionOut; decision: Decision; onClose: () => void }) {
  const decide = useDecideCorrection()
  const [note, setNote] = useState("")
  const approve = decision === "approve"
  return (
    <FormDialog open title={approve ? "Approve correction" : "Reject correction"} onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          decide.mutate({ id: item.correction_id, decision, note: note || null }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          {approve
            ? "Approving stores the new value as a new, dated version of the bank record through normal ingestion; the old version stays in the history. If the record changed after the request, nothing is overwritten and the request shows as not applied."
            : "Rejecting keeps the record as it is. Say why: the note is kept with the request and shown to the person who asked."}
        </p>
        <div className="grid gap-1 rounded-md border bg-muted/40 px-3 py-2 text-sm">
          <span>
            <span className="font-medium">{item.customer_id}</span> · {FIELD_LABEL[item.field]}
          </span>
          <span>
            <span className="text-muted-foreground line-through">{correctionValue(item.field, item.current_value, item.currency)}</span>
            {" → "}
            <span className="font-medium">{correctionValue(item.field, item.proposed_value, item.currency)}</span>
          </span>
          <span className="text-muted-foreground">
            Asked by {item.requested_by}: {item.reason}
          </span>
        </div>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Note{approve ? " (optional)" : ""}</span>
          <textarea
            required={!approve}
            maxLength={500}
            value={note}
            onChange={(e) => { setNote(e.target.value) }}
            className="h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          />
        </label>
        {decide.isError && <p className="text-sm text-destructive">{decide.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={decide.isPending}>
            {approve ? "Approve" : "Reject"}
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

/** Compliance queue for correction requests to bank records (four eyes: never your own request). */
export function CorrectionsPage() {
  const open = useCorrectionQueue("requested")
  const approved = useCorrectionQueue("approved")
  const applied = useCorrectionQueue("applied")
  const failed = useCorrectionQueue("failed")
  const rejected = useCorrectionQueue("rejected")
  const [pending, setPending] = useState<{ item: CorrectionOut; decision: Decision } | null>(null)
  const decided = [...(approved.data ?? []), ...(applied.data ?? []), ...(failed.data ?? []), ...(rejected.data ?? [])]
  const counts = {
    open: open.data?.length ?? 0,
    approved: approved.data?.length ?? 0,
    applied: applied.data?.length ?? 0,
    failed: failed.data?.length ?? 0,
    rejected: rejected.data?.length ?? 0,
  }
  const total = counts.open + counts.applied + counts.failed + counts.rejected + counts.approved

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Record corrections"
        description="Requests to correct a customer's bank record. Another compliance user decides; nobody decides their own request."
      />
      <div className="grid gap-5 xl:grid-cols-3">
        <div className="stagger grid gap-4 sm:grid-cols-2 xl:col-span-2">
          <StatCard label="Waiting for a decision" value={open.data?.length ?? "—"} tone={counts.open > 0 ? "warning" : "success"} />
          <StatCard label="Applied" value={applied.data?.length ?? "—"} tone="info" />
          <StatCard label="Not applied" value={failed.data?.length ?? "—"} tone={counts.failed > 0 ? "warning" : undefined} />
          <StatCard label="Rejected" value={rejected.data?.length ?? "—"} />
        </div>
        <Section title="Request outcomes">
          {total === 0 ? (
            <EmptyState title="No requests yet" />
          ) : (
            <Donut
              title="Request outcomes"
              centreLabel="requests"
              total={total}
              slices={[
                { key: "open", label: "Waiting", value: counts.open, tone: "text-warning" },
                { key: "approved", label: "Approved, applying", value: counts.approved, tone: "text-info" },
                { key: "applied", label: "Applied", value: counts.applied, tone: "text-success" },
                { key: "failed", label: "Not applied", value: counts.failed, tone: "text-destructive" },
                { key: "rejected", label: "Rejected", value: counts.rejected, tone: "text-muted-foreground/60" },
              ]}
            />
          )}
        </Section>
      </div>
      <Section title="Waiting for a decision">
        {open.isError && <ErrorState message={open.error.message} />}
        {open.isPending && <LoadingBlock label="Loading open requests" rows={2} />}
        {open.data &&
          (open.data.length === 0 ? (
            <EmptyState title="No open requests">Nothing is waiting for a compliance decision.</EmptyState>
          ) : (
            <CorrectionHistory
              items={open.data}
              showCustomer
              actions={(item) => (
                <span className="inline-flex gap-1">
                  <Button size="sm" onClick={() => { setPending({ item, decision: "approve" }) }} aria-label={`Approve correction ${String(item.correction_id)}`}>
                    <Check />
                    Approve
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => { setPending({ item, decision: "reject" }) }} aria-label={`Reject correction ${String(item.correction_id)}`}>
                    <X />
                    Reject
                  </Button>
                </span>
              )}
            />
          ))}
      </Section>
      <Section title="Decided">
        {decided.length === 0 ? <EmptyState title="None yet">Decided requests appear here.</EmptyState> : <CorrectionHistory items={decided} showCustomer />}
      </Section>
      {pending && <DecisionDialog key={`${String(pending.item.correction_id)}-${pending.decision}`} item={pending.item} decision={pending.decision} onClose={() => { setPending(null) }} />}
    </div>
  )
}
