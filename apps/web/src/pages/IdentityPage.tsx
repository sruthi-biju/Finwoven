import { ArrowRight, Check, Split, X } from "lucide-react"
import { useState } from "react"
import { useSearchParams } from "react-router"

import type { IdentityCase, Merge, PartyRef } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { formatDateTime, humanize } from "../lib/format"
import { useDecideCase, useIdentityCases, useMerges, useSplitMerge, type CaseStatus } from "../lib/governance"
import { cn } from "../lib/utils"

type Tab = CaseStatus | "merges"
const TABS: { id: Tab; label: string }[] = [
  { id: "open", label: "Open" },
  { id: "approved", label: "Approved, applying" },
  { id: "applied", label: "Applied" },
  { id: "rejected", label: "Rejected" },
  { id: "merges", label: "Merges" },
]

const control =
  "w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"

function Party({ label, party }: { label: string; party: PartyRef | null }) {
  return (
    <div className="min-w-0 rounded-lg border bg-muted/30 p-3">
      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{label}</p>
      {party ? (
        <>
          <p className="truncate font-medium">{party.display_name}</p>
          <p className="font-mono text-xs text-muted-foreground">
            {party.customer_id} · {humanize(party.status)}
          </p>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">None</p>
      )}
    </div>
  )
}

function CaseCard({ item, onDecide }: { item: IdentityCase; onDecide: (c: IdentityCase, d: "approve" | "reject") => void }) {
  return (
    <li className="grid gap-3 rounded-xl border bg-card p-4" data-case-id={item.case_id}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">
            Case {item.case_id}: {humanize(item.reason)}
          </p>
          <p className="text-xs text-muted-foreground">
            {humanize(item.source_system)} record <span className="font-mono">{item.source_customer_key}</span> · opened {formatDateTime(item.opened_at)}
            {item.held_records > 0 && ` · ${String(item.held_records)} record${item.held_records === 1 ? "" : "s"} held`}
          </p>
        </div>
        {item.status === "open" && (
          <div className="flex gap-2">
            <Button size="sm" onClick={() => { onDecide(item, "approve") }}>
              <Check /> Approve link
            </Button>
            <Button size="sm" variant="outline" onClick={() => { onDecide(item, "reject") }}>
              <X /> Reject
            </Button>
          </div>
        )}
      </div>
      <div className="grid items-center gap-2 sm:grid-cols-[1fr_auto_1fr]">
        <Party label="Proposed match" party={item.candidate} />
        <ArrowRight aria-hidden className="mx-auto hidden size-4 text-muted-foreground sm:block" />
        <Party label="Currently linked to" party={item.current} />
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span className="text-muted-foreground">Matched on:</span>
        {item.matched_attributes.length === 0 ? (
          <span className="text-muted-foreground">nothing that links automatically</span>
        ) : (
          item.matched_attributes.map((a) => (
            <Badge key={a} variant="outline">
              {humanize(a)}
            </Badge>
          ))
        )}
        {item.rule && <span className="text-muted-foreground">· rule {item.rule}</span>}
      </div>
      {item.decision_note && <p className="text-sm text-muted-foreground">Note: {item.decision_note}</p>}
    </li>
  )
}

