import { Check, X } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"

import type { ReviewItem } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { formatDateTime, humanize } from "../lib/format"
import { useResearchReview, useResearchSources, useReviewEvent } from "../lib/research"

type Decision = "approved" | "rejected"

function ReviewDialog({ item, decision, onClose }: { item: ReviewItem | null; decision: Decision; onClose: () => void }) {
  const review = useReviewEvent()
  const [note, setNote] = useState("")
  return (
    <FormDialog open={item !== null} title={decision === "approved" ? "Approve market event" : "Reject market event"} onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (item) review.mutate({ versionId: item.version_id, body: { decision, note: note || null } }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          {decision === "approved"
            ? "Approving lets this event appear as usable research in sector dossiers. It does not make the event a recommendation."
            : "Rejecting keeps the event visible for context but never usable in recommendations."}{" "}
          A later stage of the same event needs its own review.
        </p>
        <p className="rounded-md border bg-muted/40 px-3 py-2 text-sm font-medium">{item?.title}</p>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Note (kept in the audit record)</span>
          <textarea
            required={decision === "rejected"}
            maxLength={500}
            value={note}
            onChange={(e) => { setNote(e.target.value) }}
            className="h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          />
        </label>
        {review.isError && <p className="text-sm text-destructive">{review.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant={decision === "approved" ? "default" : "destructive"} disabled={review.isPending}>
            {decision === "approved" ? "Approve" : "Reject"}
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

/** Compliance queue for material market events, and the registered research sources with
 * their rights and delivery counts. */
export function ResearchReviewPage() {
  const queue = useResearchReview()
  const sources = useResearchSources()
  const [pending, setPending] = useState<{ item: ReviewItem; decision: Decision } | null>(null)

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Research review"
        description="Material market events need a compliance decision before a dossier treats them as usable. Synthetic research fixtures, not advice."
      />
      {queue.isError && <ErrorState message={queue.error.message} />}
      {queue.isPending && <LoadingBlock label="Loading the review queue" rows={3} />}
      {queue.data && (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <StatCard label="Awaiting review" value={queue.data.length} tone={queue.data.length > 0 ? "warning" : "success"} />
            <StatCard label="Sources registered" value={sources.data?.length ?? "—"} tone="info" />
            <StatCard label="Records rejected at intake" value={sources.data?.reduce((n, s) => n + s.rejected, 0) ?? "—"} hint="Unverified, unmapped or not permitted" />
          </div>
          {queue.data.length === 0 ? (
            <EmptyState title="Nothing to review">Every material event in force has a decision.</EmptyState>
          ) : (
            <Section title="Material events awaiting review">
              <Table data-testid="research-review-table">
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Event</TableHead>
                    <TableHead scope="col">Sector</TableHead>
                    <TableHead scope="col">Stage</TableHead>
                    <TableHead scope="col">Published</TableHead>
                    <TableHead scope="col" className="text-right">Decision</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {queue.data.map((item) => (
                    <TableRow key={item.version_id}>
                      <TableCell className="max-w-96 whitespace-normal">
                        <span className="font-medium">{item.title}</span>
                        <span className="block text-xs text-muted-foreground">
                          {humanize(item.event_type)} · {item.source}
                        </span>
                      </TableCell>
                      <TableCell>
                        <Link to={`/research/${item.sector_key}`} className="text-primary underline-offset-4 hover:underline">
                          {item.sector_key}
                        </Link>
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline">{humanize(item.stage)}</Badge>
                      </TableCell>
                      <TableCell className="text-xs">{formatDateTime(item.published_at)}</TableCell>
                      <TableCell className="text-right">
                        <span className="inline-flex gap-1">
                          <Button size="sm" onClick={() => { setPending({ item, decision: "approved" }) }} aria-label={`Approve ${item.title}`}>
                            <Check />
                            Approve
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => { setPending({ item, decision: "rejected" }) }} aria-label={`Reject ${item.title}`}>
                            <X />
                            Reject
                          </Button>
                        </span>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Section>
          )}
        </>
      )}
      <Section title="Research sources" description="Every record must come from a registered, verified source whose rights allow how it is shown.">
        {sources.isError && <ErrorState message={sources.error.message} />}
        {sources.isPending && <LoadingBlock label="Loading sources" rows={3} />}
        {sources.data && (
          <Table aria-label="Research sources">
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Source</TableHead>
                <TableHead scope="col">Kind</TableHead>
                <TableHead scope="col">Verified</TableHead>
                <TableHead scope="col">Rights</TableHead>
                <TableHead scope="col" className="text-right">Accepted</TableHead>
                <TableHead scope="col" className="text-right">Duplicates</TableHead>
                <TableHead scope="col" className="text-right">Rejected</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sources.data.map((s) => (
                <TableRow key={s.source_key}>
                  <TableCell>
                    <span className="font-medium">{s.name}</span>
                    {s.synthetic && <span className="block text-xs text-muted-foreground">Synthetic</span>}
                  </TableCell>
                  <TableCell className="text-xs">{humanize(s.kind)}</TableCell>
                  <TableCell className="text-xs">
                    {s.verified_at ? formatDateTime(s.verified_at) : <span className="text-destructive">Not verified</span>}
                  </TableCell>
                  <TableCell className="max-w-72 text-xs whitespace-normal">
                    {s.rights_note}
                    <span className="block text-muted-foreground">{s.excerpts_allowed ? "Excerpts allowed" : "No excerpts"}</span>
                  </TableCell>
                  <TableCell className="tabular text-right">{s.accepted}</TableCell>
                  <TableCell className="tabular text-right">{s.duplicates}</TableCell>
                  <TableCell className="tabular text-right">{s.rejected}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
      {pending && <ReviewDialog key={`${String(pending.item.version_id)}-${pending.decision}`} item={pending.item} decision={pending.decision} onClose={() => { setPending(null) }} />}
    </div>
  )
}
