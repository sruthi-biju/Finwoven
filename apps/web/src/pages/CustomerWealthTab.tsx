import { CircleAlert, ShieldCheck } from "lucide-react"
import { useState, type ReactNode } from "react"

import type { FactIn, GoalIn, Readiness, WealthProfile } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { newIdempotencyKey } from "../lib/actions"
import { useAuth } from "../lib/auth"
import { formatDate, formatDateTime, formatMoney, humanize } from "../lib/format"
import {
  toMinor,
  useEvaluate,
  useQuestionnaire,
  useReadinessHistory,
  useWealthProfile,
  useWealthWrite,
} from "../lib/wealth"
import { useCustomerId } from "./CustomerPage"
import { DiscoverySections } from "./WealthDiscovery"
import { EducationSection } from "./WealthEducation"
import { ErasureSection } from "./WealthErasure"
import { PlansSection } from "./WealthPlans"
import { TrackingSections } from "./WealthTracking"

const FAMILY_LABEL: Record<string, string> = {
  deposits: "Fixed and recurring deposits",
  debt_funds: "Debt mutual funds",
  hybrid_funds: "Hybrid mutual funds",
  equity_funds: "Equity mutual funds",
  etfs: "Exchange-traded funds",
  direct_equity: "Shares bought directly",
  ipo: "IPOs",
  pre_ipo: "Pre-IPO or unlisted shares",
}

const REASON: Record<string, string> = {
  consent_missing: "No wealth fact-find consent",
  consent_withdrawn: "Consent withdrawn",
  consent_expired: "Consent expired",
  legal_age_unverified: "Legal eligibility not verified",
  legal_eligibility_failed: "Not legally eligible",
  mixed_currencies: "Facts in more than one currency",
  reserve_shortfall: "Emergency reserve below policy",
  debt_service_high: "Debt repayments too high a share of income",
  no_income: "No income recorded",
  no_investable_surplus: "No investable surplus",
  financial_stress: "Recent repayment stress",
  questionnaire_missing: "No questionnaire answers",
  questionnaire_unconfirmed: "Answers not confirmed by the customer",
  questionnaire_review_due: "Questionnaire due for review",
  questionnaire_incomplete: "Questionnaire incomplete",
  research_only: "Research only",
  liquidity_need: "Money needed within 6 months",
  capacity_below_requirement: "Risk capacity too low",
  willingness_below_requirement: "Risk willingness too low",
  knowledge_gap: "Knowledge or experience gap",
  knowledge_unknown: "Knowledge not assessed",
  policy_missing: "No approved policy",
}

function reasonText(code: string): string {
  if (code in REASON) return REASON[code] ?? code
  for (const prefix of ["missing_", "unverified_", "disputed_", "stale_"]) {
    if (code.startsWith(prefix)) return `${humanize(prefix.slice(0, -1))}: ${humanize(code.slice(prefix.length)).toLowerCase()}`
  }
  return humanize(code)
}

const STATUS_STYLE: Record<string, string> = {
  READY: "border-success/40 text-success",
  REVIEW_REQUIRED: "border-warning/40 text-warning",
  NOT_READY: "border-destructive/40 text-destructive",
}
const STATUS_LABEL: Record<string, string> = {
  READY: "Ready to discuss",
  REVIEW_REQUIRED: "Review required",
  NOT_READY: "Not ready",
}

function StatusBadge({ status }: { status: string }) {
  return (
    <Badge variant="outline" className={STATUS_STYLE[status] ?? ""}>
      {STATUS_LABEL[status] ?? humanize(status)}
    </Badge>
  )
}

function VerificationBadge({ status }: { status: string }) {
  const style = status === "verified" ? "border-success/40 text-success" : status === "disputed" ? "border-destructive/40 text-destructive" : ""
  return (
    <Badge variant="outline" className={style}>
      {humanize(status)}
    </Badge>
  )
}

const field = "grid gap-1 text-sm"
const control =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
const CURRENCIES = ["INR", "USD", "EUR", "GBP", "SGD", "JPY"]

