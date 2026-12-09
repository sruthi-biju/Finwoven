import { useQuery } from "@tanstack/react-query"
import { useMemo } from "react"

import { getCustomerGraph } from "../client"
import { CustomerGraphCanvas } from "../components/CustomerGraphCanvas"
import { GraphTable } from "../components/GraphTable"
import { ErrorState, LoadingBlock, Section } from "../components/common"
import { problemMessage } from "../lib/api"
import { graphElements, graphRows } from "../lib/graph"
import { useCustomerId } from "./CustomerPage"

export function CustomerGraphTab() {
  const customerId = useCustomerId()
  const graph = useQuery({
    queryKey: ["customer-graph", customerId],
    queryFn: async () => {
      const result = await getCustomerGraph({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the graph."))
      return result.data
    },
  })
  const elements = useMemo(() => (graph.data ? graphElements(graph.data) : []), [graph.data])
  const rows = useMemo(() => (graph.data ? graphRows(graph.data) : []), [graph.data])

  if (graph.isError) return <ErrorState message={graph.error.message} />
  if (graph.isPending) return <LoadingBlock label="Loading graph" rows={6} />
  return (
    <div className="grid gap-5">
      <CustomerGraphCanvas
        elements={elements}
        label={`Graph of ${graph.data.customer_id}: ${graph.data.nodes.length} nodes, ${graph.data.edges.length} relationships. The table below lists the same nodes.`}
      />
      <Section title="Nodes (table view)">
        <GraphTable
          rows={rows}
          caption="Synthetic customer, holdings, complaints, relationship manager and related parties, from the live graph."
        />
      </Section>
    </div>
  )
}
