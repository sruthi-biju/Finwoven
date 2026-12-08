import { createBrowserRouter, Navigate, Outlet, RouterProvider } from "react-router"

import { Layout } from "./components/Layout"
import { AuthProvider, useAuth } from "./lib/auth"
import { CustomersPage } from "./pages/CustomersPage"
import { HealthPage } from "./pages/HealthPage"
import { LoginPage } from "./pages/LoginPage"

function RequireAuth() {
  const { user, loading } = useAuth()
  if (loading) return <p className="p-6 text-sm text-muted-foreground">Loading…</p>
  if (!user) return <Navigate to="/login" replace />
  return <Outlet />
}

function Root() {
  return (
    <AuthProvider>
      <Outlet />
    </AuthProvider>
  )
}

const router = createBrowserRouter([
  {
    element: <Root />,
    children: [
      { path: "/login", element: <LoginPage /> },
      {
        element: <RequireAuth />,
        children: [
          {
            element: <Layout />,
            children: [
              { index: true, element: <Navigate to="/customers" replace /> },
              { path: "/customers", element: <CustomersPage /> },
              { path: "/customers/:customerId", element: <CustomersPage /> },
              { path: "/health", element: <HealthPage /> },
            ],
          },
        ],
      },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
])

export function App() {
  return <RouterProvider router={router} />
}