function factValue(f: WealthProfile["facts"][number]): string {
  if (f.amount_minor !== null && f.currency) return formatMoney(f.amount_minor, f.currency)
  if (f.count_value !== null) return String(f.count_value)
  if (f.flag_value !== null) return f.flag_value ? "Yes" : "No"
  return "—"
}

// ---------------------------------------------------------------- readiness

function Axis({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="fw-panel rounded-xl border bg-card p-4 shadow-card">
      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{title}</p>
      <div className="mt-1.5 text-sm">{children}</div>
    </div>
  )
}

function ReadinessView({ r }: { r: Readiness }) {
  const cap = r.capacity
  const families = Object.entries(r.families)
  // Reasons every family shares are shown once; each row then shows only its own.
  const common = families.length
    ? (families[0]?.[1].reasons ?? []).filter((reason) => families.every(([, f]) => f.reasons.includes(reason)))
    : []
  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge status={r.overall} />
        <span className="text-xs text-muted-foreground">
          Business date {formatDate(r.valid_at)}, as known {formatDateTime(r.known_at)}; policy v{r.policy?.version ?? "—"}
          {r.policy?.approval_basis === "seed_illustrative" && " (illustrative seed, not approved)"}
        </span>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Axis title="Risk willingness">
          {r.willingness.band ? humanize(r.willingness.band) : "Unknown"}
          {!r.willingness.validated && r.willingness.band && <span className="block text-xs text-muted-foreground">Unvalidated questionnaire</span>}
        </Axis>
        <Axis title="Risk capacity">
          {cap.band ? humanize(cap.band) : "Unknown"}
          {cap.reserve_months && <span className="block text-xs text-muted-foreground">Reserve {cap.reserve_months} months of expenses</span>}
          {cap.debt_service_bps !== null && cap.debt_service_bps !== undefined && (
            <span className="block text-xs text-muted-foreground">Repayments {(cap.debt_service_bps / 100).toFixed(1)}% of income</span>
          )}
        </Axis>
        <Axis title="Applies">
          {r.willingness.effective_band ? humanize(r.willingness.effective_band) : "Unknown"}
          {r.willingness.capacity_below_willingness && <span className="block text-xs text-muted-foreground">Capacity is lower than willingness</span>}
        </Axis>
        <Axis title="Loss the plan can absorb">
          {cap.loss_budget_minor !== null && cap.loss_budget_minor !== undefined && cap.currency
            ? formatMoney(cap.loss_budget_minor, cap.currency)
            : "Unknown"}
          <span className="block text-xs text-muted-foreground">Share of investable surplus, per policy</span>
        </Axis>
      </div>
      {common.length > 0 && (
        <div className="rounded-lg border border-warning/40 px-3 py-2 text-sm">
          <p className="font-medium">Before any product can be discussed</p>
          <ul className="mt-1 grid gap-0.5 text-muted-foreground sm:grid-cols-2" aria-label="Gates for every product family">
            {common.map((reason) => (
              <li key={reason}>{reasonText(reason)}</li>
            ))}
          </ul>
        </div>
      )}
      <ul className="grid gap-2" aria-label="Product families">
        {families.map(([family, f]) => {
          const own = f.reasons.filter((reason) => !common.includes(reason))
          return (
            <li key={family} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm">
              <span className="font-medium">{FAMILY_LABEL[family] ?? humanize(family)}</span>
              <span className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
                {own.map((reason) => (
                  <span key={reason} className="text-xs text-muted-foreground">
                    {reasonText(reason)}
                  </span>
                ))}
                <StatusBadge status={f.status} />
              </span>
            </li>
          )
        })}
      </ul>
      {(r.unknowns.length > 0 || r.notes.length > 0) && (
        <div className="grid gap-1 text-sm">
          {r.unknowns.length > 0 && (
            <p className="flex items-start gap-2">
              <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
              <span>Unknown: {r.unknowns.map((u) => humanize(u).toLowerCase()).join(", ")}</span>
            </p>
          )}
          {r.notes.map((n) => (
            <p key={n} className="text-muted-foreground">
              {n}
            </p>
          ))}
        </div>
      )}
      <p className="text-xs text-muted-foreground">{r.disclaimer}</p>
    </div>
  )
}

