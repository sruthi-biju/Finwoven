import { useMutation, useQuery } from "@tanstack/react-query"
import { AlertTriangle, CheckCircle2, Clock, GitCompare, RotateCcw, X } from "lucide-react"
import { useMemo, useState, type SyntheticEvent } from "react"
import { useSearchParams } from "react-router"

import {
  compareCustomerGraph,
  getCustomerGraph,
  type CustomerGraph,
  type GraphDiff,
  type GraphEdge,
  type GraphNode,
} from "../client"
import { CustomerGraphCanvas } from "../components/CustomerGraphCanvas"
import { GraphTable } from "../components/GraphTable"
import { ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { problemMessage } from "../lib/api"
import { formatDate, formatDateTime, formatMoney, humanize } from "../lib/format"
import {
  KIND_META,
  LENSES,
  graphElements,
  graphRows,
  insightsCiting,
  isoToLocal,
  kindMeta,
  lensNodeIds,
  localToIso,
  type Lens,
} from "../lib/graph"
import { useAuth } from "../lib/auth"
import { useInsights } from "../lib/queries"
import { useTheme } from "../lib/theme"
import { cn } from "../lib/utils"
import { useCustomerId } from "./CustomerPage"

function FreshnessBadge({ graph }: { graph: CustomerGraph }) {
  const f = graph.freshness
  if (f.status === "quarantined")
    return (
      <Badge variant="outline" className="border-destructive/40 text-destructive">
        <AlertTriangle aria-hidden /> A change could not be applied: ask an operator
      </Badge>
    )
  if (f.status === "pending")
    return (
      <Badge variant="outline" className="border-warning/40 text-warning">
        <Clock aria-hidden /> {f.pending_events} change{f.pending_events === 1 ? "" : "s"} queued
        {f.oldest_pending_seconds !== null ? ` (oldest ${String(Math.ceil(f.oldest_pending_seconds / 60))} min)` : ""}
      </Badge>
    )
  return (
    <Badge variant="outline" className="border-success/40 text-success" title={f.last_applied_at ? `Last change applied ${formatDateTime(f.last_applied_at)}` : "Built from the full load"}>
      <CheckCircle2 aria-hidden /> Graph up to date
    </Badge>
  )
}

function Legend({ kinds }: { kinds: string[] }) {
  return (
    <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted-foreground">
      {kinds.map((k) => (
        <li key={k} className="inline-flex items-center gap-1.5">
          <span aria-hidden className={cn("size-2.5 rounded-full", kindMeta(k).swatch)} />
          {kindMeta(k).label}
        </li>
      ))}
      <li className="inline-flex items-center gap-1.5">
        <span aria-hidden className="w-5 border-t-2 border-dashed border-muted-foreground/60" />
        Relationship ended by this date
      </li>
    </ul>
  )
}

function Field({ label, value }: { label: string; value: string | null | undefined }) {
  if (!value) return null
  return (
    <div className="grid grid-cols-[7rem_1fr] gap-2 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  )
}

function Inspector({
  node,
  edge,
  cited,
  onClose,
}: {
  node: GraphNode | undefined
  edge: GraphEdge | undefined
  cited: { insight_id: number; kind: string; code: string }[]
  onClose: () => void
}) {
  if (!node)
    return (
      <p className="text-sm text-muted-foreground">
        Select a node on the graph or in the table to see its details, the relationship and any insight that cites it.
      </p>
    )
  return (
    <div className="grid gap-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{kindMeta(node.kind).label}</p>
          <h3 className="font-semibold">{node.label}</h3>
        </div>
        <Button variant="ghost" size="icon-sm" aria-label="Clear selection" onClick={onClose}>
          <X />
        </Button>
      </div>
      <dl className="grid gap-1.5">
        <Field label="Key" value={node.key} />
        <Field label="Type" value={node.product_type ? humanize(node.product_type) : null} />
        <Field label="Currency" value={node.currency} />
        <Field label="Amount" value={node.amount_minor !== null && node.amount_minor !== undefined && node.currency ? formatMoney(node.amount_minor, node.currency) : null} />
        <Field label="Opened" value={node.opened_on ? formatDate(node.opened_on) : null} />
        <Field label="Status" value={node.status ? humanize(node.status) : null} />
        <Field label="Severity" value={node.severity ? humanize(node.severity) : null} />
        <Field label="Verification" value={node.verification_status ? humanize(node.verification_status) : null} />
      </dl>
      {edge && (
        <div className="rounded-lg border bg-muted/30 p-3">
          <p className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">Relationship</p>
          <dl className="grid gap-1.5">
            <Field label="Kind" value={humanize(edge.kind)} />
            <Field label="Role" value={edge.role ? humanize(edge.role) : null} />
            <Field label="Valid from" value={edge.valid_from ? formatDate(edge.valid_from) : "Not recorded"} />
            <Field label="Valid to" value={edge.valid_to ? formatDate(edge.valid_to) : "Open"} />
            <Field label="Via merge" value={edge.via ? `From merged customer ${edge.via}` : null} />
          </dl>
        </div>
      )}
      {cited.length > 0 && (
        <div>
          <p className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">Cited by current insights</p>
          <ul className="grid gap-1 text-sm">
            {cited.map((i) => (
              <li key={i.insight_id}>
                <Badge variant="outline">{humanize(i.kind)}</Badge> {humanize(i.code)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "none"
  if (typeof v === "string") return v
  if (typeof v === "number" || typeof v === "boolean") return v.toString()
  return JSON.stringify(v)
}

function DiffList({ diff, graph }: { diff: GraphDiff; graph: CustomerGraph }) {
  const names = new Map<string, string>()
  for (const n of [...graph.nodes, ...diff.added_nodes, ...diff.removed_nodes]) names.set(n.id, `${kindMeta(n.kind).label}: ${n.label}`)
  const edgeName = (e: { kind: string; target: string }) => `${humanize(e.kind)} → ${names.get(e.target) ?? e.target}`
  const edges = new Map([...graph.edges, ...diff.removed_edges].map((e) => [e.id, e]))
  const changeName = (id: string) => {
    const e = edges.get(id)
    return e ? edgeName(e) : (names.get(id) ?? id)
  }
  const value = (v: unknown) => (typeof v === "string" && /^\d{4}-\d{2}-\d{2}/.test(v) ? formatDate(v) : show(v))
  const groups: { title: string; tone: string; items: string[] }[] = [
    {
      title: "Added",
      tone: "text-success",
      items: [
        ...diff.added_nodes.map((n) => names.get(n.id) ?? n.label),
        ...diff.added_edges.filter((e) => !diff.added_nodes.some((n) => n.id === e.target)).map(edgeName),
      ],
    },
    {
      title: "Removed",
      tone: "text-destructive",
      items: [
        ...diff.removed_nodes.map((n) => names.get(n.id) ?? n.label),
        ...diff.removed_edges.filter((e) => !diff.removed_nodes.some((n) => n.id === e.target)).map(edgeName),
      ],
    },
    {
      title: "Changed",
      tone: "text-warning",
      items: [...diff.changed_nodes, ...diff.changed_edges].map(
        (c) =>
          `${changeName(c.id)}: ${Object.entries(c.changes)
            .map(([field, [a, b]]) => `${humanize(field).toLowerCase()} ${value(a)} → ${value(b)}`)
            .join("; ")}`,
      ),
    },
  ]
  const empty = groups.every((g) => g.items.length === 0)
  return (
    <div className="grid gap-3" aria-live="polite">
      <p className="text-sm text-muted-foreground">
        From business date {formatDate(diff.before.valid_at)} as known {formatDateTime(diff.before.known_at)} to {formatDate(diff.after.valid_at)} as known{" "}
        {formatDateTime(diff.after.known_at)}.{diff.truncated ? " One side hit the size cap, so this list may be partial." : ""}
      </p>
      {empty && <p className="text-sm">No differences between the two points.</p>}
      {groups
        .filter((g) => g.items.length)
        .map((g) => (
          <div key={g.title}>
            <h3 className={cn("text-sm font-semibold", g.tone)}>
              {g.title} ({g.items.length})
            </h3>
            <ul className="mt-1 grid gap-0.5 text-sm">
              {g.items.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          </div>
        ))}
    </div>
  )
}

export function CustomerGraphTab() {
  const customerId = useCustomerId()
  const { theme } = useTheme()
  const [params, setParams] = useSearchParams()
  const validAt = params.get("valid_at") ?? undefined
  const knownAt = params.get("known_at") ?? undefined
  const [validInput, setValidInput] = useState(validAt ?? "")
  const [knownInput, setKnownInput] = useState(isoToLocal(knownAt))
  const [lens, setLens] = useState<Lens>("all")
  const [selected, setSelected] = useState<string | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)
  const [beforeValid, setBeforeValid] = useState("")
  const [beforeKnown, setBeforeKnown] = useState("")

  const graph = useQuery({
    queryKey: ["customer-graph", customerId, validAt, knownAt],
    queryFn: async () => {
      const result = await getCustomerGraph({
        path: { customer_id: customerId },
        query: { valid_at: validAt, known_at: knownAt },
      })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the graph."))
      return result.data
    },
  })
  const insights = useInsights(customerId)
  const compare = useMutation({
    mutationFn: async () => {
      const result = await compareCustomerGraph({
        path: { customer_id: customerId },
        body: {
          before: { valid_at: beforeValid || undefined, known_at: localToIso(beforeKnown) },
          after: { valid_at: validAt, known_at: knownAt },
        },
      })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not compare the two points."))
      return result.data
    },
  })

  const elements = useMemo(() => (graph.data ? graphElements(graph.data) : []), [graph.data])
  const rows = useMemo(() => (graph.data ? graphRows(graph.data) : []), [graph.data])
  const centre = graph.data ? `customer:${graph.data.customer_id}` : ""
  const { user } = useAuth()
  const wealthOn = (user?.features ?? []).includes("wealth")
  const focus = useMemo(() => lensNodeIds(insights.data, lens, centre, graph.data), [insights.data, lens, centre, graph.data])
  const diff = compare.data
  const added = useMemo(() => new Set(diff?.added_nodes.map((n) => n.id) ?? []), [diff])
  const changed = useMemo(
    () => new Set([...(diff?.changed_nodes.map((c) => c.id) ?? []), ...(diff?.changed_edges.map((c) => graph.data?.edges.find((e) => e.id === c.id)?.target ?? "") ?? [])]),
    [diff, graph.data],
  )

  const applyTime = (e: SyntheticEvent) => {
    e.preventDefault()
    const next = new URLSearchParams(params)
    if (validInput) next.set("valid_at", validInput)
    else next.delete("valid_at")
    const iso = localToIso(knownInput)
    if (iso) next.set("known_at", iso)
    else next.delete("known_at")
    setParams(next, { replace: true })
    compare.reset()
  }
  const resetTime = () => {
    const next = new URLSearchParams(params)
    next.delete("valid_at")
    next.delete("known_at")
    setValidInput("")
    setKnownInput("")
    setParams(next, { replace: true })
    compare.reset()
  }

  if (graph.isError) return <ErrorState message={graph.error.message} />
  if (graph.isPending) return <LoadingBlock label="Loading graph" rows={6} />
  const g = graph.data
  const node = g.nodes.find((n) => n.id === selected)
  const edge = g.edges.find((e) => e.target === selected)
  const kinds = Object.keys(KIND_META).filter((k) => g.nodes.some((n) => n.kind === k))
  const historical = Boolean(validAt ?? knownAt)
  const lensMeta = LENSES.find((l) => l.id === lens)

  return (
    <div className="grid min-w-0 grid-cols-1 gap-5">
      <Section
        title="Point in time"
        description="Business date: what applied on that day. Known at: what the platform knew at that moment. Corrections recorded later do not change an earlier view."
        actions={<FreshnessBadge graph={g} />}
      >
        <form className="flex flex-wrap items-end gap-3" onSubmit={applyTime} aria-label="Point in time">
          <label className="grid gap-1 text-sm">
            <span className="text-muted-foreground">Business date</span>
            <Input type="date" value={validInput} onChange={(e) => { setValidInput(e.target.value) }} className="w-44" />
          </label>
          <label className="grid gap-1 text-sm">
            <span className="text-muted-foreground">Known at (your time)</span>
            <Input type="datetime-local" value={knownInput} onChange={(e) => { setKnownInput(e.target.value) }} className="w-56" />
          </label>
          <Button type="submit">Show</Button>
          {historical && (
            <Button type="button" variant="outline" onClick={resetTime}>
              <RotateCcw /> Back to now
            </Button>
          )}
          <Button type="button" variant="outline" aria-expanded={compareOpen} onClick={() => { setCompareOpen((o) => !o) }}>
            <GitCompare /> Compare with an earlier point
          </Button>
          <p className="basis-full text-xs text-muted-foreground">
            Showing business date {formatDate(g.valid_at)}, as known {formatDateTime(g.known_at)}. Access is checked against today's permissions.
          </p>
        </form>
        {compareOpen && (
          <form
            className="mt-4 flex flex-wrap items-end gap-3 border-t pt-4"
            aria-label="Compare with an earlier point"
            onSubmit={(e) => {
              e.preventDefault()
              compare.mutate()
            }}
          >
            <label className="grid gap-1 text-sm">
              <span className="text-muted-foreground">Earlier business date</span>
              <Input type="date" value={beforeValid} onChange={(e) => { setBeforeValid(e.target.value) }} className="w-44" />
            </label>
            <label className="grid gap-1 text-sm">
              <span className="text-muted-foreground">Earlier known at</span>
              <Input type="datetime-local" value={beforeKnown} onChange={(e) => { setBeforeKnown(e.target.value) }} className="w-56" />
            </label>
            <Button type="submit" disabled={compare.isPending}>
              {compare.isPending ? "Comparing…" : "Compare"}
            </Button>
            {diff && (
              <Button type="button" variant="ghost" onClick={() => { compare.reset() }}>
                Clear comparison
              </Button>
            )}
          </form>
        )}
        {compare.isError && <p className="mt-3 text-sm text-destructive">{compare.error.message}</p>}
      </Section>

      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(15rem,0.42fr)] xl:grid-cols-[minmax(0,1fr)_20rem]">
        <Section
          title="Relationship graph"
          description={`${String(g.nodes.length)} nodes, ${String(g.edges.length)} relationships${g.truncated ? " (more exist than shown: use the table filters or a narrower date)" : ""}`}
          actions={
            <div role="radiogroup" aria-label="Lens" className="flex flex-wrap rounded-lg border bg-card p-0.5">
              {LENSES.filter((l) => l.id !== "wealth" || wealthOn).map((l) => (
                <button
                  key={l.id}
                  type="button"
                  role="radio"
                  aria-checked={lens === l.id}
                  title={l.description}
                  onClick={() => { setLens(l.id) }}
                  className={cn(
                    "rounded-md px-2.5 py-1.5 text-xs font-medium focus-visible:ring-2 focus-visible:ring-ring",
                    lens === l.id ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {l.label}
                </button>
              ))}
            </div>
          }
        >
          <div className="grid gap-3">
            <CustomerGraphCanvas
              elements={elements}
              theme={theme}
              selected={selected}
              onSelect={setSelected}
              focus={focus}
              added={added}
              changed={changed}
              label={`Graph of customer ${g.customer_id}: ${String(g.nodes.length)} nodes and ${String(g.edges.length)} relationships. The table below lists the same nodes.`}
            />
            <Legend kinds={kinds} />
            {lens !== "all" && (
              <p className="text-xs text-muted-foreground" aria-live="polite">
                {lensMeta?.description}
                {insights.data ? `, from the insight snapshot of ${formatDate(insights.data.snapshot.valid_at)}` : " (no insight snapshot yet)"}.
                {focus && focus.size <= 1 ? " No graph records are cited." : ""}
                {historical ? " Insights are today's; the graph shows the chosen point." : ""}
              </p>
            )}
          </div>
        </Section>
        <Section title={diff ? "Changes" : "Details"} description={diff ? undefined : "Evidence for the selected relationship."}>
          {diff ? (
            <DiffList diff={diff} graph={g} />
          ) : (
            <div aria-live="polite">
              <Inspector node={node} edge={edge} cited={node ? insightsCiting(insights.data, node.id) : []} onClose={() => { setSelected(null) }} />
            </div>
          )}
        </Section>
      </div>

      <Section title="Nodes (table view)" description="The same nodes and relationships as the graph, for keyboard and screen-reader use.">
        <GraphTable
          rows={rows}
          selected={selected}
          onSelect={(id) => {
            setSelected(id)
            const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches
            document.getElementById("section-relationship-graph")?.scrollIntoView({ behavior: reducedMotion ? "instant" : "smooth", block: "start" })
          }}
          caption="Synthetic customer, holdings, complaints, profile facts, relationship manager and related parties, from the living graph."
        />
      </Section>
    </div>
  )
}
