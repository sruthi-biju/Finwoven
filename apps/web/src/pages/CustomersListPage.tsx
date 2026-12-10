import { ChevronLeft, ChevronRight, Download, Search } from "lucide-react"
import { useEffect, useState } from "react"
import { useSearchParams } from "react-router"

import { CustomerTable } from "../components/CustomerTable"
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "../components/common"
import { Button, buttonVariants } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { useAuth } from "../lib/auth"
import { type CustomerQuery, useCustomers } from "../lib/queries"

const PAGE_SIZE = 25
const SORTS = [
  ["attention", "Attention first"],
  ["name", "Name"],
  ["customer_id", "Customer id"],
] as const
const TIERS = [
  ["", "Any attention"],
  ["attention", "Attention"],
  ["watch", "Watch"],
  ["unknown", "Unknown"],
  ["none", "No flag"],
] as const
const KINDS = [
  ["", "People and organisations"],
  ["person", "People"],
  ["organization", "Organisations"],
] as const

const selectClass = "h-9 rounded-md border bg-background px-2 text-sm"

function pick<V extends string>(options: readonly (readonly [V, string])[], value: string | null, fallback: V): V {
  const found = options.find(([v]) => v === value)
  return found ? found[0] : fallback
}

export function CustomersListPage() {
  const [params, setParams] = useSearchParams()
  const { user } = useAuth()
  const canExport = user?.role === "rm" || user?.role === "manager"
  const q = params.get("q") ?? ""
  const [draft, setDraft] = useState(q)
  const [lastSearch, setLastSearch] = useState(q)
  if (lastSearch !== q) {
    setLastSearch(q)
    if (draft.trim() !== q) setDraft(q)
  }
  const sort = pick(SORTS, params.get("sort"), "attention")
  const attention = pick(TIERS, params.get("attention"), "")
  const kind = pick(KINDS, params.get("kind"), "")
  const page = Math.max(0, Number.parseInt(params.get("page") ?? "0", 10) || 0)

  function update(changes: Record<string, string>) {
    const next = new URLSearchParams(params)
    for (const [k, v] of Object.entries(changes)) {
      if (v) next.set(k, v)
      else next.delete(k)
    }
    if (!("page" in changes)) next.delete("page")
    setParams(next, { replace: true })
  }

  // Search as you type, a moment after the last key.
  useEffect(() => {
    const query = draft.trim()
    if (query === q) return
    const t = window.setTimeout(() => {
      setParams((current) => {
        const next = new URLSearchParams(current)
        if (query) next.set("q", query)
        else next.delete("q")
        next.delete("page")
        return next
      }, { replace: true })
    }, 300)
    return () => { window.clearTimeout(t); }
  }, [draft, q, setParams])

  const query: CustomerQuery = {
    sort,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
    ...(q ? { q } : {}),
    ...(attention ? { attention } : {}),
    ...(kind ? { kind } : {}),
  }
  const customers = useCustomers(query)
  const data = customers.data
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1

  return (
    <>
      <PageHeader
        id="customers-title"
        title="Customers"
        description={data ? `${data.total} customers in your scope` : "Search your customers"}
        actions={
          canExport && (
            <a
              href={`/api/v1/customers/export.csv?${new URLSearchParams({ sort, ...(q ? { q } : {}), ...(attention ? { attention } : {}), ...(kind ? { kind } : {}) }).toString()}`}
              download
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              <Download aria-hidden /> Export CSV
            </a>
          )
        }
      />
      <div className="fw-panel mb-4 flex flex-wrap items-center gap-2 rounded-2xl border bg-card p-3 shadow-card" role="search" aria-label="Filter customer list">
        <div className="relative min-w-0 basis-full sm:min-w-56 sm:flex-1 sm:basis-auto">
          <Search aria-hidden className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
          <Input
            aria-label="Search by name or customer id"
            placeholder="Search by name or customer id"
            value={draft}
            onChange={(e) => { setDraft(e.target.value); }}
            className="pl-8"
          />
        </div>
        <select aria-label="Attention" className={selectClass} value={attention} onChange={(e) => { update({ attention: e.target.value }); }}>
          {TIERS.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        <select aria-label="Customer type" className={selectClass} value={kind} onChange={(e) => { update({ kind: e.target.value }); }}>
          {KINDS.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        <select aria-label="Sort by" className={selectClass} value={sort} onChange={(e) => { update({ sort: e.target.value }); }}>
          {SORTS.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <div className="overflow-hidden rounded-2xl border bg-card shadow-card">
        {customers.isError && (
          <div className="p-4">
            <ErrorState message={customers.error.message} />
          </div>
        )}
        {customers.isPending && (
          <div className="p-4">
            <LoadingBlock label="Loading customers" rows={8} />
          </div>
        )}
        {data &&
          (data.items.length ? (
            <CustomerTable rows={data.items} caption="Synthetic customers in your scope" />
          ) : (
            <div className="p-4">
              <EmptyState title={q || attention || kind ? "No customers match" : "No synthetic customers yet"}>
                {q || attention || kind ? (
                  "Try another search or clear the filters."
                ) : (
                  <>
                    Run <code>python scripts/dev.py seed</code>, or ask an administrator to assign
                    customers to you.
                  </>
                )}
              </EmptyState>
            </div>
          ))}
        {data && data.total > PAGE_SIZE && (
          <nav aria-label="Pages" className="flex items-center justify-between border-t px-4 py-3 text-sm">
            <span className="text-muted-foreground tabular">
              {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, data.total)} of {data.total}
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page === 0}
                onClick={() => { update({ page: String(page - 1) }); }}
              >
                <ChevronLeft />
                Previous
              </Button>
              <span className="tabular text-muted-foreground">
                Page {page + 1} of {pages}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={page + 1 >= pages}
                onClick={() => { update({ page: String(page + 1) }); }}
              >
                Next
                <ChevronRight />
              </Button>
            </div>
          </nav>
        )}
      </div>
    </>
  )
}
