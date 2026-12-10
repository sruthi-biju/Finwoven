import { zodResolver } from "@hookform/resolvers/zod"
import { ChevronLeft, LockKeyhole, Network, ShieldCheck, UserRoundSearch } from "lucide-react"
import { useState } from "react"
import { useForm } from "react-hook-form"
import { Link, Navigate, useNavigate } from "react-router"

import { login } from "../client"
import { PublicHeader } from "../components/PublicHeader"
import { Alert, AlertDescription } from "../components/ui/alert"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { problemMessage, setCsrfToken } from "../lib/api"
import { useAuth } from "../lib/auth"
import { loginSchema, type LoginValues } from "../lib/login-schema"

const POINTS = [
  { icon: UserRoundSearch, text: "Customer 360 across every product" },
  { icon: Network, text: "A living relationship graph" },
  { icon: ShieldCheck, text: "Human review before any action" },
]

export function LoginPage() {
  const { user, refresh } = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<LoginValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { username: "", password: "" },
  })
  const { errors, isSubmitting } = form.formState

  if (user) return <Navigate to="/app" replace />

  async function onSubmit(values: LoginValues) {
    setError(null)
    const result = await login({ body: values })
    if (!result.data) {
      setError(problemMessage(result.error, "Sign in failed."))
      return
    }
    setCsrfToken(result.data.csrf_token)
    await refresh()
    await navigate("/app")
  }

  return (
    <div className="relative flex min-h-screen flex-col overflow-x-clip">
      <div aria-hidden className="glow-brand pointer-events-none absolute inset-0 opacity-70" />
      <PublicHeader sections={false} />
      <main
        id="main"
        className="relative mx-auto grid w-full max-w-[75rem] flex-1 items-center gap-10 px-4 pb-16 md:px-6 lg:grid-cols-2"
      >
        <section aria-labelledby="signin-title" className="mx-auto w-full max-w-md lg:mx-0">
          <div className="animate-fade-up rounded-[1.5rem] border bg-card p-7 shadow-xl shadow-primary/5 sm:p-8">
            <Link
              to="/"
              className="inline-flex items-center gap-1 rounded text-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
            >
              <ChevronLeft aria-hidden className="size-4" />
              Back to home
            </Link>
            <h1 id="signin-title" className="mt-5 text-[1.75rem] leading-tight font-semibold tracking-tight">
              Sign in to Finwoven
            </h1>
            <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              Use a demo user from the seed script.
              <Badge variant="outline">
                <span aria-hidden className="size-1.5 rounded-full bg-success" />
                Synthetic data only
              </Badge>
            </p>
            <form className="mt-7 grid gap-5" noValidate onSubmit={(e) => void form.handleSubmit(onSubmit)(e)}>
              <div className="grid gap-2">
                <label htmlFor="username" className="text-sm font-medium">
                  Username
                </label>
                <Input
                  id="username"
                  className="h-11"
                  autoComplete="username"
                  aria-invalid={errors.username ? true : undefined}
                  aria-describedby={errors.username ? "username-error" : undefined}
                  {...form.register("username")}
                />
                {errors.username && (
                  <p id="username-error" className="text-sm text-destructive">
                    {errors.username.message}
                  </p>
                )}
              </div>
              <div className="grid gap-2">
                <label htmlFor="password" className="text-sm font-medium">
                  Password
                </label>
                <Input
                  id="password"
                  type="password"
                  className="h-11"
                  autoComplete="current-password"
                  aria-invalid={errors.password ? true : undefined}
                  aria-describedby={errors.password ? "password-error" : undefined}
                  {...form.register("password")}
                />
                {errors.password && (
                  <p id="password-error" className="text-sm text-destructive">
                    {errors.password.message}
                  </p>
                )}
              </div>
              {error && (
                <Alert variant="destructive">
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
              <Button type="submit" size="lg" className="w-full" disabled={isSubmitting}>
                {isSubmitting ? "Signing in…" : "Sign in"}
              </Button>
            </form>
            <p className="mt-6 flex items-start gap-2 text-xs leading-relaxed text-muted-foreground">
              <LockKeyhole aria-hidden className="mt-0.5 size-3.5 shrink-0" />
              Your session is kept in a secure, HTTP-only cookie. Every page you open is limited to your role.
            </p>
          </div>
        </section>
        <aside aria-label="About Finwoven" className="hidden lg:block">
          <div className="bg-brand animate-fade-up relative overflow-hidden rounded-[1.75rem] p-10 text-white shadow-2xl shadow-primary/20 [animation-delay:120ms]">
            <div aria-hidden className="grid-texture pointer-events-none absolute inset-0 opacity-40" />
            <div className="relative">
              <p className="text-sm font-medium text-white/85">Relationship intelligence</p>
              <p className="mt-3 text-[2rem] leading-tight font-semibold tracking-tight">
                See the whole relationship, with the evidence behind every insight.
              </p>
              <ul className="stagger mt-8 grid gap-3">
                {POINTS.map(({ icon: Icon, text }) => (
                  <li
                    key={text}
                    className="flex items-center gap-3 rounded-2xl bg-white/12 px-4 py-3 text-sm backdrop-blur"
                  >
                    <Icon aria-hidden className="size-4 shrink-0" />
                    {text}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </aside>
      </main>
    </div>
  )
}
