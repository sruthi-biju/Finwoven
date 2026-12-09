import type { AssistantStatus } from "../client"

/** Badge text and description for the Ask tab, from GET /api/v1/assistant/status. */
export function assistantMode(status: AssistantStatus | undefined): { badge: string; description: string } {
  const base = "It never predicts, advises or acts."
  if (status?.state === "ready")
    return {
      badge: `AI wording: ${status.model ?? "model"}`,
      description: `Answers come from this customer's records and fixed rules, with the record ids they rest on. An AI model rewords the checked statements; any change to a number or record id is rejected. ${base}`,
    }
  if (status?.state === "stopped_spend_cap")
    return {
      badge: "AI wording stopped: spend cap",
      description: `The AI model's spend cap was reached, so answers use the rule text. Answers come from this customer's records and fixed rules, with the record ids they rest on. ${base}`,
    }
  return {
    badge: "Deterministic",
    description: `Answers come from this customer's records and fixed rules, with the record ids they rest on. No AI model is used. ${base}`,
  }
}
