import { Archive, CalendarCheck, CircleCheck, Clock3, Coins, Download, Inbox, Landmark, RefreshCw, Target, WalletCards } from "lucide-react"
import { useState } from "react"

import type { CaseCloseIn, Tracking, TrackingCaseOut } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { newIdempotencyKey } from "../lib/actions"
import { formatDate, formatMoney } from "../lib/format"
import {
  CASE_OUTCOMES,
  CASE_STATUS,
  FEEDBACK_REASONS,
  TARGET_STATE,
  downloadSnapshot,
  lastCompletedMonth,
  totalsCaveat,
  useCloseCase,
  useDeferCase,
  useMonthlyReview,
  useRecordTarget,
  useRefreshTracking,
  useTracking,
  useTrackingHealth,
  useWithdrawTarget,
} from "../lib/tracking"

const FIELD =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"

function TargetDialog({ customerId, view, onClose }: { customerId: string; view: Tracking; onClose: () => void }) {
  const record = useRecordTarget(customerId)
  const [key] = useState(newIdempotencyKey)
  const held = view.positions.map((p) => ({ key: p.instrument_key, name: p.name }))
  const [instrument, setInstrument] = useState(held[0]?.key ?? "")
  const [direction, setDirection] = useState<"above" | "below">("above")
  const [amount, setAmount] = useState("")
  const [statedOn, setStatedOn] = useState(new Date().toISOString().slice(0, 10))
  const [note, setNote] = useState("")
  const minor = Math.round(Number(amount) * 100)
  return (
    <form
      className="grid gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        record.mutate(
          { key, body: { instrument_key: instrument, direction, target_minor: minor, stated_on: statedOn, note: note || null } },
          { onSuccess: onClose },
        )
      }}
    >
      <p className="text-sm text-muted-foreground">
        A price the customer told you they care about. Finwoven only raises a question when a fresh price crosses it; it never
        suggests buying or selling.
      </p>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Holding</span>
        <select className={FIELD} value={instrument} onChange={(e) => { setInstrument(e.target.value) }}>
          {held.map((h) => (
            <option key={h.key} value={h.key}>
              {h.name}
            </option>
          ))}
        </select>
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">When the price is</span>
          <select className={FIELD} value={direction} onChange={(e) => { setDirection(e.target.value as "above" | "below") }}>
            <option value="above">at or above</option>
            <option value="below">at or below</option>
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Price ({view.currency})</span>
          <Input required inputMode="decimal" value={amount} onChange={(e) => { setAmount(e.target.value) }} />
        </label>
      </div>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Customer said this on</span>
        <Input type="date" required value={statedOn} onChange={(e) => { setStatedOn(e.target.value) }} />
      </label>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Note (optional)</span>
        <Input maxLength={300} value={note} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      {record.isError && <p className="text-sm text-destructive">{record.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={record.isPending || !instrument || !(minor > 0)}>
          Save target
        </Button>
      </div>
    </form>
  )
}

