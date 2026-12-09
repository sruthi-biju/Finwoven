import { BookOpen, Info } from "lucide-react"
import { useState } from "react"

import type { ChoiceIn, ContentOut, EducationOut, FormOut, GoalOut } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { newIdempotencyKey } from "../lib/actions"
import { CHOICE_LABEL, TOPIC_LABEL, scoreText, useEducation, useEducationWrite } from "../lib/education"
import { formatDate, formatDateTime, humanize } from "../lib/format"

const field = "grid gap-1 text-sm"
const control =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"

type Dialog = null | "session" | "check" | "choice"

function Footer({ pending, disabled = false, error, onClose, label }: { pending: boolean; disabled?: boolean; error: Error | null; onClose: () => void; label: string }) {
  return (
    <>
      {error && <p className="text-sm text-destructive">{error.message}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending || disabled}>
          {pending ? "Saving…" : label}
        </Button>
      </div>
    </>
  )
}

function Card({ c }: { c: ContentOut }) {
  const rows: [string, string][] = [
    ["What it is", c.body.what],
    ["Why it matters", c.body.why],
    ["Upside", c.body.upside],
    ["Downside", c.body.downside],
    ["Uncertainty", c.body.uncertainty],
  ]
  return (
    <details className="rounded-lg border p-3 text-sm">
      <summary className="cursor-pointer font-medium">{c.title}</summary>
      <dl className="mt-2 grid gap-1.5">
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">
        Version {c.version} · {c.approval_basis === "seed_illustrative" ? "illustrative, not reviewed by an institution" : "approved"}
      </p>
    </details>
  )
}

function SessionDialog({ customerId, offered, onClose }: { customerId: string; offered: ContentOut[]; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const [picked, setPicked] = useState<number[]>([])
  const [note, setNote] = useState("")
  const write = useEducationWrite(customerId)
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        write.mutate({ key, write: { kind: "session", body: { content_ids: picked, note: note.trim() || null } } }, { onSuccess: onClose })
      }}
    >
      <fieldset className="grid gap-2 text-sm">
        <legend className="mb-1">Topics covered with the customer</legend>
        {offered.map((c) => (
          <label key={c.content_id} className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={picked.includes(c.content_id)}
              onChange={(e) => {
                setPicked(e.target.checked ? [...picked, c.content_id] : picked.filter((x) => x !== c.content_id))
              }}
            />
            {c.title}
          </label>
        ))}
      </fieldset>
      <label className={field}>
        Note (optional, no personal details)
        <Input maxLength={300} value={note} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      <Footer pending={write.isPending} disabled={picked.length === 0} error={write.error} onClose={onClose} label="Record session" />
    </form>
  )
}

function CheckDialog({ customerId, forms, nextPhase, onClose }: { customerId: string; forms: FormOut[]; nextPhase: "pre" | "post"; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const [phase, setPhase] = useState<"pre" | "post">(nextPhase)
  // Equivalent forms: A before, B after, so the same wording is not repeated.
  const defaultVariant = phase === "pre" ? "A" : "B"
  const form = forms.find((f) => f.variant === defaultVariant) ?? forms[0]
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const write = useEducationWrite(customerId)
  if (!form) return <EmptyState title="No knowledge form available" />
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        write.mutate({ key, write: { kind: "attempt", body: { form_id: form.form_id, phase, answers } } }, { onSuccess: onClose })
      }}
    >
      <p className="text-sm text-muted-foreground">
        {form.label}. Record the customer&apos;s own answers; leave a question blank if they skip it. Skipped questions are not counted as wrong.
      </p>
      <fieldset className="grid gap-1 text-sm">
        <legend className="mb-1">When</legend>
        <div className="flex gap-4">
          {(["pre", "post"] as const).map((p) => (
            <label key={p} className="flex items-center gap-2">
              <input type="radio" name="phase" checked={phase === p} onChange={() => { setPhase(p); setAnswers({}) }} />
              {p === "pre" ? "Before the session (form A)" : "After the session (form B)"}
            </label>
          ))}
        </div>
      </fieldset>
      {Object.entries(form.questions).map(([qid, q]) => (
        <label key={`${form.variant}-${qid}`} className={field}>
          {q.text}
          <select
            className={control}
            value={answers[qid] ?? ""}
            onChange={(e) => {
              const rest = Object.fromEntries(Object.entries(answers).filter(([k]) => k !== qid))
              setAnswers(e.target.value ? { ...rest, [qid]: e.target.value } : rest)
            }}
          >
            <option value="">Skipped</option>
            {Object.entries(q.options).map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </label>
      ))}
      <Footer pending={write.isPending} error={write.error} onClose={onClose} label="Record check" />
    </form>
  )
}

