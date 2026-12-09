import { Inbox, TriangleAlert } from "lucide-react"
import type { ReactNode } from "react"

import { cn } from "../lib/utils"
import { Badge } from "./ui/badge"

export function PageHeader({
  title,
  description,
  actions,
  id,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
  id?: string
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 id={id} className="truncate text-2xl font-semibold tracking-tight">
          {title}
        </h1>
        {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  )
}

export function StatCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string
  value: ReactNode
  hint?: ReactNode
  tone?: "default" | "attention" | "warning" | "success" | "info"
}) {
  const bar = {
    default: "bg-primary",
    attention: "bg-destructive",
    warning: "bg-warning",
    success: "bg-success",
    info: "bg-info",
  }[tone]
  return (
    <div className="relative overflow-hidden rounded-xl border bg-card p-4">
      <span aria-hidden className={cn("absolute inset-y-0 left-0 w-1", bar)} />
      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{label}</p>
      <p className="tabular mt-1 text-2xl font-semibold">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed p-10 text-center">
      <Inbox aria-hidden className="size-8 text-muted-foreground" />
      <p className="font-medium">{title}</p>
      {children && <div className="max-w-md text-sm text-muted-foreground">{children}</div>}
    </div>
  )
}

export function ErrorState({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-xl border border-destructive/40 bg-destructive/5 p-4 text-sm"
    >
      <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
      <p>{message}</p>
    </div>
  )
}

export function LoadingBlock({ label, rows = 4 }: { label: string; rows?: number }) {
  return (
    <div role="status" aria-label={label} className="grid gap-2">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-10 animate-pulse rounded-md bg-muted" />
      ))}
      <span className="sr-only">{label}</span>
    </div>
  )
}

const TIER_STYLE: Record<string, string> = {
  attention: "border-destructive/40 bg-destructive/10 text-destructive",
  watch: "border-warning/40 bg-warning/10 text-warning",
  unknown: "border-info/40 bg-info/10 text-info",
  none: "border-success/40 bg-success/10 text-success",
}

/** Churn attention tier: a prompt for review, never a probability. */
export function AttentionBadge({ tier }: { tier: string | null | undefined }) {
  if (!tier) return <Badge variant="outline">Not computed</Badge>
  const label = tier === "none" ? "No flag" : tier.charAt(0).toUpperCase() + tier.slice(1)
  return (
    <Badge variant="outline" className={TIER_STYLE[tier] ?? ""} title="Attention tier (not a probability)">
      {label}
    </Badge>
  )
}

export function Section({
  title,
  description,
  children,
  actions,
}: {
  title: string
  description?: ReactNode
  children: ReactNode
  actions?: ReactNode
}) {
  const id = `section-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`
  return (
    <section aria-labelledby={id} className="min-w-0 rounded-xl border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3">
        <div>
          <h2 id={id} className="scroll-mt-20 font-semibold">
            {title}
          </h2>
          {description && <p className="text-xs text-muted-foreground">{description}</p>}
        </div>
        {actions}
      </div>
      <div className="p-4">{children}</div>
    </section>
  )
}
