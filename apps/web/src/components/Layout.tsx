import { useQueryClient } from "@tanstack/react-query"
import {
  Activity,
  BookOpenCheck,
  GraduationCap,
  ChartNoAxesCombined,
  LayoutDashboard,
  ListChecks,
  Scale,
  UsersRound,
  LogOut,
  MessageSquareDashed,
  Moon,
  Network,
  ShieldCheck,
  Sun,
  Users,
  ClipboardCheck,
  Eraser,
} from "lucide-react"
import type { ComponentType } from "react"
import { Link, NavLink, Outlet, useNavigate } from "react-router"

import { logout } from "../client"
import { setCsrfToken, setPurpose } from "../lib/api"
import { useAuth } from "../lib/auth"
import { useTheme } from "../lib/theme"
import { cn } from "../lib/utils"
import { PurposeSelect } from "./PurposeSelect"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"

interface NavItem {
  to: string
  label: string
  icon: ComponentType<{ className?: string }>
  roles: string[]
  group: "workspace" | "wealth" | "governance" | "system"
  /** Shown only when the server reports this feature as enabled. */
  feature?: "wealth"
}

const NAV: NavItem[] = [
  {
    to: "/portfolio",
    label: "Portfolio",
    icon: LayoutDashboard,
    roles: ["rm", "manager", "compliance"],
    group: "workspace",
  },
  {
    to: "/customers",
    label: "Customers",
    icon: Users,
    roles: ["rm", "manager", "compliance"],
    group: "workspace",
  },
  {
    to: "/actions",
    label: "Action queue",
    icon: ListChecks,
    roles: ["rm", "manager", "compliance"],
    group: "workspace",
  },
  {
    to: "/team",
    label: "Team",
    icon: UsersRound,
    roles: ["manager"],
    group: "workspace",
  },
  {
    to: "/research",
    label: "Sector research",
    icon: ChartNoAxesCombined,
    roles: ["rm", "manager", "compliance"],
    group: "wealth",
    feature: "wealth",
  },
  {
    to: "/awareness",
    label: "Awareness",
    icon: GraduationCap,
    roles: ["rm", "manager", "compliance"],
    group: "wealth",
    feature: "wealth",
  },
  {
    to: "/plan-review",
    label: "Plan review",
    icon: ClipboardCheck,
    roles: ["adviser"],
    group: "wealth",
    feature: "wealth",
  },
  {
    to: "/research-review",
    label: "Research review",
    icon: BookOpenCheck,
    roles: ["compliance"],
    group: "governance",
    feature: "wealth",
  },
  {
    to: "/erasure-review",
    label: "Erasure requests",
    icon: Eraser,
    roles: ["compliance"],
    group: "governance",
    feature: "wealth",
  },
  {
    to: "/identity",
    label: "Identity review",
    icon: ShieldCheck,
    roles: ["compliance"],
    group: "governance",
  },
  {
    to: "/rules",
    label: "Rule sets",
    icon: Scale,
    roles: ["compliance", "admin"],
    group: "governance",
  },
  {
    to: "/assistant-gaps",
    label: "Assistant gaps",
    icon: MessageSquareDashed,
    roles: ["compliance", "admin"],
    group: "governance",
  },
  {
    to: "/health",
    label: "System health",
    icon: Activity,
    roles: ["rm", "manager", "compliance", "admin", "adviser"],
    group: "system",
  },
]

const GROUPS: [NavItem["group"], string][] = [
  ["workspace", "Workspace"],
  ["wealth", "Wealth (illustrative)"],
  ["governance", "Governance"],
  ["system", "System"],
]

const ROLE_LABEL: Record<string, string> = {
  rm: "Relationship manager",
  manager: "Manager",
  compliance: "Compliance",
  admin: "Administrator",
  adviser: "Adviser",
}

const linkClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "group flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
    isActive
      ? "bg-primary/12 font-medium text-foreground dark:bg-primary/18 [&_svg]:text-primary"
      : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
  )

const compactLinkClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "grid size-9 shrink-0 place-items-center rounded-lg transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
    isActive ? "bg-primary/15 text-primary" : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
  )

export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn("bg-brand grid size-8 place-items-center rounded-lg text-white shadow-sm", className)}
    >
      <Network className="size-[1.1rem]" />
    </span>
  )
}

/** Two-segment light/dark switch (the reference dashboards keep it in the sidebar). */
export function ThemeSwitch({ className }: { className?: string }) {
  const { theme, toggle } = useTheme()
  const item = (active: boolean) =>
    cn(
      "grid size-7 place-items-center rounded-full transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
      active ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
    )
  return (
    <div
      role="group"
      aria-label="Colour theme"
      className={cn("inline-flex rounded-full bg-surface-2 p-0.5", className)}
    >
      <button
        type="button"
        className={item(theme === "dark")}
        aria-pressed={theme === "dark"}
        aria-label="Dark theme"
        onClick={() => {
          if (theme !== "dark") toggle()
        }}
      >
        <Moon className="size-3.5" />
      </button>
      <button
        type="button"
        className={item(theme === "light")}
        aria-pressed={theme === "light"}
        aria-label="Light theme"
        onClick={() => {
          if (theme !== "light") toggle()
        }}
      >
        <Sun className="size-3.5" />
      </button>
    </div>
  )
}

