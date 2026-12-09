import { describe, expect, it } from "vitest"

import type { CustomerGraph } from "../client"
import { graphElements, graphRows } from "./graph"

const graph: CustomerGraph = {
  customer_id: "CIF0000001",
  synthetic: true,
  valid_at: "2026-12-09",
  known_at: "2026-12-09T00:00:00Z",
  truncated: false,
  nodes: [
    { id: "customer:CIF0000001", kind: "customer", label: "A (synthetic)", key: "CIF0000001" },
    {
      id: "loan:LN000000101",
      kind: "loan",
      label: "home loan",
      key: "LN000000101",
      product_type: "home_loan",
      currency: "INR",
      opened_on: "2020-01-02",
      status: "active",
    },
  ],
  edges: [
    { id: "holds:1", source: "customer:CIF0000001", target: "loan:LN000000101", kind: "holds", role: "borrower" },
  ],
}

describe("table equivalent matches the canvas", () => {
  it("has one table row per canvas node, with the same ids and labels", () => {
    const nodes = graphElements(graph).filter((e) => e.group === "nodes")
    const rows = graphRows(graph)
    expect(rows.map((r) => r.id)).toEqual(nodes.map((n) => n.data.id))
    expect(rows.map((r) => r.label)).toEqual(nodes.map((n) => n.data.label))
  })

  it("keeps every edge between known nodes", () => {
    const ids = new Set(graphRows(graph).map((r) => r.id))
    for (const e of graphElements(graph).filter((x) => x.group === "edges")) {
      expect(ids.has(e.data.source ?? "")).toBe(true)
      expect(ids.has(e.data.target ?? "")).toBe(true)
    }
  })

  it("shows product attributes in the table", () => {
    expect(graphRows(graph)[1]).toMatchObject({ key: "LN000000101", productType: "home_loan", currency: "INR", openedOn: "2020-01-02" })
  })
})
