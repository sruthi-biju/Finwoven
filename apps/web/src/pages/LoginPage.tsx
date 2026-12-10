import { zodResolver } from "@hookform/resolvers/zod"
import { ArrowLeft, Eye, EyeOff, LockKeyhole } from "lucide-react"
import { useState } from "react"
import { useForm } from "react-hook-form"
import { Link, Navigate, useNavigate } from "react-router"

import { login } from "../client"
import { Brand } from "../components/Brand"
import { ThemeSwitch } from "../components/Layout"
import { Alert, AlertDescription } from "../components/ui/alert"
import { Button } from "../components/ui/button"
import { Input } from "../components/ui/input"
import { problemMessage, setCsrfToken } from "../lib/api"
import { useAuth } from "../lib/auth"
import { loginSchema, type LoginValues } from "../lib/login-schema"

export function LoginPage() {
  const { user, refresh } = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState<string | null>(null)
  const [showPassword, setShowPassword] = useState(false)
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
    <main id="main" className="fw-signin fw-workspace grid min-h-dvh">
      <div className="fw-login fw-signin-art relative flex items-center border-b border-emerald-900/50 px-6 py-4 md:items-start md:border-r md:border-b-0 md:p-10 lg:p-12">
        <Link to="/" className="inline-flex self-start rounded-md focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white">
          <Brand onDark />
        </Link>
        <p className="absolute right-8 bottom-8 left-10 hidden max-w-sm text-3xl font-semibold text-white lg:block">
          See the whole relationship.
        </p>
      </div>
      <div className="flex min-w-0 flex-col">
        <header className="fw-signin-header flex items-center justify-between gap-3 px-6 sm:px-9">
          <Link
            to="/"
            className="inline-flex items-center gap-2 rounded-lg text-sm text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ArrowLeft aria-hidden className="size-4" /> Back to home
          </Link>
          <ThemeSwitch />
        </header>
        <section aria-labelledby="signin-title" className="fw-signin-body flex flex-1 items-center justify-center px-5 sm:px-8">
          <div className="fw-panel fw-signin-card animate-fade-in w-full max-w-[29rem] rounded-[1.75rem] border bg-card shadow-card">
            <h1 id="signin-title" className="text-[clamp(1.75rem,3vw,2.75rem)] leading-tight font-bold">Sign in to Finwoven</h1>
            <p className="mt-2 text-sm text-muted-foreground">Use your Finwoven demo account.</p>
            <form className="fw-signin-form grid" noValidate onSubmit={(e) => void form.handleSubmit(onSubmit)(e)}>
              <div className="grid gap-1.5">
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
              <div className="grid gap-1.5">
                <label htmlFor="password" className="text-sm font-medium">
                  Password
                </label>
                <div className="relative">
                  <Input
                    id="password"
                    type={showPassword ? "text" : "password"}
                    className="h-11 pr-12"
                    autoComplete="current-password"
                    aria-invalid={errors.password ? true : undefined}
                    aria-describedby={errors.password ? "password-error" : undefined}
                    {...form.register("password")}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="absolute top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground"
                    aria-label={showPassword ? "Hide characters" : "Show characters"}
                    aria-controls="password"
                    onClick={() => { setShowPassword(!showPassword) }}
                  >
                    {showPassword ? <EyeOff /> : <Eye />}
                  </Button>
                </div>
                {errors.password && (
                  <p id="password-error" className="text-sm text-destructive">
                    {errors.password.message}
                  </p>
                )}
              </div>
              {error && (
                <Alert variant="destructive" className="px-3 py-2">
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
              <Button type="submit" size="lg" className="w-full" disabled={isSubmitting}>
                {isSubmitting ? "Signing in…" : "Sign in"}
              </Button>
            </form>
            <p className="fw-signin-note flex items-start gap-2 border-t text-xs leading-relaxed text-muted-foreground">
              <LockKeyhole aria-hidden className="mt-0.5 size-3.5 shrink-0" />
              Demo workspace · Synthetic data only
            </p>
          </div>
        </section>
      </div>
    </main>
  )
}
