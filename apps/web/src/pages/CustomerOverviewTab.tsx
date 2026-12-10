import { ArrowUpRight, CircleCheck, CircleX, Landmark } from "lucide-react"
import type { ReactNode } from "react"
import { Link } from "react-router"

import type { Overview } from "../client"
import { BarList } from "../components/charts"
import { EmptyState, Section } from "../components/common"
import { RecordCorrections } from "../components/RecordCorrections"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { formatDate, formatMoney, humanize } from "../lib/format"
import { useOverview } from "../lib/queries"
import { cn } from "../lib/utils"
import { useCustomerId } from "./CustomerPage"

function Money({ minor, currency }: { minor: number | null | undefined; currency: string }) {
  return <span className="tabular whitespace-nowrap">{formatMoney(minor, currency)}</span>
}

function SimpleTable({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          {head.map((h) => (
            <TableHead key={h} scope="col">
              {h}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((cells, i) => (
          <TableRow key={i}>
            {cells.map((c, j) => (
              <TableCell key={j}>{c}</TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function Totals({ o }: { o: Overview }) {
  if (!o.totals.length) return <EmptyState title="Nothing held today" />
  return (
    <div className={cn("stagger grid gap-3", o.totals.length > 1 && "md:grid-cols-2")}>
      {o.totals.map((t) => {
        const rows: [string, string, number | null | undefined][] = [
          ["deposits", "Deposits", t.deposits_minor],
          ["loans", "Loans outstanding", t.loans_outstanding_minor],
          ["cards", "Card balances", t.card_balances_minor],
          ["investments", "Investments (cost)", t.investments_cost_minor],
          ["insurance", "Insurance cover", t.insurance_cover_minor],
        ]
        return (
          <div key={t.currency} className="rounded-xl border bg-background/60 p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
                  <Landmark aria-hidden className="size-4 text-primary" /> Deposits · {t.currency}
                </p>
                <p className="mt-1.5 text-2xl font-semibold tracking-tight"><Money minor={t.deposits_minor} currency={t.currency} /></p>
              </div>
              <p className="text-xs text-muted-foreground">
                of which joint <Money minor={t.deposits_joint_minor} currency={t.currency} />
              </p>
            </div>
            <div className="mt-3">
              <BarList
                title={`Holdings in ${t.currency}`}
                bars={rows.map(([key, label, minor]) => ({
                  key,
                  label,
                  value: minor ?? 0,
                  display: <Money minor={minor} currency={t.currency} />,
                }))}
              />
            </div>
          </div>
        )
      })}
    </div>
  )
}

export function CustomerOverviewTab() {
  const customerId = useCustomerId()
  const { data: o } = useOverview(customerId)
  if (!o) return null
  return (
    <div className="grid gap-5">
      <div className="grid gap-5 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section
            title="Totals by currency"
            description={`Balances on ${formatDate(o.as_of)}. Each currency is shown separately.`}
            actions={<Button asChild size="sm" variant="outline"><Link to="../graph">View graph <ArrowUpRight /></Link></Button>}
          >
            <Totals o={o} />
          </Section>
        </div>
        <Section title="Data freshness and checks">
          <ul className="grid divide-y text-sm">
            {o.freshness.map((f) => (
              <li key={f.source} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>{humanize(f.source)}</span>
                <span className="flex items-center gap-2">
                  <span className="text-muted-foreground">{formatDate(f.latest)}</span>
                  {f.stale && (
                    <Badge variant="outline" className="border-warning/40 text-warning">
                      Stale
                    </Badge>
                  )}
                </span>
              </li>
            ))}
          </ul>
          <ul className="mt-4 grid gap-1.5 border-t pt-3 text-sm">
            {o.checks.map((c) => (
              <li key={c.name} className="flex items-start gap-2" title={c.detail}>
                {c.ok ? (
                  <CircleCheck aria-label="passed" className="mt-0.5 size-4 shrink-0 text-success" />
                ) : (
                  <CircleX aria-label="failed" className="mt-0.5 size-4 shrink-0 text-destructive" />
                )}
                <span>{humanize(c.name)}</span>
              </li>
            ))}
          </ul>
        </Section>
      </div>

      <Section title="Accounts" description="Joint accounts show the full balance; signatory-only accounts are not counted.">
        {o.accounts.length ? (
          <SimpleTable
            head={["Account", "Type", "Role", "Balance", "As of", "Maturity"]}
            rows={o.accounts.map((a) => [
              <span key="id" className="font-medium">
                {a.account_id}
              </span>,
              humanize(a.account_type),
              <span key="role" className="flex items-center gap-1.5">
                {humanize(a.role)}
                {a.joint && <Badge variant="outline">Joint · {a.owners}</Badge>}
                {!a.counted_in_totals && <Badge variant="outline">Not counted</Badge>}
              </span>,
              <Money key="bal" minor={a.balance_minor} currency={a.currency} />,
              formatDate(a.balance_as_of),
              a.maturity_date ? formatDate(a.maturity_date) : "—",
            ])}
          />
        ) : (
          <EmptyState title="No accounts" />
        )}
      </Section>

      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Loans">
          {o.loans.length ? (
            <SimpleTable
              head={["Loan", "Type", "Outstanding", "Next due"]}
              rows={o.loans.map((l) => [
                l.loan_id,
                humanize(l.loan_type),
                <Money key="o" minor={l.outstanding_principal_minor} currency={l.currency} />,
                formatDate(l.next_due),
              ])}
            />
          ) : (
            <EmptyState title="No active loans" />
          )}
        </Section>
        <Section title="Cards">
          {o.cards.length ? (
            <SimpleTable
              head={["Card", "Type", "Statement balance", "Period end"]}
              rows={o.cards.map((c) => [
                `•••• ${c.last4}`,
                humanize(c.card_type),
                <Money key="b" minor={c.statement_balance_minor} currency={c.currency} />,
                formatDate(c.statement_period_end),
              ])}
            />
          ) : (
            <EmptyState title="No cards" />
          )}
        </Section>
        <Section title="Investments" description="At cost basis: no market prices are available.">
          {o.investments.length ? (
            <SimpleTable
              head={["Holding", "Type", "Units", "Cost basis"]}
              rows={o.investments.map((w) => [
                w.instrument_ref,
                humanize(w.instrument_type),
                <span key="u" className="tabular">
                  {w.units}
                </span>,
                <Money key="c" minor={w.cost_basis_minor} currency={w.currency} />,
              ])}
            />
          ) : (
            <EmptyState title="No investments" />
          )}
        </Section>
        <Section title="Insurance" description="Cover is context, not an asset.">
          {o.insurance.length ? (
            <SimpleTable
              head={["Policy", "Type", "Cover", "Status"]}
              rows={o.insurance.map((i) => [
                i.policy_id,
                humanize(i.policy_type),
                <Money key="c" minor={i.sum_assured_minor} currency={i.currency} />,
                humanize(i.status),
              ])}
            />
          ) : (
            <EmptyState title="No policies" />
          )}
        </Section>
      </div>
      <RecordCorrections customerId={customerId} />
      <ul className="list-disc pl-5 text-xs text-muted-foreground">
        {o.notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </div>
  )
}
