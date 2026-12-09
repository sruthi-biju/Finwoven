import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table"

import type { GraphRow } from "../lib/graph"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "./ui/table"

const features = tableFeatures({})
const helper = createColumnHelper<typeof features, GraphRow>()
const columns = helper.columns([
  helper.accessor("kind", { header: "Kind" }),
  helper.accessor("label", { header: "Label" }),
  helper.accessor("key", { header: "Key" }),
  helper.accessor("productType", { header: "Type" }),
  helper.accessor("currency", { header: "Currency" }),
  helper.accessor("openedOn", { header: "Opened on" }),
  helper.accessor("status", { header: "Status" }),
])

export function GraphTable({ rows, caption }: { rows: GraphRow[]; caption: string }) {
  const table = useTable({ features, columns, data: rows, getRowId: (row) => row.id })
  return (
    <Table data-testid="graph-table">
      <TableCaption>{caption}</TableCaption>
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
          <TableRow key={row.id} data-node-id={row.id}>
            {row.getAllCells().map((cell) => (
              <TableCell key={cell.id}>
                <table.FlexRender cell={cell} />
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
