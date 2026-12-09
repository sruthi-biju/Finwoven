import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  getSectorDossier,
  listResearchReview,
  listResearchSources,
  listSectors,
  reviewMarketEvent,
  type AppMarketIntelligenceApiReviewIn,
} from "../client"
import { problemMessage } from "./api"

export type SectionStatus = "ok" | "stale" | "blocked" | "empty" | "suppressed" | "none"

/** Basis points to a signed percentage string, integer maths only: 1234 -> "+12.34%". */
export function bpsToPercent(bps: number | null | undefined, signed = true): string {
  if (bps === null || bps === undefined) return "—"
  const sign = bps < 0 ? "-" : signed && bps > 0 ? "+" : ""
  const abs = Math.abs(bps)
  return `${sign}${String(Math.trunc(abs / 100))}.${String(abs % 100).padStart(2, "0")}%`
}

/** Group the whole part of a decimal string without converting it to a float. */
export function groupDecimal(value: string | null | undefined): string {
  if (value === null || value === undefined) return "—"
  const negative = value.startsWith("-")
  const [whole = "0", fraction] = (negative ? value.slice(1) : value).split(".")
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",")
  return `${negative ? "-" : ""}${grouped}${fraction ? `.${fraction}` : ""}`
}

/** A metric value for display. Money metrics arrive in minor units ("currency_minor"); they are
 * shown in major units with the currency code, by moving the decimal point in the string. */
export function metricValue(value: string | null | undefined, unit: string, currency: string | null): string {
  if (value === null || value === undefined) return "—"
  if (unit !== "currency_minor" || !currency) return groupDecimal(value)
  const digits = new Intl.NumberFormat("en", { style: "currency", currency }).resolvedOptions().maximumFractionDigits ?? 2
  const negative = value.startsWith("-")
  const [whole = "0", fraction = ""] = (negative ? value.slice(1) : value).split(".")
  const padded = whole.padStart(digits + 1, "0")
  const major = padded.slice(0, padded.length - digits)
  const minor = (padded.slice(padded.length - digits) + fraction).replace(/0+$/, "")
  return `${currency} ${groupDecimal(`${negative ? "-" : ""}${major}${minor ? `.${minor}` : ""}`)}`
}

/** Unit label for a metric: "INR" for money in minor units, otherwise the unit name. */
export function unitLabel(unit: string, currency: string | null): string {
  if (unit === "currency_minor" && currency) return currency
  return currency ? `${humanizeUnit(unit)} (${currency})` : humanizeUnit(unit)
}

function humanizeUnit(unit: string): string {
  return unit.replaceAll("_", " ")
}

/** Plain-language meaning of a section status, shown beside the section. */
export const STATUS_TEXT: Record<SectionStatus, string> = {
  ok: "Current",
  stale: "Stale: past the freshness limit, so it cannot support a recommendation",
  blocked: "Blocked: a source is not verified for this date",
  empty: "No data for this date",
  suppressed: "Suppressed: sample below the minimum",
  none: "No data for this date",
}

export function useSectors() {
  return useQuery({
    queryKey: ["research", "sectors"],
    queryFn: async () => {
      const result = await listSectors()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load sectors."))
      return result.data
    },
  })
}

export interface AsOf {
  validAt?: string
  knownAt?: string
}

export function useDossier(sectorKey: string, asOf: AsOf) {
  return useQuery({
    queryKey: ["research", "dossier", sectorKey, asOf.validAt ?? null, asOf.knownAt ?? null],
    queryFn: async () => {
      const result = await getSectorDossier({
        path: { sector_key: sectorKey },
        query: { valid_at: asOf.validAt ?? null, known_at: asOf.knownAt ?? null },
      })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the sector dossier."))
      return result.data
    },
    placeholderData: keepPreviousData,
  })
}

export function useResearchReview() {
  return useQuery({
    queryKey: ["research", "review"],
    queryFn: async () => {
      const result = await listResearchReview()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the review queue."))
      return result.data
    },
  })
}

export function useResearchSources() {
  return useQuery({
    queryKey: ["research", "sources"],
    queryFn: async () => {
      const result = await listResearchSources()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load research sources."))
      return result.data
    },
  })
}

export function useReviewEvent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ versionId, body }: { versionId: number; body: AppMarketIntelligenceApiReviewIn }) => {
      const result = await reviewMarketEvent({ path: { version_id: versionId }, body })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not record the review."))
      return result.data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["research"] }),
  })
}
