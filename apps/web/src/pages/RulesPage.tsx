import { Check, ChevronDown, ChevronRight, Pencil } from "lucide-react"
import { useState } from "react"

import type { RuleSet } from "../client"
import { FormDialog } from "../components/ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { useAuth } from "../lib/auth"
import { formatDateTime } from "../lib/format"
import { Input } from "../components/ui/input"
import {
  ENGINE_LABEL,
  parseThresholdEdits,
  thresholdRows,
  useApproveRuleSet,
  useCreateRuleSetDraft,
  useRuleSets,
} from "../lib/governance"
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
            {compare && (
              <TableCell className="tabular whitespace-normal break-words text-muted-foreground">
                {r.approved}
              </TableCell>
            )}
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
          Approving{" "}
          <span className="font-medium">{rule ? `${ENGINE_LABEL[rule.engine]} v${String(rule.version)}` : ""}</span>{" "}
          retires the engine&apos;s current version. The next daily refresh computes insights with it. You cannot
          approve a draft you wrote.
        </p>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Basis for approval (kept in the audit record)</span>
          <textarea
            required
            maxLength={500}
            value={note}
            onChange={(e) => {
              setNote(e.target.value)
            }}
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

function humanKey(key: string): string {
  const s = key.replace(/_/g, " ")
  return s.charAt(0).toUpperCase() + s.slice(1)
}

/** Draft new threshold values for one engine, starting from its approved version. The draft
 * only takes effect after someone else approves it (four eyes, enforced by the API). */