function ReadinessSection({ customerId, canWrite }: { customerId: string; canWrite: boolean }) {
  const evaluate = useEvaluate(customerId)
  const history = useReadinessHistory(customerId)
  return (
    <Section
      title="Readiness to discuss investments"
      description="Deterministic gates on consent, verified finances, goals and the questionnaire. Missing or unverified inputs make it abstain."
      actions={
        canWrite ? (
          <Button size="sm" onClick={() => { evaluate.mutate() }} disabled={evaluate.isPending}>
            <ShieldCheck aria-hidden />
            {evaluate.isPending ? "Checking…" : "Run readiness check"}
          </Button>
        ) : undefined
      }
    >
      {evaluate.isError && <ErrorState message={evaluate.error.message} />}
      {evaluate.data ? (
        <ReadinessView r={evaluate.data} />
      ) : (
        <EmptyState title="No check run in this visit">
          {history.data?.[0]
            ? `Last result: ${STATUS_LABEL[history.data[0].overall] ?? history.data[0].overall} on ${formatDateTime(history.data[0].computed_at)}.`
            : "Run the check to see where this customer stands."}
        </EmptyState>
      )}
    </Section>
  )
}

// ---------------------------------------------------------------- dialogs

type Dialog = "consent" | "fact" | "goal" | "questionnaire" | null

function Footer({ pending, error, onClose, label }: { pending: boolean; error: Error | null; onClose: () => void; label: string }) {
  return (
    <>
      {error && <p className="text-sm text-destructive">{error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : label}
        </Button>
      </div>
    </>
  )
}

function ConsentDialog({ customerId, current, onClose }: { customerId: string; current: string | null; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const [status, setStatus] = useState<"granted" | "withdrawn">(current === "granted" ? "withdrawn" : "granted")
  const [note, setNote] = useState("")
  const write = useWealthWrite(customerId)
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        write.mutate({ key, write: { kind: "consent", body: { status, note: note || null } } }, { onSuccess: onClose })
      }}
    >
      <p className="text-sm text-muted-foreground">
        Consent to collect and use financial facts for a wealth conversation. A withdrawal is recorded as a new version; the earlier grant stays in the history.
      </p>
      <label className={field}>
        <span className="text-muted-foreground">Consent</span>
        <select className={control} value={status} onChange={(e) => { setStatus(e.target.value as "granted" | "withdrawn") }}>
          <option value="granted">Granted from today</option>
          <option value="withdrawn">Withdrawn from today</option>
        </select>
      </label>
      <label className={field}>
        <span className="text-muted-foreground">Note (optional)</span>
        <Input value={note} maxLength={500} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      <Footer pending={write.isPending} error={write.error} onClose={onClose} label="Record consent" />
    </form>
  )
}

const FACT_TYPES: FactIn["fact_type"][] = [
  "net_income_monthly",
  "essential_expenses_monthly",
  "emergency_reserve",
  "debt_service_monthly",
  "investable_surplus",
  "dependants",
  "external_holdings_known",
  "legal_age_verified",
]

