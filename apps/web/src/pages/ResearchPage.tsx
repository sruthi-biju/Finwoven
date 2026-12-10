import { CircleAlert, FlaskConical, History } from "lucide-react"
import { useState, type ReactNode, type SyntheticEvent } from "react"
import { NavLink, useParams, useSearchParams } from "react-router"

import type { Dossier, EventOut, Projection, SectorSummary, SentimentSection, Series } from "../client"
import { Donut, TrendChart } from "../components/charts"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { formatDate, formatDateTime, humanize } from "../lib/format"
import {
  bpsToPercent,
  metricValue,
  STATUS_TEXT,
  useDossier,
  useSectors,
  type AsOf,
  type SectionStatus,
  unitLabel,
} from "../lib/research"
import { cn } from "../lib/utils"

const STATUS_STYLE: Record<SectionStatus, string> = {
  ok: "border-success/40 bg-success/10 text-success",
  stale: "border-warning/40 bg-warning/10 text-warning",
  blocked: "border-destructive/40 bg-destructive/10 text-destructive",
  suppressed: "border-warning/40 bg-warning/10 text-warning",
  empty: "text-muted-foreground",
  none: "text-muted-foreground",
}

function StatusBadge({ status }: { status: SectionStatus }) {
  return (
    <Badge variant="outline" className={STATUS_STYLE[status]} title={STATUS_TEXT[status]}>
      {status === "ok" ? "Current" : humanize(status)}
    </Badge>
  )
}

function SyntheticBadge() {
  return (
    <Badge variant="outline" className="border-info/40 bg-info/10 text-info">
      <FlaskConical aria-hidden className="size-3" />
      Synthetic research fixture
    </Badge>
  )
}

/** Flags like "sentiment_suppressed" read as "Sentiment suppressed". */
function flagText(flag: string): string {
  return humanize(flag)
}

function SectorList({ sectors, active }: { sectors: SectorSummary[]; active: string | undefined }) {
  const byParent = new Map<string | null, SectorSummary[]>()
  for (const s of sectors) byParent.set(s.parent_key, [...(byParent.get(s.parent_key) ?? []), s])
  const top = byParent.get(null) ?? []
  const item = (s: SectorSummary, child = false) => (
    <li key={s.sector_key}>
      <NavLink
        to={`/research/${s.sector_key}`}
        aria-current={s.sector_key === active ? "page" : undefined}
        className={cn(
          "block rounded-md border px-3 py-2 text-sm transition-colors",
          child && "ml-4",
          s.sector_key === active ? "border-primary bg-accent" : "border-transparent hover:bg-muted",
        )}
      >
        <span className="flex items-center justify-between gap-2">
          <span className="font-medium">{s.name}</span>
          <span className="text-xs text-muted-foreground">{s.issuers} issuers</span>
        </span>
        {s.flags.length > 0 && (
          <span className="mt-1 flex flex-wrap gap-1">
            {s.flags.map((f) => (
              <Badge key={f} variant="outline" className="border-warning/40 bg-warning/10 text-[11px] text-warning">
                {flagText(f)}
              </Badge>
            ))}
          </span>
        )}
      </NavLink>
    </li>
  )
  return (
    <nav aria-label="Sectors">
      <ul className="grid gap-1">
        {top.map((s) => [item(s), ...(byParent.get(s.sector_key) ?? []).map((c) => item(c, true))])}
      </ul>
    </nav>
  )
}

