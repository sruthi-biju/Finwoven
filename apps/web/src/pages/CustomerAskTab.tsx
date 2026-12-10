import { useMutation } from "@tanstack/react-query"
import { ArrowUpRight, FileText, ListPlus, Quote, Send, Sparkles } from "lucide-react"
import { useState } from "react"

import { askAssistant, type Answer, type InsightOut } from "../client"
import { ProposeActionDialog } from "../components/ActionDialogs"
import { Brand } from "../components/Brand"
import { ErrorState, Section } from "../components/common"
import { EvidenceDialog } from "../components/EvidenceDialog"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { problemMessage } from "../lib/api"
import { assistantMode } from "../lib/assistant"
import { useAuth } from "../lib/auth"
import { formatDateTime, humanize } from "../lib/format"
import { useAssistantStatus, useInsights } from "../lib/queries"
import { useCustomerId } from "./CustomerPage"

const SUGGESTIONS = [
  "Brief me for a meeting",
  "Why is there an attention flag?",
  "Which product ideas are eligible?",
  "What are the next best actions?",
  "How has cash flow looked recently?",
  "What do the notes say about fees?",
]

function Evidence({ ids, selected, onSelect }: {
  ids: string[]
  selected?: string
  onSelect: (id: string) => void
}) {
  if (!ids.length) return null
  return (
    <span className="mt-2 flex flex-wrap gap-1.5">
      {ids.map((id) => (
        <Button key={id} type="button" size="xs" variant={id === selected ? "secondary" : "outline"} aria-pressed={id === selected} onClick={() => { onSelect(id) }}>
          <FileText /><span className="font-mono">{id}</span>
        </Button>
      ))}
    </span>
  )
}

