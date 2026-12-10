import cytoscape from "cytoscape"
import { Maximize2, ZoomIn, ZoomOut } from "lucide-react"
import { useEffect, useRef } from "react"

import { KIND_META, type CyElement } from "../lib/graph"
import type { Theme } from "../lib/theme"
import { Button } from "./ui/button"

const PALETTE = {
  light: { text: "#1d2140", halo: "#ffffff", edge: "#b8bdd3", ended: "#d5d9e6", select: "#4a52d6", added: "#1d7a4f", changed: "#a76208", focus: "#b8691f" },
  dark: { text: "#e8e9f7", halo: "#191d33", edge: "#454c70", ended: "#323853", select: "#a9b3ff", added: "#6fd3a0", changed: "#f2b866", focus: "#f2b866" },
}

/** Cytoscape draws to canvas; styles go through its own API (no inline style markup), so the
 * strict CSP holds. The table next to it is the accessible equivalent. */
function stylesheet(theme: Theme): cytoscape.StylesheetJson {
  const p = PALETTE[theme]
  return [
    {
      selector: "node",
      style: {
        label: "data(short)",
        color: p.text,
        "font-size": 11,
        "font-weight": 500,
        "min-zoomed-font-size": 7,
        "text-wrap": "ellipsis",
        "text-max-width": "170px",
        "text-background-color": p.halo,
        "text-background-opacity": 1,
        "text-background-padding": "2px",
        "text-background-shape": "roundrectangle",
        width: 24,
        height: 24,
        "border-width": 2,
        "border-color": p.halo,
        "transition-property": "opacity",
        "transition-duration": 150,
      },
    },
    ...Object.entries(KIND_META).map(([kind, m]) => ({
      selector: `node[kind = "${kind}"]`,
      style: { "background-color": m[theme], shape: m.shape },
    })),
    { selector: 'node[kind = "customer"]', style: { width: 44, height: 44, "font-size": 13, "font-weight": 700 } },
    // Labels sit on the outside of each ring, away from the edges into the centre.
    { selector: 'node[lp = "right"]', style: { "text-halign": "right", "text-valign": "center", "text-margin-x": 6 } },
    { selector: 'node[lp = "left"]', style: { "text-halign": "left", "text-valign": "center", "text-margin-x": -6 } },
    { selector: 'node[lp = "top"]', style: { "text-halign": "center", "text-valign": "top", "text-margin-y": -6 } },
    { selector: 'node[lp = "bottom"], node[kind = "customer"]', style: { "text-halign": "center", "text-valign": "bottom", "text-margin-y": 7 } },
    {
      selector: "edge",
      style: { width: 1.5, "line-color": p.edge, "curve-style": "straight", "target-arrow-shape": "none" },
    },
    { selector: 'edge[ended = "yes"]', style: { "line-style": "dashed", "line-color": p.ended } },
    { selector: 'edge[merged = "yes"]', style: { "line-style": "dotted" } },
    { selector: "node:selected", style: { "border-width": 4, "border-color": p.select } },
    { selector: "node.focus", style: { "border-width": 4, "border-color": p.focus } },
    { selector: "node.added", style: { "border-width": 4, "border-color": p.added } },
    { selector: "node.changed", style: { "border-width": 4, "border-color": p.changed } },
    { selector: ".dim", style: { opacity: 0.18 } },
  ]
}

function placeLabels(cy: cytoscape.Core) {
  const centre = cy.nodes('[kind = "customer"]').first()
  if (centre.empty()) return
  const c = centre.position()
  cy.nodes().forEach((n) => {
    if (n.same(centre)) return
    const { x, y } = n.position()
    const angle = Math.atan2(y - c.y, x - c.x)
    const deg = (angle * 180) / Math.PI
    let lp = "right"
    if (deg > 50 && deg < 130) lp = "bottom"
    else if (deg < -50 && deg > -130) lp = "top"
    else if (Math.abs(deg) >= 130) lp = "left"
    n.data("lp", lp)
  })
}