function AsOfControls({ asOf, onChange }: { asOf: AsOf; onChange: (next: AsOf) => void }) {
  const [validAt, setValidAt] = useState(asOf.validAt ?? "")
  const [knownAt, setKnownAt] = useState(asOf.knownAt?.slice(0, 16) ?? "")
  function submit(e: SyntheticEvent) {
    e.preventDefault()
    onChange({ validAt: validAt || undefined, knownAt: knownAt ? `${knownAt}:00Z` : undefined })
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2" aria-label="View the dossier as of a date">
      <label className="grid gap-1 text-xs">
        <span className="text-muted-foreground">Business date</span>
        <Input type="date" value={validAt} onChange={(e) => { setValidAt(e.target.value) }} className="w-40" />
      </label>
      <label className="grid gap-1 text-xs">
        <span className="text-muted-foreground">As known at (UTC)</span>
        <Input type="datetime-local" value={knownAt} onChange={(e) => { setKnownAt(e.target.value) }} className="w-52" />
      </label>
      <Button type="submit" size="sm" variant="outline">
        <History />
        Replay
      </Button>
      {(asOf.validAt ?? asOf.knownAt) && (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          onClick={() => {
            setValidAt("")
            setKnownAt("")
            onChange({})
          }}
        >
          Now
        </Button>
      )}
    </form>
  )
}

function Banner({ dossier }: { dossier: Dossier }) {
  if (dossier.flags.length === 0) return null
  return (
    <div role="status" className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning/5 p-4 text-sm">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-warning" />
      <div>
        <p className="font-medium">Some research cannot support a recommendation on this date</p>
        <ul className="mt-1 list-disc pl-5 text-muted-foreground">
          {dossier.flags.map((f) => (
            <li key={f}>{flagText(f)}</li>
          ))}
        </ul>
      </div>
    </div>
  )
}

