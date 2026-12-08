import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createContext, use, type ReactNode } from "react"

import { me, type UserView } from "../client"
import { setCsrfToken } from "./api"

interface AuthState {
  user: UserView | null
  loading: boolean
  refresh: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      const result = await me()
      if (result.response?.status === 401 || !result.data) {
        setCsrfToken(null)
        return null
      }
      setCsrfToken(result.data.csrf_token)
      return result.data.user
    },
    retry: false,
    staleTime: 60_000,
  })
  const value: AuthState = {
    user: query.data ?? null,
    loading: query.isPending,
    refresh: async () => {
      await queryClient.invalidateQueries({ queryKey: ["me"] })
    },
  }
  return <AuthContext value={value}>{children}</AuthContext>
}

export function useAuth(): AuthState {
  const ctx = use(AuthContext)
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider")
  return ctx
}
