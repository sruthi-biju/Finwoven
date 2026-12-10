import { ArrowRight, LogIn } from "lucide-react"
import { Link } from "react-router"

import { useAuth } from "../lib/auth"
import { BrandMark, ThemeSwitch } from "./Layout"
import { Button } from "./ui/button"

/** Top bar of the public pages: brand, pill section nav (home only), theme switch, Log in. */
export function PublicHeader({ sections = true }: { sections?: boolean }) {
  const { user } = useAuth()
  return (
    <header className="relative z-10 mx-auto flex w-full max-w-[75rem] items-center gap-4 px-4 py-5 md:px-6">
      <Link
        to="/"
        className="flex items-center gap-2.5 rounded-xl outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        <BrandMark />
        <span className="text-[1.0625rem] font-semibold tracking-tight">Finwoven</span>
      </Link>
      {sections && (
        <nav
          aria-label="Home sections"
          className="mx-auto hidden items-center gap-1 rounded-full border bg-card/70 p-1 text-sm shadow-card backdrop-blur md:flex"
        >
          {[
            ["#features", "Features"],
            ["#how", "How it works"],
            ["#governance", "Governance"],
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
      <div className="ml-auto flex items-center gap-3">
        <ThemeSwitch />
        {user ? (
          <Button asChild size="sm">
            <Link to="/app">
              Open workspace
              <ArrowRight />
            </Link>
          </Button>
        ) : sections ? (
          <Button asChild size="sm" variant="outline">
            <Link to="/login">
              <LogIn />
              Log in
            </Link>
          </Button>
        ) : null}
      </div>
    </header>
  )
}
