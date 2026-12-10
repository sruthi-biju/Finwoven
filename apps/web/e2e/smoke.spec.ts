import { readFileSync } from "node:fs"
import { resolve } from "node:path"

import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Page } from "@playwright/test"

// Demo users come from `python scripts/dev.py seed-users` (var/seed-users.txt, git-ignored).
// In CI every dependency must be up, so nothing here is skipped (FINWOVEN_E2E_REQUIRE_SERVICES=1).
const requireServices = process.env.FINWOVEN_E2E_REQUIRE_SERVICES === "1"

function demoPassword(username: string): string {
  const file = process.env.FINWOVEN_E2E_USERS_FILE ?? resolve(import.meta.dirname, "../../../var/seed-users.txt")
  for (const line of readFileSync(file, "utf-8").split(/\r?\n/)) {
    const [name, password] = line.split("\t")
    if (name === username && password) return password
  }
  throw new Error(`${username} not found in ${file}; run python scripts/dev.py seed-users`)
}

const cspViolations = new WeakMap<Page, string[]>()

test.beforeEach(async ({ page }) => {
  const found: string[] = []
  cspViolations.set(page, found)
  page.on("console", (msg) => {
    if (/Content Security Policy|Refused to/i.test(msg.text())) found.push(msg.text())
  })
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) => {
      console.error(`Refused to load (CSP ${e.violatedDirective}): ${e.blockedURI}`)
    })
  })
})

test.afterEach(({ page }) => {
  expect(cspViolations.get(page) ?? [], "no CSP violations").toEqual([])
})

async function expectNoAxeViolations(page: Page) {
  // Check the settled page: entrance animations fade content in from transparent, which axe
  // would otherwise measure mid-fade. Looping decorations (iterations: Infinity) never finish.
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((a) => a.effect?.getTiming().iterations !== Infinity)
        .map((a) => a.finished.catch(() => undefined)),
    ),
  )
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze()
  expect(results.violations.map((v) => `${v.id}: ${v.help}`)).toEqual([])
}

async function signIn(page: Page, username = "rm.demo", home: RegExp = /portfolio/i) {
  await page.goto("/login")
  await page.getByLabel("Username").fill(username)
  await page.getByLabel("Password").fill(demoPassword(username))
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("heading", { name: home, level: 1 })).toBeVisible()
}

test("public home page is accessible and leads to sign-in", async ({ page }) => {
  await page.goto("/")
  await expect(page.getByRole("heading", { level: 1, name: /see the whole relationship/i })).toBeVisible()
  await page.getByRole("button", { name: "Light theme" }).click()
  await expectNoAxeViolations(page)
  await page.getByRole("button", { name: "Dark theme" }).click()
  await expectNoAxeViolations(page)
  await page.getByRole("link", { name: "Explore workspace" }).click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole("heading", { name: "Sign in to Finwoven" })).toBeVisible()
  await expect(page.getByRole("button", { name: "Dark theme" })).toHaveAttribute("aria-pressed", "true")
  await page.reload()
  await expect(page.locator("html")).toHaveClass(/dark/)
  await expectNoAxeViolations(page)
})

test("home reveals charts on scroll and respects reduced motion", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 600 })
  await page.goto("/")
  const preview = page.getByRole("heading", { name: "Portfolio at a glance" })
  await expect(preview.locator("..")).not.toHaveAttribute("data-revealed")
  await preview.scrollIntoViewIfNeeded()
  await expect(preview.locator("..")).toHaveAttribute("data-revealed", "")
  await expect(page.getByRole("img", { name: "Illustrative service follow-ups completed per week" })).toBeVisible()
  await page.getByText("View chart values").click()
  await expect(page.getByText("Week 4", { exact: true })).toBeVisible()
  await page.emulateMedia({ reducedMotion: "reduce" })
  await expect(page.locator("canvas[data-ribbon-ready]")).toHaveCount(0)
  await expect(page.getByRole("heading", { name: "Security and oversight" })).toBeVisible()
})