function FactDialog({ customerId, onClose }: { customerId: string; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const [type, setType] = useState<FactIn["fact_type"]>("net_income_monthly")
  const [amount, setAmount] = useState("")
  const [currency, setCurrency] = useState("INR")
  const [count, setCount] = useState("0")
  const [flag, setFlag] = useState("true")
  const [status, setStatus] = useState<NonNullable<FactIn["verification_status"]>>("declared")
  const [note, setNote] = useState("")
  const [invalid, setInvalid] = useState<string | null>(null)
  const write = useWealthWrite(customerId)
  const kind = type === "dependants" ? "count" : type === "external_holdings_known" || type === "legal_age_verified" ? "flag" : "money"
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        const body: FactIn = { fact_type: type, verification_status: status, note: note || null }
        if (kind === "money") {
          const minor = toMinor(amount, currency)
          if (minor === null) {
            setInvalid("Enter a plain amount, for example 25000 or 25000.50.")
            return
          }
          body.amount_minor = minor
          body.currency = currency
        } else if (kind === "count") {
          body.count_value = Number(count)
        } else {
          body.flag_value = flag === "true"
        }
        setInvalid(null)
        write.mutate({ key, write: { kind: "fact", body } }, { onSuccess: onClose })
      }}
    >
      <p className="text-sm text-muted-foreground">
        Records a new version from today. A declared value never replaces a verified one; to correct a verified value, record a verified correction or mark it disputed.
      </p>
      <label className={field}>
        <span className="text-muted-foreground">Fact</span>
        <select className={control} value={type} onChange={(e) => { setType(e.target.value as FactIn["fact_type"]) }}>
          {FACT_TYPES.map((t) => (
            <option key={t} value={t}>
              {humanize(t)}
            </option>
          ))}
        </select>
      </label>
      {kind === "money" && (
        <div className="grid grid-cols-[1fr_7rem] gap-2">
          <label className={field}>
            <span className="text-muted-foreground">Amount</span>
            <Input inputMode="decimal" required value={amount} onChange={(e) => { setAmount(e.target.value) }} />
          </label>
          <label className={field}>
            <span className="text-muted-foreground">Currency</span>
            <select className={control} value={currency} onChange={(e) => { setCurrency(e.target.value) }}>
              {CURRENCIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
        </div>
      )}
      {kind === "count" && (
        <label className={field}>
          <span className="text-muted-foreground">Number</span>
          <Input type="number" min={0} max={50} required value={count} onChange={(e) => { setCount(e.target.value) }} />
        </label>
      )}
      {kind === "flag" && (
        <label className={field}>
          <span className="text-muted-foreground">Value</span>
          <select className={control} value={flag} onChange={(e) => { setFlag(e.target.value) }}>
            <option value="true">Yes</option>
            <option value="false">No</option>
          </select>
        </label>
      )}
      <label className={field}>
        <span className="text-muted-foreground">Verification</span>
        <select className={control} value={status} onChange={(e) => { setStatus(e.target.value as NonNullable<FactIn["verification_status"]>) }}>
          <option value="declared">Declared by the customer</option>
          <option value="verified">Verified against a document</option>
          <option value="disputed">Disputed</option>
        </select>
      </label>
      <label className={field}>
        <span className="text-muted-foreground">{status === "verified" ? "Document checked (required)" : "Note (optional)"}</span>
        <Input value={note} maxLength={500} required={status === "verified"} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      {invalid && <p className="text-sm text-destructive">{invalid}</p>}
      <Footer pending={write.isPending} error={write.error} onClose={onClose} label="Record fact" />
    </form>
  )
}

const GOAL_KINDS: GoalIn["kind"][] = ["emergency_fund", "home", "education", "retirement", "wealth_creation", "major_purchase", "other"]

function GoalDialog({ customerId, onClose }: { customerId: string; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const [kind, setKind] = useState<GoalIn["kind"]>("education")
  const [label, setLabel] = useState("")
  const [amount, setAmount] = useState("")
  const [currency, setCurrency] = useState("INR")
  const [target, setTarget] = useState("")
  const [priority, setPriority] = useState("3")
  const [invalid, setInvalid] = useState<string | null>(null)
  const write = useWealthWrite(customerId)
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        const minor = toMinor(amount, currency)
        if (minor === null || minor === 0) {
          setInvalid("Enter a target amount above zero.")
          return
        }
        setInvalid(null)
        write.mutate(
          {
            key,
            write: {
              kind: "goal",
              body: { kind, label, target_amount_minor: minor, currency, target_date: target, priority: Number(priority) },
            },
          },
          { onSuccess: onClose },
        )
      }}
    >
      <p className="text-sm text-muted-foreground">The horizon comes from the target date, never from the customer's age.</p>
      <label className={field}>
        <span className="text-muted-foreground">Goal</span>
        <select className={control} value={kind} onChange={(e) => { setKind(e.target.value as GoalIn["kind"]) }}>
          {GOAL_KINDS.map((k) => (
            <option key={k} value={k}>
              {humanize(k)}
            </option>
          ))}
        </select>
      </label>
      <label className={field}>
        <span className="text-muted-foreground">Short label</span>
        <Input required maxLength={120} value={label} onChange={(e) => { setLabel(e.target.value) }} />
      </label>
      <div className="grid grid-cols-[1fr_7rem] gap-2">
        <label className={field}>
          <span className="text-muted-foreground">Target amount</span>
          <Input inputMode="decimal" required value={amount} onChange={(e) => { setAmount(e.target.value) }} />
        </label>
        <label className={field}>
          <span className="text-muted-foreground">Currency</span>
          <select className={control} value={currency} onChange={(e) => { setCurrency(e.target.value) }}>
            {CURRENCIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <label className={field}>
          <span className="text-muted-foreground">Target date</span>
          <Input type="date" required value={target} onChange={(e) => { setTarget(e.target.value) }} />
        </label>
        <label className={field}>
          <span className="text-muted-foreground">Priority (1 highest)</span>
          <select className={control} value={priority} onChange={(e) => { setPriority(e.target.value) }}>
            {["1", "2", "3", "4", "5"].map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </label>
      </div>
      {invalid && <p className="text-sm text-destructive">{invalid}</p>}
      <Footer pending={write.isPending} error={write.error} onClose={onClose} label="Add goal" />
    </form>
  )
}