function SeriesTable({ series }: { series: Series }) {
  const unit = unitLabel(series.unit, series.currency)
  const minorDigits = series.unit === "currency_minor" && series.currency
    ? new Intl.NumberFormat("en", { style: "currency", currency: series.currency }).resolvedOptions().maximumFractionDigits ?? 2
    : 0
  const observations = series.points.filter((point) => point.usable).map((point) => ({
    at: Date.parse(point.period_end),
    label: formatDate(point.period_end),
    value: Number(point.value) / (10 ** minorDigits),
    display: metricValue(point.value, series.unit, series.currency),
  }))
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <p className="font-medium">
            {humanize(series.metric_name)} <span className="text-xs text-muted-foreground">· {series.geography} · {unit}</span>
          </p>
          <p className="text-xs text-muted-foreground">{series.definition}</p>
        </div>
        <div className="text-right">
          <p className="tabular font-semibold">{bpsToPercent(series.growth.value_bps)} a year</p>
          <p className="max-w-64 text-xs text-muted-foreground">
            {series.growth.value_bps === null
              ? `Growth not shown: ${series.growth.reason ?? "insufficient data"}`
              : `${formatDate(series.growth.from_period_end)} to ${formatDate(series.growth.to_period_end)}. ${series.growth.label}`}
          </p>
        </div>
      </div>
      {observations.length > 1 && (
        <div className="mb-1 rounded-xl border bg-background/55 p-3">
          <p className="mb-2 text-xs font-semibold text-muted-foreground">Verified observations · {unit}</p>
          <TrendChart points={observations} title={`${humanize(series.metric_name)} verified observations in ${unit}`} table={false} />
        </div>
      )}
      <Table aria-label={`${humanize(series.metric_name)} history`} className="[&_td]:whitespace-normal">
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Period</TableHead>
            <TableHead scope="col" className="text-right">Value</TableHead>
            <TableHead scope="col">Released</TableHead>
            <TableHead scope="col">Source</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {series.points.map((p) => (
            <TableRow key={p.version_id} className={cn(!p.usable && "text-muted-foreground")}>
              <TableCell className="text-xs">
                {formatDate(p.period_start)} – {formatDate(p.period_end)}
              </TableCell>
              <TableCell className="tabular text-right font-medium">{metricValue(p.value, series.unit, series.currency)}</TableCell>
              <TableCell className="text-xs">{formatDate(p.released_on)}</TableCell>
              <TableCell className="text-xs">
                {p.source}
                {!p.usable && <span className="ml-1 text-destructive">(not verified for this date)</span>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function ProjectionTable({ items, label }: { items: Projection[]; label: string }) {
  return (
    <Table aria-label={label} className="[&_td]:whitespace-normal [&_th]:whitespace-normal">
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Metric</TableHead>
          <TableHead scope="col">Target period</TableHead>
          <TableHead scope="col" className="text-right">Value</TableHead>
          <TableHead scope="col" className="text-right">Range</TableHead>
          <TableHead scope="col">Issued</TableHead>
          <TableHead scope="col">Method and assumptions</TableHead>
          <TableHead scope="col" className="text-right">Realized</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((p) => (
          <TableRow key={p.version_id} className={cn(!p.usable && "text-muted-foreground")}>
            <TableCell className="text-xs">
              {humanize(p.metric_name)}
              <span className="block text-muted-foreground">{p.geography} · {unitLabel(p.unit, p.currency)}</span>
            </TableCell>
            <TableCell className="text-xs">
              {formatDate(p.target_start)} – {formatDate(p.target_end)}
            </TableCell>
            <TableCell className="tabular text-right font-medium">{metricValue(p.value, p.unit, p.currency)}</TableCell>
            <TableCell className="tabular text-right text-xs">
              {p.value_low || p.value_high ? `${metricValue(p.value_low, p.unit, p.currency)} – ${metricValue(p.value_high, p.unit, p.currency)}` : "—"}
            </TableCell>
            <TableCell className="text-xs">
              {formatDate(p.issued_at)}
              {p.stale && <span className="block text-warning">Stale</span>}
              <span className="block text-muted-foreground">{p.source}</span>
            </TableCell>
            <TableCell className="max-w-72 text-xs whitespace-normal">
              {p.method && <span className="block font-medium">{p.method}</span>}
              {p.assumptions ?? "—"}
            </TableCell>
            <TableCell className="tabular text-right text-xs">
              {p.realized ? (
                <>
                  {metricValue(p.realized.actual, p.unit, p.currency)}
                  <span className="block text-muted-foreground">error {metricValue(p.realized.error, p.unit, p.currency)}</span>
                </>
              ) : (
                <span className="text-muted-foreground">Not yet</span>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

const REVIEW_TEXT: Record<EventOut["review"], string> = {
  approved: "Reviewed",
  rejected: "Rejected in review",
  awaiting_review: "Awaiting compliance review",
  not_required: "No review needed",
}

function EventCard({ event }: { event: EventOut }) {
  return (
    <li className="rounded-lg border p-3" data-testid="market-event">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">{event.title}</p>
          <p className="text-xs text-muted-foreground">
            {humanize(event.event_type)} · {event.source} · published {formatDateTime(event.published_at)}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          <Badge variant="outline">{humanize(event.stage)}</Badge>
          {event.event_type === "policy" && (
            <Badge
              variant="outline"
              className={event.in_force ? "border-success/40 bg-success/10 text-success" : "text-muted-foreground"}
            >
              {event.in_force ? "In force" : "Not in force"}
            </Badge>
          )}
          {event.material && (
            <Badge
              variant="outline"
              className={cn(
                event.review === "approved" && "border-success/40 bg-success/10 text-success",
                event.review === "awaiting_review" && "border-warning/40 bg-warning/10 text-warning",
                event.review === "rejected" && "border-destructive/40 bg-destructive/10 text-destructive",
              )}
            >
              {REVIEW_TEXT[event.review]}
            </Badge>
          )}
        </div>
      </div>
      <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">Possible impact</dt>
        <dd>
          {humanize(event.impact.direction)} over the {humanize(event.impact.horizon).toLowerCase()}, {event.impact.confidence} confidence.{" "}
          <span className="text-muted-foreground">{event.impact.label}</span>
        </dd>
        {event.impact.mechanism && (
          <>
            <dt className="text-muted-foreground">Mechanism</dt>
            <dd>{event.impact.mechanism}</dd>
          </>
        )}
        {event.impact.counterevidence && (
          <>
            <dt className="text-muted-foreground">Counterevidence</dt>
            <dd>{event.impact.counterevidence}</dd>
          </>
        )}
        {event.effective_on && (
          <>
            <dt className="text-muted-foreground">Effective</dt>
            <dd>{formatDate(event.effective_on)}</dd>
          </>
        )}
        {event.stages.length > 1 && (
          <>
            <dt className="text-muted-foreground">Stages</dt>
            <dd>
              <ol className="flex flex-wrap gap-x-2">
                {event.stages.map((s, i) => (
                  <li key={`${s.stage}-${s.published_at}`}>
                    {i > 0 && <span aria-hidden className="mr-2 text-muted-foreground">→</span>}
                    {humanize(s.stage)} <span className="text-muted-foreground">({formatDate(s.published_at)})</span>
                  </li>
                ))}
              </ol>
            </dd>
          </>
        )}
      </dl>
      {!event.usable && (
        <p className="mt-2 text-xs text-warning">Not usable in recommendations until it passes review and its source is verified.</p>
      )}
    </li>
  )
}

function SentimentCard({ s }: { s: SentimentSection }) {
  if (s.status === "none") return <p className="text-sm text-muted-foreground">No sentiment window for this date.</p>
  const classified = s.classified ?? 0
  return (
    <div className="grid gap-3">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard
          label="Sentiment index"
          value={s.index_bps === null || s.index_bps === undefined ? "Hidden" : bpsToPercent(s.index_bps)}
          hint={s.index_bps === null || s.index_bps === undefined ? `Sample ${String(classified)} is below ${String(s.minimum_sample ?? "")}` : "Positive minus negative, of classified"}
          tone={s.status === "ok" ? "info" : "warning"}
        />
        <StatCard label="Classified mentions" value={classified} hint={`Minimum ${String(s.minimum_sample ?? "—")}`} />
        <StatCard
          label="Coverage"
          value={bpsToPercent(s.language_coverage_bps, false)}
          hint={`${String(s.distinct_sources ?? 0)} sources · ${(s.languages ?? []).join(", ") || "—"}`}
        />
      </div>
      {classified > 0 && s.positive != null && s.neutral != null && s.negative != null && (
        <div className="rounded-xl border bg-background/55 p-4">
          <Donut title="Mix of classified mentions" total={classified} centreLabel="classified mentions" slices={[
            { key: "positive", label: "Positive", value: s.positive, tone: "text-success" },
            { key: "neutral", label: "Neutral", value: s.neutral, tone: "text-muted-foreground" },
            { key: "negative", label: "Negative", value: s.negative, tone: "text-destructive" },
          ]} />
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        Window {formatDate(s.window_start)} – {formatDate(s.window_end)} · {s.positive ?? 0} positive, {s.neutral ?? 0} neutral,{" "}
        {s.negative ?? 0} negative, {s.unclassified ?? 0} unclassified, {s.spam_removed ?? 0} spam removed · {s.source ?? "—"}.{" "}
        {s.label}
      </p>
    </div>
  )
}

function DossierSection({ title, status, description, children }: { title: string; status: SectionStatus; description?: ReactNode; children: ReactNode }) {
  return (
    <Section
      title={title}
      description={description}
      actions={
        <span className="flex items-center gap-2">
          <StatusBadge status={status} />
          {status !== "ok" && <span className="sr-only">{STATUS_TEXT[status]}</span>}
        </span>
      }
    >
      {children}
    </Section>
  )
}

function DossierView({ sectorKey }: { sectorKey: string }) {
  const [params, setParams] = useSearchParams()
  const asOf: AsOf = { validAt: params.get("valid_at") ?? undefined, knownAt: params.get("known_at") ?? undefined }
  const dossier = useDossier(sectorKey, asOf)
  const d = dossier.data

  function onAsOf(next: AsOf) {
    const p: Record<string, string> = {}
    if (next.validAt) p.valid_at = next.validAt
    if (next.knownAt) p.known_at = next.knownAt
    setParams(p, { replace: true })
  }

  return (
    <div className="grid min-w-0 gap-4">
      <PageHeader
        title={d?.name ?? "Sector dossier"}
        description={d ? `Business date ${formatDate(d.valid_at)}, as known at ${formatDateTime(d.known_at)}` : undefined}
        actions={<AsOfControls key={`${asOf.validAt ?? ""}|${asOf.knownAt ?? ""}`} asOf={asOf} onChange={onAsOf} />}
      />
      {dossier.isError && <ErrorState message={dossier.error.message} />}
      {dossier.isPending && <LoadingBlock label="Loading the dossier" rows={6} />}
      {d && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            {d.synthetic && <SyntheticBadge />}
            <span>{d.disclaimer}</span>
          </div>
          <Banner dossier={d} />
          <DossierSection
            title="Historical data"
            status={d.historical.status}
            description="Published figures, by release date. Growth is sector output growth, not an investor return."
          >
            {d.historical.series.length === 0 ? (
              <p className="text-sm text-muted-foreground">No historical figures for this date.</p>
            ) : (
              <div className="grid gap-6">
                {d.historical.series.map((s) => (
                  <SeriesTable key={`${s.metric_name}-${s.geography}-${s.unit}`} series={s} />
                ))}
              </div>
            )}
          </DossierSection>
          <DossierSection
            title="Forecasts"
            status={d.forecasts.status}
            description="Third-party projections with their stated method and assumptions. A forecast is not a fact."
          >
            {d.forecasts.items.length === 0 ? (
              <p className="text-sm text-muted-foreground">No forecasts for this date.</p>
            ) : (
              <ProjectionTable items={d.forecasts.items} label="Forecasts" />
            )}
          </DossierSection>
          <DossierSection title="Assumptions" status={d.assumptions.status} description="Scenario inputs stated by a source. They are not predictions.">
            {d.assumptions.items.length === 0 ? (
              <p className="text-sm text-muted-foreground">No assumptions for this date.</p>
            ) : (
              <ProjectionTable items={d.assumptions.items} label="Assumptions" />
            )}
          </DossierSection>
          <DossierSection
            title="Events and policy"
            status={d.events.status}
            description={
              d.events.awaiting_review > 0
                ? `${String(d.events.awaiting_review)} material event(s) awaiting compliance review.`
                : "Dated events with their stage. Proposed policy is never treated as in force."
            }
          >
            {d.events.items.length === 0 ? (
              <p className="text-sm text-muted-foreground">No events for this date.</p>
            ) : (
              <ul className="grid gap-2">
                {d.events.items.map((e) => (
                  <EventCard key={e.version_id} event={e} />
                ))}
              </ul>
            )}
          </DossierSection>
          <DossierSection title="Public sentiment" status={d.sentiment.status} description="Aggregate only, never linked to a customer.">
            <SentimentCard s={d.sentiment} />
          </DossierSection>
          <p className="text-xs text-muted-foreground">
            Policy: sentiment minimum {String(d.policy.min_sentiment_sample)}, historical stale after{" "}
            {String(d.policy.historical_stale_days)} days, forecasts after {String(d.policy.forecast_stale_days)} days,
            sentiment after {String(d.policy.sentiment_stale_days)} days ({String(d.policy.basis)}).
          </p>
        </>
      )}
    </div>
  )
}

/** Sector research hub: sector list with freshness flags, and a dated dossier per sector. */
export function ResearchPage() {
  const { sectorKey } = useParams()
  const sectors = useSectors()
  const first = sectors.data?.[0]?.sector_key
  const active = sectorKey ?? first
  return (
    <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
      <aside className="grid content-start gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Sector research</h1>
          <p className="mt-1 text-xs text-muted-foreground">Synthetic research fixtures for discovery and education. Not advice.</p>
        </div>
        {sectors.isError && <ErrorState message={sectors.error.message} />}
        {sectors.isPending && <LoadingBlock label="Loading sectors" rows={6} />}
        {sectors.data && <SectorList sectors={sectors.data} active={active} />}
      </aside>
      {sectors.data?.length === 0 && (
        <EmptyState title="No research loaded">Run the research seed step to load the synthetic research fixtures.</EmptyState>
      )}
      {active && <DossierView key={active} sectorKey={active} />}
    </div>
  )
}