test("sign-in fits compact screens without page scrolling", async ({ page }) => {
  await page.goto("/login")
  for (const [width, height] of [[1440, 900], [1024, 600], [390, 600], [844, 390]] as const) {
    await page.setViewportSize({ width, height })
    const fit = await page.evaluate(() => ({
      horizontal: document.documentElement.scrollWidth <= innerWidth,
      vertical: document.documentElement.scrollHeight <= innerHeight,
    }))
    expect(fit, `${width} × ${height}`).toEqual({ horizontal: true, vertical: true })
    await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeInViewport()
  }
})

test("login page is accessible and rejects a wrong password", async ({ page }) => {
  await page.goto("/login")
  await expect(page.getByRole("heading", { name: "Sign in to Finwoven" })).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByLabel("Username").fill("rm.demo")
  await page.getByLabel("Password").fill("definitely-not-the-password")
  await page.getByRole("button", { name: "Show characters" }).click()
  await expect(page.getByLabel("Password")).toHaveAttribute("type", "text")
  await page.getByRole("button", { name: "Hide characters" }).click()
  await expect(page.getByLabel("Password")).toHaveAttribute("type", "password")
  await page.getByRole("button", { name: "Sign in" }).click()
  await expect(page.getByRole("alert")).toBeVisible()
  await expect(page).toHaveURL(/\/login$/)
})

