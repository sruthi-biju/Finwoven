import { useSearchParams } from "react-router"

import { EmptyState, ErrorState, LoadingBlock, PageHeader, Section, StatCard } from "../components/common"
import { Badge } from "../components/ui/badge"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table"
import { formatDateTime, humanize } from "../lib/format"
import { useAssistantGaps } from "../lib/governance"
import { cn } from "../lib/utils"

const WINDOWS = [30, 90, 180] as const

/** Assistant gap log: questions no approved tool fits, personal details removed, grouped by
 * wording. It informs which approved tool to build next; nothing here runs a query. */
export function GapsPage() {
  const [params, setParams] = useSearchParams()
  const requested = Number(params.get("window"))
  const windowDays = WINDOWS.find((w) => w === requested) ?? 90
  const gaps = useAssistantGaps(windowDays)
  const data = gaps.data

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Assistant gaps"
        description="Questions the assistant could not answer because no approved tool fits. Use them to decide which tool to build next."
        actions={
          <div role="radiogroup" aria-label="Window" className="inline-flex rounded-md border p-0.5">
            {WINDOWS.map((w) => (
              <button
                key={w}
                type="button"
                role="radio"
                aria-checked={w === windowDays}
                onClick={() => { setParams({ window: String(w) }, { replace: true }) }}
                className={cn(
                  "rounded px-3 py-1 text-sm",
                  w === windowDays ? "bg-accent font-medium text-accent-foreground" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {w} days
              </button>
            ))}
          </div>
        }
      />
      {gaps.isError && <ErrorState message={gaps.error.message} />}
      {gaps.isPending && <LoadingBlock label="Loading the gap log" rows={4} />}
      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <StatCard label="Unanswered questions" value={data.total} hint={`Last ${String(windowDays)} days`} />
            <StatCard label="Distinct questions" value={data.groups.length} tone="info" />
            <StatCard label="Asked more than once" value={data.groups.filter((g) => g.asked > 1).length} tone="warning" />
          </div>
          {data.groups.length === 0 ? (
            <EmptyState title="No gaps">Every question in this window was answered or declined by policy.</EmptyState>
          ) : (
            <Section title="Most asked" description={data.note}>
              <Table data-testid="gap-table">
                <TableCaption className="sr-only">Unanswered questions grouped by wording</TableCaption>
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Question (personal details removed)</TableHead>
                    <TableHead scope="col" className="text-right">Asked</TableHead>
                    <TableHead scope="col" className="text-right">People</TableHead>
                    <TableHead scope="col">Roles</TableHead>
                    <TableHead scope="col">Nearest tools</TableHead>
                    <TableHead scope="col">Last asked</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.groups.map((g) => (
                    <TableRow key={`${g.question}-${g.last_asked}`}>
                      <TableCell className="max-w-96 whitespace-normal">{g.question}</TableCell>
                      <TableCell className="tabular text-right font-medium">{g.asked}</TableCell>
                      <TableCell className="tabular text-right">{g.people}</TableCell>
                      <TableCell className="text-xs">{g.roles.map(humanize).join(", ")}</TableCell>
                      <TableCell className="whitespace-normal">
                        {g.nearest_tools.length === 0 ? (
                          <span className="text-xs text-muted-foreground">None close</span>
                        ) : (
                          <span className="flex flex-wrap gap-1">
                            {g.nearest_tools.map((t) => (
                              <Badge key={t} variant="outline" className="font-mono font-normal">
                                {t}
                              </Badge>
                            ))}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="text-xs">{formatDateTime(g.last_asked)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Section>
          )}
        </>
      )}
    </div>
  )
}
