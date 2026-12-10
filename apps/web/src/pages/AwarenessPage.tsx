import { Info } from "lucide-react"

import { BarList } from "../components/charts"
import { ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Table, TableBody, TableCell, TableHead, TableRow } from "../components/ui/table"
import { CHOICE_LABEL, cell, hidden, scoreText, useAwareness } from "../lib/education"
import { useAuth } from "../lib/auth"
import { humanize } from "../lib/format"
import { TrackingHealthCard } from "./WealthTracking"

const SCOPE_LABEL: Record<string, string> = {
  rm: "your customers",
  branch: "your branch's customers",
  institution: "all customers (stated purpose recorded)",
  none: "no customers",
}

const LEVEL: Record<string, string> = { not_interested: "Not interested", unsure: "Unsure", interested: "Interested" }

function transitionText(key: string): string {
  const [from = "", to = ""] = key.split("->")
  return from === to ? `${LEVEL[from] ?? humanize(from)} (no change)` : `${LEVEL[from] ?? humanize(from)} → ${LEVEL[to] ?? humanize(to)}`
}

export function AwarenessPage() {
  const report = useAwareness()
  const { user } = useAuth()
  const seesHealth = user?.role === "manager" || user?.role === "compliance"
  if (report.isPending) return <LoadingBlock label="Loading awareness report" rows={4} />
  if (report.isError) return <ErrorState message={report.error.message} />
  const r = report.data
  const k = r.knowledge
  const ic = r.informed_choice
  const min = r.min_cell
  const knowledge = [
    { key: "before", label: "Average before", value: k.mean_pre_points },
    { key: "after", label: "Average after", value: k.mean_post_points },
  ]
  const hasKnowledge = knowledge.some((item) => item.value !== null)
  return (
    <div className="grid gap-5">
      <PageHeader
        title="Awareness and informed choices"
        description={`Education outcomes for ${SCOPE_LABEL[r.scope] ?? r.scope}. Groups smaller than ${String(min)} customers are hidden (shown as <${String(min)}).`}
      />
      <p role="note" className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/5 p-3 text-sm">
        <Info className="mt-0.5 size-4 shrink-0" aria-hidden />
        {r.disclaimer}
      </p>
      <TrackingHealthCard enabled={seesHealth} />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Customers with consent" value={r.customers} />
        <StatCard label="Took part in education" value={r.participants} />
        <StatCard label="Opted out of education" value={cell(r.opted_out, min)} hint="Respected: nothing is offered to them" />
        <StatCard
          label="Informed choice rate"
          value={ic.rate_bps === null ? "Hidden" : `${scoreText(ic.rate_bps)}%`}
          tone="info"
          hint={`${cell(ic.numerator, min)} of ${cell(ic.denominator, min)} with a recorded choice; no action counts`}
        />
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Knowledge before and after" description="100 x correct / answered on equivalent illustrative forms. Only customers with both checks count; skipped questions are not scored as wrong.">
          {hasKnowledge && (
            <div className="mb-3 rounded-xl border bg-background/55 p-3">
              <BarList
                title="Average knowledge score out of 100"
                maximum={100}
                bars={knowledge.map(({ key, label, value }) => ({
                  key, label, value: value === null ? null : Number(value),
                  display: value === null ? "Hidden" : `${value} / 100`,
                }))}
              />
            </div>
          )}
          <Table aria-label="Knowledge before and after">
            <TableBody>
              <TableRow><TableHead scope="row">Customers with both checks</TableHead><TableCell className="tabular">{cell(k.paired_n, min)}</TableCell></TableRow>
              {!hasKnowledge && knowledge.map(({ key, label, value }) => (
                <TableRow key={key}><TableHead scope="row">{label}</TableHead><TableCell className="tabular">{hidden(value)}</TableCell></TableRow>
              ))}
              <TableRow><TableHead scope="row">Average change (points)</TableHead><TableCell className="tabular font-medium">{hidden(k.mean_gain_points)}</TableCell></TableRow>
              <TableRow><TableHead scope="row">Before only (no later check)</TableHead><TableCell className="tabular">{cell(k.pre_only, min)}</TableCell></TableRow>
              <TableRow><TableHead scope="row">After only</TableHead><TableCell className="tabular">{cell(k.post_only, min)}</TableCell></TableRow>
              <TableRow><TableHead scope="row">Pairs with a skipped question</TableHead><TableCell className="tabular">{cell(k.paired_incomplete, min)}</TableCell></TableRow>
            </TableBody>
          </Table>
        </Section>
        <Section title="Choices recorded" description="Latest documented voluntary choice per customer who took part. There is no target to increase investment.">
          <BarList title="Customers by recorded choice" bars={Object.entries(ic.choice_mix).map(([choice, value]) => ({
            key: choice, label: CHOICE_LABEL[choice] ?? humanize(choice), value, display: cell(value, min),
          }))} />
        </Section>
      </div>
      <Section
        title="Meeting plans and customer outcomes"
        description="Adviser decisions on RM plans and each plan's latest outcome. Uptake of an approved plan is not proof that it was suitable or that it caused anything."
      >
        <Table aria-label="Meeting plans and customer outcomes">
          <TableBody>
            <TableRow><TableHead scope="row">Plans</TableHead><TableCell className="tabular">{cell(r.plans.plans, min)}</TableCell></TableRow>
            <TableRow><TableHead scope="row">Approved / rejected by an adviser</TableHead><TableCell className="tabular">{cell(r.plans.approved, min)} / {cell(r.plans.rejected, min)}</TableCell></TableRow>
            <TableRow><TableHead scope="row">Approval rate among decided plans</TableHead><TableCell className="tabular">{r.plans.approval_rate_bps == null ? "Hidden" : `${scoreText(r.plans.approval_rate_bps)}%`}</TableCell></TableRow>
            <TableRow><TableHead scope="row">Approved plans the customer accepted</TableHead><TableCell className="tabular">{r.plans.approved_uptake_bps == null ? "Hidden" : `${scoreText(r.plans.approved_uptake_bps)}%`}</TableCell></TableRow>
            <TableRow><TableHead scope="row">Declined / no action / cancelled</TableHead><TableCell className="tabular">{cell(r.plans.declined, min)} / {cell(r.plans.no_action, min)} / {cell(r.plans.cancelled, min)}</TableCell></TableRow>
            <TableRow><TableHead scope="row">Complaints (rate among plans with an outcome)</TableHead><TableCell className="tabular">{cell(r.plans.complaint, min)} ({r.plans.complaint_rate_bps == null ? "hidden" : `${scoreText(r.plans.complaint_rate_bps)}%`})</TableCell></TableRow>
          </TableBody>
        </Table>
      </Section>
      <Section title="Sector interest: first answer to latest" description="Counts of how customers' stated interest moved. Stated interest is not suitability or intent to buy.">
        {Object.keys(r.interest_transitions).length ? (
          <BarList title="Customer-sector pairs by change in interest" bars={Object.entries(r.interest_transitions).map(([key, value]) => ({
            key, label: transitionText(key), value, display: cell(value, min),
          }))} />
        ) : (
          <p className="text-sm text-muted-foreground">No interest recorded.</p>
        )}
      </Section>
    </div>
  )
}
