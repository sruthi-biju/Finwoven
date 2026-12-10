import type { CustomerGraph, CustomerInsights, GraphEdge, GraphNode, InsightOut } from "../client"
import { humanize } from "./format"

/** How each node kind looks and where it sits. `ring` 0 is the customer, 1 holdings, 2 context.
 * Colours are hex because the canvas cannot read oklch tokens; the swatch classes repeat them as
 * literal Tailwind classes so the legend needs no inline style (strict CSP). */
export interface KindMeta {
  label: string
  ring: 0 | 1 | 2
  shape: "ellipse" | "round-rectangle" | "diamond" | "hexagon" | "round-tag"
  light: string
  dark: string
  swatch: string
}

export const KIND_META: Record<string, KindMeta> = {
  customer: { label: "Customer", ring: 0, shape: "ellipse", light: "#127950", dark: "#82efb8", swatch: "bg-[#127950] dark:bg-[#82efb8]" },
  account: { label: "Account", ring: 1, shape: "ellipse", light: "#2f6fb2", dark: "#6aa7e8", swatch: "bg-[#2f6fb2] dark:bg-[#6aa7e8]" },
  loan: { label: "Loan", ring: 1, shape: "ellipse", light: "#b4466a", dark: "#e58aa6", swatch: "bg-[#b4466a] dark:bg-[#e58aa6]" },
  card: { label: "Card", ring: 1, shape: "ellipse", light: "#b8691f", dark: "#eba765", swatch: "bg-[#b8691f] dark:bg-[#eba765]" },
  policy: { label: "Insurance policy", ring: 1, shape: "ellipse", light: "#1f8a7a", dark: "#5cc8b4", swatch: "bg-[#1f8a7a] dark:bg-[#5cc8b4]" },
  wealth_holding: { label: "Investment", ring: 1, shape: "ellipse", light: "#4a8a2a", dark: "#96cf6f", swatch: "bg-[#4a8a2a] dark:bg-[#96cf6f]" },
  complaint: { label: "Complaint", ring: 2, shape: "diamond", light: "#c0392b", dark: "#f07a6a", swatch: "bg-[#c0392b] dark:bg-[#f07a6a]" },
  profile_fact: { label: "Profile fact", ring: 2, shape: "round-tag", light: "#64748b", dark: "#a3b1c6", swatch: "bg-[#64748b] dark:bg-[#a3b1c6]" },
  relationship_manager: { label: "Relationship manager", ring: 2, shape: "round-rectangle", light: "#4054b2", dark: "#8fa0f0", swatch: "bg-[#4054b2] dark:bg-[#8fa0f0]" },
  organization: { label: "Related organisation", ring: 2, shape: "hexagon", light: "#9a7b1c", dark: "#d9b955", swatch: "bg-[#9a7b1c] dark:bg-[#d9b955]" },
  person: { label: "Related person", ring: 2, shape: "hexagon", light: "#8a6a12", dark: "#cfae48", swatch: "bg-[#8a6a12] dark:bg-[#cfae48]" },
  sector: { label: "Sector of interest", ring: 2, shape: "round-rectangle", light: "#0e7490", dark: "#5fc4dc", swatch: "bg-[#0e7490] dark:bg-[#5fc4dc]" },
  goal: { label: "Investor goal", ring: 2, shape: "round-tag", light: "#7c3aed", dark: "#b99af7", swatch: "bg-[#7c3aed] dark:bg-[#b99af7]" },
  wealth_plan: { label: "RM plan", ring: 2, shape: "round-rectangle", light: "#a21caf", dark: "#e08aea", swatch: "bg-[#a21caf] dark:bg-[#e08aea]" },
  other: { label: "Other", ring: 2, shape: "ellipse", light: "#6b7280", dark: "#9ca3af", swatch: "bg-[#6b7280] dark:bg-[#9ca3af]" },
}

export function kindMeta(kind: string): KindMeta {
  return KIND_META[kind] ?? (KIND_META.other as KindMeta)
}

const MAX_LABEL = 22

/** Short canvas label: the type plus the tail of the key, so two savings accounts differ. The full
 * label is in the inspector and the table. */
export function shortLabel(node: GraphNode): string {
  if (["customer", "relationship_manager", "organization", "person", "sector", "goal", "wealth_plan"].includes(node.kind)) {
    // The page already marks all data as synthetic; the canvas drops the suffix to save room.
    const name = node.label.replace(/ \(synthetic\)$/, "")
    return name.length > MAX_LABEL ? `${name.slice(0, MAX_LABEL - 1)}…` : name
  }
  const base = humanize(node.product_type ?? node.label)
  const tail = node.key ? ` ·${node.key.slice(-4)}` : ""
  const room = MAX_LABEL - tail.length
  return (base.length > room ? `${base.slice(0, room - 1)}…` : base) + tail
}

export interface GraphRow {
  id: string
  kind: string
  label: string
  key: string
  productType: string
  currency: string
  openedOn: string
  status: string
  relation: string
  validFrom: string
  validTo: string
}

