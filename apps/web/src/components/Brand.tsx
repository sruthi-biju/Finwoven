import markDark from "../assets/finwoven/brand/mark-dark.svg"
import markLight from "../assets/finwoven/brand/mark-light.svg"
import wordmarkDark from "../assets/finwoven/brand/wordmark-dark.svg"
import wordmarkLight from "../assets/finwoven/brand/wordmark-light.svg"
import demoProfile from "../assets/finwoven/avatars/person-01.webp"
import demoClient from "../assets/finwoven/avatars/person-03.webp"
import { useTheme } from "../lib/theme"
import { cn } from "../lib/utils"

export function Brand({ className, compact = false, onDark = false }: {
  className?: string
  compact?: boolean
  onDark?: boolean
}) {
  const { theme } = useTheme()
  const dark = onDark || theme === "dark"
  const source = compact
    ? dark ? markDark : markLight
    : dark ? wordmarkDark : wordmarkLight
  return (
    <img
      src={source}
      alt="Finwoven"
      className={cn(compact ? "size-8" : "h-auto w-[9rem] sm:w-[10.3rem]", className)}
    />
  )
}

export function Avatar({ name, demo, className }: {
  name: string
  demo?: "profile" | "client"
  className?: string
}) {
  const initials = name.trim().split(/\s+/).slice(0, 2).map((part) => part.charAt(0)).join("").toUpperCase()
  return (
    <span
      aria-hidden
      className={cn(
        "bg-brand inline-grid size-10 shrink-0 place-items-center overflow-hidden rounded-full text-sm font-semibold text-white ring-1 ring-primary/25",
        className,
      )}
    >
      {demo ? <img src={demo === "profile" ? demoProfile : demoClient} alt="" className="size-full object-cover" /> : initials}
    </span>
  )
}
