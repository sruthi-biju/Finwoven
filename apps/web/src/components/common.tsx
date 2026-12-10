import { Inbox, TriangleAlert } from "lucide-react"
import type { ComponentType, ReactNode } from "react"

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
    <div className="fw-page-heading animate-fade-up flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <h1 id={id} className="text-[clamp(1.8rem,3vw,2.375rem)] leading-tight font-bold tracking-tight">
            {title}
          </h1>
          {help && typeof title === "string" && <InfoTip text={help} label={title} className="mt-1" />}
        </div>
        {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "default",
}: {
  label: string
  value: ReactNode
  hint?: ReactNode
  icon?: ComponentType<{ className?: string }>
  tone?: "default" | "attention" | "warning" | "success" | "info"
}) {
  const color = {
    default: "text-primary",
    attention: "text-destructive",
    warning: "text-warning",
    success: "text-success",
    info: "text-info",
  }[tone]
  const help = helpFor(label)
  return (
    <div className="fw-stat card-hover relative min-w-0 rounded-2xl border bg-card p-4 shadow-card sm:p-5">
      <div className="flex items-start justify-between gap-2">
        <p className="flex min-w-0 items-center gap-2 text-xs font-semibold text-muted-foreground sm:text-sm">
          {label}
          {help && <InfoTip text={help} label={label} />}
        </p>
        <span aria-hidden className={cn("grid size-7 shrink-0 place-items-center rounded-lg border border-current/15 bg-current/5", color)}>
          {Icon ? <Icon className="size-4" /> : <span className="size-2 rounded-full bg-current" />}
        </span>
      </div>
      <p className="tabular mt-2 text-[clamp(1.375rem,2.5vw,2.125rem)] leading-tight font-semibold tracking-tight">
        {typeof value === "number" ? <AnimatedNumber value={value} /> : value}
      </p>
      {hint && (
        <p className="mt-2 text-xs text-muted-foreground">{hint}</p>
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
  className,
}: {
  title: string
  description?: ReactNode
  children: ReactNode
  actions?: ReactNode
  className?: string
}) {
  const id = `section-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`
  const help = helpFor(title)
  return (
    <section aria-labelledby={id} className={cn("fw-panel animate-fade-up min-w-0 rounded-2xl border bg-card shadow-card", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-4 pb-3 sm:px-5">
        <div>
          <div className="flex items-center gap-1.5">
            <h2 id={id} tabIndex={-1} className="scroll-mt-32 rounded-sm text-[1.125rem] font-semibold tracking-tight">
              {title}
            </h2>
            {help && <InfoTip text={help} label={title} />}
          </div>
          {description && <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{description}</p>}
        </div>
        {actions}
      </div>
      <div className="px-4 pt-1 pb-4 sm:px-5 sm:pb-5">{children}</div>
    </section>
  )
}
