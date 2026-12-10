import { Link } from "react-router"

import { Donut } from "../components/charts"
import { CustomerTable } from "../components/CustomerTable"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Button } from "../components/ui/button"
import { useAuth } from "../lib/auth"
import { formatDateTime } from "../lib/format"
import { useCustomers, usePortfolio } from "../lib/queries"

const SCOPE_TEXT: Record<string, string> = {
  rm: "Customers assigned to you today",
  branch: "Customers of your branch's relationship managers",
  institution: "Every customer of the institution (purpose recorded)",
}

export function PortfolioPage() {
  const { user } = useAuth()
  const portfolio = usePortfolio()
  const focus = useCustomers({
    sort: "attention",
    has_service_actions: true,
    limit: 10,
  })
  const p = portfolio.data

  return (
    <>
      <PageHeader
        id="portfolio-title"
        title={user?.role === "manager" ? "Team portfolio" : "Portfolio"}
        description={p ? (SCOPE_TEXT[p.scope] ?? "") : "Your portfolio at a glance"}
      />
      {portfolio.isError && <ErrorState message={portfolio.error.message} />}
      {portfolio.isPending && <LoadingBlock label="Loading portfolio" rows={2} />}
      {p && (
        <div className="grid gap-6">
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="bg-brand relative flex flex-col justify-between overflow-hidden rounded-2xl p-6 text-white shadow-lg shadow-primary/15 lg:col-span-5">
              <div aria-hidden className="grid-texture pointer-events-none absolute inset-0 opacity-30" />
              <p className="relative w-fit rounded-full border border-white/30 bg-white/10 px-3 py-1 text-xs font-medium">
                Today&apos;s focus
              </p>
              <p className="relative mt-8 text-xl leading-snug font-semibold tracking-tight">
                {p.attention.attention} customers flagged for attention and {p.customers_with_service_actions} with a
                service follow-up.
              </p>
              <div className="relative mt-6 flex flex-wrap items-center justify-between gap-3">
                <span className="text-xs text-white/85">Flags are prompts for review, not probabilities.</span>
                <Button asChild size="sm" className="bg-white text-[oklch(0.3_0.15_268)] shadow-none hover:bg-white/90">
                  <Link to="/customers?sort=attention">Review now</Link>
                </Button>
              </div>
            </div>
            <div className="stagger grid grid-cols-2 gap-4 lg:col-span-7">
              <StatCard label="Customers" value={p.customers} hint="in your scope today" />
              <StatCard
                label="Attention"
                value={p.attention.attention}
                tone="attention"
                hint={`${p.attention.watch} more on watch`}
              />
              <StatCard
                label="Service follow-ups"
                value={p.customers_with_service_actions}
                tone="warning"
                hint="customers with a service action"
              />
              <StatCard
                label="Open needs"
                value={p.open_needs}
                tone="info"
                hint={`${p.customers_with_eligible_candidates} customers with eligible ideas`}
              />
            </div>
          </div>
          <div className="grid gap-6 xl:grid-cols-3">
            <Section title="Attention mix" description="Latest attention tier of every customer in scope.">
              <Donut
                title="Attention mix"
                centreLabel="customers in scope"
                total={p.customers}
                slices={[
                  { key: "attention", label: "Attention", value: p.attention.attention, tone: "text-destructive" },
                  { key: "watch", label: "Watch", value: p.attention.watch, tone: "text-warning" },
                  { key: "unknown", label: "Unknown (missing data)", value: p.attention.unknown, tone: "text-info" },
                  { key: "none", label: "No flag", value: p.attention.none, tone: "text-success" },
                  {
                    key: "not_computed",
                    label: "Not computed yet",
                    value: p.attention.not_computed,
                    tone: "text-muted-foreground/60",
                  },
                ]}
              />
            </Section>
            <div className="min-w-0 xl:col-span-2">
              <Section
                title="Who needs you first"
                description="Customers with service actions, highest attention first."
                actions={
                  <Button asChild variant="outline" size="sm">
                    <Link to="/customers?sort=attention">All customers</Link>
                  </Button>
                }
              >
                {focus.isError && <ErrorState message={focus.error.message} />}
                {focus.isPending && <LoadingBlock label="Loading customers" />}
                {focus.data &&
                  (focus.data.items.length ? (
                    <CustomerTable rows={focus.data.items} caption="Customers with service actions" />
                  ) : (
                    <EmptyState title="No service follow-ups today">
                      No customer in your scope has a service action in their current snapshot.
                    </EmptyState>
                  ))}
              </Section>
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            {p.note} Snapshots computed between {formatDateTime(p.oldest_snapshot_at)} and{" "}
            {formatDateTime(p.newest_snapshot_at)}
            {p.attention.not_computed > 0 && `; ${p.attention.not_computed} customers not computed yet`}.
          </p>
        </div>
      )}
    </>
  )
}