function QuestionnaireDialog({ customerId, onClose }: { customerId: string; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const q = useQuestionnaire(true)
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [confirmed, setConfirmed] = useState(false)
  const write = useWealthWrite(customerId)
  if (q.isPending) return <LoadingBlock label="Loading questionnaire" rows={3} />
  if (q.isError) return <ErrorState message={q.error.message} />
  const questions = Object.entries(q.data.questions)
  return (
    <form
      className="grid max-h-[70vh] gap-4 overflow-y-auto"
      onSubmit={(e) => {
        e.preventDefault()
        write.mutate(
          { key, write: { kind: "questionnaire", body: { questionnaire_id: q.data.questionnaire_id, answers, customer_confirmed: confirmed } } },
          { onSuccess: onClose },
        )
      }}
    >
      <p className="text-sm text-muted-foreground">
        {q.data.title}. Ask the customer each question; losses come first. Unanswered questions are recorded as unknown.
      </p>
      {questions.map(([id, question]) => (
        <label key={id} className={field}>
          <span>{question.text}</span>
          <select
            className={control}
            value={answers[id] ?? ""}
            onChange={(e) => {
              const value = e.target.value
              setAnswers((prev) => {
                const rest = Object.fromEntries(Object.entries(prev).filter(([k]) => k !== id))
                return value ? { ...rest, [id]: value } : rest
              })
            }}
          >
            <option value="">Not answered</option>
            {Object.entries(question.options).map(([optionId, option]) => (
              <option key={optionId} value={optionId}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      ))}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={confirmed} onChange={(e) => { setConfirmed(e.target.checked) }} />
        The customer has read and confirmed these answers
      </label>
      <Footer pending={write.isPending} error={write.error} onClose={onClose} label="Record answers" />
    </form>
  )
}

// ---------------------------------------------------------------- page

export function CustomerWealthTab() {
  const customerId = useCustomerId()
  const { user } = useAuth()
  const canWrite = user?.permissions.includes("wealth:write") ?? false
  // Advisers only review plans; they do not run or store calculations (ADR-064).
  const canCalculate = user !== null && user.role !== "adviser"
  const canErase = user?.permissions.includes("privacy:erase") ?? false
  const profile = useWealthProfile(customerId)
  const [dialog, setDialog] = useState<Dialog>(null)
  const close = () => { setDialog(null) }

  if (profile.isPending) return <LoadingBlock label="Loading wealth profile" rows={4} />
  if (profile.isError) return <ErrorState message={profile.error.message} />
  const p = profile.data
  const add = (d: Dialog, label: string) =>
    canWrite ? (
      <Button size="sm" variant="outline" onClick={() => { setDialog(d) }}>
        {label}
      </Button>
    ) : undefined

  return (
    <div className="grid gap-5">
      <ReadinessSection customerId={customerId} canWrite={canCalculate} />

      <div className="grid gap-5 lg:grid-cols-3">
        <Section title="Consent" actions={add("consent", "Record consent")}>
          {p.consent ? (
            <div className="grid gap-1 text-sm">
              <span className="flex items-center gap-2">
                <Badge variant="outline" className={p.consent.status === "granted" ? "border-success/40 text-success" : "border-destructive/40 text-destructive"}>
                  {humanize(p.consent.status)}
                </Badge>
                since {formatDate(p.consent.valid_from)}
              </span>
              {p.consent.expires_on && <span className="text-muted-foreground">Expires {formatDate(p.consent.expires_on)}</span>}
              <span className="text-xs text-muted-foreground">Source: {humanize(p.consent.source)}</span>
            </div>
          ) : (
            <EmptyState title="No consent recorded">Readiness abstains until the customer consents to a fact-find.</EmptyState>
          )}
        </Section>
        <div className="lg:col-span-2">
          <Section title="Questionnaire" actions={add("questionnaire", "Record answers")}>
            {p.questionnaire ? (
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span>
                  Version {p.questionnaire.questionnaire_version} answered {formatDate(p.questionnaire.valid_from)}
                </span>
                {p.questionnaire.questionnaire_status !== "approved" && <Badge variant="outline">Illustrative, not validated</Badge>}
                <Badge variant="outline" className={p.questionnaire.customer_confirmed ? "border-success/40 text-success" : "border-warning/40 text-warning"}>
                  {p.questionnaire.customer_confirmed ? "Confirmed by customer" : "Not confirmed"}
                </Badge>
                <span className="text-muted-foreground">Review due {formatDate(p.questionnaire.review_due)}</span>
              </div>
            ) : (
              <EmptyState title="No answers recorded" />
            )}
          </Section>
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Financial facts" description="Current versions; corrections keep their history." actions={add("fact", "Add or correct")}>
          {p.facts.length ? (
            <ul className="grid gap-2">
              {p.facts.map((f) => (
                <li key={f.version_id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span>{humanize(f.fact_type)}</span>
                  <span className="flex items-center gap-2">
                    <span className="tabular font-medium">{factValue(f)}</span>
                    <VerificationBadge status={f.verification_status} />
                    <span className="text-xs text-muted-foreground">{formatDate(f.valid_from)}</span>
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState title="No financial facts" />
          )}
        </Section>
        <Section title="Goals" description="Horizon from the target date: under 6 months, short (to 3 years), medium (to 10), long (10 to 25)." actions={add("goal", "Add goal")}>
          {p.goals.length ? (
            <ul className="grid gap-2">
              {p.goals.map((g) => (
                <li key={g.version_id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span>
                    <span className="font-medium">{g.label}</span>
                    <span className="block text-xs text-muted-foreground">
                      {humanize(g.kind)} · priority {g.priority} · by {formatDate(g.target_date)}
                    </span>
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="tabular">{formatMoney(g.target_amount_minor, g.currency)}</span>
                    <Badge variant="outline">{g.horizon === "immediate" ? "Under 6 months" : humanize(g.horizon)}</Badge>
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState title="No goals recorded" />
          )}
        </Section>
      </div>

      <DiscoverySections customerId={customerId} goals={p.goals} canWrite={canWrite} canCalculate={canCalculate} />
      <PlansSection customerId={customerId} canWrite={canWrite} />
      {canCalculate && <TrackingSections customerId={customerId} canWrite={canWrite} />}
      <EducationSection customerId={customerId} goals={p.goals} canWrite={canWrite} />
      <ErasureSection customerId={customerId} canAsk={canWrite || canErase} />

      <FormDialog open={dialog === "consent"} title="Wealth fact-find consent" onClose={close}>
        <ConsentDialog customerId={customerId} current={p.consent?.status ?? null} onClose={close} />
      </FormDialog>
      <FormDialog open={dialog === "fact"} title="Record a financial fact" onClose={close}>
        <FactDialog customerId={customerId} onClose={close} />
      </FormDialog>
      <FormDialog open={dialog === "goal"} title="Add a goal" onClose={close}>
        <GoalDialog customerId={customerId} onClose={close} />
      </FormDialog>
      <FormDialog open={dialog === "questionnaire"} title="Risk and knowledge questionnaire" onClose={close}>
        <QuestionnaireDialog customerId={customerId} onClose={close} />
      </FormDialog>
    </div>
  )
}
