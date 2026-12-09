import { useQuery } from "@tanstack/react-query"
import { useMemo } from "react"
import { Link, useParams } from "react-router"

import { getCustomerGraph, listCustomers } from "../client"
import { CustomerGraphCanvas } from "../components/CustomerGraphCanvas"
import { GraphTable } from "../components/GraphTable"
import { Alert, AlertDescription } from "../components/ui/alert"
import { Badge } from "../components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card"
import { problemMessage } from "../lib/api"
import { graphElements, graphRows } from "../lib/graph"

export function CustomersPage() {
  const { customerId } = useParams()
  const customers = useQuery({
    queryKey: ["customers"],
    queryFn: async () => {
      const result = await listCustomers({ query: { limit: 100 } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load customers."))
      return result.data.items
    },
  })

  return (
    <div className="grid gap-6 md:grid-cols-[18rem_1fr]">
      <section aria-labelledby="customers-title">
        <h1 id="customers-title" className="mb-3 text-xl font-semibold">
          Customers
        </h1>
        {customers.isError && (
          <Alert variant="destructive">
            <AlertDescription>{customers.error.message}</AlertDescription>
          </Alert>
        )}
        {customers.data?.length === 0 && (
          <p className="text-sm text-muted-foreground">
            No synthetic customers yet. Run <code>python scripts/dev.py seed</code>.
          </p>
        )}
        <ul className="grid gap-1" aria-label="Synthetic customers">
          {customers.data?.map((c) => (
            <li key={c.customer_id}>
              <Link
                to={`/customers/${encodeURIComponent(c.customer_id)}`}
                aria-current={c.customer_id === customerId ? "page" : undefined}
                className="block rounded-md px-3 py-2 text-sm hover:bg-accent aria-[current=page]:bg-accent"
              >
                <span className="block font-medium">{c.display_name}</span>
                <span className="text-muted-foreground">
                  {c.customer_id} · {c.segment ?? c.kind} · {c.product_count} holdings
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
      {customerId ? (
        <CustomerGraphSection customerId={customerId} />
      ) : (
        <p className="text-sm text-muted-foreground">Choose a customer to see their graph.</p>
      )}
    </div>
  )
}

function CustomerGraphSection({ customerId }: { customerId: string }) {
  const graph = useQuery({
    queryKey: ["customer-graph", customerId],
    queryFn: async () => {
      const result = await getCustomerGraph({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the graph."))
      return result.data.items
    },
  })
  const elements = useMemo(() => (graph.data ? graphElements(graph.data) : []), [graph.data])
  const rows = useMemo(() => (graph.data ? graphRows(graph.data) : []), [graph.data])

  return (
    <section aria-labelledby="graph-title" className="grid gap-4">
      <h2 id="graph-title" className="flex items-center gap-2 text-lg font-semibold">
        Relationship graph <Badge variant="outline">{customerId}</Badge>
      </h2>
      {graph.isPending && (
        <p role="status" className="text-sm text-muted-foreground">
          Loading graph…
        </p>
      )}
      {graph.isError && (
        <Alert variant="destructive">
          <AlertDescription>{graph.error.message}</AlertDescription>
        </Alert>
      )}
      {graph.data && (
        <>
          <CustomerGraphCanvas
            elements={elements}
            label={`Graph of ${graph.data.customer_id}: ${graph.data.nodes.length} nodes, ${graph.data.edges.length} relationships. The table below lists the same nodes.`}
          />
          <Card>
            <CardHeader>
              <CardTitle>Nodes (table view)</CardTitle>
            </CardHeader>
            <CardContent>
              <GraphTable rows={rows} caption="Synthetic customer, holdings, complaints, relationship manager and related parties, from the live graph." />
            </CardContent>
          </Card>
        </>
      )}
    </section>
  )
}
