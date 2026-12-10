import { FilePenLine } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"

import type { CorrectableRecord, CorrectionOut } from "../client"
import { useAuth } from "../lib/auth"
import {
  CORRECTION_STATUS,
  correctionValue,
  FIELD_LABEL,
  initialValue,
  useCorrectableRecords,
  useCustomerCorrections,
  useRequestCorrection,
} from "../lib/corrections"
import { formatDateTime } from "../lib/format"
import { FormDialog } from "./ActionDialogs"
import { EmptyState, ErrorState, LoadingBlock, Section } from "./common"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Input } from "./ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./ui/table"

const FIELD_CLASS =
  "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"

function statusVariant(status: CorrectionOut["status"]): "secondary" | "outline" | "destructive" {
  if (status === "applied") return "secondary"
  if (status === "failed") return "destructive"
  return "outline"
}

function RequestDialog({ customerId, record, onClose }: { customerId: string; record: CorrectableRecord; onClose: () => void }) {
  const ask = useRequestCorrection(customerId)
  const [fieldName, setFieldName] = useState(record.fields[0]?.field ?? "")
  const field = record.fields.find((f) => f.field === fieldName) ?? record.fields[0]
  const [value, setValue] = useState(field ? initialValue(field) : "")
  const [reason, setReason] = useState("")
  if (!field) return null
  const amount = field.field === "amount_minor"
  return (
    <FormDialog open title="Request a correction" onClose={onClose}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          ask.mutate(
            {
              source_system: record.source_system,
              source_record_id: record.source_record_id,
              field: field.field,
              proposed_value: value,
              reason,
            },
            { onSuccess: onClose },
          )
        }}
      >
        <p className="text-sm text-muted-foreground">
          Nothing changes until a compliance user who did not ask approves. The fix is then stored as a new, dated version of{" "}
          <span className="font-medium text-foreground">{record.title}</span>; the old version stays in the history.
        </p>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Field</span>
          <select
            className={FIELD_CLASS}
            value={field.field}
            onChange={(e) => {
              const next = record.fields.find((f) => f.field === e.target.value)
              setFieldName(e.target.value)
              setValue(next ? initialValue(next) : "")
            }}
          >
            {record.fields.map((f) => (
              <option key={f.field} value={f.field}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <p className="rounded-md border bg-muted/40 px-3 py-2 text-sm">
          Now: <span className="font-medium">{correctionValue(field.field, field.value, field.currency)}</span>
        </p>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">
            New value{amount && field.currency ? ` (${field.currency}, e.g. 125000.50)` : ""}
          </span>
          {field.choices ? (
            <select className={FIELD_CLASS} value={value} onChange={(e) => { setValue(e.target.value) }} required>
              {field.choices.map((c) => (
                <option key={c} value={c}>
                  {correctionValue(field.field, c, null)}
                </option>
              ))}
            </select>
          ) : (
            <Input
              value={value}
              required
              maxLength={200}
              inputMode={amount ? "decimal" : undefined}
              onChange={(e) => { setValue(e.target.value) }}
            />
          )}
          {field.field === "display_name" && (
            <span className="text-xs text-muted-foreground">Names must end with “(synthetic)”: this platform holds synthetic data only.</span>
          )}
        </label>
        <label className="grid gap-1 text-sm">
          <span className="text-muted-foreground">Why this correction (evidence seen)</span>
          <textarea
            required
            minLength={3}
            maxLength={500}
            value={reason}
            onChange={(e) => { setReason(e.target.value) }}
            className="h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          />
        </label>
        {ask.isError && <p className="text-sm text-destructive">{ask.error.message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={ask.isPending}>
            Send for approval
          </Button>
        </div>
      </form>
    </FormDialog>
  )
}

export function CorrectionHistory({ items, showCustomer = false, actions }: { items: CorrectionOut[]; showCustomer?: boolean; actions?: (c: CorrectionOut) => React.ReactNode }) {
  return (
    <Table aria-label="Correction requests">
      <TableHeader>
        <TableRow>
          {showCustomer && <TableHead scope="col">Customer</TableHead>}
          <TableHead scope="col">Field</TableHead>
          <TableHead scope="col">Change</TableHead>
          <TableHead scope="col">Reason</TableHead>
          <TableHead scope="col">Asked</TableHead>
          <TableHead scope="col">{actions ? "Decision" : "Status"}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((c) => (
          <TableRow key={c.correction_id}>
            {showCustomer && (
              <TableCell>
                <Link to={`/customers/${c.customer_id}/overview`} className="text-primary underline-offset-4 hover:underline">
                  {c.customer_id}
                </Link>
              </TableCell>
            )}
            <TableCell className="text-sm">
              {c.entity_type === "party" ? "Customer master" : "Profile fact"}
              <span className="block text-xs text-muted-foreground">{FIELD_LABEL[c.field]}</span>
            </TableCell>
            <TableCell className="text-sm">
              <span className="text-muted-foreground line-through decoration-muted-foreground/50">{correctionValue(c.field, c.current_value, c.currency)}</span>
              <span className="block font-medium">{correctionValue(c.field, c.proposed_value, c.currency)}</span>
            </TableCell>
            <TableCell className="max-w-72 whitespace-normal text-sm">
              {c.reason}
              {c.decision_note && <span className="block text-xs text-muted-foreground">Decision note: {c.decision_note}</span>}
              {c.failure && <span className="block text-xs text-destructive">{c.failure}</span>}
            </TableCell>
            <TableCell className="text-xs">
              {formatDateTime(c.requested_at)}
              <span className="block text-muted-foreground">by {c.requested_by}</span>
            </TableCell>
            <TableCell>
              {actions ? (
                actions(c)
              ) : (
                <>
                  <Badge variant={statusVariant(c.status)}>{CORRECTION_STATUS[c.status]}</Badge>
                  {c.decided_by && <span className="block text-xs text-muted-foreground">by {c.decided_by}</span>}
                  {c.applied_version && <span className="block text-xs text-muted-foreground">version {c.applied_version}</span>}
                </>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

/** Customer 360: the customer's bank records a permitted user can ask to correct, and the requests so far. */
export function RecordCorrections({ customerId }: { customerId: string }) {
  const { user } = useAuth()
  const canCorrect = user?.permissions.includes("records:correct") ?? false
  const records = useCorrectableRecords(customerId, canCorrect)
  const history = useCustomerCorrections(customerId)
  const [target, setTarget] = useState<CorrectableRecord | null>(null)
  return (
    <Section title="Record corrections">
      {canCorrect && (
        <div className="stagger mb-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {records.isPending && <LoadingBlock label="Loading records" rows={2} />}
          {records.isError && <ErrorState message={records.error.message} />}
          {records.data?.map((r) => (
            <div key={`${r.source_system}:${r.source_record_id}`} className="card-hover grid gap-2 rounded-xl border bg-background/40 p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-medium">{r.title}</p>
                  <p className="text-xs text-muted-foreground">
                    {r.source_system === "core_banking" ? "Core banking" : "Registry"} · version {r.source_version}
                  </p>
                </div>
                <Button size="sm" variant="outline" onClick={() => { setTarget(r) }} aria-label={`Request a correction to ${r.title}`}>
                  <FilePenLine />
                  Correct
                </Button>
              </div>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                {r.fields.map((f) => (
                  <div key={f.field} className="contents">
                    <dt className="text-muted-foreground">{f.label}</dt>
                    <dd className="truncate">{correctionValue(f.field, f.value, f.currency)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      )}
      {history.isError && <ErrorState message={history.error.message} />}
      {history.data &&
        (history.data.length === 0 ? (
          <EmptyState title="No correction requests">
            {canCorrect ? "If a bank record is wrong, ask for a correction above; compliance approves it." : "Nobody has asked to correct this customer's records."}
          </EmptyState>
        ) : (
          <CorrectionHistory items={history.data} />
        ))}
      {target && <RequestDialog key={target.source_record_id} customerId={customerId} record={target} onClose={() => { setTarget(null) }} />}
    </Section>
  )
}
