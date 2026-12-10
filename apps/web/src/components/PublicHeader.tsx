import { ArrowUpRight } from "lucide-react"
import { Link } from "react-router"

import { useAuth } from "../lib/auth"
import { Brand } from "./Brand"
import { ThemeSwitch } from "./Layout"
import { Button } from "./ui/button"

/** Top bar of the public pages: brand, pill section nav (home only), theme switch, Log in. */
export function PublicHeader({ sections = true }: { sections?: boolean }) {
  const { user } = useAuth()
  return (
    <header className="relative z-10 mx-auto flex min-h-18 w-full max-w-[88rem] items-center gap-3 px-4 py-3 sm:px-6 lg:px-8">
      <Link
        to="/"
        className="flex items-center gap-2.5 rounded-xl outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        <Brand />
      </Link>
      {sections && (
        <nav
          aria-label="Home sections"
          className="ml-auto hidden items-center gap-1 rounded-full border bg-card/85 p-1 text-sm shadow-card md:flex"
        >
          {[
            ["#features", "Platform"],
            ["#governance", "Security"],
          ].map(([href, label]) => (
            <a
              key={href}
              href={href}
              className="rounded-full px-4 py-1.5 text-muted-foreground transition-colors outline-none hover:bg-surface-2 hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
            >
              {label}
            </a>
          ))}
        </nav>
      )}
      <div className="ml-auto flex items-center gap-2 sm:gap-3 md:ml-2">
        <ThemeSwitch />
        {user ? (
          <Button asChild size="sm">
            <Link to="/app">
              Open workspace
              <ArrowUpRight />
            </Link>
          </Button>
        ) : sections ? (
          <Button asChild size="sm">
            <Link to="/login">
              Log in
            </Link>
          </Button>
        ) : null}
      </div>
    </header>
  )
}
