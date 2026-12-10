/**
 * Short "what is this and how does it work" notes shown by the info icon next to page, section
 * and stat titles. Keyed by the visible title, so `PageHeader`, `Section` and `StatCard` pick them
 * up without each page wiring them. Plain language; no claims beyond what the code does.
 */
export const HELP: Record<string, string> = {
  // Pages
  Portfolio:
    "Your customers at a glance. Counts come from each customer's latest decision snapshot, which the worker recomputes daily and whenever their data changes.",
  "Team portfolio":
    "The customers of your branch's relationship managers, summarised from their latest decision snapshots.",
  Customers:
    "Every customer you may see, filtered and sorted on the server. Your role decides the scope: assigned customers, your branch, or the whole institution with a stated purpose.",
  "Action queue":
    "Follow-ups raised from insights. Sales follow-ups need a manager's approval; service follow-ups go straight to the queue. Recording no action is always a valid outcome.",
  Team: "Follow-ups across your branch over the chosen window: what is open, overdue, waiting for your approval and closed.",
  "Identity review":
    "Possible duplicate customers found by identity resolution. A compliance user confirms or rejects each match; merges can be split again later.",
  "Rule sets":
    "Versioned thresholds behind every insight engine. A permitted user drafts new values, a different person approves them, and the next daily refresh uses the approved version.",
  "Assistant gaps":
    "Questions the assistant could not answer with an approved tool, with personal details removed. Use it to decide which tools to add next.",
  "System health":
    "Live status of the local services and the graph projection pipeline. Refreshes every 15 seconds.",
  "Research review":
    "Compliance review of sector research sources and material events before they appear in dossiers.",
  "Record corrections":
    "Fixes to a customer's bank record (name, segment, status, or an income fact). A relationship manager, manager or compliance user asks with a reason; a different compliance user approves; the worker then stores the fix as a new, dated version of the source record and the old version stays as history.",
  "Request outcomes":
    "How correction requests ended. Not applied means the record changed after the request was made, so nothing was overwritten.",
  "Erasure requests":
    "Requests to erase a customer's optional wealth data. Someone other than the requester approves; core banking records and audit events are kept.",
  "Plan review":
    "Meeting plans submitted by relationship managers. An adviser checks suitability inputs, disclosures and freshness before a plan can be discussed.",
  "Awareness and informed choices":
    "Aggregate results of neutral education: knowledge before and after, choices recorded and plan outcomes. Small groups are hidden. Awareness gain is not proof of suitability.",
  "Sector dossier":
    "Synthetic research for one sector: history, forecasts, assumptions, events and aggregate sentiment, each with its source and date.",

  // Customer 360
  "Totals by currency":
    "Balances held on the shown date, per currency. Amounts in different currencies are never added together.",
  "Data freshness and checks":
    "When each source last delivered data for this customer, and consistency checks run on the totals above.",
  Accounts: "Deposit accounts linked to this customer, with their role (primary, joint or signatory) and latest balance.",
  Cards: "Cards held by this customer with their current balance and status.",
  Loans: "Loans and their outstanding amounts as of the latest source update.",
  Insurance: "Insurance policies and their cover amounts.",
  Investments: "Wealth holdings at cost, as reported by the investment platform.",
  "Attention flag":
    "A rule-based prompt to review the relationship, from signals such as falling activity or open complaints. It is not a churn probability.",
  "Next best actions":
    "Suggested follow-ups ranked by the next-best-action rules, each with its evidence. You decide; no action is a valid outcome.",
  "Product ideas":
    "Products this customer may be eligible for. Eligibility and suitability are deterministic checks; blocked ideas show why.",
  Needs: "Customer needs inferred by rules from their records. Confirm or dismiss each one; your decision is audited.",
  "Point in time":
    "Business date is what applied on that day; known at is what the platform knew then. Later corrections never change an earlier view.",
  "Relationship graph":
    "The customer's products, people and organisations from the Neo4j projection. Use lenses to highlight risk, opportunity or wealth, and select a node for details.",
  "Nodes (table view)": "The same graph as a table, for keyboard and screen-reader use.",
  Details: "Details of the selected node or relationship, and any insight that cites it.",
  Changes: "What changed between the two points in time you compared.",
  "Ask about this customer":
    "The assistant answers only from approved, read-only tools inside your permissions and cites the records it used. It declines predictions.",
  Try: "Example questions the assistant can answer from records.",

  // Wealth (illustrative)
  Consent: "Whether the customer agreed to optional wealth profiling. Without consent, wealth features stay off for them.",
  "Financial facts": "Income, expenses, assets and debts the customer reported or that were verified. Each fact keeps its source and status.",
  Goals: "The customer's own goals with amount, horizon and priority.",
  Questionnaire: "Validated risk questions. Answers measure willingness and knowledge; capacity comes from verified finances.",
  "Readiness to discuss investments":
    "Deterministic gates such as emergency reserve, debt and consent. If a gate fails, no investment discussion is suggested.",
  "Sector interests": "Sectors the customer said they are curious about. Interest is not a recommendation.",
  "Products and scenarios": "Side-by-side comparison of product types and constrained allocation scenarios. Illustrative only, never advice.",
  "Education and choices": "Neutral lessons with a knowledge check before and after, and the choice the customer made.",
  "Meeting plans": "Plans an RM prepares for a conversation. An adviser must approve before use.",
  "Erase wealth data": "Ask to erase this customer's optional wealth data. A compliance user other than you must approve.",

  // Health and governance
  Services: "Whether each local dependency answers its readiness check.",
  Pipeline: "The outbox events waiting for the worker to apply to the graph, and how far behind the projection is.",
  "Pending events": "Changes saved in PostgreSQL that the worker has not yet applied to the graph.",
  Quarantined: "Events that failed repeatedly and need an operator to look at them.",
  "Projection lag p50 / p95": "How long recent changes took to reach the graph: median and 95th percentile.",
  "Identity cases waiting": "Possible duplicate customers waiting for review or for an approved merge to be applied.",

  // Portfolio stats
  Attention: "Customers whose attention flag is raised. A prompt for review, not a probability.",
  "Service follow-ups": "Customers with at least one service action in their current snapshot.",
  "Open needs": "Needs inferred by rules that nobody has confirmed or dismissed yet.",
  "Who needs you first": "Customers with service actions, highest attention first.",

  "Attention mix": "How many customers in scope sit in each attention tier. Tiers are prompts for review, not probabilities.",
  "Open follow-ups by person": "Open and overdue follow-ups for each person in your branch, on one scale.",
  "By person": "Follow-up counts, recorded outcomes and usefulness feedback for each person.",
  Open: "Follow-ups someone is working on.",
  Overdue: "Open follow-ups past their due date.",
  "Awaiting approval": "Sales follow-ups waiting for a manager's approval. Nobody approves their own.",

  // Rule engines
  Opportunities: "Thresholds for product eligibility ideas, such as maturity windows and balance levels.",
  "Churn attention": "Thresholds for the attention flag, such as activity decline and complaint age.",
  "Next best action": "Weights and limits used to rank suggested follow-ups.",

  // Wealth tracking
  "Tracked portfolio":
    "Holdings built from an authorised broker feed: trades at average cost, dated prices, and the broker's own statement. Holdings without a fresh price are left out of the value and the total says so. Synthetic data only.",
  "Review questions":
    "Questions raised when a price crosses a customer's stated target, the broker statement differs from the trades, access ends, or approved research touches a holding. They are prompts for a conversation, never advice. Closing one needs an outcome; no action is a valid outcome.",
  "Price targets":
    "Prices the customer told you they care about. A question opens only when a fresh price crosses the target; a stale price never raises one.",
  "Monthly reviews":
    "A stored summary of a completed calendar month: opening and closing value, contributions, withdrawals, income and market change. It is marked partial when some holdings had no fresh price.",
  "Tracking health":
    "How tracking questions are handled across your scope: open cases, cases closed in the last 30 days, instruments whose price is stale, and broker deliveries held back because coverage was missing or ended.",
}

export function helpFor(title: unknown): string | undefined {
  return typeof title === "string" ? HELP[title] : undefined
}
