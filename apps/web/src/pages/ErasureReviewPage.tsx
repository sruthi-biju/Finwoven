import { Check, X } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"

import type { ErasureRequestOut } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { ERASURE_STATUS, erasedRows, useDecideErasure, useErasureQueue } from "../lib/erasure"
import { formatDateTime } from "../lib/format"

type Decision = "approve" | "reject"

function DecisionDialog({ item, decision, onClose }: { item: ErasureRequestOut; decision: Decision; onClose: () => void }) {
  const decide = useDecideErasure()
  const [note, setNote] = useState("")
  const approve = decision === "approve"
  return (
    <FormDialog open title={approve ? "Approve erasure" : "Reject erasure request"} onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          decide.mutate({ requestId: item.request_id, decision, note: note || null }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          {approve
            ? "Approving deletes this customer's wealth fact-find, goals, questionnaire answers, readiness results, interests, scenarios, education records, choices and plans now. Core banking records, decision snapshots and the audit trail are kept. This cannot be undone; backups made earlier still hold the data until they are pruned."
            : "Rejecting keeps the data. Say why: the note is kept with the request and in the audit record."}
        </p>
        <p className="rounded-md border bg-muted/40 px-3 py-2 text-sm">
          <span className="font-medium">{item.customer_id}</span> · asked by {item.requested_by}: {item.reason}
        </p>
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
          <Button type="submit" variant={approve ? "destructive" : "default"} disabled={decide.isPending}>
            {approve ? "Erase wealth data" : "Reject"}
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

function RequestTable({ items, label, actions }: { items: ErasureRequestOut[]; label: string; actions?: (item: ErasureRequestOut) => React.ReactNode }) {
  return (
    <Table aria-label={label}>
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Customer</TableHead>
          <TableHead scope="col">Reason</TableHead>
          <TableHead scope="col">Asked</TableHead>
          <TableHead scope="col">Status</TableHead>
          <TableHead scope="col" className="text-right">{actions ? "Decision" : "Rows erased"}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.request_id}>
            <TableCell>
              <Link to={`/customers/${item.customer_id}/wealth`} className="text-primary underline-offset-4 hover:underline">
                {item.customer_id}
              </Link>
            </TableCell>
            <TableCell className="max-w-80 whitespace-normal text-sm">
              {item.reason}
              {item.decision_note && <span className="block text-xs text-muted-foreground">Decision note: {item.decision_note}</span>}
            </TableCell>
            <TableCell className="text-xs">
              {formatDateTime(item.requested_at)}
              <span className="block text-muted-foreground">by {item.requested_by}</span>
            </TableCell>
            <TableCell>
              <Badge variant={item.status === "executed" ? "secondary" : "outline"}>{ERASURE_STATUS[item.status]}</Badge>
              {item.decided_by && <span className="block text-xs text-muted-foreground">by {item.decided_by}</span>}
            </TableCell>
            <TableCell className="tabular text-right">{actions ? actions(item) : item.status === "executed" ? erasedRows(item) : "—"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

/** Compliance queue for erasure of customers' optional wealth data (four eyes: never your own request). */
export function ErasureReviewPage() {
  const open = useErasureQueue("requested")
  const executed = useErasureQueue("executed")
  const rejected = useErasureQueue("rejected")
  const [pending, setPending] = useState<{ item: ErasureRequestOut; decision: Decision } | null>(null)

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Erasure requests"
        description="Requests to erase a customer's optional wealth data. Another compliance user decides; nobody decides their own request."
      />
      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Waiting for a decision" value={open.data?.length ?? "—"} tone={(open.data?.length ?? 0) > 0 ? "warning" : "success"} />
        <StatCard label="Erased" value={executed.data?.length ?? "—"} tone="info" />
        <StatCard label="Rejected" value={rejected.data?.length ?? "—"} />
      </div>
      <Section title="Waiting for a decision">
        {open.isError && <ErrorState message={open.error.message} />}
        {open.isPending && <LoadingBlock label="Loading open requests" rows={2} />}
        {open.data &&
          (open.data.length === 0 ? (
            <EmptyState title="No open requests">Nothing is waiting for a compliance decision.</EmptyState>
          ) : (
            <RequestTable
              items={open.data}
              label="Open erasure requests"
              actions={(item) => (
                <span className="inline-flex gap-1">
                  <Button size="sm" variant="destructive" onClick={() => { setPending({ item, decision: "approve" }) }} aria-label={`Approve erasure for ${item.customer_id}`}>
                    <Check />
                    Approve
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => { setPending({ item, decision: "reject" }) }} aria-label={`Reject erasure for ${item.customer_id}`}>
                    <X />
                    Reject
                  </Button>
                </span>
              )}
            />
          ))}
      </Section>
      <Section title="Decided" description="Kept as the record of each erasure, with the rows deleted.">
        {(executed.isError || rejected.isError) && <ErrorState message="Could not load decided requests." />}
        {executed.data && rejected.data && (
          [...executed.data, ...rejected.data].length === 0 ? (
            <EmptyState title="None yet">Decided requests appear here.</EmptyState>
          ) : (
            <RequestTable items={[...executed.data, ...rejected.data]} label="Decided erasure requests" />
          )
        )}
      </Section>
      {pending && <DecisionDialog key={`${String(pending.item.request_id)}-${pending.decision}`} item={pending.item} decision={pending.decision} onClose={() => { setPending(null) }} />}
    </div>
  )
}
