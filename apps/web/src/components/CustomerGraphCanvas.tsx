import cytoscape from "cytoscape"
import { useEffect, useRef } from "react"

import type { CyElement } from "../lib/graph"

// Cytoscape draws to canvas; styles are applied through its own API (no inline style markup),
// so the strict CSP holds. The table next to it is the accessible equivalent.
const STYLE: cytoscape.StylesheetJson = [
  {
    selector: "node",
    style: {
      label: "data(label)",
      color: "#e5e4f0",
      "font-size": 11,
      "text-valign": "bottom",
      "text-margin-y": 6,
      "background-color": "#8b7bd8",
      width: 26,
      height: 26,
    },
  },
  { selector: 'node[kind = "customer"]', style: { "background-color": "#e0a458", width: 38, height: 38 } },
  { selector: 'node[kind = "loan"], node[kind = "card"]', style: { "background-color": "#d07a8f" } },
  { selector: 'node[kind = "policy"], node[kind = "wealth_holding"]', style: { "background-color": "#5fb3a8" } },
  { selector: 'node[kind = "complaint"]', style: { "background-color": "#c95a4f", shape: "diamond" } },
  { selector: 'node[kind = "relationship_manager"]', style: { "background-color": "#7f9cc9", shape: "round-rectangle" } },
  { selector: 'node[kind = "organization"], node[kind = "person"]', style: { "background-color": "#b9a06a", shape: "hexagon" } },
  { selector: "edge", style: { width: 1.5, "line-color": "#5a5873", "curve-style": "straight" } },
]

export function CustomerGraphCanvas({ elements, label }: { elements: CyElement[]; label: string }) {
  const container = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!container.current) return
    const cy = cytoscape({
      container: container.current,
      elements,
      style: STYLE,
      layout: { name: "concentric", minNodeSpacing: 40 },
      wheelSensitivity: 0.4,
    })
    return () => {
      cy.destroy()
    }
  }, [elements])

  return (
    <div
      ref={container}
      role="img"
      aria-label={label}
      data-testid="graph-canvas"
      className="h-96 w-full rounded-lg border bg-card"
    />
  )
}
