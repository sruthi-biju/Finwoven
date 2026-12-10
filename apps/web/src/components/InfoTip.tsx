import { Info } from "lucide-react"
import { useEffect, useId, useRef, useState } from "react"

import { cn } from "../lib/utils"

/**
 * Info icon that explains a feature on hover or keyboard focus. The tip stays while hovered
 * (WCAG 1.4.13), closes on Escape, and is linked to the button with aria-describedby.
 */
export function InfoTip({ text, label, className }: { text: string; label: string; className?: string }) {
  const id = useId()
  const anchor = useRef<HTMLSpanElement>(null)
  const [placement, setPlacement] = useState<"start" | "end" | "center" | "viewport" | null>(null)
  const open = placement !== null

  function show() {
    const bounds = anchor.current?.getBoundingClientRect()
    if (!bounds) return
    const right = document.documentElement.clientWidth - bounds.right
    const width = 18 * Number.parseFloat(getComputedStyle(document.documentElement).fontSize)
    if (bounds.left >= width / 2 && right >= width / 2) setPlacement("center")
    else if (right >= width) setPlacement("start")
    else if (bounds.left >= width) setPlacement("end")
    else setPlacement("viewport")
  }

  useEffect(() => {
    if (!open) return
    const close = () => { setPlacement(null) }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close()
    }
    window.addEventListener("keydown", onKey)
    window.addEventListener("resize", close)
    return () => {
      window.removeEventListener("keydown", onKey)
      window.removeEventListener("resize", close)
    }
  }, [open])
  return (
    <span
      ref={anchor}
      className={cn("relative inline-flex shrink-0 align-middle", className)}
      onMouseEnter={show}
      onMouseLeave={() => { if (!anchor.current?.contains(document.activeElement)) setPlacement(null) }}
    >
      <button
        type="button"
        aria-label={`About ${label}`}
        aria-describedby={open ? id : undefined}
        aria-expanded={open}
        onFocus={show}
        onBlur={() => { if (!anchor.current?.matches(":hover")) setPlacement(null) }}
        onClick={show}
        className="grid size-5 place-items-center rounded-full text-muted-foreground/80 transition-colors outline-none hover:bg-surface-2 hover:text-primary focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        <Info aria-hidden className="size-3.5" />
      </button>
      {open && (
        <span
          id={id}
          role="tooltip"
          className={cn(
            "z-50 block w-[min(18rem,calc(100vw-2rem))] pt-1",
            placement === "viewport" ? "fixed bottom-4 left-1/2 -translate-x-1/2" : "absolute top-full",
            placement === "center" && "left-1/2 -translate-x-1/2",
            placement === "start" && "left-0",
            placement === "end" && "right-0",
          )}
        >
          <span className="block rounded-xl border bg-card px-3.5 py-2.5 text-left text-xs leading-relaxed font-normal tracking-normal text-card-foreground normal-case shadow-xl">
            {text}
          </span>
        </span>
      )}
    </span>
  )
}