const TODAY = new Intl.DateTimeFormat("en-GB", {
  weekday: "long",
  day: "numeric",
  month: "long",
})

export function Layout() {
  const { user } = useAuth()
  const { theme, toggle } = useTheme()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  async function onLogout() {
    await logout()
    setCsrfToken(null)
    setPurpose(null)
    // Tell the mounted auth observer the session is gone, then drop every other cached
    // response so no customer data outlives the session in memory.
    queryClient.setQueryData(["me"], null)
    queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" })
    await navigate("/login", { replace: true })
  }

  const items = NAV.filter(
    (n) => !user || (n.roles.includes(user.role) && (!n.feature || (user.features ?? []).includes(n.feature))),
  )
  const firstName = user?.display_name.split(" ")[0] ?? ""

  return (
    <div className="min-h-screen bg-sidebar md:flex">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <aside className="hidden w-[17rem] shrink-0 md:block">
        <div className="sticky top-0 flex h-screen flex-col gap-3 overflow-y-auto p-3">
          <Link
            to="/"
            className="flex items-center gap-2.5 rounded-xl px-2 py-2 outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
          >
            <BrandMark />
            <span className="text-[1.0625rem] font-semibold tracking-tight">Finwoven</span>
          </Link>
          <div className="rounded-2xl border bg-card p-4 shadow-card">
            <div className="flex items-start justify-between gap-2">
              <span
                aria-hidden
                className="bg-brand grid size-10 place-items-center rounded-xl text-sm font-semibold text-white"
              >
                {firstName.slice(0, 1).toUpperCase() || "?"}
              </span>
              <ThemeSwitch />
            </div>
            <p className="mt-3 text-[0.6875rem] font-medium tracking-wider text-muted-foreground uppercase">
              {TODAY.format(new Date())}
            </p>
            <p className="mt-0.5 text-xl leading-tight font-semibold tracking-tight">
              Welcome back{firstName ? `, ${firstName}` : ""}
            </p>
            {user && (
              <p className="mt-2 inline-flex rounded-full bg-surface-2 px-2.5 py-0.5 text-xs text-muted-foreground">
                {ROLE_LABEL[user.role] ?? user.role}
              </p>
            )}
          </div>
          <nav aria-label="Main" className="flex-1 rounded-2xl border bg-card p-2 shadow-card">
            {GROUPS.map(([group, heading]) => {
              const groupItems = items.filter((i) => i.group === group)
              if (!groupItems.length) return null
              return (
                <div key={group} className="mb-1 last:mb-0">
                  <p className="px-3 pt-2 pb-1 text-[0.6875rem] font-medium tracking-wider text-muted-foreground uppercase">
                    {heading}
                  </p>
                  <div className="grid gap-0.5">
                    {groupItems.map(({ to, label, icon: Icon }) => (
                      <NavLink key={to} to={to} className={linkClass}>
                        <Icon className="size-4 shrink-0" />
                        {label}
                      </NavLink>
                    ))}
                  </div>
                </div>
              )
            })}
          </nav>
          <div className="bg-brand rounded-2xl p-4 text-white shadow-sm">
            <p className="flex items-center gap-2 text-sm font-semibold">
              <ShieldCheck aria-hidden className="size-4" />
              Synthetic data only
            </p>
            <p className="mt-1 text-xs leading-relaxed text-white/90">
              Rule-based insights are prompts for review, not advice.
            </p>
          </div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col md:h-screen md:py-3 md:pr-3">
        {/* On desktop the rounded content panel is the scroll container, so the header sticks inside it. */}
        <div className="flex flex-1 flex-col bg-background md:overflow-y-auto md:rounded-[1.375rem] md:border">
          <header className="sticky top-0 z-10 flex items-center gap-3 border-b bg-background/85 px-4 py-3 backdrop-blur md:px-8">
            <nav aria-label="Main (compact)" className="flex gap-1 overflow-x-auto md:hidden">
              {items.map(({ to, label, icon: Icon }) => (
                <NavLink key={to} to={to} className={compactLinkClass} aria-label={label}>
                  <Icon className="size-4" />
                </NavLink>
              ))}
            </nav>
            <Badge variant="outline" className="hidden sm:inline-flex">
              <span aria-hidden className="size-1.5 rounded-full bg-success" />
              Synthetic data only
            </Badge>
            <div className="ml-auto flex items-center gap-2 text-sm">
              {user?.role === "compliance" && <PurposeSelect />}
              {user && (
                <span className="hidden items-center gap-2 text-muted-foreground lg:inline-flex">
                  <span className="text-foreground">{user.display_name}</span>
                  <span className="text-xs">({user.role})</span>
                </span>
              )}
              <Button
                variant="ghost"
                size="icon-sm"
                className="md:hidden"
                onClick={toggle}
                aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              >
                {theme === "dark" ? <Sun /> : <Moon />}
              </Button>
              <Button variant="outline" size="sm" onClick={() => void onLogout()}>
                <LogOut />
                Sign out
              </Button>
            </div>
          </header>
          <main id="main" className="mx-auto w-full max-w-[90rem] flex-1 px-4 py-6 md:px-8 md:py-8">
            <Outlet />
          </main>
        </div>
      </div>
    </div>
  )
}
