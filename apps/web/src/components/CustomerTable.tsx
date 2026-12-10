import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table"
import { Link } from "react-router"

import type { CustomerSummary } from "../client"
import { humanize } from "../lib/format"
import { Avatar } from "./Brand"
import { AttentionBadge } from "./common"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "./ui/table"

const features = tableFeatures({})
const helper = createColumnHelper<typeof features, CustomerSummary>()
const summaryColumns = helper.columns([
  helper.accessor("display_name", {
    header: "Customer",
    cell: (info) => {
      const c = info.row.original
      return (
        <Link
          to={`/customers/${encodeURIComponent(c.customer_id)}`}
          className="group flex w-fit items-center gap-2.5 rounded-lg font-medium text-foreground hover:text-primary focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Avatar name={c.display_name} demo={c.display_name === "Meera Nair" ? "client" : undefined} className="size-8 text-[0.6875rem]" />
          <span>
            <span className="group-hover:underline">{c.display_name}</span>
            <span className="block text-xs font-normal text-muted-foreground">
              {c.customer_id} · {humanize(c.kind)}
            </span>
          </span>
        </Link>
      )
    },
  }),
  helper.accessor("attention", {
    header: "Attention",
    cell: (info) => <AttentionBadge tier={info.getValue()} />,
  }),
  helper.accessor("service_actions", {
    header: "Service actions",
    cell: (info) => <span className="tabular">{info.getValue() ?? 0}</span>,
  }),
  helper.accessor("open_needs", {
    header: "Open needs",
    cell: (info) => <span className="tabular">{info.getValue() ?? 0}</span>,
  }),
])
const detailColumns = helper.columns([
  helper.accessor("eligible_candidates", {
    header: "Eligible ideas",
    cell: (info) => <span className="tabular">{info.getValue() ?? 0}</span>,
  }),
  helper.accessor("product_count", {
    header: "Holdings",
    cell: (info) => <span className="tabular">{info.getValue()}</span>,
  }),
  helper.accessor("rm_name", {
    header: "Relationship manager",
    cell: (info) => <span className="text-muted-foreground">{info.getValue() ?? "—"}</span>,
  }),
])
const columns = [...summaryColumns, ...detailColumns]

export function CustomerTable({ rows, caption, compact = false }: { rows: CustomerSummary[]; caption: string; compact?: boolean }) {
  const table = useTable({ features, columns: compact ? summaryColumns : columns, data: rows, getRowId: (row) => row.customer_id })
  return (
    <Table aria-label="Synthetic customers">
      <TableCaption className="sr-only">{caption}</TableCaption>
      <TableHeader>
        {table.getHeaderGroups().map((group) => (
          <TableRow key={group.id}>
            {group.headers.map((header) => (
              <TableHead key={header.id} scope="col">
                {header.isPlaceholder ? null : <table.FlexRender header={header} />}
              </TableHead>
            ))}
          </TableRow>
        ))}
      </TableHeader>
      <TableBody>
        {table.getRowModel().rows.map((row) => (
          <TableRow key={row.id}>
            {row.getAllCells().map((cell) => (
              <TableCell key={cell.id} className="py-2.5">
                <table.FlexRender cell={cell} />
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
