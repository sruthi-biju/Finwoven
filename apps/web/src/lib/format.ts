/** Money is stored in minor units with its ISO currency; format without floating-point maths. */
export function formatMoney(minor: number | null | undefined, currency: string): string {
  if (minor === null || minor === undefined) return "unknown"
  const digits = new Intl.NumberFormat("en-IN", { style: "currency", currency }).resolvedOptions()
    .maximumFractionDigits ?? 2
  const negative = minor < 0
  const abs = Math.abs(minor)
  const scale = 10 ** digits
  const whole = Math.trunc(abs / scale)
  const fraction = abs % scale
  const fmt = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency,
    minimumFractionDigits: 0,
    maximumFractionDigits: 0,
  })
  const head = fmt.format(whole)
  const text = digits > 0 ? `${head}.${String(fraction).padStart(digits, "0")}` : head
  return negative ? `-${text}` : text
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—"
  const d = new Date(value.length === 10 ? `${value}T00:00:00Z` : value)
  return new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" }).format(d)
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—"
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value))
}

const WORDS: Record<string, string> = { crm: "CRM", rm: "RM", nba: "Next best action", dob: "Date of birth" }

export function humanize(code: string | null | undefined): string {
  if (!code) return "—"
  if (code in WORDS) return WORDS[code] ?? code
  const text = code.replaceAll("_", " ")
  return text.charAt(0).toUpperCase() + text.slice(1)
}