function EditDialog({ base, onClose }: { base: RuleSet | null; onClose: () => void }) {
  const create = useCreateRuleSetDraft()
  const [label, setLabel] = useState("")
  const [edits, setEdits] = useState<Record<string, string | boolean>>({})
  const thresholds = base?.thresholds ?? {}
  return (
    <FormDialog
      open={base !== null}
      title={base ? `Edit ${ENGINE_LABEL[base.engine]} thresholds` : "Edit thresholds"}
      onClose={onClose}
    >
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!base) return
          create.mutate(
            { engine: base.engine, label: label.trim(), thresholds: parseThresholdEdits(thresholds, edits) },
            { onSuccess: onClose },
          )
        }}
      >
        <p className="text-sm text-muted-foreground">
          Saving creates a new draft version. It changes nothing until a different person with approval rights approves
          it.
        </p>
        <div className="grid max-h-[50vh] gap-3 overflow-y-auto pr-1">
          {Object.entries(thresholds).map(([key, was]) => {
            const id = `threshold-${key}`
            if (typeof was === "boolean") {
              const checked = typeof edits[key] === "boolean" ? (edits[key]) : was
              return (
                <label
                  key={key}
                  htmlFor={id}
                  className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2 text-sm"
                >
                  <span>{humanKey(key)}</span>
                  <input
                    id={id}
                    type="checkbox"
                    className="size-4 accent-[var(--primary)]"
                    checked={checked}
                    onChange={(e) => {
                      setEdits({ ...edits, [key]: e.target.checked })
                    }}
                  />
                </label>
              )
            }
            const current = Array.isArray(was) ? was.join(", ") : String(was)
            const value = typeof edits[key] === "string" ? (edits[key]) : current
            return (
              <div key={key} className="grid gap-1">
                <label htmlFor={id} className="text-sm">
                  {humanKey(key)}
                  {Array.isArray(was) && <span className="text-muted-foreground"> (comma separated)</span>}
                </label>
                <Input
                  id={id}
                  inputMode={typeof was === "number" || typeof was === "string" ? "decimal" : undefined}
                  value={value}
                  aria-describedby={value !== current ? `${id}-was` : undefined}
                  onChange={(e) => {
                    setEdits({ ...edits, [key]: e.target.value })
                  }}
                />
                {value !== current && (
                  <span id={`${id}-was`} className="text-xs text-warning">
                    Approved now: {current}
                  </span>
                )}
              </div>
            )
          })}
        </div>
        <label className="grid gap-1 text-sm">
          <span>Why this change (kept with the version)</span>
          <Input
            required
            minLength={3}
            maxLength={200}
            value={label}
            onChange={(e) => {
              setLabel(e.target.value)
            }}
          />
        </label>
        {create.isError && <p className="text-sm text-destructive">{create.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={create.isPending}>
            Save draft
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

function Version({
  rule,
  approved,
  canApprove,
  onApprove,
}: {
  rule: RuleSet
  approved: RuleSet | undefined
  canApprove: boolean
  onApprove: (r: RuleSet) => void
}) {
  const [open, setOpen] = useState(rule.status !== "retired")
  const Icon = open ? ChevronDown : ChevronRight
  return (
    <li className="rounded-lg border" data-rule-set-id={rule.rule_set_id}>
      <div className="flex flex-wrap items-center gap-2 px-3 py-2">
        <Button
          variant="ghost"
          size="icon-sm"
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} thresholds of version ${String(rule.version)}`}
          onClick={() => {
            setOpen(!open)
          }}
        >
          <Icon />
        </Button>
        <span className="font-medium">v{rule.version}</span>
        <Badge variant="outline" className={STATUS_STYLE[rule.status]}>
          {rule.status === "approved" ? "Approved" : rule.status === "draft" ? "Draft" : "Retired"}
        </Badge>
        {rule.approval_basis === "seed_illustrative" && (
          <Badge
            variant="outline"
            className="border-info/40 text-info"
            title="The demo seed's starting thresholds: illustrative, uncalibrated, approved by nobody"
          >
            Illustrative seed
          </Badge>
        )}
        <span className="ml-auto text-xs text-muted-foreground">
          {rule.approved_at
            ? `Approved ${formatDateTime(rule.approved_at)}`
            : `Drafted ${formatDateTime(rule.created_at)}`}
        </span>
        {rule.status === "draft" && canApprove && (
          <Button
            size="sm"
            onClick={() => {
              onApprove(rule)
            }}
          >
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
  const canEdit = user?.permissions.includes("rules:write") ?? false
  const [editing, setEditing] = useState<RuleSet | null>(null)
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
      {rules.data?.length === 0 && (
        <EmptyState title="No rule sets">Run the seed to create the illustrative first versions.</EmptyState>
      )}
      {rules.data && rules.data.length > 0 && (
        <div className="grid items-start gap-4 xl:grid-cols-[repeat(2,minmax(0,1fr))]">
          {engines.map((engine) => {
            const versions = rules.data.filter((r) => r.engine === engine)
            const approved = versions.find((r) => r.status === "approved")
            const drafts = versions.filter((r) => r.status === "draft").length
            return (
              <Section
                key={engine}
                title={ENGINE_LABEL[engine]}
                description={
                  drafts > 0
                    ? `${String(drafts)} draft${drafts === 1 ? "" : "s"} awaiting review`
                    : "No drafts awaiting review"
                }
                actions={
                  canEdit && (approved ?? versions[0]) ? (
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`Edit thresholds: ${ENGINE_LABEL[engine]}`}
                      onClick={() => {
                        setEditing(approved ?? versions[0] ?? null)
                      }}
                    >
                      <Pencil /> Edit thresholds
                    </Button>
                  ) : undefined
                }
              >
                {versions.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No versions.</p>
                ) : (
                  <ul className="grid gap-2">
                    {versions.map((r) => (
                      <Version
                        key={r.rule_set_id}
                        rule={r}
                        approved={approved}
                        canApprove={canApprove}
                        onApprove={setApproving}
                      />
                    ))}
                  </ul>
                )}
              </Section>
            )
          })}
        </div>
      )}
      <EditDialog
        key={`edit-${String(editing?.rule_set_id)}`}
        base={editing}
        onClose={() => {
          setEditing(null)
        }}
      />
      <ApproveDialog
        key={`approve-${String(approving?.rule_set_id)}`}
        rule={approving}
        onClose={() => {
          setApproving(null)
        }}
      />
    </div>
  )
}