function ChoiceDialog({ customerId, goals, onClose }: { customerId: string; goals: GoalOut[]; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey)
  const [choice, setChoice] = useState<ChoiceIn["choice"]>("no_action")
  const [goal, setGoal] = useState("")
  const [voluntary, setVoluntary] = useState(false)
  const [note, setNote] = useState("")
  const write = useEducationWrite(customerId)
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        write.mutate(
          { key, write: { kind: "choice", body: { choice, goal_key: goal || null, voluntary_confirmed: voluntary, note: note.trim() || null } } },
          { onSuccess: onClose },
        )
      }}
    >
      <p className="text-sm text-muted-foreground">Every choice is a valid outcome, including no action. Investing goes through an adviser-reviewed plan.</p>
      <fieldset className="grid gap-1 text-sm">
        <legend className="mb-1">The customer&apos;s choice</legend>
        {(Object.keys(CHOICE_LABEL) as ChoiceIn["choice"][]).map((c) => (
          <label key={c} className="flex items-center gap-2">
            <input type="radio" name="choice" checked={choice === c} onChange={() => { setChoice(c) }} />
            {CHOICE_LABEL[c]}
          </label>
        ))}
      </fieldset>
      {goals.length > 0 && (
        <label className={field}>
          Goal (optional)
          <select className={control} value={goal} onChange={(e) => { setGoal(e.target.value) }}>
            <option value="">Not about one goal</option>
            {goals.map((g) => (
              <option key={g.goal_key} value={g.goal_key}>
                {g.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className={field}>
        Note (optional, no personal details)
        <Input maxLength={300} value={note} onChange={(e) => { setNote(e.target.value) }} />
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={voluntary} onChange={(e) => { setVoluntary(e.target.checked) }} />
        The customer confirms this is their own decision, made without pressure
      </label>
      <Footer pending={write.isPending} disabled={!voluntary} error={write.error} onClose={onClose} label="Record choice" />
    </form>
  )
}

function History({ e }: { e: EducationOut }) {
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <div className="grid content-start gap-2 text-sm">
        <h3 className="font-semibold">Sessions</h3>
        {e.sessions.length ? (
          <ul className="grid gap-1.5">
            {e.sessions.map((s) => (
              <li key={s.session_id}>
                <span className="tabular">{formatDate(s.recorded_at as string)}</span>: {s.topics.map((t) => TOPIC_LABEL[t] ?? humanize(t)).join(", ")}
                {s.source === "simulator" && <span className="text-xs text-muted-foreground"> (simulated)</span>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">None yet.</p>
        )}
      </div>
      <div className="grid content-start gap-2 text-sm">
        <h3 className="font-semibold">Knowledge checks</h3>
        {e.attempts.length ? (
          <ul className="grid gap-1.5">
            {e.attempts.map((a) => (
              <li key={a.attempt_id} className="flex flex-wrap items-center gap-2">
                <span>{a.phase === "pre" ? "Before" : "After"} (form {a.variant})</span>
                <span className="tabular font-medium">{a.score_bps === null ? "not scored" : `${scoreText(a.score_bps)} / 100`}</span>
                <span className="text-xs text-muted-foreground">
                  {a.correct} right of {a.answered} answered{a.complete ? "" : `, ${String(a.total - a.answered)} skipped`}
                </span>
                {!a.complete && <Badge variant="outline" className="border-warning/40 text-warning">Incomplete</Badge>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">None yet.</p>
        )}
        {e.gain_points !== null && (
          <p>
            Change from the earlier check: <span className="tabular font-medium">{e.gain_points} points</span>. This describes one customer; it does not show the
            session caused it.
          </p>
        )}
      </div>
      <div className="grid content-start gap-2 text-sm">
        <h3 className="font-semibold">Choices</h3>
        {e.choices.length ? (
          <ul className="grid gap-1.5">
            {e.choices.map((c) => (
              <li key={c.choice_id}>
                <span className="font-medium">{CHOICE_LABEL[c.choice] ?? humanize(c.choice)}</span>
                <span className="block text-xs text-muted-foreground">
                  {formatDateTime(c.recorded_at as string)} · {c.voluntary_confirmed ? "confirmed as their own decision" : "not confirmed"}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">None yet.</p>
        )}
      </div>
    </div>
  )
}

export function EducationSection({ customerId, goals, canWrite }: { customerId: string; goals: GoalOut[]; canWrite: boolean }) {
  const education = useEducation(customerId)
  const write = useEducationWrite(customerId)
  const [dialog, setDialog] = useState<Dialog>(null)
  const [prefKey, setPrefKey] = useState(newIdempotencyKey)
  const close = () => { setDialog(null) }
  if (education.isPending) return <LoadingBlock label="Loading education" rows={3} />
  if (education.isError) return <ErrorState message={education.error.message} />
  const e = education.data
  const active = e.consent_granted && !e.opted_out
  const hasPre = e.attempts.some((a) => a.phase === "pre")
  const actions = canWrite ? (
    <div className="flex flex-wrap gap-2">
      {active && (
        <>
          <Button size="sm" variant="outline" onClick={() => { setDialog("session") }}>
            Record session
          </Button>
          <Button size="sm" variant="outline" onClick={() => { setDialog("check") }}>
            Record knowledge check
          </Button>
        </>
      )}
      {e.consent_granted && (
        <Button size="sm" variant="outline" onClick={() => { setDialog("choice") }}>
          Record choice
        </Button>
      )}
      {(e.consent_granted || !e.opted_out) && (
        <Button
          size="sm"
          variant="ghost"
          disabled={write.isPending}
          onClick={() => {
            write.mutate(
              { key: prefKey, write: { kind: "preference", body: { status: e.opted_out ? "opted_in" : "opted_out" } } },
              { onSuccess: () => { setPrefKey(newIdempotencyKey()) } },
            )
          }}
        >
          {e.opted_out ? "Record opt-in" : "Record opt-out"}
        </Button>
      )}
    </div>
  ) : undefined
  return (
    <Section
      title="Education and choices"
      description="Neutral topic cards, before and after knowledge checks, and the customer's own choice. No action is a valid outcome."
      actions={actions}
    >
      <div className="grid gap-4">
        {!e.consent_granted && (
          <EmptyState title="No wealth consent">Education and choices are recorded only after the customer consents to a fact-find.</EmptyState>
        )}
        {e.opted_out && (
          <p role="status" className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/5 p-2 text-sm">
            <Info className="mt-0.5 size-4 shrink-0" aria-hidden />
            The customer opted out of education. Nothing is offered and no checks are recorded until they opt back in. Their choices can still be recorded.
          </p>
        )}
        {active && e.offered.length > 0 && (
          <div className="grid gap-2">
            <h3 className="flex items-center gap-2 text-sm font-semibold">
              <BookOpen className="size-4" aria-hidden /> Topic cards to discuss
            </h3>
            <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
              {e.offered.map((c) => (
                <Card key={c.content_id} c={c} />
              ))}
            </div>
          </div>
        )}
        <History e={e} />
        {write.error && <p className="text-sm text-destructive">{write.error.message}</p>}
        <p className="text-xs text-muted-foreground">{e.note}</p>
      </div>
      <FormDialog open={dialog === "session"} title="Record an education session" onClose={close}>
        <SessionDialog customerId={customerId} offered={e.offered} onClose={close} />
      </FormDialog>
      <FormDialog open={dialog === "check"} title="Record a knowledge check" onClose={close}>
        <CheckDialog customerId={customerId} forms={e.forms} nextPhase={hasPre ? "post" : "pre"} onClose={close} />
      </FormDialog>
      <FormDialog open={dialog === "choice"} title="Record the customer's choice" onClose={close}>
        <ChoiceDialog customerId={customerId} goals={goals.filter((g) => g.status === "active")} onClose={close} />
      </FormDialog>
    </Section>
  )
}
