import { Check, ChevronDown, ChevronRight } from "lucide-react"
import { useState } from "react"

import type { RuleSet } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { useAuth } from "../lib/auth"
import { formatDateTime } from "../lib/format"
import { ENGINE_LABEL, thresholdRows, useApproveRuleSet, useRuleSets } from "../lib/governance"
import { cn } from "../lib/utils"

const STATUS_STYLE: Record<RuleSet["status"], string> = {
  draft: "border-warning/40 bg-warning/10 text-warning",
  approved: "border-success/40 bg-success/10 text-success",
  retired: "text-muted-foreground",
}

function Thresholds({ rule, approved }: { rule: RuleSet; approved: RuleSet | undefined }) {
  const rows = thresholdRows(rule, approved)
  const compare = rows.some((r) => r.approved !== null)
  return (
    <Table aria-label={`Thresholds of ${ENGINE_LABEL[rule.engine]} version ${String(rule.version)}`}>
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Threshold</TableHead>
          <TableHead scope="col">This version</TableHead>
          {compare && <TableHead scope="col">Approved now</TableHead>}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={r.key} data-changed={r.changed || undefined}>
            <TableCell className="font-mono text-xs">{r.key}</TableCell>
            <TableCell className={cn("tabular whitespace-normal break-words", r.changed && "font-medium text-warning")}>
              {r.value}
              {r.changed && <span className="sr-only"> (changed)</span>}
            </TableCell>
            {compare && <TableCell className="tabular whitespace-normal break-words text-muted-foreground">{r.approved}</TableCell>}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function ApproveDialog({ rule, onClose }: { rule: RuleSet | null; onClose: () => void }) {
  const [note, setNote] = useState("")
  const approve = useApproveRuleSet()
  return (
    <FormDialog open={rule !== null} title="Approve rule set" onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (rule) approve.mutate({ id: rule.rule_set_id, note: note || null }, { onSuccess: onClose })
        }}
      >
        <p className="text-sm">
          Approving <span className="font-medium">{rule ? `${ENGINE_LABEL[rule.engine]} v${String(rule.version)}` : ""}</span> retires the
          engine&apos;s current version. The next daily refresh computes insights with it. You cannot approve a draft you wrote.
        </p>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Basis for approval (kept in the audit record)</span>
          <textarea
            required
            maxLength={500}
            value={note}
            onChange={(e) => { setNote(e.target.value) }}
            className="h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          />
        </label>
        {approve.isError && <p className="text-sm text-destructive">{approve.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={approve.isPending}>
            Approve
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

function Version({ rule, approved, canApprove, onApprove }: { rule: RuleSet; approved: RuleSet | undefined; canApprove: boolean; onApprove: (r: RuleSet) => void }) {
  const [open, setOpen] = useState(rule.status !== "retired")
  const Icon = open ? ChevronDown : ChevronRight
  return (
    <li className="rounded-lg border" data-rule-set-id={rule.rule_set_id}>
      <div className="flex flex-wrap items-center gap-2 px-3 py-2">
        <Button variant="ghost" size="icon-sm" aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} thresholds of version ${String(rule.version)}`} onClick={() => { setOpen(!open) }}>
          <Icon />
        </Button>
        <span className="font-medium">v{rule.version}</span>
        <Badge variant="outline" className={STATUS_STYLE[rule.status]}>
          {rule.status === "approved" ? "Approved" : rule.status === "draft" ? "Draft" : "Retired"}
        </Badge>
        {rule.approval_basis === "seed_illustrative" && (
          <Badge variant="outline" className="border-info/40 text-info" title="The demo seed's starting thresholds: illustrative, uncalibrated, approved by nobody">
            Illustrative seed
          </Badge>
        )}
        <span className="ml-auto text-xs text-muted-foreground">
          {rule.approved_at ? `Approved ${formatDateTime(rule.approved_at)}` : `Drafted ${formatDateTime(rule.created_at)}`}
        </span>
        {rule.status === "draft" && canApprove && (
          <Button size="sm" onClick={() => { onApprove(rule) }}>
            <Check /> Approve
          </Button>
        )}
      </div>
      <p className="px-3 pb-2 text-sm">{rule.label}</p>
      {rule.approval_note && <p className="px-3 pb-2 text-sm text-muted-foreground">Basis: {rule.approval_note}</p>}
      {open && (
        <div className="border-t px-3 py-2">
          <Thresholds rule={rule} approved={approved} />
        </div>
      )}
    </li>
  )
}

/** Rule set review (handbook §8): every engine's versions, what a draft changes against the
 * approved version, and four-eyes approval for compliance. Drafts are written through the API. */
export function RulesPage() {
  const { user } = useAuth()
  const canApprove = user?.permissions.includes("rules:approve") ?? false
  const rules = useRuleSets()
  const [approving, setApproving] = useState<RuleSet | null>(null)
  const engines = Object.keys(ENGINE_LABEL) as RuleSet["engine"][]

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Rule sets"
        description="Versioned thresholds behind opportunities, churn attention, needs and next best actions. Thresholds are review prompts, not calibrated probabilities."
      />
      {rules.isError && <ErrorState message={rules.error.message} />}
      {rules.isPending && <LoadingBlock label="Loading rule sets" rows={4} />}
      {rules.data?.length === 0 && <EmptyState title="No rule sets">Run the seed to create the illustrative first versions.</EmptyState>}
      {rules.data && rules.data.length > 0 && (
        <div className="grid items-start gap-4 xl:grid-cols-[repeat(2,minmax(0,1fr))]">
          {engines.map((engine) => {
            const versions = rules.data.filter((r) => r.engine === engine)
            const approved = versions.find((r) => r.status === "approved")
            const drafts = versions.filter((r) => r.status === "draft").length
            return (
              <Section key={engine} title={ENGINE_LABEL[engine]} description={drafts > 0 ? `${String(drafts)} draft${drafts === 1 ? "" : "s"} awaiting review` : "No drafts awaiting review"}>
                {versions.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No versions.</p>
                ) : (
                  <ul className="grid gap-2">
                    {versions.map((r) => (
                      <Version key={r.rule_set_id} rule={r} approved={approved} canApprove={canApprove} onApprove={setApproving} />
                    ))}
                  </ul>
                )}
              </Section>
            )
          })}
        </div>
      )}
      <ApproveDialog key={`approve-${String(approving?.rule_set_id)}`} rule={approving} onClose={() => { setApproving(null) }} />
    </div>
  )
}
