import { CircleCheck, CircleX } from "lucide-react"
import type { ReactNode } from "react"

import type { Overview } from "../client"
import { EmptyState, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { formatDate, formatMoney, humanize } from "../lib/format"
import { useOverview } from "../lib/queries"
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
    <div className="grid gap-3 md:grid-cols-2">
      {o.totals.map((t) => (
        <div key={t.currency} className="rounded-lg border p-4">
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{t.currency}</p>
          <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted-foreground">Deposits</dt>
            <dd className="text-right font-semibold">
              <Money minor={t.deposits_minor} currency={t.currency} />
            </dd>
            <dt className="text-muted-foreground">of which joint</dt>
            <dd className="text-right">
              <Money minor={t.deposits_joint_minor} currency={t.currency} />
            </dd>
            <dt className="text-muted-foreground">Loans outstanding</dt>
            <dd className="text-right">
              <Money minor={t.loans_outstanding_minor} currency={t.currency} />
            </dd>
            <dt className="text-muted-foreground">Card balances</dt>
            <dd className="text-right">
              <Money minor={t.card_balances_minor} currency={t.currency} />
            </dd>
            <dt className="text-muted-foreground">Investments (cost)</dt>
            <dd className="text-right">
              <Money minor={t.investments_cost_minor} currency={t.currency} />
            </dd>
            <dt className="text-muted-foreground">Insurance cover</dt>
            <dd className="text-right text-muted-foreground">
              <Money minor={t.insurance_cover_minor} currency={t.currency} />
            </dd>
          </dl>
        </div>
      ))}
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
          <Section title="Totals by currency" description={`Held on ${formatDate(o.as_of)}; nothing is added across currencies.`}>
            <Totals o={o} />
          </Section>
        </div>
        <Section title="Data freshness and checks">
          <ul className="grid gap-2 text-sm">
            {o.freshness.map((f) => (
              <li key={f.source} className="flex items-center justify-between gap-2">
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
      <ul className="list-disc pl-5 text-xs text-muted-foreground">
        {o.notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </div>
  )
}