test("compact workspace navigation and customer search", async ({ page }) => {
  await signIn(page)
  await expect(page.getByText("Today's focus", { exact: true })).toBeVisible()
  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 844 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  const menu = page.getByRole("button", { name: "Open navigation" })
  await menu.click()
  const drawer = page.getByRole("dialog", { name: "Workspace navigation" })
  await expect(drawer.getByRole("link", { name: "Customers" })).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(drawer).not.toBeVisible()
  await expect(menu).toBeFocused()
  const search = page.getByRole("textbox", { name: "Find a customer" })
  await search.fill("first test query")
  await search.press("Enter")
  await expect(page.getByRole("textbox", { name: "Search by name or customer id" })).toHaveValue("first test query")
  await search.fill("second test query")
  await search.press("Enter")
  await expect(page).toHaveURL(/q=second\+test\+query/)
  await expect(page.getByRole("textbox", { name: "Search by name or customer id" })).toHaveValue("second test query")
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test("sign in, health, sign out", async ({ page, context }) => {
  await signIn(page)
  const cookies = await context.cookies()
  const session = cookies.find((c) => c.name.endsWith("finwoven_session"))
  expect(session?.httpOnly).toBe(true)
  expect(session?.sameSite).toBe("Strict")

  await expectNoAxeViolations(page) // portfolio home
  await page.getByRole("link", { name: "System health" }).first().click()
  await expect(page.getByRole("heading", { name: "System health" })).toBeVisible()
  const state = page.getByTestId("health-state")
  await expect(state).not.toHaveAttribute("data-state", "loading")
  if (requireServices) await expect(state).toHaveAttribute("data-state", "ready")
  await expectNoAxeViolations(page)

  await page.getByRole("button", { name: "Sign out" }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.goto("/customers")
  await expect(page).toHaveURL(/\/login$/)
})

test("customer list, Customer 360 and insights", async ({ page }) => {
  await signIn(page)
  await page.getByRole("link", { name: "Customers" }).first().click()
  await expect(page.getByRole("heading", { name: "Customers", level: 1 })).toBeVisible()
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  if (!requireServices) {
    test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  }
  await expectNoAxeViolations(page)
  const href = (await customers.first().getAttribute("href")) ?? ""
  const id = decodeURIComponent(href.split("/").pop() ?? "")
  // Search by customer id narrows the list to that customer.
  await page.getByLabel("Search by name or customer id").fill(id)
  await expect(page).toHaveURL(/q=/)
  await expect(customers).toHaveCount(1)
  await expect(customers.first()).toContainText(id)

  await customers.first().click()
  await expect(page.getByRole("heading", { name: "Totals by currency" })).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByRole("link", { name: "Insights and actions" }).click()
  // The worker computes insights after start-up; allow for that.
  await expect(async () => {
    await page.reload()
    await expect(page.getByRole("heading", { name: "Next best actions" })).toBeVisible({ timeout: 3_000 })
  }).toPass({ timeout: 60_000 })
  await expect(page.getByText(/No action: a valid outcome/)).toBeVisible()
  await expectNoAxeViolations(page)

  // Recording "no action" is always possible and lands in the queue as a closed follow-up.
  await page.getByRole("button", { name: "Record no action" }).click()
  const dialog = page.getByRole("dialog", { name: "Record no action" })
  await expect(dialog).toBeVisible()
  await expectNoAxeViolations(page)
  await dialog.getByRole("button", { name: "Record no action" }).click()
  await expect(dialog).toBeHidden()
  await page.getByRole("link", { name: "Action queue" }).click()
  await page.getByRole("tab", { name: "Closed" }).click()
  await expect(page.getByTestId("action-table").getByText(id).first()).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByRole("button", { name: /^Useful:/ }).first().click()
  await expect(page.getByText("Marked useful").first()).toBeVisible()
})

test("customer graph and table come from the live projection", async ({ page }) => {
  await signIn(page)
  await page.goto("/customers")
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  if (!requireServices) {
    test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  }
  await customers.first().click()
  await page.getByRole("link", { name: "Relationship graph" }).click()
  // The worker projects seeded customers asynchronously; allow for projection lag.
  await expect(async () => {
    await page.reload()
    await expect(page.getByRole("img", { name: /^Graph of / })).toBeVisible({ timeout: 3_000 })
  }).toPass({ timeout: 30_000 })
  const table = page.getByTestId("graph-table")
  await expect(table).toBeVisible()
  await expect(table.getByRole("row")).not.toHaveCount(0)
  await expect(page.getByRole("list", { name: "Legend" })).toBeVisible()
  await table.getByRole("button").first().click()
  await expect(page.getByRole("button", { name: "Clear selection" })).toBeVisible()
  await page.getByRole("radio", { name: "Risk and service" }).click()
  await expect(page.getByRole("radio", { name: "Risk and service" })).toHaveAttribute("aria-checked", "true")
  await expectNoAxeViolations(page)
})

test("assistant answers from cited records and declines predictions", async ({ page }) => {
  await signIn(page)
  await page.goto("/customers")
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  if (!requireServices) {
    test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  }
  await customers.first().click()
  await page.getByRole("link", { name: "Ask" }).click()
  await page.getByRole("button", { name: "Brief me for a meeting" }).click()
  await expect(page.getByText("Facts from records").or(page.getByText("Not answered"))).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByLabel("Question").fill("Will this customer leave next month?")
  await page.getByRole("button", { name: "Ask", exact: true }).click()
  await expect(page.getByText("I cannot predict what a customer will do.", { exact: false })).toBeVisible()
})

test("manager team, compliance identity and rule review, operator pipeline", async ({ page }) => {
  await signIn(page, "manager.demo")
  await page.getByRole("link", { name: "Customers" }).first().click()
  const download = page.waitForEvent("download")
  await page.getByRole("link", { name: "Export CSV" }).click()
  const file = await download
  expect(file.suggestedFilename()).toMatch(/^finwoven-customers-.*\.csv$/)
  await page.getByRole("link", { name: "Team", exact: true }).first().click()
  await expect(page.getByRole("heading", { name: "Team", level: 1 })).toBeVisible()
  await expect(page.getByRole("radio", { name: "90 days" })).toHaveAttribute("aria-checked", "true")
  await page.getByRole("radio", { name: "30 days" }).click()
  await expect(page).toHaveURL(/window=30/)
  await expect(page.getByText(/not measure performance/).or(page.getByText("No follow-ups yet"))).toBeVisible()
  await expectNoAxeViolations(page)
  // Relationship managers and managers have no identity or rule screens.
  await expect(page.getByRole("link", { name: "Identity review" })).toHaveCount(0)
  await page.getByRole("button", { name: "Sign out" }).click()

  await signIn(page, "compliance.demo")
  await page.getByRole("link", { name: "Identity review" }).first().click()
  await expect(page.getByRole("heading", { name: "Identity review", level: 1 })).toBeVisible()
  await expect(page.getByTestId("identity-cases").or(page.getByText("No cases"))).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByRole("tab", { name: "Merges" }).click()
  await expect(page.getByTestId("merge-table").or(page.getByText("No merges"))).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByRole("link", { name: "Customers" }).first().click()
  await expect(page.getByRole("link", { name: "Export CSV" })).toHaveCount(0)
  await page.getByRole("link", { name: "Rule sets" }).first().click()
  await expect(page.getByRole("heading", { name: "Rule sets", level: 1 })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Churn attention" })).toBeVisible()
  await expect(page.getByText("Illustrative seed").first()).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByRole("button", { name: "Sign out" }).click()

  await signIn(page, "admin.demo", /System health/)
  await expect(page.getByTestId("pipeline-health")).toBeVisible()
  await expectNoAxeViolations(page)
  await page.getByRole("link", { name: "Assistant gaps" }).first().click()
  await expect(page.getByRole("heading", { name: "Assistant gaps", level: 1 })).toBeVisible()
  await expect(page.getByTestId("gap-table").or(page.getByText("No gaps"))).toBeVisible()
  await expectNoAxeViolations(page)
  await expect(page.getByRole("link", { name: "Customers" })).toHaveCount(0)
})

test("wealth tab: fact-find, goal and readiness gates (when wealth is on)", async ({ page }) => {
  await signIn(page)
  await page.getByRole("link", { name: "Customers" }).first().click()
  await expect(page.getByRole("heading", { name: "Customers", level: 1 })).toBeVisible()
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  await customers.first().click()
  await expect(page.getByRole("heading", { name: "Totals by currency" })).toBeVisible()
  const wealth = page.getByRole("link", { name: "Wealth", exact: true })
  test.skip((await wealth.count()) === 0, "FINWOVEN_FEATURE_WEALTH is off")
  await wealth.click()
  await expect(page.getByRole("heading", { name: "Readiness to discuss investments" })).toBeVisible()
  await expectNoAxeViolations(page)

  await page.getByRole("button", { name: "Add goal" }).click()
  const dialog = page.getByRole("dialog", { name: "Add a goal" })
  await expect(dialog).toBeVisible()
  await expectNoAxeViolations(page)
  const label = `E2E goal ${String(Date.now())}`
  await dialog.getByLabel("Short label").fill(label)
  await dialog.getByLabel("Target amount").fill("500000")
  await dialog.getByLabel("Target date").fill(`${String(new Date().getUTCFullYear() + 5)}-06-30`)
  await dialog.getByRole("button", { name: "Add goal" }).click()
  await expect(dialog).toBeHidden()
  await expect(page.getByText(label, { exact: true }).first()).toBeVisible()

  await page.getByRole("button", { name: "Run readiness check" }).click()
  await expect(page.getByRole("list", { name: "Product families" })).toBeVisible()
  await expect(page.getByText(/Readiness gates for a conversation, not advice/)).toBeVisible()
  // Pre-IPO stays research-only whatever the profile says.
  await expect(page.getByRole("list", { name: "Product families" }).getByText("Research only")).toBeVisible()
  await expectNoAxeViolations(page)

  await page.getByRole("button", { name: "Record answers" }).click()
  const q = page.getByRole("dialog", { name: "Risk and knowledge questionnaire" })
  await expect(q.getByText(/illustrative, not validated/)).toBeVisible()
  await expectNoAxeViolations(page)
  await q.getByRole("button", { name: "Cancel" }).click()
  await expect(q).toBeHidden()
})

test("wealth tab: sector interest, product comparison and scenario (when wealth is on)", async ({ page }) => {
  await signIn(page)
  await page.getByRole("link", { name: "Customers" }).first().click()
  await expect(page.getByRole("heading", { name: "Customers", level: 1 })).toBeVisible()
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  await customers.first().click()
  await expect(page.getByRole("heading", { name: "Totals by currency" })).toBeVisible()
  const wealth = page.getByRole("link", { name: "Wealth", exact: true })
  test.skip((await wealth.count()) === 0, "FINWOVEN_FEATURE_WEALTH is off")
  await wealth.click()
  await expect(page.getByRole("heading", { name: "Sector interests" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Products and scenarios" })).toBeVisible()

  await page.getByRole("button", { name: "Record interest" }).click()
  const dialog = page.getByRole("dialog", { name: "Record sector interest" })
  await expect(dialog.getByText(/never makes a product eligible/)).toBeVisible()
  await expectNoAxeViolations(page)
  await dialog.getByRole("button", { name: "Cancel" }).click()
  await expect(dialog).toBeHidden()

  const amount = page.getByLabel(/Amount to explore/)
  test.skip((await amount.count()) === 0, "customer has no active goal")
  await expect(page.getByRole("region", { name: "Product comparison" })).toBeVisible()
  await expectNoAxeViolations(page)
  await amount.fill("1000")
  await page.getByRole("button", { name: "Run scenario" }).click()
  // Whatever the profile, the result is labelled and keeps the no-new-investment alternative.
  await expect(page.getByText(/Illustrative scenario from policy assumptions/)).toBeVisible()
  await expect(page.getByText("No new investment", { exact: true })).toBeVisible()
  await expectNoAxeViolations(page)
})

test("wealth tab: education, knowledge check, choice and awareness (when wealth is on)", async ({ page }) => {
  await signIn(page)
  await page.getByRole("link", { name: "Customers" }).first().click()
  await expect(page.getByRole("heading", { name: "Customers", level: 1 })).toBeVisible()
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  await customers.first().click()
  await expect(page.getByRole("heading", { name: "Totals by currency" })).toBeVisible()
  const wealth = page.getByRole("link", { name: "Wealth", exact: true })
  test.skip((await wealth.count()) === 0, "FINWOVEN_FEATURE_WEALTH is off")
  await wealth.click()
  await expect(page.getByRole("heading", { name: "Education and choices" })).toBeVisible()
  const check = page.getByRole("button", { name: "Record knowledge check" })
  if ((await check.count()) > 0) {
    await check.click()
    const dialog = page.getByRole("dialog", { name: "Record a knowledge check" })
    await expect(dialog.getByText(/Skipped questions are not counted as wrong/)).toBeVisible()
    await expectNoAxeViolations(page)
    await dialog.getByRole("button", { name: "Cancel" }).click()
    await expect(dialog).toBeHidden()
  }
  const choice = page.getByRole("button", { name: "Record choice" })
  if ((await choice.count()) > 0) {
    await choice.click()
    const dialog = page.getByRole("dialog", { name: "Record the customer's choice" })
    await expect(dialog.getByText("No action for now")).toBeVisible()
    // Nothing is recorded until the customer confirms it is their own decision.
    await expect(dialog.getByRole("button", { name: "Record choice" })).toBeDisabled()
    await dialog.getByLabel(/their own decision/).check()
    await dialog.getByRole("button", { name: "Record choice" }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByText("No action for now").first()).toBeVisible()
  }
  await expectNoAxeViolations(page)

  await page.getByRole("link", { name: "Awareness" }).first().click()
  await expect(page.getByRole("heading", { name: "Awareness and informed choices", level: 1 })).toBeVisible()
  await expect(page.getByText(/not evidence that education caused any change/)).toBeVisible()
  await expectNoAxeViolations(page)
})

test("sector research hub and compliance research review (when wealth is on)", async ({ page }) => {
  await signIn(page)
  const research = page.getByRole("link", { name: "Sector research" }).first()
  test.skip((await research.count()) === 0, "FINWOVEN_FEATURE_WEALTH is off")
  await research.click()
  await expect(page.getByRole("heading", { name: "Sector research", level: 1 })).toBeVisible()
  const sectors = page.getByRole("navigation", { name: "Sectors" }).getByRole("link")
  await expect(sectors.first().or(page.getByText("No research loaded"))).toBeVisible()
  test.skip((await sectors.count()) === 0, "no research loaded (run dev.py seed with wealth on)")
  await sectors.first().click()
  await expect(page.getByRole("heading", { name: "Historical data" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Forecasts" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Public sentiment" })).toBeVisible()
  await expect(page.getByText("Synthetic research fixture").first()).toBeVisible()
  await expect(page.getByText(/not advice/i).first()).toBeVisible()
  await expectNoAxeViolations(page)
  // Replaying an earlier business date keeps the page on the same sector.
  await page.getByLabel("Business date").fill("2025-01-31")
  await page.getByRole("button", { name: "Replay" }).click()
  await expect(page).toHaveURL(/valid_at=2025-01-31/)
  await expect(page.getByText(/Business date 31 Jan 2025/)).toBeVisible()
  // Relationship managers do not review research.
  await expect(page.getByRole("link", { name: "Research review" })).toHaveCount(0)
  await page.getByRole("button", { name: "Sign out" }).click()

  await signIn(page, "compliance.demo")
  await page.getByRole("link", { name: "Research review" }).first().click()
  await expect(page.getByRole("heading", { name: "Research review", level: 1 })).toBeVisible()
  await expect(page.getByRole("table", { name: "Research sources" })).toBeVisible()
  await expect(page.getByTestId("research-review-table").or(page.getByText("Nothing to review"))).toBeVisible()
  await expectNoAxeViolations(page)
  const approve = page.getByRole("button", { name: /^Approve / })
  if ((await approve.count()) > 0) {
    await approve.first().click()
    const dialog = page.getByRole("dialog", { name: "Approve market event" })
    await expect(dialog).toBeVisible()
    await expectNoAxeViolations(page)
    await dialog.getByRole("button", { name: "Cancel" }).click()
    await expect(dialog).toBeHidden()
  }
})

test("meeting plans on the wealth tab and the adviser review queue (when wealth is on)", async ({ page }) => {
  await signIn(page)
  await page.getByRole("link", { name: "Customers" }).first().click()
  await expect(page.getByRole("heading", { name: "Customers", level: 1 })).toBeVisible()
  const customers = page.getByRole("table", { name: "Synthetic customers" }).getByRole("link")
  await expect(customers.first().or(page.getByText("No synthetic customers yet"))).toBeVisible()
  test.skip((await customers.count()) === 0, "no seeded customers (run dev.py seed)")
  await customers.first().click()
  await expect(page.getByRole("heading", { name: "Totals by currency" })).toBeVisible()
  const wealth = page.getByRole("link", { name: "Wealth", exact: true })
  test.skip((await wealth.count()) === 0, "FINWOVEN_FEATURE_WEALTH is off")
  await wealth.click()
  await expect(page.getByRole("heading", { name: "Meeting plans" })).toBeVisible()
  await page.getByRole("button", { name: "Build plan" }).click()
  const dialog = page.getByRole("dialog", { name: "Build a meeting plan" })
  await expect(dialog.getByText(/An adviser must approve it/)).toBeVisible()
  await expectNoAxeViolations(page)
  await dialog.getByRole("button", { name: "Cancel" }).click()
  await expect(dialog).toBeHidden()

  // The adviser lands on the review queue; RMs have no such page.
  await expect(page.getByRole("link", { name: "Plan review" })).toHaveCount(0)
  await page.context().clearCookies()
  await signIn(page, "adviser.demo", /plan review/i)
  await expect(page.getByText(/You cannot review a plan you wrote/)).toBeVisible()
  await expectNoAxeViolations(page)
})
