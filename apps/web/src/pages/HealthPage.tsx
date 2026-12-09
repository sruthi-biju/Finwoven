import { useQuery } from "@tanstack/react-query"

import { healthLive, healthReady, type DependencyStatus } from "../client"
import { Badge } from "../components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card"
import { HEALTH_LABEL, healthState } from "../lib/health"

export function HealthPage() {
  const live = useQuery({
    queryKey: ["health", "live"],
    queryFn: async () => (await healthLive()).response?.ok ?? false,
    refetchInterval: 15_000,
  })
  const ready = useQuery({
    queryKey: ["health", "ready"],
    queryFn: async () => {
      const result = await healthReady()
      const body = (result.data ?? result.error) as { checks?: DependencyStatus[] } | undefined
      return { ok: result.response?.ok ?? false, checks: body?.checks ?? [] }
    },
    refetchInterval: 15_000,
  })
  const state = healthState(ready.data, live.data)

  return (
    <section aria-labelledby="health-title" className="grid gap-4">
      <h1 id="health-title" className="text-xl font-semibold">
        System health
      </h1>
      <Card>
        <CardHeader>
          <CardTitle>
            <span data-testid="health-state" data-state={state}>
              {HEALTH_LABEL[state]}
            </span>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="grid gap-2" aria-label="Dependencies">
            {(ready.data?.checks ?? []).map((c) => (
              <li key={c.name} className="flex items-center gap-2">
                <span className="w-28">{c.name}</span>
                <Badge variant={c.ok ? "secondary" : "destructive"}>{c.ok ? "up" : "down"}</Badge>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </section>
  )
}
