import { useEffect, useRef, useState, type ReactNode } from "react"

import { cn } from "../lib/utils"

/*
 * Small dependency-free charts drawn with SVG attributes (no inline style: strict CSP, ADR-019).
 * Every chart shows its values as text too, so colour never carries meaning alone.
 */

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches
}

/** Counts up from 0 to `value` once (skipped when the user prefers reduced motion). */
export function AnimatedNumber({ value, format }: { value: number; format?: (n: number) => string }) {
  const [shown, setShown] = useState(() => (prefersReducedMotion() ? value : 0))
  const from = useRef(0)
  useEffect(() => {
    if (prefersReducedMotion()) {
      setShown(value)
      return
    }
    const start = performance.now()
    const begin = from.current
    const duration = 700
    let frame = 0
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration)
      const eased = 1 - Math.pow(1 - t, 3)
      setShown(Math.round(begin + (value - begin) * eased))
      if (t < 1) frame = requestAnimationFrame(tick)
      else from.current = value
    }
    frame = requestAnimationFrame(tick)
    return () => {
      cancelAnimationFrame(frame)
    }
  }, [value])
  const text = format ? format(shown) : shown.toLocaleString("en-IN")
  return (
    <>
      <span aria-hidden>{text}</span>
      <span className="sr-only">{format ? format(value) : value.toLocaleString("en-IN")}</span>
    </>
  )
}

export interface Slice {
  key: string
  label: string
  value: number
  /** Tailwind text colour class; the arc uses currentColor. */
  tone: string
}

/** Ring chart with a centre total and a legend that lists every value. */
export function Donut({
  slices,
  total,
  centreLabel,
  title,
}: {
  slices: Slice[]
  total?: number
  centreLabel: string
  title: string
}) {
  const sum = slices.reduce((a, s) => a + s.value, 0)
  const r = 42
  const circ = 2 * Math.PI * r
  const gap = sum > 0 && slices.filter((s) => s.value > 0).length > 1 ? 2 : 0
  let offset = 0
  return (
    <figure className="flex flex-wrap items-center gap-6">
      <div className="relative size-40 shrink-0">
        <svg
          viewBox="0 0 100 100"
          className="size-full -rotate-90"
          role="img"
          aria-label={`${title}: ${slices.map((s) => `${s.label} ${String(s.value)}`).join(", ")}`}
        >
          <circle cx="50" cy="50" r={r} fill="none" strokeWidth="10" className="stroke-surface-2" />
          {sum > 0 &&
            slices.map((s) => {
              if (s.value <= 0) return null
              const len = (s.value / sum) * circ
              const dash = Math.max(len - gap, 0.5)
              const el = (
                <circle
                  key={s.key}
                  cx="50"
                  cy="50"
                  r={r}
                  fill="none"
                  strokeWidth="10"
                  strokeLinecap="butt"
                  stroke="currentColor"
                  strokeDasharray={`${String(dash)} ${String(circ - dash)}`}
                  strokeDashoffset={String(-offset)}
                  className={cn("chart-draw transition-opacity hover:opacity-80", s.tone)}
                >
                  <title>{`${s.label}: ${String(s.value)}`}</title>
                </circle>
              )
              offset += len
              return el
            })}
        </svg>
        <div className="absolute inset-0 grid place-content-center text-center">
          <p className="tabular text-2xl leading-none font-semibold tracking-tight">
            <AnimatedNumber value={total ?? sum} />
          </p>
          <p className="mt-1 max-w-24 text-[0.6875rem] leading-tight text-muted-foreground">{centreLabel}</p>
        </div>
      </div>
      <div className="min-w-48 flex-1">
        <ul className="grid gap-1.5 text-sm">
          {slices.map((s) => (
            <li key={s.key} className="flex items-center gap-2">
              <span aria-hidden className={cn("size-2.5 rounded-full bg-current", s.tone)} />
              <span className="text-muted-foreground">{s.label}</span>
              <span className="tabular ml-auto pl-4 font-medium">{s.value.toLocaleString("en-IN")}</span>
            </li>
          ))}
        </ul>
      </div>
    </figure>
  )
}

export interface Bar {
  key: string
  label: string
  value: number
  display: ReactNode
}

/** Horizontal bars on one scale, one hue (magnitude), value printed at the end of each row. */
export function BarList({ bars, title, tone = "text-primary" }: { bars: Bar[]; title: string; tone?: string }) {
  const max = Math.max(...bars.map((b) => Math.abs(b.value)), 0)
  return (
    <figure aria-label={title} className="grid gap-2.5">
      {bars.map((b) => {
        const pct = max > 0 ? Math.max((Math.abs(b.value) / max) * 100, b.value !== 0 ? 1.5 : 0) : 0
        return (
          <div key={b.key} className="grid grid-cols-[8.5rem_1fr_auto] items-center gap-3 text-sm">
            <span className="truncate text-muted-foreground">{b.label}</span>
            <svg aria-hidden viewBox="0 0 100 8" preserveAspectRatio="none" className="h-2.5 w-full">
              <rect x="0" y="0" width="100" height="8" rx="4" className="fill-surface-2" />
              {pct > 0 && (
                <rect
                  x="0"
                  y="0"
                  width={pct}
                  height="8"
                  rx="4"
                  fill="currentColor"
                  className={cn("chart-grow-x", tone)}
                >
                  <title>{b.label}</title>
                </rect>
              )}
            </svg>
            <span className="tabular text-right font-medium whitespace-nowrap">{b.display}</span>
          </div>
        )
      })}
    </figure>
  )
}
