import { ArrowUpRight, ClipboardList, Flag, ListChecks, Target, UsersRound } from "lucide-react"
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
        actions={<Button asChild variant="outline"><Link to="/actions"><ListChecks /> Action queue</Link></Button>}
      />
      {portfolio.isError && <ErrorState message={portfolio.error.message} />}
      {portfolio.isPending && <LoadingBlock label="Loading portfolio" rows={2} />}
      {p && (
        <div className="grid gap-6">
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="fw-feature animate-fade-up relative flex min-h-56 flex-col justify-between overflow-hidden rounded-2xl border border-emerald-900/70 p-6 lg:col-span-5">
              <p className="inline-flex items-center gap-2 self-start rounded-full border border-white/25 bg-emerald-950/50 px-3 py-1.5 text-xs font-semibold text-emerald-50">
                <span aria-hidden className="size-1.5 rounded-full bg-emerald-200 shadow-[0_0_9px_#87efb5]" />
                Today&apos;s focus
              </p>
              <div className="mt-5">
                <p className="tabular text-4xl leading-none font-bold tracking-tight">{p.customers_with_service_actions.toLocaleString("en-IN")}</p>
                <p className="mt-2 text-sm font-medium text-emerald-50">Customers with a service follow-up</p>
              </div>
              <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
                <span className="text-xs text-emerald-50">{p.attention.attention} flagged for attention</span>
                <Button asChild size="sm" className="fw-light-button">
                  <Link to="/customers?sort=attention">Review customers <ArrowUpRight /></Link>
                </Button>
              </div>
            </div>
            <div className="stagger grid grid-cols-2 gap-4 lg:col-span-7">
              <StatCard label="Customers" value={p.customers} hint="In your scope" icon={UsersRound} />
              <StatCard
                label="Attention"
                value={p.attention.attention}
                tone="attention"
                hint={`${p.attention.watch} more on watch`}
                icon={Flag}
              />
              <StatCard
                label="Service follow-ups"
                value={p.customers_with_service_actions}
                tone="warning"
                hint="Customers with an action"
                icon={ClipboardList}
              />
              <StatCard
                label="Open needs"
                value={p.open_needs}
                tone="info"
                hint={`${p.customers_with_eligible_candidates} customers with eligible ideas`}
                icon={Target}
              />
            </div>
          </div>
          <div className="grid gap-6 xl:grid-cols-3">
            <Section title="Attention mix" description="Latest attention tier of every customer in scope." className="xl:order-2">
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
            <div className="min-w-0 xl:order-1 xl:col-span-2">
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
                    <CustomerTable rows={focus.data.items} caption="Customers with service actions" compact />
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
