import { Info } from "lucide-react"
import { useEffect, useId, useState } from "react"

import { cn } from "../lib/utils"

/**
 * Info icon that explains a feature on hover or keyboard focus. The tip stays while hovered
 * (WCAG 1.4.13), closes on Escape, and is linked to the button with aria-describedby.
 */
export function InfoTip({ text, label, className }: { text: string; label: string; className?: string }) {
  const id = useId()
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false)
    }
    window.addEventListener("keydown", onKey)
    return () => {
      window.removeEventListener("keydown", onKey)
    }
  }, [open])
  return (
    <span
      className={cn("relative inline-flex align-middle", className)}
      onMouseEnter={() => {
        setOpen(true)
      }}
      onMouseLeave={() => {
        setOpen(false)
      }}
    >
      <button
        type="button"
        aria-label={`About ${label}`}
        aria-describedby={open ? id : undefined}
        aria-expanded={open}
        onFocus={() => {
          setOpen(true)
        }}
        onBlur={() => {
          setOpen(false)
        }}
        onClick={() => {
          setOpen((o) => !o)
        }}
        className="grid size-5 place-items-center rounded-full text-muted-foreground/80 transition-colors outline-none hover:bg-surface-2 hover:text-primary focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        <Info aria-hidden className="size-3.5" />
      </button>
      <span
        id={id}
        role="tooltip"
        className={cn(
          "pointer-events-none absolute top-full left-1/2 z-50 mt-2 w-72 -translate-x-1/2 rounded-xl border bg-card px-3.5 py-2.5 text-left text-xs leading-relaxed font-normal tracking-normal text-card-foreground normal-case shadow-xl transition-all duration-150",
          open ? "visible translate-y-0 opacity-100" : "invisible -translate-y-1 opacity-0",
        )}
      >
        {text}
      </span>
    </span>
  )
}
