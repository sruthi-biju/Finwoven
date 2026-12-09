import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react"

export type Theme = "light" | "dark"
const KEY = "finwoven-theme"

function initialTheme(): Theme {
  const saved = window.localStorage.getItem(KEY)
  if (saved === "light" || saved === "dark") return saved
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
}

/** Apply the saved or preferred theme before React renders (no inline script: strict CSP). */
export function applyInitialTheme(): Theme {
  const theme = initialTheme()
  document.documentElement.classList.toggle("dark", theme === "dark")
  return theme
}

const ThemeContext = createContext<{ theme: Theme; toggle: () => void }>({
  theme: "light",
  toggle: () => undefined,
})

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(() =>
    document.documentElement.classList.contains("dark") ? "dark" : "light",
  )
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark")
    window.localStorage.setItem(KEY, theme)
  }, [theme])
  const toggle = useCallback(() => { setTheme((t) => (t === "dark" ? "light" : "dark")); }, [])
  return <ThemeContext value={{ theme, toggle }}>{children}</ThemeContext>
}

export function useTheme() {
  return useContext(ThemeContext)
}
