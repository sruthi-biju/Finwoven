import { describe, expect, it } from "vitest"

import type { CustomerGraph } from "../client"
import type { CustomerInsights } from "../client"
import { graphElements, graphRows, insightsCiting, lensNodeIds, refToNodeId, shortLabel } from "./graph"

const graph: CustomerGraph = {
  customer_id: "CIF0000001",
  synthetic: true,
  valid_at: "2026-12-09",
  known_at: "2026-12-09T00:00:00Z",
  truncated: false,
  freshness: { status: "current", last_applied_at: null, pending_events: 0, oldest_pending_seconds: null },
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

describe("labels, evidence and lenses", () => {
  it("shortens canvas labels but keeps the key tail so siblings differ", () => {
    expect(shortLabel({ id: "account:SB000000301", kind: "account", label: "savings", key: "SB000000301", product_type: "savings" })).toBe("Savings ·0301")
    const long = shortLabel({ id: "customer:X", kind: "customer", label: "A very long synthetic customer name indeed" })
    expect(long.length).toBeLessThanOrEqual(22)
    expect(long.endsWith("…")).toBe(true)
  })

  it("maps evidence references to graph node ids", () => {
    expect(refToNodeId("deposit_terms:TD1")).toBe("account:TD1")
    expect(refToNodeId("insurance_policy:P1")).toBe("policy:P1")
    expect(refToNodeId("financial_profile_fact:F1")).toBe("profile_fact:F1")
    expect(refToNodeId("interaction:IX1")).toBeNull()
    expect(refToNodeId("nonsense")).toBeNull()
  })

  const insight = (id: number, kind: "candidate" | "flag" | "need" | "action", evidence: string[]) => ({
    insight_id: id, engine: "e", kind, code: `c${String(id)}`, rank: id, detail: {}, evidence,
  })
  const insights = {
    customer_id: "CIF0000001",
    disclaimer: "",
    snapshot: {} as CustomerInsights["snapshot"],
    churn: insight(1, "flag", ["loan:LN000000101"]),
    actions: [insight(2, "action", ["complaint:C1"])],
    candidates: [insight(3, "candidate", ["account:A1"])],
    needs: [],
  } satisfies CustomerInsights

  it("risk lens keeps flag and action evidence; opportunity lens keeps candidates and needs", () => {
    const centre = "customer:CIF0000001"
    expect(lensNodeIds(insights, "all", centre)).toBeNull()
    expect([...(lensNodeIds(insights, "risk", centre) ?? [])].sort()).toEqual([centre, "complaint:C1", "loan:LN000000101"].sort())
    expect([...(lensNodeIds(insights, "opportunity", centre) ?? [])].sort()).toEqual(["account:A1", centre].sort())
    expect(lensNodeIds(null, "risk", centre)).toBeNull()
  })

  it("lists the insights citing a node", () => {
    expect(insightsCiting(insights, "loan:LN000000101").map((i) => i.insight_id)).toEqual([1])
  })

  it("puts the relationship in the table row", () => {
    expect(graphRows(graph)[1]).toMatchObject({ relation: "Holds (borrower)" })
    expect(graphRows(graph)[0]).toMatchObject({ relation: "Centre" })
  })
})

describe("wealth lens", () => {
  it("keeps goals, plans, sectors, investments and profile facts without insights", () => {
    const graph = {
      customer_id: "CIF1",
      nodes: [
        { id: "customer:CIF1", kind: "customer", label: "A" },
        { id: "goal:g-1", kind: "goal", label: "University" },
        { id: "wealth_plan:plan-3", kind: "wealth_plan", label: "plan for g-1", status: "draft" },
        { id: "sector:ai", kind: "sector", label: "AI" },
        { id: "account:A1", kind: "account", label: "savings" },
      ],
      edges: [],
    } as unknown as Parameters<typeof lensNodeIds>[3]
    const ids = lensNodeIds(null, "wealth", "customer:CIF1", graph)
    expect([...(ids ?? [])].sort()).toEqual(["customer:CIF1", "goal:g-1", "sector:ai", "wealth_plan:plan-3"])
    expect(lensNodeIds(null, "wealth", "customer:CIF1", null)).toBeNull()
  })
})
