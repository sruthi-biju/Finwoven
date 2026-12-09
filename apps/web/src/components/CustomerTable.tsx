import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table"
import { Link } from "react-router"

import type { CustomerSummary } from "../client"
import { humanize } from "../lib/format"
import { AttentionBadge } from "./common"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "./ui/table"

const features = tableFeatures({})
const helper = createColumnHelper<typeof features, CustomerSummary>()
const columns = helper.columns([
  helper.accessor("display_name", {
    header: "Customer",
    cell: (info) => {
      const c = info.row.original
      return (
        <Link
          to={`/customers/${encodeURIComponent(c.customer_id)}`}
          className="font-medium text-foreground hover:text-primary hover:underline"
        >
          {c.display_name}
          <span className="block text-xs font-normal text-muted-foreground">
            {c.customer_id} · {humanize(c.kind)}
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

export function CustomerTable({ rows, caption }: { rows: CustomerSummary[]; caption: string }) {
  const table = useTable({ features, columns, data: rows, getRowId: (row) => row.customer_id })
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
