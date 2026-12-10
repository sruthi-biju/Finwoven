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
import { NavLink, Outlet, useNavigate } from "react-router"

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
  /** Shown only when the server reports this feature as enabled. */
  feature?: "wealth"
}

const NAV: NavItem[] = [
  { to: "/portfolio", label: "Portfolio", icon: LayoutDashboard, roles: ["rm", "manager", "compliance"] },
  { to: "/customers", label: "Customers", icon: Users, roles: ["rm", "manager", "compliance"] },
  { to: "/actions", label: "Action queue", icon: ListChecks, roles: ["rm", "manager", "compliance"] },
  { to: "/research", label: "Sector research", icon: ChartNoAxesCombined, roles: ["rm", "manager", "compliance"], feature: "wealth" },
  { to: "/research-review", label: "Research review", icon: BookOpenCheck, roles: ["compliance"], feature: "wealth" },
  { to: "/erasure-review", label: "Erasure requests", icon: Eraser, roles: ["compliance"], feature: "wealth" },
  { to: "/awareness", label: "Awareness", icon: GraduationCap, roles: ["rm", "manager", "compliance"], feature: "wealth" },
  { to: "/plan-review", label: "Plan review", icon: ClipboardCheck, roles: ["adviser"], feature: "wealth" },
  { to: "/team", label: "Team", icon: UsersRound, roles: ["manager"] },
  { to: "/identity", label: "Identity review", icon: ShieldCheck, roles: ["compliance"] },
  { to: "/rules", label: "Rule sets", icon: Scale, roles: ["compliance", "admin"] },
  { to: "/assistant-gaps", label: "Assistant gaps", icon: MessageSquareDashed, roles: ["compliance", "admin"] },
  { to: "/health", label: "System health", icon: Activity, roles: ["rm", "manager", "compliance", "admin", "adviser"] },
]

const linkClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
    isActive
      ? "bg-accent font-medium text-accent-foreground"
      : "text-muted-foreground hover:bg-muted hover:text-foreground",
  )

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

  return (
    <div className="flex min-h-screen">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <aside className="hidden w-60 shrink-0 border-r bg-sidebar md:block">
        <div className="sticky top-0 flex h-screen flex-col">
        <div className="flex items-center gap-2 px-5 py-5">
          <Network aria-hidden className="size-5 text-primary" />
          <span className="text-lg font-semibold tracking-tight">Finwoven</span>
        </div>
        <nav aria-label="Main" className="grid gap-1 px-3">
          {items.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} className={linkClass}>
              <Icon className="size-4" />
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto px-5 py-4 text-xs text-muted-foreground">
          Synthetic data only. Rule-based insights are prompts for review, not advice.
        </div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex items-center gap-3 border-b bg-background/90 px-4 py-2.5 backdrop-blur md:px-8">
          <nav aria-label="Main (compact)" className="flex gap-1 md:hidden">
            {items.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={to} className={linkClass} aria-label={label}>
                <Icon className="size-4" />
              </NavLink>
            ))}
          </nav>
          <Badge variant="outline">Synthetic data only</Badge>
          <div className="ml-auto flex items-center gap-2 text-sm">
            {user?.role === "compliance" && <PurposeSelect />}
            {user && (
              <span className="hidden text-muted-foreground sm:inline">
                {user.display_name} <span className="text-xs">({user.role})</span>
              </span>
            )}
            <Button
              variant="ghost"
              size="icon-sm"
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
        <main id="main" className="w-full max-w-7xl flex-1 px-4 py-6 md:px-8">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
