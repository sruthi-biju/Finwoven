import { useQueryClient } from "@tanstack/react-query"
import { NavLink, Outlet, useNavigate } from "react-router"

import { logout } from "../client"
import { setCsrfToken } from "../lib/api"
import { useAuth } from "../lib/auth"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"

const linkClass = ({ isActive }: { isActive: boolean }) =>
  `rounded-md px-3 py-1.5 text-sm ${isActive ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:text-foreground"}`

export function Layout() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  async function onLogout() {
    await logout()
    setCsrfToken(null)
    // Tell the mounted auth observer the session is gone, then drop every other cached
    // response so no customer data outlives the session in memory.
    queryClient.setQueryData(["me"], null)
    queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" })
    await navigate("/login", { replace: true })
  }

  return (
    <div className="min-h-screen">
      <header className="border-b">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3">
          <span className="font-semibold">Finwoven</span>
          <Badge variant="outline">Synthetic data only</Badge>
          <nav aria-label="Main" className="flex gap-1">
            <NavLink to="/customers" className={linkClass}>
              Customers
            </NavLink>
            <NavLink to="/health" className={linkClass}>
              Health
            </NavLink>
          </nav>
          <div className="ml-auto flex items-center gap-3 text-sm">
            {user && (
              <span className="text-muted-foreground">
                {user.display_name} ({user.role})
              </span>
            )}
            <Button variant="outline" size="sm" onClick={() => void onLogout()}>
              Sign out
            </Button>
          </div>
        </div>
      </header>
      <main id="main" className="mx-auto max-w-6xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  )
}
