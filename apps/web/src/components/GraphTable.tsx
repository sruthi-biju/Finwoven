import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table"

import { formatDate, humanize } from "../lib/format"
import { kindMeta, type GraphRow } from "../lib/graph"
import { cn } from "../lib/utils"
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "./ui/table"

const features = tableFeatures({})
const helper = createColumnHelper<typeof features, GraphRow>()

export function GraphTable({
  rows,
  caption,
  selected,
  onSelect,
}: {
  rows: GraphRow[]
  caption: string
  selected: string | null
  onSelect: (id: string) => void
}) {
  const columns = helper.columns([
    helper.accessor("label", {
      header: "Node",
      cell: (info) => (
        <button
          type="button"
          className="inline-flex items-center gap-2 text-left font-medium hover:underline focus-visible:underline"
          aria-pressed={selected === info.row.original.id}
          onClick={() => { onSelect(info.row.original.id) }}
        >
          <span aria-hidden className={cn("size-2.5 shrink-0 rounded-full", kindMeta(info.row.original.kind).swatch)} />
          {info.getValue()}
        </button>
      ),
    }),
    helper.accessor("kind", { header: "Kind", cell: (info) => kindMeta(info.getValue()).label }),
    helper.accessor("relation", { header: "Relationship" }),
    helper.accessor("key", { header: "Key", cell: (info) => <span className="font-mono text-xs">{info.getValue()}</span> }),
    helper.accessor("productType", { header: "Type", cell: (info) => (info.getValue() ? humanize(info.getValue()) : "") }),
    helper.accessor("currency", { header: "Currency" }),
    helper.accessor("validFrom", { header: "Valid from", cell: (info) => (info.getValue() ? formatDate(info.getValue()) : "") }),
    helper.accessor("validTo", { header: "Valid to", cell: (info) => (info.getValue() ? formatDate(info.getValue()) : "") }),
    helper.accessor("status", { header: "Status", cell: (info) => (info.getValue() ? humanize(info.getValue()) : "") }),
  ])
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
          <TableRow key={row.id} data-node-id={row.id} data-state={selected === row.id ? "selected" : undefined}>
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
