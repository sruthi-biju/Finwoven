import { ChevronLeft } from "lucide-react"
import { Link, NavLink, Outlet, useParams } from "react-router"

import { AttentionBadge, ErrorState, LoadingBlock } from "../components/common"
import { Badge } from "../components/ui/badge"
import { formatDate, humanize } from "../lib/format"
import { useAuth } from "../lib/auth"
import { useInsights, useOverview } from "../lib/queries"
import { cn } from "../lib/utils"

const TABS = [
  ["overview", "Overview"],
  ["insights", "Insights and actions"],
  ["graph", "Relationship graph"],
  ["ask", "Ask"],
] as const
// Shown only when the deployment switches the wealth module on (FINWOVEN_FEATURE_WEALTH).
const WEALTH_TAB = ["wealth", "Wealth"] as const

export function useCustomerId(): string {
  const { customerId } = useParams()
  return customerId ?? ""
}

export function CustomerPage() {
  const customerId = useCustomerId()
  const overview = useOverview(customerId)
  const insights = useInsights(customerId)
  const p = overview.data?.profile
  const { user } = useAuth()
  const tabs = user?.features?.includes("wealth") ? [...TABS, WEALTH_TAB] : TABS

  return (
    <>
      <Link
        to="/customers"
        className="mb-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden />
        Customers
      </Link>
      {overview.isError && <ErrorState message={overview.error.message} />}
      {overview.isPending && <LoadingBlock label="Loading customer" rows={3} />}
      {p && (
        <>
          <header className="mb-5 flex flex-wrap items-start justify-between gap-4 rounded-2xl border bg-card p-5 shadow-card">
            <div className="flex min-w-0 items-start gap-4">
              <span
                aria-hidden
                className="bg-brand grid size-12 shrink-0 place-items-center rounded-xl text-lg font-semibold text-white"
              >
                {p.display_name.slice(0, 1).toUpperCase()}
              </span>
              <div className="min-w-0">
                <h1 className="text-[1.75rem] leading-tight font-semibold tracking-tight">{p.display_name}</h1>
                <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                  <span>{p.customer_id}</span>
                  <span aria-hidden>·</span>
                  <span>{humanize(p.kind)}</span>
                  {p.segment && (
                    <>
                      <span aria-hidden>·</span>
                      <span>{humanize(p.segment)}</span>
                    </>
                  )}
                  <span aria-hidden>·</span>
                  <span>Customer since {formatDate(p.customer_since)}</span>
                  {p.synthetic && <Badge variant="outline">Synthetic</Badge>}
                </p>
              </div>
            </div>
            <div className="flex flex-col items-end gap-1 text-sm">
              <AttentionBadge tier={insights.data?.churn?.code} />
              <span className="text-muted-foreground">
                RM:{" "}
                {p.relationship_manager
                  ? `${p.relationship_manager.name} (${p.relationship_manager.branch_code})`
                  : "not assigned"}
              </span>
            </div>
          </header>
          <nav
            aria-label="Customer sections"
            className="mb-6 flex w-fit max-w-full gap-1 overflow-x-auto rounded-full border bg-surface-2 p-1"
          >
            {tabs.map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  cn(
                    "rounded-full px-4 py-1.5 text-sm whitespace-nowrap transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
                    isActive
                      ? "bg-card font-medium text-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground",
                  )
                }
              >
                {label}
              </NavLink>
            ))}
          </nav>
          <Outlet />
        </>
      )}
    </>
  )
}
