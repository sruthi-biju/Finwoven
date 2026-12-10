import { createBrowserRouter, Navigate, Outlet, RouterProvider } from "react-router"

import { Layout } from "./components/Layout"
import { AuthProvider, useAuth } from "./lib/auth"
import { ThemeProvider } from "./lib/theme"
import { ActionsPage } from "./pages/ActionsPage"
import { CustomerAskTab } from "./pages/CustomerAskTab"
import { CustomerGraphTab } from "./pages/CustomerGraphTab"
import { CustomerInsightsTab } from "./pages/CustomerInsightsTab"
import { CustomerOverviewTab } from "./pages/CustomerOverviewTab"
import { CustomerPage } from "./pages/CustomerPage"
import { CustomersListPage } from "./pages/CustomersListPage"
import { CustomerWealthTab } from "./pages/CustomerWealthTab"
import { GapsPage } from "./pages/GapsPage"
import { HealthPage } from "./pages/HealthPage"
import { IdentityPage } from "./pages/IdentityPage"
import { LoginPage } from "./pages/LoginPage"
import { PlanReviewPage } from "./pages/PlanReviewPage"
import { PortfolioPage } from "./pages/PortfolioPage"
import { ResearchPage } from "./pages/ResearchPage"
import { ResearchReviewPage } from "./pages/ResearchReviewPage"
import { ErasureReviewPage } from "./pages/ErasureReviewPage"
import { AwarenessPage } from "./pages/AwarenessPage"
import { RulesPage } from "./pages/RulesPage"
import { TeamPage } from "./pages/TeamPage"

function RequireAuth() {
  const { user, loading } = useAuth()
  if (loading) return <p className="p-6 text-sm text-muted-foreground">Loading…</p>
  if (!user) return <Navigate to="/login" replace />
  return <Outlet />
}

function HomeRedirect() {
  const { user } = useAuth()
  const home = user?.role === "admin" ? "/health" : user?.role === "adviser" ? "/plan-review" : "/portfolio"
  return <Navigate to={home} replace />
}

function Root() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <Outlet />
      </AuthProvider>
    </ThemeProvider>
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
              { index: true, element: <HomeRedirect /> },
              { path: "/portfolio", element: <PortfolioPage /> },
              { path: "/customers", element: <CustomersListPage /> },
              { path: "/actions", element: <ActionsPage /> },
              {
                path: "/customers/:customerId",
                element: <CustomerPage />,
                children: [
                  { index: true, element: <Navigate to="overview" replace /> },
                  { path: "overview", element: <CustomerOverviewTab /> },
                  { path: "insights", element: <CustomerInsightsTab /> },
                  { path: "graph", element: <CustomerGraphTab /> },
                  { path: "ask", element: <CustomerAskTab /> },
                  { path: "wealth", element: <CustomerWealthTab /> },
                ],
              },
              { path: "/research", element: <ResearchPage /> },
              { path: "/research/:sectorKey", element: <ResearchPage /> },
              { path: "/research-review", element: <ResearchReviewPage /> },
              { path: "/erasure-review", element: <ErasureReviewPage /> },
              { path: "/awareness", element: <AwarenessPage /> },
              { path: "/plan-review", element: <PlanReviewPage /> },
              { path: "/team", element: <TeamPage /> },
              { path: "/identity", element: <IdentityPage /> },
              { path: "/rules", element: <RulesPage /> },
              { path: "/assistant-gaps", element: <GapsPage /> },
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