function edgeByTarget(graph: CustomerGraph): Map<string, GraphEdge> {
  const map = new Map<string, GraphEdge>()
  for (const e of graph.edges) if (!map.has(e.target)) map.set(e.target, e)
  return map
}

/** Rows for the accessible table equivalent of the graph canvas: one per node, same ids. */
export function graphRows(graph: CustomerGraph): GraphRow[] {
  const edges = edgeByTarget(graph)
  return graph.nodes.map((n) => {
    const e = edges.get(n.id)
    return {
      id: n.id,
      kind: n.kind,
      label: n.label,
      key: n.key ?? "",
      productType: n.product_type ?? "",
      currency: n.currency ?? "",
      openedOn: n.opened_on ?? "",
      status: n.status ?? n.severity ?? n.verification_status ?? "",
      relation: e ? [humanize(e.kind), e.role ? `(${e.role})` : ""].filter(Boolean).join(" ") : n.kind === "customer" ? "Centre" : "",
      validFrom: e?.valid_from ?? "",
      validTo: e?.valid_to ?? "",
    }
  })
}

export interface CyElement {
  group: "nodes" | "edges"
  data: Record<string, string>
}

/** Elements for the Cytoscape canvas, derived from the same API response as the table. */
export function graphElements(graph: CustomerGraph): CyElement[] {
  return [
    ...graph.nodes.map((n) => ({
      group: "nodes" as const,
      data: { id: n.id, label: n.label, short: shortLabel(n), kind: KIND_META[n.kind] ? n.kind : "other", ring: String(kindMeta(n.kind).ring) },
    })),
    ...graph.edges.map((e) => ({
      group: "edges" as const,
      data: { id: e.id, source: e.source, target: e.target, kind: e.kind, ended: e.valid_to ? "yes" : "no", merged: e.via ? "yes" : "no" },
    })),
  ]
}

/** Evidence references ("table:key") to graph node ids; records without a node return null. */
const REF_KINDS: Record<string, string> = {
  account: "account",
  deposit_terms: "account",
  loan: "loan",
  card: "card",
  wealth_holding: "wealth_holding",
  insurance_policy: "policy",
  complaint: "complaint",
  financial_profile_fact: "profile_fact",
}

export function refToNodeId(ref: string): string | null {
  const i = ref.indexOf(":")
  if (i < 0) return null
  const kind = REF_KINDS[ref.slice(0, i)]
  return kind ? `${kind}:${ref.slice(i + 1)}` : null
}

export type Lens = "all" | "risk" | "opportunity" | "wealth"

export const LENSES: { id: Lens; label: string; description: string }[] = [
  { id: "all", label: "Everything", description: "All relationships" },
  { id: "risk", label: "Risk and service", description: "Records cited by the attention flag and service actions" },
  { id: "opportunity", label: "Opportunities", description: "Records cited by eligible candidates and needs" },
  { id: "wealth", label: "Wealth", description: "Goals, RM plans, declared sector interest, investments and profile facts" },
]

/** Node kinds the wealth lens keeps (no insight citations needed). */
export const WEALTH_KINDS = new Set(["goal", "wealth_plan", "sector", "wealth_holding", "profile_fact"])

function lensInsights(insights: CustomerInsights, lens: Lens): InsightOut[] {
  if (lens === "risk") return [...(insights.churn ? [insights.churn] : []), ...insights.actions]
  if (lens === "opportunity") return [...insights.candidates, ...insights.needs]
  return []
}

/** Node ids a lens highlights: the records its insights cite. The centre is always kept. */
export function lensNodeIds(
  insights: CustomerInsights | null | undefined,
  lens: Lens,
  centre: string,
  graph?: CustomerGraph | null,
): Set<string> | null {
  if (lens === "wealth") {
    if (!graph) return null
    return new Set([centre, ...graph.nodes.filter((n) => WEALTH_KINDS.has(n.kind)).map((n) => n.id)])
  }
  if (lens === "all" || !insights) return null
  const ids = new Set<string>([centre])
  for (const insight of lensInsights(insights, lens)) {
    for (const ref of insight.evidence) {
      const id = refToNodeId(ref)
      if (id) ids.add(id)
    }
  }
  return ids
}

/** Insights that cite a node, for the inspector. */
export function insightsCiting(insights: CustomerInsights | null | undefined, nodeId: string): InsightOut[] {
  if (!insights) return []
  const all = [...(insights.churn ? [insights.churn] : []), ...insights.actions, ...insights.candidates, ...insights.needs]
  return all.filter((i) => i.evidence.some((ref) => refToNodeId(ref) === nodeId))
}

/** A datetime-local value (the browser's local time) as an ISO instant with offset, or undefined. */
export function localToIso(value: string): string | undefined {
  if (!value) return undefined
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString()
}

/** An ISO instant as a datetime-local value in the browser's time zone. */
export function isoToLocal(iso: string | undefined | null): string {
  if (!iso) return ""
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ""
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${String(d.getFullYear())}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