function DecideDialog({ target, onClose }: { target: { item: IdentityCase; decision: "approve" | "reject" } | null; onClose: () => void }) {
  const [note, setNote] = useState("")
  const decide = useDecideCase()
  const approve = target?.decision === "approve"
  return (
    <FormDialog open={target !== null} title={approve ? "Approve identity link" : "Reject identity link"} onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!target) return
          decide.mutate({ id: target.item.case_id, body: { decision: target.decision, note: note || null } }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          {approve
            ? "The worker links the source record to the candidate customer and releases any held records. A merge never deletes data and can be split later."
            : "The source record stays unlinked to the candidate. Held records stay held until a new decision."}
        </p>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Note (kept in the audit record)</span>
          <textarea className={cn(control, "h-20")} maxLength={500} required={!approve} value={note} onChange={(e) => { setNote(e.target.value) }} />
        </label>
        {decide.isError && <p className="text-sm text-destructive">{decide.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant={approve ? "default" : "destructive"} disabled={decide.isPending}>
            {approve ? "Approve" : "Reject"}
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

function SplitDialog({ merge, onClose }: { merge: Merge | null; onClose: () => void }) {
  const split = useSplitMerge()
  return (
    <FormDialog open={merge !== null} title="Split merge" onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (merge) split.mutate(merge.merge_id, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          Restore <span className="font-medium">{merge?.merged.display_name}</span> as a separate customer from{" "}
          <span className="font-medium">{merge?.survivor.display_name}</span>. The worker applies the split; history is kept.
        </p>
        {split.isError && <p className="text-sm text-destructive">{split.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="destructive" disabled={split.isPending}>
            Request split
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

function MergesTable({ onSplit }: { onSplit: (m: Merge) => void }) {
  const merges = useMerges(true)
  if (merges.isError) return <ErrorState message={merges.error.message} />
  if (merges.isPending) return <LoadingBlock label="Loading merges" rows={3} />
  if (merges.data.length === 0) return <EmptyState title="No merges">Approved identity links that merged two customers appear here.</EmptyState>
  return (
    <div className="rounded-xl border bg-card">
      <Table data-testid="merge-table">
        <TableCaption className="pb-3">Merges keep both records; a split restores the merged customer.</TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Kept customer</TableHead>
            <TableHead scope="col">Merged into it</TableHead>
            <TableHead scope="col">Case</TableHead>
            <TableHead scope="col">Merged</TableHead>
            <TableHead scope="col">Split</TableHead>
            <TableHead scope="col">
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {merges.data.map((m) => (
            <TableRow key={m.merge_id}>
              <TableCell>
                {m.survivor.display_name}
                <span className="block font-mono text-xs text-muted-foreground">{m.survivor.customer_id}</span>
              </TableCell>
              <TableCell>
                {m.merged.display_name}
                <span className="block font-mono text-xs text-muted-foreground">{m.merged.customer_id}</span>
              </TableCell>
              <TableCell className="tabular">{m.case_id}</TableCell>
              <TableCell className="text-xs">{formatDateTime(m.merged_at)}</TableCell>
              <TableCell className="text-xs">{m.split_at ? formatDateTime(m.split_at) : "—"}</TableCell>
              <TableCell className="text-right">
                {!m.split_at && (
                  <Button size="sm" variant="outline" onClick={() => { onSplit(m) }}>
                    <Split /> Split
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function CaseList({ status, onDecide }: { status: CaseStatus; onDecide: (c: IdentityCase, d: "approve" | "reject") => void }) {
  const cases = useIdentityCases(status)
  if (cases.isError) return <ErrorState message={cases.error.message} />
  if (cases.isPending) return <LoadingBlock label="Loading identity cases" rows={3} />
  if (cases.data.length === 0)
    return <EmptyState title="No cases">{status === "open" ? "Every source record is linked or decided." : "No cases with this status."}</EmptyState>
  return (
    <ul className="grid gap-3" aria-label="Identity cases" data-testid="identity-cases">
      {cases.data.map((c) => (
        <CaseCard key={c.case_id} item={c} onDecide={onDecide} />
      ))}
    </ul>
  )
}

/** Identity review for compliance (CORE-02): source records that matched only partly, or
 * conflicted with an existing link, wait here. Decisions are recorded and the worker applies
 * them; nothing links on a name alone. */
export function IdentityPage() {
  const [params, setParams] = useSearchParams()
  const tab = TABS.find((t) => t.id === params.get("tab"))?.id ?? "open"
  const [deciding, setDeciding] = useState<{ item: IdentityCase; decision: "approve" | "reject" } | null>(null)
  const [splitting, setSplitting] = useState<Merge | null>(null)

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Identity review"
        description="Source records the matcher could not link with certainty. Exact national ID and date of birth link automatically; partial matches wait for a decision here."
      />
      <div role="tablist" aria-label="Identity views" className="flex flex-wrap gap-1 border-b">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={t.id === tab}
            onClick={() => { setParams({ tab: t.id }, { replace: true }) }}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm",
              t.id === tab ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === "merges" ? (
        <MergesTable onSplit={setSplitting} />
      ) : (
        <CaseList status={tab} onDecide={(item, decision) => { setDeciding({ item, decision }) }} />
      )}
      <DecideDialog key={`decide-${String(deciding?.item.case_id)}-${String(deciding?.decision)}`} target={deciding} onClose={() => { setDeciding(null) }} />
      <SplitDialog key={`split-${String(splitting?.merge_id)}`} merge={splitting} onClose={() => { setSplitting(null) }} />
    </div>
  )
}
