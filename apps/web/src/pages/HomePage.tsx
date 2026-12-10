import {
  ArrowRight,
  BookOpenCheck,
  DatabaseZap,
  FileSearch,
  GraduationCap,
  ListChecks,
  LockKeyhole,
  MessageSquareText,
  Network,
  ShieldCheck,
  UserRoundSearch,
  Workflow,
} from "lucide-react"
import type { ComponentType, ReactNode } from "react"
import { Link } from "react-router"

import { PublicHeader } from "../components/PublicHeader"
import { Button } from "../components/ui/button"
import { useAuth } from "../lib/auth"
import { cn } from "../lib/utils"

/*
 * Public home page. Static description of what the software does. It must not claim customers,
 * results or performance: the platform runs on synthetic data and wealth guidance is illustrative.
 */

const FEATURES: {
  icon: ComponentType<{ className?: string }>
  title: string
  body: string
  tag?: string
}[] = [
  {
    icon: UserRoundSearch,
    title: "Customer 360",
    body: "Accounts, loans, deposits, cards, insurance, wealth, complaints and CRM notes for one resolved customer, with source and freshness on every fact.",
  },
  {
    icon: Network,
    title: "Living relationship graph",
    body: "A 2D graph of products, people and organisations around the customer, with valid-time and system-time views and a table equivalent.",
  },
  {
    icon: ListChecks,
    title: "Evidence-backed actions",
    body: "Rule-based cross-sell candidates, attention flags and needs, each with its evidence. Follow-ups go through review; taking no action is a valid outcome.",
  },
  {
    icon: MessageSquareText,
    title: "Governed assistant",
    body: "Answers only from typed tools and cited evidence inside your permissions. It never writes facts, runs model-generated queries or contacts customers.",
  },
  {
    icon: GraduationCap,
    title: "Wealth awareness",
    tag: "Illustrative",
    body: "Goals, horizons and neutral education to prepare an adviser conversation. Optional module; never personal advice without adviser review.",
  },
  {
    icon: LockKeyhole,
    title: "Privacy and audit",
    body: "Server-side scope on every read, stated purpose for compliance access, audit records, retention rules and erasure with four-eyes approval.",
  },
]

const STEPS: {
  icon: ComponentType<{ className?: string }>
  title: string
  body: string
}[] = [
  {
    icon: DatabaseZap,
    title: "Ingest and resolve",
    body: "Source records land in PostgreSQL with their history; identity resolution links them to one customer and keeps corrections.",
  },
  {
    icon: Workflow,
    title: "Project the graph",
    body: "A worker keeps a Neo4j projection in step through an outbox, and shows how fresh it is.",
  },
  {
    icon: FileSearch,
    title: "Review with evidence",
    body: "Relationship managers see insights with their evidence and decide what happens next. People decide; software explains.",
  },
]

const GOVERNANCE: {
  icon: ComponentType<{ className?: string }>
  title: string
  body: string
}[] = [
  {
    icon: ShieldCheck,
    title: "Scope checked on the server",
    body: "Every query, graph read, export and stream is limited to what your role may see.",
  },
  {
    icon: BookOpenCheck,
    title: "Evidence on every insight",
    body: "Facts, calculations and hypotheses are labelled, with their sources and dates.",
  },
  {
    icon: Workflow,
    title: "No autonomous actions",
    body: "No trades, loans or customer contact. Follow-ups wait for a person.",
  },
  {
    icon: LockKeyhole,
    title: "Synthetic data only",
    body: "No real customer data, employer data or secrets in this build.",
  },
]

function Pill({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border bg-card/70 px-3 py-1 text-xs text-muted-foreground backdrop-blur">
      {children}
    </span>
  )
}

function FloatingChip({
  className,
  icon: Icon,
  text,
}: {
  className?: string
  icon: ComponentType<{ className?: string }>
  text: string
}) {
  return (
    <span
      aria-hidden
      className={cn(
        "animate-float absolute z-10 hidden items-center gap-2 rounded-full border bg-card/90 px-3 py-1.5 text-xs font-medium shadow-lg backdrop-blur sm:inline-flex",
        className,
      )}
    >
      <span className="bg-brand grid size-5 place-items-center rounded-full text-white">
        <Icon className="size-3" />
      </span>
      {text}
    </span>
  )
}

