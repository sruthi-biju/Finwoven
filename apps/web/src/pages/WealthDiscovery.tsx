import { Info } from "lucide-react"
import { useState } from "react"

import type { CandidateOut, GoalOut, InterestIn, Scenario } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { Donut } from "../components/charts"
import { EmptyState, ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { newIdempotencyKey } from "../lib/actions"
import { formatDate, formatDateTime, formatMoney, humanize } from "../lib/format"
import { reasonText, topSectors, useCandidates, useInterests, useRecordInterest, useRunScenario, useScenarioHistory } from "../lib/matching"
import { bpsToPercent, useSectors } from "../lib/research"
import { toMinor } from "../lib/wealth"

const field = "grid gap-1 text-sm"
const control =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
const table = "w-full text-sm [&_td]:px-2 [&_td]:py-1.5 [&_td]:align-top [&_th]:px-2 [&_th]:py-1.5 [&_th]:text-left [&_th]:font-medium [&_th]:text-muted-foreground"

const RESPONSE_STYLE: Record<string, string> = {
  interested: "border-success/40 text-success",
  unsure: "border-warning/40 text-warning",
  not_interested: "",
}
const RESPONSE_LABEL: Record<string, string> = {
  interested: "Interested",
  unsure: "Unsure",
  not_interested: "Not interested",
}
const FAMILY_LABEL: Record<string, string> = {
  direct_equity: "Shares",
  mutual_fund: "Mutual fund",
  etf: "ETF",
  ipo: "IPO",
  pre_ipo: "Pre-IPO",
  deposits: "Deposits",
  etfs: "ETF",
  equity_funds: "Equity fund",
  debt_funds: "Debt fund",
  hybrid_funds: "Hybrid fund",
}
const STATUS_STYLE: Record<string, string> = {
  feasible: "border-success/40 text-success",
  review_required: "border-warning/40 text-warning",
  infeasible: "border-destructive/40 text-destructive",
}
const STATUS_LABEL: Record<string, string> = {
  feasible: "Scenario computed",
  review_required: "Review required",
  infeasible: "No scenario within the limits",
}

/** Sector names carry a "(synthetic research)" suffix; the tables say so once instead. */
function shortSector(name: string): string {
  return name.replace(/\s*\(synthetic research\)$/i, "")
}

function useSectorName() {
  const sectors = useSectors()
  const names = new Map((sectors.data ?? []).map((s) => [s.sector_key, s.name]))
  return { sectors: sectors.data ?? [], name: (key: string) => shortSector(names.get(key) ?? humanize(key)) }
}

// ---------------------------------------------------------------- interests

function InterestDialog({ customerId, onClose }: { customerId: string; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const { sectors } = useSectorName()
  const [sector, setSector] = useState("")
  const [response, setResponse] = useState<InterestIn["response"]>("interested")
  const [aspect, setAspect] = useState("")
  const [question, setQuestion] = useState("")
  const write = useRecordInterest(customerId)
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        write.mutate(
          {
            key,
            body: {
              sector_key: sector,
              response,
              aspect: aspect ? (aspect as NonNullable<InterestIn["aspect"]>) : null,
              question: question.trim() || null,
            },
          },
          { onSuccess: onClose },
        )
      }}
    >
      <p className="text-sm text-muted-foreground">
        Record what the customer said. Interest only orders what to discuss; it never makes a product eligible.
      </p>
      <label className={field}>
        Sector
        <select className={control} required value={sector} onChange={(e) => { setSector(e.target.value) }}>
          <option value="">Choose a sector</option>
          {sectors.map((s) => (
            <option key={s.sector_key} value={s.sector_key}>
              {s.name}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="grid gap-1 text-sm">
        <legend className="mb-1">Customer's response</legend>
        <div className="flex flex-wrap gap-4">
          {(["interested", "unsure", "not_interested"] as const).map((r) => (
            <label key={r} className="flex items-center gap-2">
              <input type="radio" name="response" checked={response === r} onChange={() => { setResponse(r) }} />
              {RESPONSE_LABEL[r]}
            </label>
          ))}
        </div>
      </fieldset>
      <label className={field}>
        What drew their attention (optional)
        <select className={control} value={aspect} onChange={(e) => { setAspect(e.target.value) }}>
          <option value="">Not stated</option>
          {["growth_story", "policy_support", "technology", "diversification", "values", "other"].map((a) => (
            <option key={a} value={a}>
              {humanize(a)}
            </option>
          ))}
        </select>
      </label>
      <label className={field}>
        Customer's question (optional, no personal details)
        <Input maxLength={300} value={question} onChange={(e) => { setQuestion(e.target.value) }} />
      </label>
      {write.error && <p className="text-sm text-destructive">{write.error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={write.isPending}>
          {write.isPending ? "Saving…" : "Record interest"}
        </Button>
      </div>
    </form>
  )
}

function InterestsSection({ customerId, canWrite }: { customerId: string; canWrite: boolean }) {
  const interests = useInterests(customerId)
  const { name } = useSectorName()
  const [open, setOpen] = useState(false)
  return (
    <Section
      title="Sector interests"
      description="What the customer said about sectors, newest answer per sector. Used to order the discussion, never to decide eligibility."
      actions={
        canWrite ? (
          <Button size="sm" variant="outline" onClick={() => { setOpen(true) }}>
            Record interest
          </Button>
        ) : undefined
      }
    >
      {interests.isPending ? (
        <LoadingBlock label="Loading sector interests" rows={2} />
      ) : interests.isError ? (
        <ErrorState message={interests.error.message} />
      ) : interests.data.current.length ? (
        <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {interests.data.current.map((i) => (
            <li key={i.feedback_id} className="rounded-lg border p-3 text-sm">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">{name(i.sector_key)}</span>
                <Badge variant="outline" className={RESPONSE_STYLE[i.response] ?? ""}>
                  {RESPONSE_LABEL[i.response] ?? humanize(i.response)}
                </Badge>
              </div>
              {i.aspect && <p className="mt-1 text-xs text-muted-foreground">Drawn by: {humanize(i.aspect).toLowerCase()}</p>}
              {i.question && <p className="mt-1 text-xs italic">“{i.question}”</p>}
              <p className="mt-1 text-xs text-muted-foreground">
                {formatDate(i.recorded_at)} · {i.source === "rm_entry" ? "recorded by RM" : humanize(i.source)}
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState title="No sector interests recorded">{interests.data.note}</EmptyState>
      )}
      <FormDialog open={open} title="Record sector interest" onClose={() => { setOpen(false) }}>
        <InterestDialog customerId={customerId} onClose={() => { setOpen(false) }} />
      </FormDialog>
    </Section>
  )
}

// ---------------------------------------------------------------- comparison

function CandidateRow({ c, name }: { c: CandidateOut; name: (k: string) => string }) {
  const t = c.terms
  return (
    <tr className="border-t">
      <td>
        <span className="font-medium">{c.name}</span>
        <span className="block text-xs text-muted-foreground">{FAMILY_LABEL[c.family] ?? humanize(c.family)}</span>
      </td>
      <td>
        {c.eligible ? (
          <Badge variant="outline" className="border-success/40 text-success">
            Can be discussed
          </Badge>
        ) : (
          <ul className="grid gap-0.5 text-xs text-destructive">
            {c.reasons.map((r) => (
              <li key={r}>{reasonText(r, name)}</li>
            ))}
          </ul>
        )}
      </td>
      <td className="tabular">{c.score_bps === null ? "—" : `${String(Math.floor(c.score_bps / 100))} / 100`}</td>
      <td className="text-xs">
        {topSectors(c.sectors, 2).map(([k, v]) => (
          <span key={k} className="block">
            {name(k)} {bpsToPercent(v, false)}
          </span>
        ))}
      </td>
      <td className="tabular text-xs">
        {t ? (
          <>
            <span className="block whitespace-nowrap">{bpsToPercent(t.ongoing_fee_bps, false)} a year</span>
            {t.entry_fee_bps > 0 && <span className="block whitespace-nowrap">entry {bpsToPercent(t.entry_fee_bps, false)}</span>}
            {t.exit_fee_bps > 0 && <span className="block whitespace-nowrap">exit {bpsToPercent(t.exit_fee_bps, false)}</span>}
          </>
        ) : (
          "—"
        )}
      </td>
      <td className="text-xs">
        {t ? (
          <>
            {humanize(t.liquidity_class)}, T+{t.settlement_days}
            {t.lockup_until && <span className="block">locked until {formatDate(t.lockup_until)}</span>}
          </>
        ) : (
          "—"
        )}
      </td>
      <td className="tabular text-xs">{t ? formatMoney(t.min_investment_minor, c.currency) : "—"}</td>
    </tr>
  )
}

function ComparisonView({ customerId, goalKey, currency }: { customerId: string; goalKey: string; currency: string }) {
  const comparison = useCandidates(customerId, goalKey)
  const { name } = useSectorName()
  const [showGated, setShowGated] = useState(false)
  if (comparison.isPending) return <LoadingBlock label="Comparing products" rows={4} />
  if (comparison.isError) return <ErrorState message={comparison.error.message} />
  const c = comparison.data
  const eligible = c.candidates.filter((x) => x.eligible).length
  const gated = c.candidates.length - eligible
  const shown = showGated ? c.candidates : c.candidates.filter((x) => x.eligible)
  return (
    <div className="grid gap-3">
      <p className="text-sm">
        <span className="font-medium">{eligible}</span> of {c.candidates.length} products can be discussed for a{" "}
        {c.horizon === "immediate" ? "need under 6 months" : `${humanize(c.horizon).toLowerCase()} horizon`}. Order is by goal fit, declared
        interest, diversification against current holdings and evidence quality; it is not a forecast of returns.
      </p>
      <div className="overflow-x-auto rounded-lg border" tabIndex={0} role="region" aria-label="Product comparison">
        <table className={table}>
          <thead>
            <tr>
              <th scope="col">Product</th>
              <th scope="col">Status</th>
              <th scope="col">Order score</th>
              <th scope="col">Main sectors</th>
              <th scope="col">Fees</th>
              <th scope="col">Liquidity</th>
              <th scope="col">Minimum</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((x) => (
              <CandidateRow key={x.instrument_key} c={x} name={name} />
            ))}
          </tbody>
        </table>
      </div>
      {gated > 0 && (
        <Button variant="outline" size="sm" className="justify-self-start" aria-expanded={showGated} onClick={() => { setShowGated(!showGated) }}>
          {showGated ? "Hide products that cannot be discussed" : `Show ${String(gated)} products that cannot be discussed, with reasons`}
        </Button>
      )}
      <p className="text-xs text-muted-foreground">
        {c.disclaimer} Policy {c.policy ? `v${String(c.policy.version)} (${humanize(c.policy.approval_basis ?? "")})` : "missing"}. Existing
        holdings: {c.holdings.count}
        {c.holdings.unmapped_minor > 0 ? `, ${formatMoney(c.holdings.unmapped_minor, currency)} without a sector breakdown` : ""}.
      </p>
    </div>
  )
}

// ---------------------------------------------------------------- scenario

/** "6.0014" -> "6.0" without float maths. */
function yearsText(years: string): string {
  const [whole = "0", fraction = ""] = years.split(".")
  return `${whole}.${(fraction + "0").slice(0, 1)}`
}

function ScenarioView({ s }: { s: Scenario }) {
  const { name } = useSectorName()
  const tones = ["text-primary", "text-info", "text-warning", "text-success", "text-muted-foreground"]
  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge variant="outline" className={STATUS_STYLE[s.status] ?? ""}>
          {STATUS_LABEL[s.status] ?? humanize(s.status)}
        </Badge>
        <span>
          {formatMoney(s.amount_minor, s.currency)} over about {yearsText(s.years)} years
        </span>
        <span className="text-xs text-muted-foreground">computed {formatDateTime(s.computed_at)}</span>
      </div>
      <p className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/5 p-2 text-xs">
        <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        {s.label}
      </p>
      {s.reasons.length > 0 && (
        <ul className="grid gap-1 text-sm">
          {s.reasons.map((r) => (
            <li key={r}>{reasonText(r, name)}</li>
          ))}
        </ul>
      )}
      {s.lines.length > 0 && (
        <div className="fw-panel rounded-2xl border bg-card p-4 sm:p-5">
          <h3 className="mb-4 text-base font-semibold">Illustrative allocation</h3>
          <Donut
            title="Illustrative allocation"
            centreLabel="Scenario amount"
            centreValue={formatMoney(s.amount_minor, s.currency)}
            slices={s.lines.map((line, index) => ({
              key: line.instrument_key,
              label: line.name,
              value: line.weight_bps,
              display: bpsToPercent(line.weight_bps, false),
              tone: tones[index % tones.length] ?? "text-primary",
            }))}
          />
        </div>
      )}
      {s.lines.length > 0 && (
        <div className="overflow-x-auto rounded-lg border" tabIndex={0} role="region" aria-label="Scenario split">
          <table className={table}>
            <thead>
              <tr>
                <th scope="col">Product</th>
                <th scope="col">Share</th>
                <th scope="col">Amount</th>
                <th scope="col">Fees a year</th>
                <th scope="col">Stress loss</th>
              </tr>
            </thead>
            <tbody>
              {s.lines.map((ln) => (
                <tr key={ln.instrument_key} className="border-t">
                  <td>
                    <span className="font-medium">{ln.name}</span>
                    <span className="block text-xs text-muted-foreground">{FAMILY_LABEL[ln.family] ?? humanize(ln.family)}</span>
                  </td>
                  <td className="tabular">{bpsToPercent(ln.weight_bps, false)}</td>
                  <td className="tabular">{formatMoney(ln.amount_minor, s.currency)}</td>
                  <td className="tabular">{formatMoney(ln.ongoing_fee_annual_minor, s.currency)}</td>
                  <td className="tabular">{formatMoney(ln.stress_loss_minor, s.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <div className="fw-panel rounded-xl border bg-card p-4 text-sm">
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">No new investment</p>
          <p className="tabular mt-1 font-medium">{formatMoney(s.no_new_investment.value_minor, s.currency)}</p>
          <p className="text-xs text-muted-foreground">
            Gap to goal {formatMoney(s.no_new_investment.funding_gap_minor, s.currency)}. Always a valid choice.
          </p>
        </div>
        {s.projections &&
          (["downside", "base", "upside"] as const).map((k) => {
            const p = s.projections?.[k]
            return p ? (
              <div key={k} className="fw-panel rounded-xl border bg-card p-4 text-sm">
                <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{humanize(k)} assumption</p>
                <p className="tabular mt-1 font-medium">{formatMoney(p.value_minor, s.currency)}</p>
                <p className="text-xs text-muted-foreground">Gap to goal {formatMoney(p.funding_gap_minor, s.currency)}, after fees</p>
              </div>
            ) : null
          })}
      </div>
      {s.status === "feasible" && (
        <div className="grid gap-1 text-sm">
          <p>
            Stress loss {formatMoney(s.stress_loss_minor ?? 0, s.currency)} against a loss budget of{" "}
            {formatMoney(s.loss_budget_minor ?? 0, s.currency)}.
            {s.fees && <> Fees over the horizon about {formatMoney(s.fees.ongoing_over_horizon_minor, s.currency)}.</>}
          </p>
          {s.sector_exposure_bps && (
            <p className="text-xs text-muted-foreground">
              Look-through sectors:{" "}
              {topSectors(s.sector_exposure_bps, 6)
                .map(([k, v]) => `${name(k)} ${bpsToPercent(v, false)}`)
                .join(", ")}
              . Limits: {bpsToPercent(s.caps_bps?.instrument, false)} per product, {bpsToPercent(s.caps_bps?.issuer, false)} per issuer,{" "}
              {bpsToPercent(s.caps_bps?.sector, false)} per sector.
            </p>
          )}
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        Policy {s.policy ? `v${String(s.policy.version)} (${humanize(s.policy.approval_basis ?? "")})` : "missing"}. Returns are policy assumptions,
        not forecasts. Any recommendation needs adviser review.
      </p>
    </div>
  )
}

function ScenarioForm({ customerId, goal }: { customerId: string; goal: GoalOut }) {
  const [amount, setAmount] = useState("")
  const [invalid, setInvalid] = useState<string | null>(null)
  const run = useRunScenario(customerId)
  return (
    <div className="grid gap-3">
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          const minor = toMinor(amount, goal.currency)
          if (minor === null || minor === 0) {
            setInvalid("Enter an amount above zero.")
            return
          }
          setInvalid(null)
          run.mutate({ goal_key: goal.goal_key, amount_minor: minor })
        }}
      >
        <label className={field}>
          Amount to explore ({goal.currency})
          <Input inputMode="decimal" className="w-48" value={amount} onChange={(e) => { setAmount(e.target.value) }} />
        </label>
        <Button type="submit" disabled={run.isPending}>
          {run.isPending ? "Computing…" : "Run scenario"}
        </Button>
      </form>
      {invalid && <p className="text-sm text-destructive">{invalid}</p>}
      {run.error && <p className="text-sm text-destructive">{run.error.message}</p>}
      {run.data && run.data.goal_key === goal.goal_key && <ScenarioView s={run.data} />}
    </div>
  )
}

function ScenarioHistory({ customerId }: { customerId: string }) {
  const history = useScenarioHistory(customerId)
  if (history.isPending || history.isError || history.data.length === 0) return null
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-muted-foreground">Earlier scenarios ({history.data.length})</summary>
      <ul className="mt-2 grid gap-1">
        {history.data.slice(0, 10).map((h) => (
          <li key={h.scenario_id} className="flex flex-wrap gap-2">
            <span>{formatDateTime(h.computed_at)}</span>
            <span className="tabular">{formatMoney(h.amount_minor, h.currency)}</span>
            <span>{STATUS_LABEL[h.status] ?? humanize(h.status)}</span>
            {h.policy_version !== null && <span className="text-muted-foreground">policy v{h.policy_version}</span>}
          </li>
        ))}
      </ul>
    </details>
  )
}

// ---------------------------------------------------------------- page section

export function DiscoverySections({ customerId, goals, canWrite, canCalculate }: { customerId: string; goals: GoalOut[]; canWrite: boolean; canCalculate: boolean }) {
  const active = goals.filter((g) => g.status === "active")
  const [goalKey, setGoalKey] = useState<string | null>(null)
  const goal = active.find((g) => g.goal_key === goalKey) ?? active[0] ?? null
  return (
    <>
      <InterestsSection customerId={customerId} canWrite={canWrite} />
      <Section
        title="Products and scenarios"
        description="Compare products for one goal, then explore an illustrative split. Illustrative scenario, not advice."
        actions={
          active.length > 1 ? (
            <label className="flex items-center gap-2 text-sm">
              Goal
              <select className={`${control} w-56`} value={goal?.goal_key ?? ""} onChange={(e) => { setGoalKey(e.target.value) }}>
                {active.map((g) => (
                  <option key={g.goal_key} value={g.goal_key}>
                    {g.label}
                  </option>
                ))}
              </select>
            </label>
          ) : undefined
        }
      >
        {goal ? (
          <div className="grid gap-6">
            <p className="text-sm">
              Goal <span className="font-medium">{goal.label}</span>: {formatMoney(goal.target_amount_minor, goal.currency)} by{" "}
              {formatDate(goal.target_date)}.
            </p>
            <ComparisonView customerId={customerId} goalKey={goal.goal_key} currency={goal.currency} />
            <div className="grid gap-3 border-t pt-4">
              <h3 className="text-sm font-semibold">Allocation scenario</h3>
              {canCalculate ? (
                <ScenarioForm key={goal.goal_key} customerId={customerId} goal={goal} />
              ) : (
                <p className="text-sm text-muted-foreground">Advisers review plans and do not run scenarios; earlier ones are listed below.</p>
              )}
              <ScenarioHistory customerId={customerId} />
            </div>
          </div>
        ) : (
          <EmptyState title="No active goal">Record a goal to compare products and explore scenarios.</EmptyState>
        )}
      </Section>
    </>
  )
}
