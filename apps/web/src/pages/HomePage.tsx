import { ArrowUpRight, ChartNoAxesCombined, Layers3, ShieldCheck } from "lucide-react"
import { useEffect, useRef } from "react"
import { Link } from "react-router"

import { Brand } from "../components/Brand"
import { Donut, TrendChart } from "../components/charts"
import { HeroRibbon } from "../components/HeroRibbon"
import { PublicHeader } from "../components/PublicHeader"
import { Button } from "../components/ui/button"
import { useAuth } from "../lib/auth"

const FEATURES = [
  {
    icon: Layers3,
    title: "Unified customer view",
    body: "Explore accounts, products and activity in Customer 360 and see where they connect in the relationship graph.",
  },
  {
    icon: ChartNoAxesCombined,
    title: "Relationship growth",
    body: "Review opportunities, attention flags and follow-ups with the source records behind each insight.",
  },
  {
    icon: ShieldCheck,
    title: "Built for review",
    body: "Role-based access and approval workflows support relationship, compliance and adviser teams.",
  },
]

const EXAMPLE_FOLLOW_UPS = [5, 8, 7, 11, 14, 13, 17, 19].map((value, index) => ({
  at: index,
  label: `Week ${String(index + 1)}`,
  value,
  display: String(value),
}))

const EXAMPLE_ATTENTION = [
  { key: "none", label: "No flag", value: 37, tone: "text-success" },
  { key: "watch", label: "Watch", value: 12, tone: "text-warning" },
  { key: "attention", label: "Needs attention", value: 5, tone: "text-destructive" },
  { key: "unknown", label: "Unknown", value: 6, tone: "text-info" },
]

export function HomePage() {
  const { user } = useAuth()
  const page = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const root = page.current
    if (!root || !("IntersectionObserver" in window)) return
    const observer = new IntersectionObserver((entries) => {
      for (const { target, isIntersecting } of entries) {
        if (!isIntersecting) continue
        target.setAttribute("data-revealed", "")
        observer.unobserve(target)
      }
    }, { threshold: 0.12 })
    root.querySelectorAll("[data-scroll-reveal]").forEach((element) => {
      if (element.getBoundingClientRect().top < window.innerHeight) element.setAttribute("data-revealed", "")
      else observer.observe(element)
    })
    root.classList.add("fw-scroll-reveals")
    return () => {
      observer.disconnect()
      root.classList.remove("fw-scroll-reveals")
    }
  }, [])

  return (
    <div ref={page} className="fw-workspace min-h-screen">
      <PublicHeader />
      <main id="main" className="mx-auto max-w-[88rem] px-4 sm:px-6 lg:px-8">
        <section
          aria-labelledby="hero-title"
          className="fw-hero relative flex min-h-[28rem] items-center overflow-hidden rounded-[1.75rem] border border-emerald-900/75 px-6 py-14 shadow-2xl shadow-emerald-950/20 sm:px-12 lg:min-h-[32rem] lg:px-18"
        >
          <HeroRibbon />
          <div className="stagger relative max-w-[36rem]">
            <h1 id="hero-title" className="text-[clamp(3rem,6vw,5.5rem)] leading-[0.99] font-bold tracking-[-0.065em]">
              See the whole<br className="hidden sm:block" /> relationship.
            </h1>
            <p className="mt-5 max-w-[23rem] text-[0.9375rem] leading-relaxed text-emerald-50 sm:text-base">
              Customer relationships, opportunities, and risk signals in one evidence-backed banking workspace.
            </p>
            <Button asChild size="lg" className="fw-light-button mt-7">
              <Link to={user ? "/app" : "/login"}>
                {user ? "Open workspace" : "Explore workspace"}
                <ArrowUpRight />
              </Link>
            </Button>
          </div>
        </section>

        <section id="features" aria-label="Platform capabilities" className="mt-5 grid scroll-mt-6 gap-4 md:grid-cols-3">
          {FEATURES.map(({ icon: Icon, title, body }) => (
            <article key={title} data-scroll-reveal="" className="fw-panel card-hover rounded-2xl border bg-card p-5 shadow-card sm:p-6">
              <span aria-hidden className="grid size-10 place-items-center rounded-xl border border-primary/20 bg-accent/60 text-primary">
                <Icon className="size-5" />
              </span>
              <h2 className="mt-4 text-lg font-semibold">{title}</h2>
              <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{body}</p>
            </article>
          ))}
        </section>

        <section aria-labelledby="home-preview-title" className="mt-14 sm:mt-18">
          <div data-scroll-reveal="" className="mb-5 flex flex-wrap items-end justify-between gap-2">
            <h2 id="home-preview-title" className="text-[clamp(1.75rem,3vw,2.5rem)] leading-tight font-bold">Portfolio at a glance</h2>
            <span className="rounded-full border border-primary/25 bg-accent px-3 py-1 text-xs font-semibold text-accent-foreground">Illustrative data</span>
          </div>
          <div className="grid items-stretch gap-4 lg:grid-cols-[1.3fr_1fr]">
            <article data-scroll-reveal="" className="fw-panel min-w-0 rounded-2xl border bg-card p-5 shadow-card sm:p-6">
              <h3 className="text-lg font-semibold">Completed follow-ups</h3>
              <p className="mt-1 mb-4 text-sm text-muted-foreground">Example service follow-ups completed each week.</p>
              <TrendChart points={EXAMPLE_FOLLOW_UPS} title="Illustrative service follow-ups completed per week" />
            </article>
            <article data-scroll-reveal="" className="fw-panel min-w-0 rounded-2xl border bg-card p-5 shadow-card sm:p-6">
              <h3 className="text-lg font-semibold">Customer attention mix</h3>
              <p className="mt-1 mb-4 text-sm text-muted-foreground">Example classifications at a single point in time.</p>
              <Donut title="Illustrative customer attention mix" centreLabel="example customers" slices={EXAMPLE_ATTENTION} />
            </article>
          </div>
        </section>

        <section
          id="governance"
          aria-labelledby="gov-title"
          data-scroll-reveal=""
          className="fw-panel mt-16 grid scroll-mt-6 items-center gap-6 rounded-2xl border bg-card p-6 shadow-card sm:p-8 md:grid-cols-[1fr_auto]"
        >
          <div>
            <h2 id="gov-title" className="text-2xl font-semibold">Security and oversight</h2>
            <p className="mt-2 max-w-prose text-sm leading-relaxed text-muted-foreground">
              Customer scope is checked on every request. Insights link to their evidence, and follow-ups are
              recorded for human review. This research prototype runs on synthetic data only.
            </p>
          </div>
          <Button asChild variant="outline" className="justify-self-start">
            <Link to={user ? "/app" : "/login"}>{user ? "Open workspace" : "Sign in"} <ArrowUpRight /></Link>
          </Button>
        </section>
      </main>
      <footer className="mx-auto mt-12 flex max-w-[88rem] flex-wrap items-center justify-between gap-4 border-t px-4 py-7 text-xs text-muted-foreground sm:px-6 lg:px-8">
        <Brand className="w-24 sm:w-28" />
        <span>Synthetic data only · For research and demonstration</span>
      </footer>
    </div>
  )
}