function CloseDialog({ item, onClose }: { item: TrackingCaseOut; onClose: () => void }) {
  const close = useCloseCase()
  const [outcome, setOutcome] = useState<CaseCloseIn["outcome"]>("resolved")
  const [note, setNote] = useState("")
  const [reason, setReason] = useState<CaseCloseIn["feedback_reason"]>(null)
  const useful = reason === null ? null : reason === "accurate" ? "useful" : "not_useful"
  return (
    <form
      className="grid gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        close.mutate(
          { caseId: item.case_id, body: { outcome, note, feedback: useful, feedback_reason: reason } },
          { onSuccess: onClose },
        )
      }}
    >
      <p className="text-sm">{item.question}</p>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Outcome</span>
        <select className={FIELD} value={outcome} onChange={(e) => { setOutcome(e.target.value as CaseCloseIn["outcome"]) }}>
          {CASE_OUTCOMES.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">What happened</span>
        <Input required maxLength={500} value={note} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Was the question useful? (optional)</span>
        <select
          className={FIELD}
          value={reason ?? ""}
          onChange={(e) => { setReason((e.target.value || null) as CaseCloseIn["feedback_reason"]) }}
        >
          <option value="">No feedback</option>
          {FEEDBACK_REASONS.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </select>
      </label>
      {close.isError && <p className="text-sm text-destructive">{close.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={close.isPending || !note.trim()}>
          Close case
        </Button>
      </div>
    </form>
  )
}

function DeferDialog({ item, onClose }: { item: TrackingCaseOut; onClose: () => void }) {
  const defer = useDeferCase()
  const [until, setUntil] = useState("")
  const [note, setNote] = useState("")
  return (
    <form
      className="grid gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        defer.mutate({ caseId: item.case_id, body: { until, note } }, { onSuccess: onClose })
      }}
    >
      <p className="text-sm">{item.question}</p>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Ask again on</span>
        <Input type="date" required value={until} onChange={(e) => { setUntil(e.target.value) }} />
      </label>
      <label className="grid gap-1 text-sm">
        <span className="text-muted-foreground">Why wait</span>
        <Input required maxLength={500} value={note} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      {defer.isError && <p className="text-sm text-destructive">{defer.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={defer.isPending || !until || !note.trim()}>
          Defer
        </Button>
      </div>
    </form>
  )
}

function Portfolio({ view }: { view: Tracking }) {
  const caveat = totalsCaveat(view.totals)
  return (
    <div className="grid gap-3">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard label="Tracked value" value={formatMoney(view.totals.value_minor, view.currency)} hint={caveat ?? "All holdings priced"} tone={caveat ? "warning" : "default"} icon={WalletCards} />
        <StatCard label="Cost" value={formatMoney(view.totals.cost_minor, view.currency)} icon={Landmark} />
        <StatCard label="Income received" value={formatMoney(view.income_total_minor, view.currency)} hint={`${String(view.income.length)} payments`} icon={Coins} />
      </div>
      {view.positions.length === 0 ? (
        <EmptyState title="No holdings">No broker coverage or no trades received yet.</EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Holdings</caption>
            <thead>
              <tr className="text-left text-muted-foreground">
                <th scope="col" className="py-1 font-medium">Holding</th>
                <th scope="col" className="py-1 pl-4 text-right font-medium">Quantity</th>
                <th scope="col" className="py-1 text-right font-medium">Cost</th>
                <th scope="col" className="py-1 text-right font-medium">Price</th>
                <th scope="col" className="py-1 text-right font-medium">Value</th>
                <th scope="col" className="py-1 pl-6 font-medium">Broker statement</th>
              </tr>
            </thead>
            <tbody>
              {view.positions.map((p) => (
                <tr key={`${p.account}-${p.instrument_key}`} className="border-t">
                  <td className="py-1.5">
                    {p.name}
                    <span className="block text-xs text-muted-foreground">{p.account}</span>
                  </td>
                  <td className="tabular py-1.5 text-right">{p.quantity}</td>
                  <td className="tabular py-1.5 text-right">{formatMoney(p.cost_minor, view.currency)}</td>
                  <td className="tabular py-1.5 text-right">
                    {p.price_minor === null ? "no price" : formatMoney(p.price_minor, view.currency)}
                    <span className="block text-xs text-muted-foreground">
                      {p.price_date ? `${formatDate(p.price_date)}${p.stale ? " (stale)" : ""}` : ""}
                    </span>
                  </td>
                  <td className="tabular py-1.5 text-right">{p.value_minor === null ? "not valued" : formatMoney(p.value_minor, view.currency)}</td>
                  <td className="py-1.5 pl-6">
                    <Badge variant={p.reconciliation === "differs" ? "destructive" : p.reconciliation === "matched" ? "secondary" : "outline"}>
                      {p.reconciliation === "matched" ? "Matches" : p.reconciliation === "differs" ? "Differs" : "Not confirmed"}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {view.coverage.length > 0 && (
        <ul className="flex flex-wrap gap-2 text-xs text-muted-foreground" aria-label="Broker coverage">
          {view.coverage.map((c) => (
            <li key={c.coverage_id} className="rounded-md border px-2 py-1">
              {c.account}: {c.active ? "authorised" : "access ended"} from {formatDate(c.authorised_from)}
              {c.ownership_bps < 10000 ? `, ${String(c.ownership_bps / 100)}% share` : ""}
              {c.synthetic ? " (synthetic)" : ""}
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-muted-foreground">{view.cash_flow.label}</p>
    </div>
  )
}

function Cases({ view, canWrite }: { view: Tracking; canWrite: boolean }) {
  const [closing, setClosing] = useState<TrackingCaseOut | null>(null)
  const [deferring, setDeferring] = useState<TrackingCaseOut | null>(null)
  const open = view.cases.filter((c) => c.status === "open" || c.status === "deferred")
  return (
    <>
      {open.length === 0 ? (
        <EmptyState title="Nothing to review">No open questions from broker data, prices or research.</EmptyState>
      ) : (
        <ul className="grid gap-2" aria-label="Review cases">
          {open.map((c) => (
            <li key={c.case_id} className="rounded-md border px-3 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={c.status === "open" ? "default" : "outline"}>{CASE_STATUS[c.status]}</Badge>
                <span className="font-medium">{c.title}</span>
                <span className="text-xs text-muted-foreground">
                  opened {formatDate(c.opened_at)}
                  {c.deferred_until ? `, ask again ${formatDate(c.deferred_until)}` : ""}
                </span>
              </div>
              <p className="mt-1">{c.question}</p>
              {canWrite && (
                <div className="mt-2 flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => { setClosing(c) }}>
                    Close
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => { setDeferring(c) }}>
                    Defer
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <FormDialog open={closing !== null} title="Close review case" onClose={() => { setClosing(null) }}>
        {closing && <CloseDialog item={closing} onClose={() => { setClosing(null) }} />}
      </FormDialog>
      <FormDialog open={deferring !== null} title="Defer review case" onClose={() => { setDeferring(null) }}>
        {deferring && <DeferDialog item={deferring} onClose={() => { setDeferring(null) }} />}
      </FormDialog>
    </>
  )
}

function Targets({ customerId, view, canWrite }: { customerId: string; view: Tracking; canWrite: boolean }) {
  const withdraw = useWithdrawTarget(customerId)
  if (view.targets.length === 0) return <EmptyState title="No price targets">The customer has not stated any.</EmptyState>
  return (
    <ul className="grid gap-2" aria-label="Price targets">
      {view.targets.map((t) => (
        <li key={t.target_id} className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm">
          <span className="font-medium">{t.name}</span>
          <span>
            {t.direction === "above" ? "at or above" : "at or below"} {formatMoney(t.target_minor, t.currency)}
          </span>
          <Badge variant={t.state === "reached" ? "default" : "outline"}>{TARGET_STATE[t.state]}</Badge>
          <span className="text-xs text-muted-foreground">
            {t.quote_minor === null ? "" : `last ${formatMoney(t.quote_minor, t.currency)} on ${formatDate(t.quote_date ?? "")}`}
          </span>
          {canWrite && (
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              disabled={withdraw.isPending}
              onClick={() => { withdraw.mutate({ key: newIdempotencyKey(), targetId: t.target_id }) }}
            >
              Withdraw
            </Button>
          )}
        </li>
      ))}
    </ul>
  )
}

function Monthly({ customerId, view, canWrite }: { customerId: string; view: Tracking; canWrite: boolean }) {
  const review = useMonthlyReview(customerId)
  const month = lastCompletedMonth(new Date())
  const done = view.monthly.some((m) => m.month_start === month)
  return (
    <div className="grid gap-2">
      {canWrite && !done && (
        <div>
          <Button
            size="sm"
            variant="outline"
            disabled={review.isPending}
            onClick={() => { review.mutate({ key: newIdempotencyKey(), monthStart: month }) }}
          >
            <CalendarCheck aria-hidden />
            Record review for {formatDate(month).replace(/^\d+\s/, "")}
          </Button>
          {review.isError && <p className="mt-1 text-sm text-destructive">{review.error.message}</p>}
        </div>
      )}
      {view.monthly.length === 0 ? (
        <EmptyState title="No monthly reviews">Record one after a month ends.</EmptyState>
      ) : (
        <ul className="grid gap-2" aria-label="Monthly reviews">
          {view.monthly.map((m) => (
            <li key={m.review_id} className="rounded-md border px-3 py-2 text-sm">
              <span className="font-medium">{formatDate(m.month_start)}</span>: opening {formatMoney(m.opening_value_minor, m.currency)},
              closing {formatMoney(m.closing_value_minor, m.currency)}, contributions {formatMoney(m.contributions_minor, m.currency)},
              income {formatMoney(m.income_minor, m.currency)}, market change {formatMoney(m.market_change_minor, m.currency)}
              {m.partial ? " (partial)" : ""}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Broker-fed portfolio tracking for one customer: holdings, income, targets and review questions. */
export function TrackingSections({ customerId, canWrite }: { customerId: string; canWrite: boolean }) {
  const q = useTracking(customerId)
  const refresh = useRefreshTracking(customerId)
  const [targetOpen, setTargetOpen] = useState(false)
  const [downloadError, setDownloadError] = useState<string | null>(null)
  if (q.isError) return <ErrorState message={q.error.message} />
  if (q.isPending) return <LoadingBlock label="Loading wealth tracking" rows={3} />
  const view = q.data
  return (
    <>
      <Section
        title="Tracked portfolio"
        description={`As of ${formatDate(view.as_of)}. ${view.label}`}
        actions={
          <div className="flex gap-2">
            {canWrite && (
              <Button size="sm" variant="outline" disabled={refresh.isPending} onClick={() => { refresh.mutate(newIdempotencyKey()) }}>
                <RefreshCw aria-hidden />
                Refresh
              </Button>
            )}
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setDownloadError(null)
                downloadSnapshot(customerId).catch((e: unknown) => { setDownloadError(e instanceof Error ? e.message : "Download failed.") })
              }}
            >
              <Download aria-hidden />
              Download snapshot
            </Button>
          </div>
        }
      >
        {downloadError && <ErrorState message={downloadError} />}
        <Portfolio view={view} />
      </Section>
      <Section title="Review questions" description="Raised by broker data, prices and approved research. Each needs a person to close it.">
        {view.questions.length > 0 && (
          <ul className="mb-3 list-disc pl-5 text-sm text-muted-foreground">
            {view.questions.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        )}
        <Cases view={view} canWrite={canWrite} />
      </Section>
      <Section
        title="Price targets"
        description="Prices the customer stated. Stale prices never raise an alert."
        actions={
          canWrite && view.positions.length > 0 ? (
            <Button size="sm" variant="outline" onClick={() => { setTargetOpen(true) }}>
              <Target aria-hidden />
              Add target
            </Button>
          ) : undefined
        }
      >
        <Targets customerId={customerId} view={view} canWrite={canWrite} />
      </Section>
      <Section title="Monthly reviews" description="Completed calendar months only; partial when prices are missing.">
        <Monthly customerId={customerId} view={view} canWrite={canWrite} />
      </Section>
      <FormDialog open={targetOpen} title="Add price target" onClose={() => { setTargetOpen(false) }}>
        {targetOpen && <TargetDialog customerId={customerId} view={view} onClose={() => { setTargetOpen(false) }} />}
      </FormDialog>
    </>
  )
}

/** Manager and compliance view of how tracking questions are handled across the institution. */
export function TrackingHealthCard({ enabled }: { enabled: boolean }) {
  const q = useTrackingHealth(enabled)
  if (!enabled) return null
  if (q.isError) return <ErrorState message={q.error.message} />
  if (q.isPending) return <LoadingBlock label="Loading tracking health" rows={1} />
  const h = q.data
  return (
    <Section title="Tracking health" description={h.note}>
      <div className="grid gap-3 sm:grid-cols-4">
        <StatCard label="Open review cases" value={h.open_total} icon={Inbox} />
        <StatCard label="Closed in 30 days" value={h.closed_last_30_days} hint={`${String(h.no_action_last_30_days)} no action`} icon={CircleCheck} />
        <StatCard label="Stale prices" value={h.stale_price_instruments} tone={h.stale_price_instruments > 0 ? "warning" : "default"} icon={Clock3} />
        <StatCard label="Quarantined deliveries" value={h.quarantined_deliveries_last_30_days} icon={Archive} />
      </div>
    </Section>
  )
}
