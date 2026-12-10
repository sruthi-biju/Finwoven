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
  Menu,
  Search,
  X,
  ShieldCheck,
  Sun,
  Users,
  ClipboardCheck,
  Eraser,
  FilePenLine,
} from "lucide-react"
import { useEffect, useRef, type ComponentType, type SubmitEvent } from "react"
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router"

import { logout } from "../client"
import { setCsrfToken, setPurpose } from "../lib/api"
import { useAuth } from "../lib/auth"
import { useTheme } from "../lib/theme"
import { cn } from "../lib/utils"
import { Avatar, Brand } from "./Brand"
import { PurposeSelect } from "./PurposeSelect"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Input } from "./ui/input"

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
    to: "/corrections",
    label: "Record corrections",
    icon: FilePenLine,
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

function WorkspaceNav({ items, drawer = false, onNavigate }: {
  items: NavItem[]
  drawer?: boolean
  onNavigate?: () => void
}) {
  return (
    <nav aria-label="Main" className="grid gap-5">
      {GROUPS.map(([group, heading]) => {
        const links = items.filter((item) => item.group === group)
        if (!links.length) return null
        return (
          <div key={group} className="grid gap-1">
            <p className={cn("px-3 pb-1 text-[0.6875rem] font-semibold tracking-wider text-muted-foreground uppercase", !drawer && "hidden lg:block")}>
              {heading}
            </p>
            {links.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                title={label}
                onClick={onNavigate}
                className={({ isActive }) => cn(
                  "fw-nav flex min-h-10 items-center gap-3 rounded-xl px-3 text-sm transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  !drawer && "md:justify-center lg:justify-start",
                  isActive ? "bg-accent font-semibold text-accent-foreground" : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
                )}
              >
                <Icon className="size-[1.125rem] shrink-0" />
                <span className={drawer ? undefined : "md:sr-only lg:not-sr-only"}>{label}</span>
              </NavLink>
            ))}
          </div>
        )
      })}
    </nav>
  )
}

export function ThemeSwitch({ className }: { className?: string }) {
  const { theme, toggle } = useTheme()
  const item = (active: boolean) =>
    cn(
      "grid size-8 place-items-center rounded-full transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring",
      active ? "bg-card text-primary shadow-sm" : "text-muted-foreground hover:text-foreground",
    )
  return (
    <div role="group" aria-label="Colour theme" className={cn("inline-flex rounded-full border bg-surface-2 p-0.5", className)}>
      <button
        type="button"
        className={item(theme === "light")}
        aria-pressed={theme === "light"}
        aria-label="Light theme"
        onClick={theme === "dark" ? toggle : undefined}
      >
        <Sun className="size-4" />
      </button>
      <button
        type="button"
        className={item(theme === "dark")}
        aria-pressed={theme === "dark"}
        aria-label="Dark theme"
        onClick={theme === "light" ? toggle : undefined}
      >
        <Moon className="size-4" />
      </button>
    </div>
  )
}

