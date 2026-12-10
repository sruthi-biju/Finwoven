import { CheckCircle2, Clock3, Inbox, ListChecks } from "lucide-react"
import { useSearchParams } from "react-router"

import { BarList } from "../components/charts"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { OUTCOMES } from "../lib/actions"
import { formatDateTime, humanize } from "../lib/format"
import { useTeamSummary } from "../lib/governance"
import { cn } from "../lib/utils"

const WINDOWS = [30, 90, 180] as const
const OUTCOME_KEYS = OUTCOMES.map((o) => o.value)

function Outcomes({ counts }: { counts: Record<string, number> }) {
  const present = OUTCOME_KEYS.filter((k) => (counts[k] ?? 0) > 0)
  if (present.length === 0) return <span className="text-muted-foreground">—</span>
  return (
    <span className="flex flex-wrap gap-1">
      {present.map((k) => (
        <Badge key={k} variant="outline" className="font-normal">
          {humanize(k)} <span className="tabular font-medium">{counts[k]}</span>
        </Badge>
      ))}
    </span>
  )
}

/** Branch workload and recorded outcomes for a manager. Counts only: they describe what people
 * recorded, not performance, customer benefit or whether an insight caused an outcome. */
export function TeamPage() {
  const [params, setParams] = useSearchParams()
  const requested = Number(params.get("window"))
  const windowDays = WINDOWS.find((w) => w === requested) ?? 90
  const team = useTeamSummary(windowDays)
  const data = team.data
  const sum = (f: (m: NonNullable<typeof data>["members"][number]) => number) =>
    (data?.members ?? []).reduce((n, m) => n + f(m), 0)

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Team"
        description="Follow-up workload and recorded outcomes for customers of your branch."
        actions={
          <div role="radiogroup" aria-label="Window" className="inline-flex rounded-md border p-0.5">
            {WINDOWS.map((w) => (
              <button
                key={w}
                type="button"
                role="radio"
                aria-checked={w === windowDays}
                onClick={() => {
                  setParams({ window: String(w) }, { replace: true })
                }}
                className={cn(
                  "rounded px-3 py-1 text-sm",
                  w === windowDays
                    ? "bg-accent font-medium text-accent-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {w} days
              </button>
            ))}
          </div>
        }
      />
      {team.isError && <ErrorState message={team.error.message} />}
      {team.isPending && <LoadingBlock label="Loading the team summary" rows={4} />}
      {data && (
        <>
          <div className="stagger grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Open" value={sum((m) => m.open)} hint="Follow-ups being worked" icon={Inbox} />
            <StatCard
              label="Overdue"
              value={sum((m) => m.overdue)}
              hint="Open past their due date"
              tone={sum((m) => m.overdue) > 0 ? "warning" : "success"}
              icon={Clock3}
            />
            <StatCard
              label="Awaiting approval"
              value={sum((m) => m.awaiting_approval)}
              hint="Sales follow-ups to review"
              tone="info"
              icon={ListChecks}
            />
            <StatCard
              label={`Closed, last ${String(windowDays)} days`}
              value={sum((m) => m.closed_in_window)}
              hint={`${String(data.useful)} of ${String(data.feedback_given)} feedback marked useful`}
              icon={CheckCircle2}
            />
          </div>
          {data.members.length === 0 ? (
            <EmptyState title="No follow-ups yet">
              Follow-ups your branch takes on from customer insights appear here.
            </EmptyState>
          ) : (
            <div className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(16rem,0.44fr)_minmax(0,1fr)]">
              <Section title="Open follow-ups by person" description="Open and overdue follow-ups per assigned person.">
                <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-1">
                  <div>
                    <p className="mb-3 text-sm font-medium">Open</p>
                    <BarList
                      title="Open follow-ups by person"
                      bars={data.members.map((m) => ({
                        key: m.user_name,
                        label: m.user_name,
                        value: m.open,
                        display: m.open,
                      }))}
                    />
                  </div>
                  <div>
                    <p className="mb-3 text-sm font-medium">Overdue</p>
                    <BarList
                      title="Overdue follow-ups by person"
                      tone="text-warning"
                      bars={data.members.map((m) => ({
                        key: m.user_name,
                        label: m.user_name,
                        value: m.overdue,
                        display: m.overdue,
                      }))}
                    />
                  </div>
                </div>
              </Section>
              <Section title="By person" description={`As of ${formatDateTime(data.as_of)}. ${data.note}`}>
                <Table data-testid="team-table">
                  <TableCaption className="sr-only">Follow-ups by assigned person</TableCaption>
                  <TableHeader>
                    <TableRow>
                      <TableHead scope="col">Person</TableHead>
                      <TableHead scope="col" className="text-right">
                        Open
                      </TableHead>
                      <TableHead scope="col" className="text-right">
                        Overdue
                      </TableHead>
                      <TableHead scope="col" className="text-right">
                        Awaiting approval
                      </TableHead>
                      <TableHead scope="col" className="text-right">
                        Closed
                      </TableHead>
                      <TableHead scope="col">Recorded outcomes</TableHead>
                      <TableHead scope="col" className="text-right">
                        Useful / not
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.members.map((m) => (
                      <TableRow key={m.user_name}>
                        <TableCell className="font-medium">{m.user_name}</TableCell>
                        <TableCell className="tabular text-right">{m.open}</TableCell>
                        <TableCell className={cn("tabular text-right", m.overdue > 0 && "font-medium text-warning")}>
                          {m.overdue}
                        </TableCell>
                        <TableCell className="tabular text-right">{m.awaiting_approval}</TableCell>
                        <TableCell className="tabular text-right">{m.closed_in_window}</TableCell>
                        <TableCell className="whitespace-normal">
                          <Outcomes counts={m.outcomes} />
                        </TableCell>
                        <TableCell className="tabular text-right">
                          {m.useful} / {m.not_useful}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Section>
            </div>
          )}
        </>
      )}
    </div>
  )
}
