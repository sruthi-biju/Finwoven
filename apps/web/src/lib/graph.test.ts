import { describe, expect, it } from "vitest"

import type { CustomerGraph } from "../client"
import { graphElements, graphRows } from "./graph"

const graph: CustomerGraph = {
  customer_id: "SIM-1-0001",
  synthetic: true,
  nodes: [
    { id: "customer:SIM-1-0001", kind: "customer", label: "A (synthetic)" },
    {
      id: "product:SIM-1-0001-P01",
      kind: "product",
      label: "loan",
      product_type: "loan",
      currency: "INR",
      opened_on: "2020-01-02",
      status: "active",
    },
  ],
  edges: [
    { id: "holds:1", source: "customer:SIM-1-0001", target: "product:SIM-1-0001-P01", kind: "holds" },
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
    expect(graphRows(graph)[1]).toMatchObject({ productType: "loan", currency: "INR", openedOn: "2020-01-02" })
  })
})
