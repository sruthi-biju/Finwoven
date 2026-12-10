import { ChevronLeft, LayoutPanelTop, ListChecks, Network, Sparkles, Wallet } from "lucide-react"
import { Link, NavLink, Outlet, useParams } from "react-router"

import { Avatar } from "../components/Brand"
import { AttentionBadge, ErrorState, LoadingBlock } from "../components/common"
import { Badge } from "../components/ui/badge"
import { formatDate, humanize } from "../lib/format"
import { useAuth } from "../lib/auth"
import { useInsights, useOverview } from "../lib/queries"
import { cn } from "../lib/utils"

const TABS = [
  ["overview", "Overview", LayoutPanelTop],
  ["insights", "Insights and actions", ListChecks],
  ["graph", "Relationship graph", Network],
  ["ask", "Ask", Sparkles],
] as const
// Shown only when the deployment switches the wealth module on (FINWOVEN_FEATURE_WEALTH).
const WEALTH_TAB = ["wealth", "Wealth", Wallet] as const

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
          <header className="fw-panel mb-4 flex flex-wrap items-center justify-between gap-x-8 gap-y-4 rounded-2xl border bg-card p-4 shadow-card sm:p-6">
            <div className="flex min-w-0 items-center gap-4">
              <Avatar name={p.display_name} demo={p.synthetic && p.display_name === "Meera Nair" ? "client" : undefined} className="size-13 text-lg sm:size-16" />
              <div className="min-w-0">
                <p className="mb-1 text-xs font-semibold text-primary">Customer 360</p>
                <h1 className="text-[clamp(1.55rem,3vw,2.125rem)] leading-tight font-bold tracking-tight">{p.display_name}</h1>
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
                  {p.synthetic && <Badge variant="outline">Synthetic</Badge>}
                </p>
              </div>
            </div>
            <dl className="flex flex-wrap items-center gap-x-6 gap-y-3 text-sm">
              <div className="border-l pl-3 sm:pl-4">
                <dt className="text-xs text-muted-foreground">Customer since</dt>
                <dd className="mt-1 font-semibold">{formatDate(p.customer_since)}</dd>
              </div>
              <div className="border-l pl-3 sm:pl-4">
                <dt className="text-xs text-muted-foreground">Relationship manager</dt>
                <dd className="mt-1 font-semibold">
                  {p.relationship_manager ? `${p.relationship_manager.name} (${p.relationship_manager.branch_code})` : "Unassigned"}
                </dd>
              </div>
              <div><dt className="sr-only">Attention tier</dt><dd><AttentionBadge tier={insights.data?.churn?.code} /></dd></div>
            </dl>
          </header>
          <nav
            aria-label="Customer sections"
            className="mb-5 flex w-fit max-w-full gap-1 overflow-x-auto rounded-xl border bg-card p-1 shadow-card"
          >
            {tabs.map(([to, label, Icon]) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  cn(
                    "fw-nav flex min-h-9 items-center gap-2 rounded-lg px-3 text-sm whitespace-nowrap transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring sm:px-4",
                    isActive
                      ? "bg-accent font-semibold text-accent-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )
                }
              >
                <Icon aria-hidden className="size-4 shrink-0" /> {label}
              </NavLink>
            ))}
          </nav>
          <Outlet key={customerId} />
        </>
      )}
    </>
  )
}
