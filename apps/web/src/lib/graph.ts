import type { CustomerGraph } from "../client"

export interface GraphRow {
  id: string
  kind: string
  label: string
  key: string
  productType: string
  currency: string
  openedOn: string
  status: string
}

/** Rows for the accessible table equivalent of the graph canvas: one per node, same ids. */
export function graphRows(graph: CustomerGraph): GraphRow[] {
  return graph.nodes.map((n) => ({
    id: n.id,
    kind: n.kind,
    label: n.label,
    key: n.key ?? "",
    productType: n.product_type ?? "",
    currency: n.currency ?? "",
    openedOn: n.opened_on ?? "",
    status: n.status ?? "",
  }))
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
      data: { id: n.id, label: n.label, kind: n.kind },
    })),
    ...graph.edges.map((e) => ({
      group: "edges" as const,
      data: { id: e.id, source: e.source, target: e.target, kind: e.kind },
    })),
  ]
}
