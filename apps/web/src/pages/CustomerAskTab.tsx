import { useMutation } from "@tanstack/react-query"
import { Bot, ListPlus, Quote } from "lucide-react"
import { useState } from "react"

import { askAssistant, type Answer, type InsightOut } from "../client"
import { ProposeActionDialog } from "../components/ActionDialogs"
import { Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { problemMessage } from "../lib/api"
import { useAuth } from "../lib/auth"
import { formatDateTime, humanize } from "../lib/format"
import { useInsights } from "../lib/queries"
import { useCustomerId } from "./CustomerPage"

const SUGGESTIONS = [
  "Brief me for a meeting",
  "Why is there an attention flag?",
  "Which product ideas are eligible?",
  "What are the next best actions?",
  "How has cash flow looked recently?",
  "What do the notes say about fees?",
]

function Evidence({ ids }: { ids: string[] }) {
  return (
    <span className="mt-1 flex flex-wrap gap-1">
      {ids.map((id) => (
        <Badge key={id} variant="outline" className="font-mono text-[11px] font-normal">
          {id}
        </Badge>
      ))}
    </span>
  )
}

function AnswerView({ answer, onPropose }: { answer: Answer; onPropose: (insightId: number) => void }) {
  if (answer.abstained)
    return (
      <div className="grid gap-2 rounded-lg border border-warning/30 bg-warning/5 p-4 text-sm" aria-live="polite">
        <p className="font-medium">Not answered</p>
        <p>{answer.summary}</p>
      </div>
    )
  return (
    <div className="grid gap-4" aria-live="polite">
      <p className="font-medium">{answer.summary}</p>
      {answer.facts.length > 0 && (
        <div>
          <h3 className="mb-1.5 text-xs font-medium tracking-wide text-muted-foreground uppercase">Facts from records</h3>
          <ul className="grid gap-2">
            {answer.facts.map((f, i) => (
              <li key={i} className="rounded-lg border p-3 text-sm">
                {f.untrusted && (
                  <Badge variant="outline" className="mb-1 border-warning/40 text-warning">
                    <Quote aria-hidden /> Note written by a person: unverified
                  </Badge>
                )}
                <p className="break-words">{f.text}</p>
                <Evidence ids={f.evidence_ids} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {answer.inferences.length > 0 && (
        <div>
          <h3 className="mb-1.5 text-xs font-medium tracking-wide text-muted-foreground uppercase">Rule-based inferences</h3>
          <ul className="grid gap-2">
            {answer.inferences.map((f, i) => (
              <li key={i} className="rounded-lg border border-dashed p-3 text-sm">
                <p>{f.text}</p>
                <p className="text-xs text-muted-foreground">Basis: {f.basis}</p>
                <Evidence ids={f.evidence_ids} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {answer.suggested_action && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-3 text-sm">
          <span>
            Suggested follow-up: <span className="font-medium">{answer.suggested_action.title}</span>
            {answer.suggested_action.requires_manager_approval && " (needs a manager's approval)"}
          </span>
          <Button size="sm" variant="outline" onClick={() => { onPropose(answer.suggested_action?.insight_id ?? 0) }}>
            <ListPlus /> Add to queue
          </Button>
        </div>
      )}
      <div className="grid gap-1 text-xs text-muted-foreground">
        {answer.limitations.map((l) => (
          <p key={l}>{l}</p>
        ))}
        <p>
          Sources: {answer.tools_used.map(humanize).join(", ")}. Data as known {formatDateTime(answer.cutoff)}.
          {(answer.dropped_claims ?? 0) > 0 && ` ${String(answer.dropped_claims)} statement(s) without evidence were removed.`}
        </p>
      </div>
    </div>
  )
}

export function CustomerAskTab() {
  const customerId = useCustomerId()
  const { user } = useAuth()
  const insights = useInsights(customerId)
  const [question, setQuestion] = useState("")
  const [proposing, setProposing] = useState<InsightOut | null>(null)
  const ask = useMutation({
    mutationFn: async (q: string) => {
      const result = await askAssistant({ body: { customer_id: customerId, question: q } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not answer."))
      return result.data
    },
  })
  const canPropose = user?.permissions.includes("action:propose") ?? false
  const submit = (q: string) => {
    if (q.trim().length >= 2) ask.mutate(q.trim())
  }

  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_18rem]">
      <Section
        title="Ask about this customer"
        description="Answers come from this customer's records and fixed rules, with the record ids they rest on. No AI model is used. It never predicts, advises or acts."
        actions={
          <Badge variant="outline">
            <Bot aria-hidden /> Deterministic
          </Badge>
        }
      >
        <form
          className="grid gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            submit(question)
          }}
        >
          <label className="grid gap-1 text-sm">
            <span className="text-muted-foreground">Question</span>
            <textarea
              className="h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
              maxLength={500}
              value={question}
              onChange={(e) => { setQuestion(e.target.value) }}
            />
          </label>
          <div className="flex justify-end">
            <Button type="submit" disabled={ask.isPending || question.trim().length < 2}>
              {ask.isPending ? "Answering…" : "Ask"}
            </Button>
          </div>
        </form>
        <div className="mt-5">
          {ask.isError && <p className="text-sm text-destructive">{ask.error.message}</p>}
          {ask.data && (
            <AnswerView
              answer={ask.data}
              onPropose={(id) => {
                const found = insights.data?.actions.find((a) => a.insight_id === id) ?? null
                if (canPropose) setProposing(found)
              }}
            />
          )}
        </div>
      </Section>
      <div className="self-start">
      <Section title="Try">
        <ul className="grid gap-1.5">
          {SUGGESTIONS.map((s) => (
            <li key={s}>
              <button
                type="button"
                className="w-full rounded-md border px-3 py-2 text-left text-sm hover:bg-muted"
                onClick={() => {
                  setQuestion(s)
                  submit(s)
                }}
              >
                {s}
              </button>
            </li>
          ))}
        </ul>
      </Section>
      </div>
      <ProposeActionDialog key={`ask-${String(proposing?.insight_id)}`} insight={proposing} onClose={() => { setProposing(null) }} />
    </div>
  )
}
