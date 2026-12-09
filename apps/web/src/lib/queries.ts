import { keepPreviousData, useQuery } from "@tanstack/react-query"

import {
  assistantStatus,
  getCustomerInsights,
  getCustomerOverview,
  getPortfolio,
  listCustomers,
  type ListCustomersData,
} from "../client"
import { problemMessage } from "./api"

export type CustomerQuery = NonNullable<ListCustomersData["query"]>

export function useCustomers(query: CustomerQuery) {
  return useQuery({
    queryKey: ["customers", query],
    queryFn: async () => {
      const result = await listCustomers({ query })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load customers."))
      return result.data
    },
    placeholderData: keepPreviousData,
  })
}

export function usePortfolio() {
  return useQuery({
    queryKey: ["portfolio"],
    queryFn: async () => {
      const result = await getPortfolio()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the portfolio."))
      return result.data
    },
  })
}

export function useOverview(customerId: string) {
  return useQuery({
    queryKey: ["overview", customerId],
    queryFn: async () => {
      const result = await getCustomerOverview({ path: { customer_id: customerId } })
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load this customer."))
      return result.data
    },
  })
}

export function useInsights(customerId: string) {
  return useQuery({
    queryKey: ["insights", customerId],
    queryFn: async () => {
      const result = await getCustomerInsights({ path: { customer_id: customerId } })
      if (result.response?.status === 404) return null
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load insights."))
      return result.data
    },
  })
}

export function useAssistantStatus() {
  return useQuery({
    queryKey: ["assistant-status"],
    queryFn: async () => {
      const result = await assistantStatus()
      if (!result.data) throw new Error(problemMessage(result.error, "Could not load the assistant status."))
      return result.data
    },
    staleTime: 60_000,
  })
}