/** Abstract product picture drawn with CSS. It shows layout only: no names, figures or results. */
function ProductIllustration() {
  const node = "absolute rounded-full ring-4 ring-card"
  return (
    <figure className="relative">
      <div
        role="img"
        aria-label="Illustration of the Finwoven workspace: a sidebar, summary cards and a relationship graph. Not real data."
        className="relative overflow-hidden rounded-[1.5rem] border bg-card/80 p-3 shadow-2xl shadow-primary/10 backdrop-blur"
      >
        <div className="flex gap-3">
          <div className="hidden w-28 shrink-0 flex-col gap-2 sm:flex">
            <div className="h-16 rounded-xl bg-surface-2" />
            <div className="flex flex-1 flex-col gap-1.5 rounded-xl bg-surface-2 p-2">
              <div className="h-2.5 w-16 rounded-full bg-primary/50" />
              <div className="h-2.5 w-14 rounded-full bg-muted-foreground/25" />
              <div className="h-2.5 w-20 rounded-full bg-muted-foreground/25" />
              <div className="h-2.5 w-12 rounded-full bg-muted-foreground/25" />
              <div className="h-2.5 w-16 rounded-full bg-muted-foreground/25" />
            </div>
            <div className="bg-brand h-12 rounded-xl" />
          </div>
          <div className="grid min-w-0 flex-1 gap-3">
            <div className="grid grid-cols-3 gap-3">
              {["bg-primary", "bg-warning", "bg-success"].map((c) => (
                <div key={c} className="rounded-xl border bg-background/60 p-3">
                  <div className={cn("size-2 rounded-full", c)} />
                  <div className="mt-3 h-4 w-12 rounded bg-foreground/15" />
                  <div className="mt-2 h-2 w-16 rounded-full bg-muted-foreground/20" />
                </div>
              ))}
            </div>
            <div className="relative h-48 overflow-hidden rounded-xl border bg-background/60">
              <div className="grid-texture absolute inset-0 opacity-60" />
              <svg aria-hidden viewBox="0 0 300 160" className="absolute inset-0 size-full text-muted-foreground/40">
                <g stroke="currentColor" strokeWidth="1.2">
                  <line x1="150" y1="80" x2="70" y2="40" />
                  <line x1="150" y1="80" x2="235" y2="38" />
                  <line x1="150" y1="80" x2="60" y2="118" />
                  <line x1="150" y1="80" x2="240" y2="122" />
                  <line x1="150" y1="80" x2="150" y2="20" />
                  <line x1="235" y1="38" x2="275" y2="80" />
                  <line x1="60" y1="118" x2="30" y2="75" />
                </g>
              </svg>
              <span className={cn(node, "bg-brand animate-pulse-ring top-[42%] left-[46%] size-6")} />
              <span className={cn(node, "top-[20%] left-[21%] size-3.5 bg-info")} />
              <span className={cn(node, "top-[18%] left-[76%] size-3.5 bg-success")} />
              <span className={cn(node, "top-[70%] left-[18%] size-3.5 bg-warning")} />
              <span className={cn(node, "top-[72%] left-[78%] size-3.5 bg-destructive")} />
              <span className={cn(node, "top-[6%] left-[48%] size-3 bg-primary")} />
              <span className={cn(node, "top-[46%] left-[90%] size-2.5 bg-muted-foreground")} />
              <span className={cn(node, "top-[43%] left-[8%] size-2.5 bg-muted-foreground")} />
            </div>
          </div>
        </div>
      </div>
      <figcaption className="mt-3 text-center text-xs text-muted-foreground">Illustration, not real data.</figcaption>
    </figure>
  )
}

