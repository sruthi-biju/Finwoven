import { useQuery } from "@tanstack/react-query"
import { Activity, CircleAlert, Database, GitBranch, Zap } from "lucide-react"

import { healthLive, healthReady, type DependencyStatus, type PipelineHealth } from "../client"
import { ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { useAuth } from "../lib/auth"
import { formatDateTime } from "../lib/format"
import { usePipelineHealth } from "../lib/governance"
import { HEALTH_LABEL, healthState } from "../lib/health"

function seconds(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—"
  if (v < 1) return `${String(Math.round(v * 1000))} ms`
  if (v < 120) return `${v.toFixed(1)} s`
  return `${String(Math.round(v / 60))} min`
}

const PIPELINE_LABEL: Record<PipelineHealth["status"], string> = {
  ok: "Graph projection up to date",
  lagging: "Graph projection lagging",
  stalled: "Graph projection stalled: the worker is not running",
}

function Pipeline() {
  const health = usePipelineHealth(true)
  if (health.isError) return <ErrorState message={health.error.message} />
  if (health.isPending) return <LoadingBlock label="Loading pipeline health" rows={2} />
  const p = health.data
  const tone = p.status === "ok" ? "success" : p.status === "lagging" ? "warning" : "attention"
  return (
    <Section title="Pipeline" description={PIPELINE_LABEL[p.status]}>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" data-testid="pipeline-health" data-status={p.status}>
        <StatCard label="Pending events" value={p.pending_events} hint={`Oldest ${seconds(p.oldest_pending_seconds)}`} tone={tone} icon={Zap} />
        <StatCard label="Quarantined" value={p.quarantined_events} hint="Events that failed and need an operator" tone={p.quarantined_events > 0 ? "attention" : "success"} icon={CircleAlert} />
        <StatCard
          label="Projection lag p50 / p95"
          value={`${seconds(p.projection_lag.p50_seconds)} / ${seconds(p.projection_lag.p95_seconds)}`}
          hint={`Last ${String(p.projection_lag.window_events)} applied events`}
          tone="info"
          icon={Activity}
        />
        <StatCard label="Identity cases waiting" value={p.identity_cases_waiting} hint="Open, or approved and not yet applied" icon={GitBranch} />
      </div>
      <dl className="mt-4 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">Worker</dt>
        <dd>
          <Badge variant="outline" className={p.worker_alive ? "border-success/40 text-success" : "border-destructive/40 text-destructive"}>
            {p.worker_alive ? "Running" : "Not running"}
          </Badge>
          <span className="ml-2 text-xs text-muted-foreground">heartbeat {formatDateTime(p.worker_heartbeat_at)}</span>
        </dd>
        <dt className="text-muted-foreground">Last applied</dt>
        <dd>{formatDateTime(p.last_applied_at)}</dd>
      </dl>
    </Section>
  )
}

export function HealthPage() {
  const { user } = useAuth()
  const canSeePipeline = user?.permissions.includes("pipeline:read") ?? false
  const live = useQuery({
    queryKey: ["health", "live"],
    queryFn: async () => (await healthLive()).response?.ok ?? false,
    refetchInterval: 15_000,
  })
  const ready = useQuery({
    queryKey: ["health", "ready"],
    queryFn: async () => {
      const result = await healthReady()
      const body = (result.data ?? result.error) as { checks?: DependencyStatus[] } | undefined
      return { ok: result.response?.ok ?? false, checks: body?.checks ?? [] }
    },
    refetchInterval: 15_000,
  })
  const state = healthState(ready.data, live.data)

  return (
    <div className="grid gap-6">
      <PageHeader id="health-title" title="System health" description="Local services this instance depends on. Refreshes every 15 seconds." />
      <Section
        title="Services"
        actions={<Badge data-testid="health-state" data-state={state} variant="outline" className="border-primary/20 bg-accent/45 text-accent-foreground">{HEALTH_LABEL[state]}</Badge>}
      >
        {ready.isPending && <LoadingBlock label="Loading services" rows={2} />}
        <ul className="stagger grid gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-label="Dependencies">
          {(ready.data?.checks ?? []).map((c) => (
            <li key={c.name} className="flex items-center gap-3 rounded-xl border bg-background/70 px-4 py-3">
              <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-lg bg-accent text-primary">
                {c.name.toLowerCase().includes("neo4j") ? <GitBranch className="size-4" /> : <Database className="size-4" />}
              </span>
              <span className="flex-1 text-sm font-semibold">{c.name}</span>
              <Badge variant="outline" className={c.ok ? "border-success/40 text-success" : "border-destructive/40 text-destructive"}>
                {c.ok ? "Up" : "Down"}
              </Badge>
            </li>
          ))}
        </ul>
      </Section>
      {canSeePipeline && <Pipeline />}
    </div>
  )
}
