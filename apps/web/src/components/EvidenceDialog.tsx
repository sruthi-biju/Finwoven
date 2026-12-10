import { useQuery } from "@tanstack/react-query"
import { X } from "lucide-react"
import { useEffect, useRef } from "react"

import { getInsightEvidence } from "../client"
import { problemMessage } from "../lib/api"
import { formatDate, formatDateTime, humanize } from "../lib/format"
import { ErrorState, LoadingBlock } from "./common"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"

const KIND_LABEL: Record<string, string> = {
  candidate: "product idea",
  flag: "attention flag",
  need: "need",
  action: "action",
}

interface FeatureView {
  status?: string
  value?: unknown
  window?: [string, string] | null
  sources?: string[]
  note?: string | null
}

function Value({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="text-muted-foreground">—</span>
  if (typeof value === "object") {
    return (
      <pre className="max-h-48 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap">
        {JSON.stringify(value, null, 2)}
      </pre>
    )
  }
  return <span>{typeof value === "string" ? value : JSON.stringify(value)}</span>
}

/** The records and feature values behind one insight, at the snapshot's own cutoff. */
export function EvidenceDialog({ insightId, onClose }: { insightId: number | null; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (insightId !== null && !d.open) d.showModal()
    if (insightId === null && d.open) d.close()
  }, [insightId])
  const evidence = useQuery({
    queryKey: ["evidence", insightId],
    enabled: insightId !== null,
    queryFn: async () => {
      const result = await getInsightEvidence({ path: { insight_id: insightId ?? 0 } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load evidence."))
      return result.data
    },
  })
  const e = evidence.data
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby="evidence-title"
      className="m-auto w-full max-w-2xl rounded-2xl border bg-card p-0 text-card-foreground shadow-2xl backdrop:bg-black/50 backdrop:backdrop-blur-sm open:animate-fade-up"
    >
      <div className="flex items-center justify-between border-b px-5 py-3">
        <h2 id="evidence-title" className="font-semibold">
          Evidence{e ? `: ${humanize(KIND_LABEL[e.insight.kind] ?? e.insight.kind)} (${humanize(e.insight.code)})` : ""}
        </h2>
        <Button variant="ghost" size="icon-sm" aria-label="Close" onClick={onClose}>
          <X />
        </Button>
      </div>
      <div className="grid max-h-[70vh] gap-4 overflow-y-auto px-5 py-4 text-sm">
        {evidence.isError && <ErrorState message={evidence.error.message} />}
        {evidence.isPending && insightId !== null && <LoadingBlock label="Loading evidence" rows={3} />}
        {e && (
          <>
            <p className="text-muted-foreground">
              Computed {formatDateTime(e.snapshot.computed_at)} for business date{" "}
              {formatDate(e.snapshot.valid_at)}, using rule versions{" "}
              {Object.entries(e.snapshot.rule_versions)
                .map(([k, v]) => `${humanize(k)} v${v}`)
                .join(", ")}
              . {e.snapshot.status === "superseded" && "A newer snapshot has replaced this one."}
            </p>
            <div>
              <h3 className="mb-1 font-medium">Cited records</h3>
              {e.insight.evidence.length ? (
                <ul className="flex flex-wrap gap-1.5">
                  {e.insight.evidence.map((ref) => (
                    <li key={ref}>
                      <Badge variant="outline" className="font-mono">
                        {ref}
                      </Badge>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-muted-foreground">No record cited (for example, a missing input).</p>
              )}
            </div>
            <div>
              <h3 className="mb-1 font-medium">Inputs</h3>
              <dl className="grid gap-3">
                {Object.entries(e.features as Record<string, FeatureView>).map(([name, f]) => (
                  <div key={name} className="rounded-lg border p-3">
                    <dt className="flex items-center justify-between gap-2">
                      <span className="font-medium">{humanize(name)}</span>
                      <Badge variant="outline">{f.status ?? "unknown"}</Badge>
                    </dt>
                    <dd className="mt-1 grid gap-1">
                      <Value value={f.value} />
                      {f.window && (
                        <span className="text-xs text-muted-foreground">
                          Window {formatDate(f.window[0])} to {formatDate(f.window[1])} (end excluded)
                        </span>
                      )}
                      {f.note && <span className="text-xs text-muted-foreground">{f.note}</span>}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          </>
        )}
      </div>
    </dialog>
  )
}