export function Layout() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const drawer = useRef<HTMLDialogElement>(null)
  const section = location.pathname.split("/")[1] ?? ""
  const queryClient = useQueryClient()

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 768px)")
    function closeOnDesktop(event: MediaQueryListEvent) {
      if (event.matches) drawer.current?.close()
    }
    desktop.addEventListener("change", closeOnDesktop)
    return () => { desktop.removeEventListener("change", closeOnDesktop) }
  }, [])

  async function onLogout() {
    await logout()
    setCsrfToken(null)
    setPurpose(null)
    queryClient.setQueryData(["me"], null)
    queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" })
    await navigate("/login", { replace: true })
  }

  function searchCustomers(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const value = new FormData(form).get("customer")
    const query = typeof value === "string" ? value.trim() : ""
    if (!query) return
    form.reset()
    void navigate({ pathname: "/customers", search: new URLSearchParams({ q: query }).toString() })
  }

  const items = NAV.filter(
    (n) => !user || (n.roles.includes(user.role) && (!n.feature || (user.features ?? []).includes(n.feature))),
  )
  const canSearch = items.some((item) => item.to === "/customers")
  const role = user ? ROLE_LABEL[user.role] ?? user.role : ""

  return (
    <div className="grid min-h-screen md:grid-cols-[4.75rem_minmax(0,1fr)] lg:grid-cols-[14.5rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>

      <aside className="hidden border-r bg-sidebar md:block">
        <div className="sticky top-0 flex max-h-dvh flex-col gap-5 overflow-y-auto px-2.5 pb-4 lg:px-4">
          <Link to="/" className="grid h-18 shrink-0 place-items-center rounded-xl border-b outline-none focus-visible:ring-2 focus-visible:ring-ring lg:justify-start lg:px-2">
            <Brand compact className="lg:hidden" />
            <Brand className="hidden lg:block" />
          </Link>
          <WorkspaceNav items={items} />
        </div>
      </aside>

      <div className="fw-workspace min-w-0">
        <header className="sticky top-0 z-10 flex min-h-18 flex-wrap items-center gap-x-3 gap-y-2 border-b bg-sidebar/95 px-4 py-3 backdrop-blur-xl sm:px-6 lg:px-8">
          <div className="flex items-center gap-2 md:hidden">
            <Button
              variant="ghost"
              size="icon"
              type="button"
              aria-label="Open navigation"
              aria-haspopup="dialog"
              onClick={() => { drawer.current?.showModal() }}
            >
              <Menu />
            </Button>
            <Link to="/" className="rounded-md focus-visible:ring-2 focus-visible:ring-ring">
              <Brand compact />
            </Link>
          </div>
          {canSearch && (
            <form
              role="search"
              aria-label="Workspace customer search"
              className="relative order-last w-full max-w-xl md:order-none md:w-auto md:min-w-40 md:flex-1"
              onSubmit={searchCustomers}
            >
              <Search aria-hidden className="pointer-events-none absolute top-2.5 left-3 size-4 text-muted-foreground" />
              <Input name="customer" maxLength={100} aria-label="Find a customer" placeholder="Search customers by name or ID" className="h-9 bg-background/80 pl-9" />
            </form>
          )}
          <div className="ml-auto flex shrink-0 items-center gap-2">
            <Badge variant="outline" className="border-primary/20 bg-accent/45 text-accent-foreground">
              <span aria-hidden className="size-1.5 rounded-full bg-success" />
              <span>Synthetic<span className="hidden xl:inline"> data only</span></span>
            </Badge>
            <ThemeSwitch />
            {user && (
              <div className="hidden min-w-0 items-center gap-2 border-l pl-3 lg:flex" title={user.display_name}>
                <Avatar name={user.display_name} demo={user.username === "rm.demo" ? "profile" : undefined} className="size-8" />
                <div className="hidden min-w-0 2xl:block">
                  <p className="max-w-36 truncate text-xs font-semibold">{user.display_name}</p>
                  <p className="text-[0.6875rem] text-muted-foreground">{role}</p>
                </div>
              </div>
            )}
            <Button variant="outline" size="sm" onClick={() => void onLogout()} aria-label="Sign out">
              <LogOut />
              <span className="hidden sm:inline">Sign out</span>
            </Button>
          </div>
        </header>
        {user?.role === "compliance" && (
          <div className="flex justify-end border-b bg-card px-4 py-2 sm:px-6 lg:px-8"><PurposeSelect /></div>
        )}
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[99rem] px-4 py-6 outline-none sm:px-6 lg:px-8 lg:py-8">
          <div key={section} className="animate-fade-in">
            <Outlet />
          </div>
        </main>
      </div>

      <dialog
        ref={drawer}
        aria-label="Workspace navigation"
        className="m-0 h-dvh max-h-dvh w-[min(19rem,88vw)] max-w-none overflow-y-auto border-r bg-sidebar p-4 text-foreground shadow-2xl backdrop:bg-black/60 backdrop:backdrop-blur-sm open:animate-drawer-in md:hidden"
      >
        <div className="mb-5 flex items-center justify-between gap-4 border-b pb-4">
          <Brand />
          <Button variant="ghost" size="icon" aria-label="Close navigation" onClick={() => { drawer.current?.close() }}><X /></Button>
        </div>
        {user && (
          <div className="mb-5 flex items-center gap-3 rounded-2xl border bg-card p-3">
            <Avatar name={user.display_name} demo={user.username === "rm.demo" ? "profile" : undefined} />
            <div><p className="text-sm font-semibold">{user.display_name}</p><p className="text-xs text-muted-foreground">{role}</p></div>
          </div>
        )}
        <WorkspaceNav items={items} drawer onNavigate={() => { drawer.current?.close() }} />
        <p className="mt-5 border-t pt-4 text-xs text-muted-foreground">Synthetic data only</p>
      </dialog>
    </div>
  )
}