function AnswerView({ answer, selected, onSelect, onPropose }: {
  answer: Answer
  selected?: string
  onSelect: (id: string) => void
  onPropose?: () => void
}) {
  if (answer.abstained) {
    return (
      <div className="rounded-xl border border-warning/35 bg-warning/5 p-4 text-sm" aria-live="polite">
        <p className="mb-1 font-semibold">Not answered</p>
        <p>{answer.summary}</p>
      </div>
    )
  }

  return (
    <article className="grid min-w-0 gap-4 rounded-xl border bg-card p-4 text-sm sm:p-5" aria-live="polite">
      <p className="leading-relaxed font-semibold">{answer.summary}</p>
      {answer.facts.length > 0 && (
        <div>
          <h3 className="mb-2 text-xs font-semibold text-muted-foreground">Facts from records</h3>
          <ul className="grid divide-y rounded-xl border bg-background/70 px-3">
            {answer.facts.map((fact, index) => (
              <li key={index} className="py-3">
                {fact.untrusted && (
                  <Badge variant="outline" className="mb-2 border-warning/40 text-warning">
                    <Quote aria-hidden /> Note written by a person: unverified
                  </Badge>
                )}
                <p className="break-words">{fact.text}</p>
                <Evidence ids={fact.evidence_ids} selected={selected} onSelect={onSelect} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {answer.inferences.length > 0 && (
        <div>
          <h3 className="mb-2 text-xs font-semibold text-muted-foreground">Rule-based inferences</h3>
          <ul className="grid divide-y rounded-xl border bg-background/70 px-3">
            {answer.inferences.map((fact, index) => (
              <li key={index} className="py-3">
                <p>{fact.text}</p>
                <p className="mt-1 text-xs text-muted-foreground">Basis: {fact.basis}</p>
                <Evidence ids={fact.evidence_ids} selected={selected} onSelect={onSelect} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {answer.suggested_action && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-primary/20 bg-accent/50 p-3">
          <div>
            <p className="text-xs text-muted-foreground">Suggested follow-up</p>
            <p className="font-semibold">{answer.suggested_action.title}</p>
            {answer.suggested_action.requires_manager_approval && <p className="text-xs text-muted-foreground">Needs a manager’s approval</p>}
          </div>
          {onPropose && <Button size="sm" variant="outline" onClick={onPropose}><ListPlus /> Add to queue</Button>}
        </div>
      )}
      <div className="grid gap-1 text-xs text-muted-foreground">
        {answer.limitations.map((line) => <p key={line}>{line}</p>)}
        <p>
          Tools: {answer.tools_used.map(humanize).join(", ")}. Data as known {formatDateTime(answer.cutoff)}.
          {(answer.dropped_claims ?? 0) > 0 && ` ${String(answer.dropped_claims)} statement(s) without evidence were removed.`}
        </p>
      </div>
    </article>
  )
}

export function CustomerAskTab() {
  const customerId = useCustomerId()
  const { user } = useAuth()
  const { data: insights } = useInsights(customerId)
  const mode = assistantMode(useAssistantStatus().data)
  const [question, setQuestion] = useState("")
  const [proposing, setProposing] = useState<InsightOut | null>(null)
  const [selected, setSelected] = useState<string>()
  const [evidenceId, setEvidenceId] = useState<number | null>(null)
  const ask = useMutation({
    mutationFn: async (q: string) => {
      const result = await askAssistant({ body: { customer_id: customerId, question: q } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not answer."))
      return result.data
    },
  })
  const canPropose = user?.permissions.includes("action:propose") ?? false
  const action = canPropose ? insights?.actions.find((item) => item.insight_id === ask.data?.suggested_action?.insight_id) : undefined
  const source = selected ?? ask.data?.evidence_ids[0]
  const cited = source && ask.data ? [...ask.data.facts, ...ask.data.inferences].filter((claim) => claim.evidence_ids.includes(source)) : []
  const sourceInsight = source && insights
    ? [insights.churn, ...insights.candidates, ...insights.needs, ...insights.actions].find((item) => item?.evidence.includes(source))
    : undefined

  function submit(value: string) {
    const text = value.trim()
    if (ask.isPending || text.length < 2) return
    setQuestion("")
    setSelected(undefined)
    ask.mutate(text)
  }

  return (
    <div className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(15rem,0.42fr)] xl:grid-cols-[minmax(0,1fr)_20rem]">
      <Section
        title="Ask Finwoven"
        description={mode.description}
        actions={<Badge variant="outline" className="border-primary/20 bg-accent/50 text-accent-foreground"><Sparkles aria-hidden /> {mode.badge}</Badge>}
      >
        <div className="grid min-h-64 min-w-0 content-start gap-4 rounded-xl bg-background/60 p-3 sm:p-4">
          {ask.variables ? (
            <p className="my-1 max-w-full justify-self-end rounded-2xl rounded-tr-sm border border-primary/20 bg-accent px-4 py-2.5 text-sm break-words text-accent-foreground">{ask.variables}</p>
          ) : (
            <div className="px-1 py-3">
              <Brand compact className="size-9" />
              <p className="mt-3 text-lg font-semibold">What would you like to know?</p>
              <div className="mt-3 flex flex-wrap gap-2">
                {SUGGESTIONS.map((suggestion) => (
                  <Button key={suggestion} variant="outline" size="sm" className="h-auto min-h-8 whitespace-normal" onClick={() => { submit(suggestion) }}>
                    {suggestion}
                  </Button>
                ))}
              </div>
            </div>
          )}
          {ask.isPending && <p className="px-1 text-sm text-muted-foreground" role="status">Reviewing customer records…</p>}
          {ask.isError && <ErrorState message={ask.error.message} />}
          {ask.data && (
            <AnswerView answer={ask.data} selected={source} onSelect={setSelected} onPropose={action ? () => { setProposing(action) } : undefined} />
          )}
        </div>
        <form className="mt-3 flex items-end gap-2" onSubmit={(event) => { event.preventDefault(); submit(question) }}>
          <label className="grid min-w-0 flex-1 gap-1 text-sm">
            <span className="sr-only">Question</span>
            <textarea
              rows={2}
              className="min-h-12 w-full resize-y px-3 py-2 text-sm"
              placeholder="Ask about this customer"
              maxLength={500}
              value={question}
              onChange={(event) => { setQuestion(event.target.value) }}
            />
          </label>
          <Button type="submit" disabled={ask.isPending || question.trim().length < 2}><Send /> Ask</Button>
        </form>
      </Section>
      <Section title="Sources" description="Records cited in the current answer." className="lg:sticky lg:top-24">
        {source && ask.data ? (
          <div className="grid gap-3">
            <div aria-label="Cited records">
              <Evidence ids={ask.data.evidence_ids} selected={source} onSelect={setSelected} />
            </div>
            <div className="rounded-xl border border-primary/20 bg-accent/40 p-3" aria-live="polite">
              <p className="break-all font-mono text-xs font-semibold text-accent-foreground">{source}</p>
              {cited.length > 0 && (
                <ul className="mt-2 grid gap-2 text-sm">
                  {cited.map((claim, index) => <li key={index}>{claim.text}</li>)}
                </ul>
              )}
            </div>
            {sourceInsight && (
              <Button variant="outline" size="sm" className="justify-self-start" onClick={() => { setEvidenceId(sourceInsight.insight_id) }}>
                View insight evidence <ArrowUpRight />
              </Button>
            )}
          </div>
        ) : <p className="rounded-xl border border-dashed p-3 text-sm text-muted-foreground">Sources will appear when an answer cites a record.</p>}
      </Section>
      <EvidenceDialog insightId={evidenceId} onClose={() => { setEvidenceId(null) }} />
      <ProposeActionDialog key={`ask-${String(proposing?.insight_id)}`} insight={proposing} onClose={() => { setProposing(null) }} />
    </div>
  )
}
