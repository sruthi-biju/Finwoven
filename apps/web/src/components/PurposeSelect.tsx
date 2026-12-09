import { useQueryClient } from "@tanstack/react-query"
import { useState } from "react"

import { getPurpose, setPurpose } from "../lib/api"

const PURPOSES = [
  ["", "Choose a purpose…"],
  ["complaint_review", "Complaint review"],
  ["identity_review", "Identity review"],
  ["audit_review", "Audit review"],
] as const

/** Compliance users see every customer only for a stated purpose, recorded with each read. */
export function PurposeSelect() {
  const queryClient = useQueryClient()
  const [value, setValue] = useState(getPurpose() ?? "")
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">Purpose</span>
      <select
        value={value}
        onChange={(e) => {
          setValue(e.target.value)
          setPurpose(e.target.value || null)
          void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "me" })
        }}
        className="h-8 rounded-md border bg-background px-2 text-sm"
      >
        {PURPOSES.map(([v, label]) => (
          <option key={v} value={v}>
            {label}
          </option>
        ))}
      </select>
    </label>
  )
}
