import { Eraser } from "lucide-react"
import { useState } from "react"

import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { ERASURE_STATUS, erasedRows, useCustomerErasures, useRequestErasure } from "../lib/erasure"
import { formatDateTime } from "../lib/format"

function RequestDialog({ customerId, onClose }: { customerId: string; onClose: () => void }) {
  const ask = useRequestErasure(customerId)
  const [reason, setReason] = useState("")
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        ask.mutate(reason, { onSuccess: onClose })
      }}
    >
      <p className="text-sm">
        Asks compliance to erase this customer's wealth fact-find, goals, questionnaire answers, readiness results, interests,
        scenarios, education records, choices and plans. Nothing is deleted until another compliance user approves. Core
        banking records and the audit trail are kept.
      </p>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Reason (for example: the customer asked in branch on a date)</span>
        <textarea
          required
          maxLength={500}
          value={reason}
          onChange={(e) => { setReason(e.target.value) }}
          className="h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
        />
      </label>
      {ask.isError && <p className="text-sm text-destructive">{ask.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={ask.isPending || !reason.trim()}>
          Send to compliance
        </Button>
      </div>
    </form>
  )
}

/** Erasure of the customer's optional wealth data: ask, and see earlier requests. */
export function ErasureSection({ customerId, canAsk }: { customerId: string; canAsk: boolean }) {
  const history = useCustomerErasures(customerId)
  const [open, setOpen] = useState(false)
  const hasOpen = history.data?.some((r) => r.status === "requested") ?? false
  return (
    <Section
      title="Erase wealth data"
      description="On the customer's request, with a compliance decision by someone other than the person asking."
      actions={
        canAsk && !hasOpen ? (
          <Button size="sm" variant="outline" onClick={() => { setOpen(true) }}>
            <Eraser aria-hidden />
            Request erasure
          </Button>
        ) : undefined
      }
    >
      {history.isError && <ErrorState message={history.error.message} />}
      {history.isPending && <LoadingBlock label="Loading erasure requests" rows={1} />}
      {history.data &&
        (history.data.length === 0 ? (
          <EmptyState title="No requests">No erasure has been asked for.</EmptyState>
        ) : (
          <ul className="grid gap-2" aria-label="Erasure requests">
            {history.data.map((r) => (
              <li key={r.request_id} className="rounded-md border px-3 py-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={r.status === "executed" ? "secondary" : "outline"}>{ERASURE_STATUS[r.status]}</Badge>
                  <span className="text-muted-foreground">
                    asked {formatDateTime(r.requested_at)} by {r.requested_by}
                    {r.decided_by && r.decided_at ? `; decided ${formatDateTime(r.decided_at)} by ${r.decided_by}` : ""}
                  </span>
                </div>
                <p className="mt-1">{r.reason}</p>
                {r.status === "executed" && <p className="text-xs text-muted-foreground">{erasedRows(r)} rows erased.</p>}
                {r.decision_note && <p className="text-xs text-muted-foreground">Decision note: {r.decision_note}</p>}
              </li>
            ))}
          </ul>
        ))}
      <FormDialog open={open} title="Request erasure of wealth data" onClose={() => { setOpen(false) }}>
        <RequestDialog customerId={customerId} onClose={() => { setOpen(false) }} />
      </FormDialog>
    </Section>
  )
}