export function HomePage() {
  const { user } = useAuth()
  return (
    <div className="relative min-h-screen overflow-x-clip">
      <div aria-hidden className="glow-brand pointer-events-none absolute inset-x-0 top-0 h-[46rem]" />
      <div
        aria-hidden
        className="grid-texture pointer-events-none absolute inset-x-0 top-0 h-[40rem] [mask-image:linear-gradient(to_bottom,black,transparent)]"
      />
      <PublicHeader />
      <main id="main" className="relative">
        <section
          aria-labelledby="hero-title"
          className="mx-auto grid max-w-[75rem] items-center gap-12 px-4 pt-10 pb-20 md:px-6 lg:grid-cols-12 lg:pt-16"
        >
          <div className="stagger lg:col-span-6">
            <div className="flex flex-wrap gap-2">
              <Pill>
                <span aria-hidden className="size-1.5 rounded-full bg-success" />
                Synthetic data only
              </Pill>
              <Pill>Human review on every action</Pill>
            </div>
            <h1
              id="hero-title"
              className="mt-6 text-[2.75rem] leading-[1.04] font-bold tracking-[-0.03em] sm:text-[3.5rem] lg:text-[4rem]"
            >
              Every relationship, <span className="text-brand">woven</span> into one living picture.
            </h1>
            <p className="mt-6 max-w-xl text-lg leading-relaxed text-muted-foreground">
              Finwoven brings a bank&apos;s scattered customer records into one resolved view and a living relationship
              graph, so relationship managers can see needs, risks and next steps with the evidence behind them.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              {user ? (
                <Button asChild size="lg">
                  <Link to="/app">
                    Open workspace
                    <ArrowRight />
                  </Link>
                </Button>
              ) : (
                <Button asChild size="lg">
                  <Link to="/login">
                    Log in
                    <ArrowRight />
                  </Link>
                </Button>
              )}
              <Button asChild size="lg" variant="outline">
                <a href="#how">How it works</a>
              </Button>
            </div>
            <p className="mt-6 text-xs text-muted-foreground">
              A research prototype running on generated data. Nothing here is financial advice.
            </p>
          </div>
          <div className="animate-fade-up relative lg:col-span-6 [animation-delay:150ms]">
            <FloatingChip className="-top-4 left-6 [animation-delay:0s]" icon={ShieldCheck} text="Scope checked" />
            <FloatingChip className="top-1/3 -right-3 [animation-delay:1.5s]" icon={Network} text="Living graph" />
            <FloatingChip className="-bottom-2 left-1/4 [animation-delay:3s]" icon={BookOpenCheck} text="Evidence cited" />
            <ProductIllustration />
          </div>
        </section>

        <section
          id="features"
          aria-labelledby="features-title"
          className="mx-auto max-w-[75rem] scroll-mt-6 px-4 py-16 md:px-6"
        >
          <p className="text-sm font-medium text-primary">What it does</p>
          <h2 id="features-title" className="mt-2 max-w-2xl text-3xl font-semibold tracking-tight sm:text-4xl">
            One workspace for the whole customer relationship
          </h2>
          <div className="stagger mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map(({ icon: Icon, title, body, tag }) => (
              <div key={title} className="card-hover rounded-2xl border bg-card p-6 shadow-card">
                <div className="flex items-center justify-between">
                  <span aria-hidden className="grid size-10 place-items-center rounded-xl bg-primary/12 text-primary">
                    <Icon className="size-5" />
                  </span>
                  {tag && (
                    <span className="rounded-full bg-surface-2 px-2.5 py-0.5 text-xs text-muted-foreground">{tag}</span>
                  )}
                </div>
                <h3 className="mt-5 font-semibold">{title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{body}</p>
              </div>
            ))}
          </div>
        </section>

        <section id="how" aria-labelledby="how-title" className="mx-auto max-w-[75rem] scroll-mt-6 px-4 py-16 md:px-6">
          <div className="relative overflow-hidden rounded-[1.75rem] border bg-card p-8 shadow-card md:p-12">
            <div aria-hidden className="glow-brand pointer-events-none absolute inset-0 opacity-60" />
            <div className="relative">
              <p className="text-sm font-medium text-primary">How it works</p>
              <h2 id="how-title" className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">
                From scattered records to a reviewed next step
              </h2>
              <ol className="stagger mt-10 grid gap-6 md:grid-cols-3">
                {STEPS.map(({ icon: Icon, title, body }, i) => (
                  <li key={title} className="rounded-2xl border bg-background/70 p-6 backdrop-blur">
                    <div className="flex items-center gap-3">
                      <span aria-hidden className="bg-brand grid size-9 place-items-center rounded-lg text-white">
                        <Icon className="size-[1.1rem]" />
                      </span>
                      <span className="text-sm text-muted-foreground">Step {i + 1}</span>
                    </div>
                    <h3 className="mt-4 font-semibold">{title}</h3>
                    <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{body}</p>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        </section>

        <section
          id="governance"
          aria-labelledby="gov-title"
          className="mx-auto max-w-[75rem] scroll-mt-6 px-4 py-16 md:px-6"
        >
          <div className="grid gap-10 lg:grid-cols-12">
            <div className="lg:col-span-5">
              <p className="text-sm font-medium text-primary">Governance first</p>
              <h2 id="gov-title" className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">
                Built to explain, not to decide
              </h2>
              <p className="mt-4 leading-relaxed text-muted-foreground">
                Attention flags are prompts for review, not probabilities. Policies, eligibility and suitability are
                deterministic rules. Regulated recommendations need a human reviewer.
              </p>
            </div>
            <ul className="stagger grid gap-3 sm:grid-cols-2 lg:col-span-7">
              {GOVERNANCE.map(({ icon: Icon, title, body }) => (
                <li key={title} className="card-hover flex gap-4 rounded-2xl border bg-card p-5 shadow-card">
                  <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-primary" />
                  <div>
                    <p className="font-medium">{title}</p>
                    <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{body}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section aria-labelledby="cta-title" className="mx-auto max-w-[75rem] px-4 pt-4 pb-20 md:px-6">
          <div className="bg-brand relative overflow-hidden rounded-[1.75rem] p-10 text-white md:p-14">
            <div aria-hidden className="grid-texture pointer-events-none absolute inset-0 opacity-40" />
            <div className="relative flex flex-wrap items-center justify-between gap-6">
              <div>
                <h2 id="cta-title" className="text-3xl font-semibold tracking-tight">
                  Ready to explore the demo workspace?
                </h2>
                <p className="mt-2 text-white/90">Sign in with a demo user created by the seed script.</p>
              </div>
              <Button asChild size="lg" className="bg-white text-[oklch(0.3_0.15_268)] shadow-none hover:bg-white/90">
                <Link to={user ? "/app" : "/login"}>
                  {user ? "Open workspace" : "Log in"}
                  <ArrowRight />
                </Link>
              </Button>
            </div>
          </div>
        </section>
      </main>
      <footer className="border-t">
        <div className="mx-auto flex max-w-[75rem] flex-wrap items-center justify-between gap-4 px-4 py-8 text-sm text-muted-foreground md:px-6">
          <span className="flex items-center gap-2">
            <BrandIcon />
            Finwoven
          </span>
          <span>Research prototype on synthetic data. Not financial advice.</span>
        </div>
      </footer>
    </div>
  )
}

function BrandIcon() {
  return <Network aria-hidden className="size-4 text-primary" />
}
