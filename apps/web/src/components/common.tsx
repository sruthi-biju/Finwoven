import { Inbox, TriangleAlert } from "lucide-react"
import type { ReactNode } from "react"

import { helpFor } from "../lib/help"
import { cn } from "../lib/utils"
import { InfoTip } from "./InfoTip"
import { AnimatedNumber } from "./charts"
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
  const help = helpFor(title)
  return (
    <div className="animate-fade-up mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <h1 id={id} className="truncate text-[1.75rem] leading-tight font-semibold tracking-tight">
            {title}
          </h1>
          {help && typeof title === "string" && <InfoTip text={help} label={title} className="mt-1" />}
        </div>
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
  const dot = {
    default: "bg-primary",
    attention: "bg-destructive",
    warning: "bg-warning",
    success: "bg-success",
    info: "bg-info",
  }[tone]
  const help = helpFor(label)
  return (
    <div className="card-hover relative rounded-2xl border bg-card p-5 shadow-card">
      <p className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
        <span aria-hidden className={cn("size-2 rounded-full", dot)} />
        {label}
        {help && <InfoTip text={help} label={label} />}
      </p>
      <p className="tabular mt-3 text-[1.875rem] leading-none font-semibold tracking-tight">
        {typeof value === "number" ? <AnimatedNumber value={value} /> : value}
      </p>
      {hint && (
        <p className="mt-3 inline-flex rounded-lg bg-surface-2 px-2.5 py-1 text-xs text-muted-foreground">{hint}</p>
      )}
    </div>
  )
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-2xl border border-dashed bg-surface-2/40 p-10 text-center">
      <span aria-hidden className="mb-1 grid size-12 place-items-center rounded-xl bg-card text-muted-foreground shadow-card">
        <Inbox className="size-6" />
      </span>
      <p className="font-medium">{title}</p>
      {children && <div className="max-w-md text-sm text-muted-foreground">{children}</div>}
    </div>
  )
}

export function ErrorState({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-2xl border border-destructive/40 bg-destructive/5 p-4 text-sm"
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
        <div key={i} className="h-10 animate-pulse rounded-lg bg-surface-2" />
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
  const help = helpFor(title)
  return (
    <section aria-labelledby={id} className="animate-fade-up min-w-0 rounded-2xl border bg-card shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-4 pb-3">
        <div>
          <div className="flex items-center gap-1.5">
            <h2 id={id} className="scroll-mt-20 text-[1.0625rem] font-semibold tracking-tight">
              {title}
            </h2>
            {help && <InfoTip text={help} label={title} />}
          </div>
          {description && <p className="text-xs text-muted-foreground">{description}</p>}
        </div>
        {actions}
      </div>
      <div className="px-5 pt-1 pb-5">{children}</div>
    </section>
  )
}