export interface CanvasProps {
  elements: CyElement[]
  label: string
  theme: Theme
  selected: string | null
  onSelect: (id: string | null) => void
  /** Ids to keep at full strength (others dimmed); null shows everything. */
  focus: Set<string> | null
  added?: Set<string>
  changed?: Set<string>
}

export function CustomerGraphCanvas({ elements, label, theme, selected, onSelect, focus, added, changed }: CanvasProps) {
  const container = useRef<HTMLDivElement>(null)
  const cyRef = useRef<cytoscape.Core | null>(null)
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect

  useEffect(() => {
    if (!container.current) return
    const cy = cytoscape({
      container: container.current,
      elements,
      style: stylesheet(theme),
      minZoom: 0.25,
      maxZoom: 3,
      wheelSensitivity: 0.3,
      selectionType: "single",
      boxSelectionEnabled: false,
    })
    const layout = cy.layout({
      name: "concentric",
      concentric: (n: cytoscape.NodeSingular) => 3 - Number(n.data("ring")),
      levelWidth: () => 1,
      minNodeSpacing: 48,
      spacingFactor: 1.2,
      avoidOverlap: true,
      padding: 48,
      animate: false,
    })
    layout.run()
    placeLabels(cy)
    cy.fit(undefined, 48)
    if (cy.zoom() > 1.4) cy.zoom({ level: 1.4, position: cy.nodes('[kind = "customer"]').first().position() })
    cy.center()
    cy.on("tap", "node", (evt) => {
      const target = evt.target as cytoscape.NodeSingular
      onSelectRef.current(target.id())
    })
    cy.on("tap", (evt) => {
      if (evt.target === cy) onSelectRef.current(null)
    })
    cyRef.current = cy
    return () => {
      cyRef.current = null
      cy.destroy()
    }
    // The theme is applied by the effect below without a re-layout.
  }, [elements])

  useEffect(() => {
    cyRef.current?.style(stylesheet(theme))
  }, [theme])

  useEffect(() => {
    const cy = cyRef.current
    if (!cy) return
    cy.batch(() => {
      cy.elements().removeClass("dim focus added changed")
      if (focus) {
        cy.nodes().forEach((n) => {
          if (focus.has(n.id())) {
            if (n.data("kind") !== "customer") n.addClass("focus")
          } else n.addClass("dim")
        })
        cy.edges().forEach((e) => {
          if (!focus.has(e.target().id())) e.addClass("dim")
        })
      }
      added?.forEach((id) => cy.getElementById(id).addClass("added"))
      changed?.forEach((id) => cy.getElementById(id).addClass("changed"))
      cy.nodes().unselect()
      if (selected) cy.getElementById(selected).removeClass("dim").select()
    })
  }, [elements, focus, added, changed, selected])

  const zoom = (factor: number) => {
    const cy = cyRef.current
    if (!cy) return
    cy.zoom({ level: cy.zoom() * factor, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } })
  }

  return (
    <div className="relative">
      <div
        ref={container}
        role="img"
        aria-label={label}
        data-testid="graph-canvas"
        className="h-[30rem] w-full rounded-xl bg-surface-2/50"
      />
      <div className="absolute right-2 top-2 flex flex-col gap-1">
        <Button size="icon-sm" variant="outline" aria-label="Zoom in" onClick={() => { zoom(1.25) }}>
          <ZoomIn className="size-4" />
        </Button>
        <Button size="icon-sm" variant="outline" aria-label="Zoom out" onClick={() => { zoom(0.8) }}>
          <ZoomOut className="size-4" />
        </Button>
        <Button size="icon-sm" variant="outline" aria-label="Fit graph to view" onClick={() => cyRef.current?.fit(undefined, 48)}>
          <Maximize2 className="size-4" />
        </Button>
      </div>
    </div>
  )
}
