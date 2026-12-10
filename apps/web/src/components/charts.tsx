import { useEffect, useId, useRef, useState, type ReactNode } from "react"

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
  display?: string
  /** Tailwind text colour class; the arc uses currentColor. */
  tone: string
}

/** Ring chart with a centre total and a legend that lists every value. */
export function Donut({
  slices,
  total,
  centreLabel,
  centreValue,
  title,
}: {
  slices: Slice[]
  total?: number
  centreLabel: string
  centreValue?: ReactNode
  title: string
}) {
  const chartId = useId()
  const sum = slices.reduce((a, s) => a + s.value, 0)
  const r = 42
  const circ = 2 * Math.PI * r
  const gap = sum > 0 && slices.filter((s) => s.value > 0).length > 1 ? 2 : 0
  let offset = 0
  return (
    <figure className="flex flex-wrap items-center justify-center gap-4">
      <div className="relative size-40 shrink-0 sm:size-44">
        <svg
          viewBox="0 0 100 100"
          className="size-full -rotate-90"
          role="img"
          aria-label={`${title}: ${slices.map((s) => `${s.label} ${s.display ?? String(s.value)}`).join(", ")}`}
        >
          <defs>
            {slices.map((s, index) => (
              <linearGradient key={s.key} id={`${chartId}-${index}`} x1="0" x2="1" y1="0" y2="1" className={s.tone}>
                <stop stopColor="currentColor" />
                <stop offset="100%" stopColor="currentColor" stopOpacity=".62" />
              </linearGradient>
            ))}
          </defs>
          <circle cx="50" cy="50" r={r} fill="none" strokeWidth="9" className="stroke-surface-2" />
          {sum > 0 &&
            slices.map((s, index) => {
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
                  strokeWidth="9"
                  strokeLinecap="butt"
                  stroke={`url(#${chartId}-${index})`}
                  strokeDasharray={`${String(dash)} ${String(circ - dash)}`}
                  strokeDashoffset={String(-offset)}
                  className={cn("fw-chart-glow chart-draw transition-opacity hover:opacity-80", s.tone)}
                >
                  <title>{`${s.label}: ${s.display ?? String(s.value)}`}</title>
                </circle>
              )
              offset += len
              return el
            })}
        </svg>
        <div className="absolute inset-0 grid place-content-center text-center">
          <p className={cn("tabular max-w-28 leading-tight font-semibold tracking-tight", centreValue ? "text-sm sm:text-base" : "text-2xl")}>
            {centreValue ?? <AnimatedNumber value={total ?? sum} />}
          </p>
          <p className="mt-1 max-w-24 text-[0.6875rem] leading-tight text-muted-foreground">{centreLabel}</p>
        </div>
      </div>
      <div className="w-full min-w-36 flex-1">
        <ul className="grid divide-y text-sm">
          {slices.map((s) => (
            <li key={s.key} className="flex items-center gap-2 py-2">
              <span aria-hidden className={cn("size-2.5 rounded-full bg-current", s.tone)} />
              <span className="text-muted-foreground">{s.label}</span>
              <span className="tabular ml-auto shrink-0 pl-2 font-medium">{s.display ?? s.value.toLocaleString("en-IN")}</span>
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
  value: number | null
  display: ReactNode
}

/** Horizontal bars on one scale, one hue (magnitude), value printed at the end of each row. */
export function BarList({ bars, title, tone = "text-primary", maximum = 0 }: {
  bars: Bar[]
  title: string
  tone?: string
  maximum?: number
}) {
  const gradientId = useId()
  const max = Math.max(maximum, ...bars.map((b) => Math.abs(b.value ?? 0)))
  return (
    <figure aria-label={title} className="grid gap-2.5">
      {bars.map((b, index) => {
        const pct = max > 0 && b.value !== null ? (Math.abs(b.value) / max) * 100 : 0
        return (
          <div key={b.key} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 text-sm sm:grid-cols-[minmax(5rem,8.5rem)_minmax(0,1fr)_auto]">
            <span className="text-muted-foreground">{b.label}</span>
            <svg aria-hidden viewBox="0 0 100 8" preserveAspectRatio="none" className={cn("order-last col-span-2 h-2 w-full overflow-visible sm:order-none sm:col-span-1", tone)}>
              <defs>
                <linearGradient id={`${gradientId}-${index}`}>
                  <stop stopColor="currentColor" stopOpacity=".55" />
                  <stop offset="100%" stopColor="currentColor" />
                </linearGradient>
              </defs>
              {b.value === null ? (
                <line x1="0" x2="100" y1="4" y2="4" strokeDasharray="2 2" className="stroke-input" />
              ) : (
                <rect x="0" y="0" width="100" height="8" rx="4" className="fill-surface-2" />
              )}
              {pct > 0 && (
                <rect
                  x="0"
                  y="0"
                  width={pct}
                  height="8"
                  rx="4"
                  fill={`url(#${gradientId}-${index})`}
                  className="fw-chart-glow chart-grow-x"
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

export interface TrendPoint {
  at: number
  label: string
  value: number
  display: string
}

const compactNumber = new Intl.NumberFormat("en-IN", { notation: "compact", maximumFractionDigits: 2 })

/** Time is proportional to the distance between observations. Exact values are supplied by the caller. */
export function TrendChart({ points, title, table = true }: { points: TrendPoint[]; title: string; table?: boolean }) {
  const id = useId()
  const observed = points.filter(({ at, value }) => Number.isFinite(at) && Number.isFinite(value)).toSorted((a, b) => a.at - b.at)
  const first = observed[0]
  const last = observed.at(-1)
  if (!first || !last || first.at === last.at) return null

  const width = 560
  const height = 140
  const pad = 7
  const values = observed.map((point) => point.value)
  const low = Math.min(0, ...values)
  const high = Math.max(0, ...values)
  const range = high - low || 1
  const xAt = (time: number) => pad + (width - 2 * pad) * ((time - first.at) / (last.at - first.at))
  const yAt = (amount: number) => high === low ? height - pad : pad + (height - 2 * pad) * ((high - amount) / range)
  const coordinates = observed.map((point) => `${xAt(point.at)},${yAt(point.value)}`)
  const line = coordinates.join(" ")
  const baseline = yAt(0)
  const ticks = high === low ? [low] : [high, (high + low) / 2, low]

  return (
    <figure className="min-w-0 text-primary">
      <div className="relative grid grid-cols-[auto_minmax(0,1fr)] gap-x-2">
        <div aria-hidden className={cn("flex min-w-7 flex-col py-1 text-right text-[0.625rem] text-muted-foreground sm:text-xs", ticks.length > 1 ? "justify-between" : "justify-end")}>
          {ticks.map((value) => <span key={value}>{compactNumber.format(value)}</span>)}
        </div>
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label={title} className="h-36 w-full overflow-visible sm:h-40">
          <defs>
            <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
              <stop stopColor="currentColor" stopOpacity=".26" />
              <stop offset="100%" stopColor="currentColor" stopOpacity=".035" />
            </linearGradient>
          </defs>
          {ticks.map((value) => (
            <line key={value} x1="0" x2={width} y1={yAt(value)} y2={yAt(value)} strokeWidth="1" strokeDasharray="3 4" className="stroke-input" />
          ))}
          <polygon points={`${xAt(first.at)},${baseline} ${line} ${xAt(last.at)},${baseline}`} fill={`url(#${id})`} />
          <polyline points={line} fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke" className="fw-chart-glow" />
          {observed.map((point, index) => (
            <circle key={index} cx={xAt(point.at)} cy={yAt(point.value)} r="3.2" fill="currentColor" className="hover:[r:4.5px]">
              <title>{point.label}: {point.display}</title>
            </circle>
          ))}
        </svg>
        <div className="col-start-2 mt-1 flex justify-between gap-3 text-xs text-muted-foreground">
          <span>{first.label}</span>
          <span className="text-right">{last.label}</span>
        </div>
      </div>
      {table && (
        <details className="mt-3 text-xs text-foreground">
          <summary className="w-fit cursor-pointer rounded text-muted-foreground hover:text-primary focus-visible:ring-2 focus-visible:ring-ring">View chart values</summary>
          <dl className="mt-2 grid gap-1">
            {observed.map((point, index) => (
              <div key={index} className="flex justify-between gap-3 border-b py-1">
                <dt>{point.label}</dt><dd className="tabular">{point.display}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </figure>
  )
}
