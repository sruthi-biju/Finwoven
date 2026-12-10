# UI redesign plan: visual system, home page, sign-in and platform

Owner request (2026-12-10): fix the overall UI/UX and web design, using four reference images
(two dashboard variants in dark navy and light, a black trading dashboard, a black marketing
hero). Deliver a public home page with a log-in option, a redesigned sign-in page, then the
redesigned platform behind sign-in. Plan first, then execute without waiting.

Scope limits: presentation only. No change to business logic, API contracts, permissions,
generated client code, test ids or accessible names used by tests. The home page is static
marketing copy: it claims no customers, results or performance (the data is synthetic and wealth
guidance is illustrative). Wealth surfaces stay behind the `wealth` feature flag. No new
dependencies; no web fonts from a CDN (strict CSP, ADR-019); no inline style attributes.

Requirement IDs touched: UI-01 (Customer 360 usability), UI-02 (graph explorer), A11Y (WCAG 2.1
AA via the axe checks in e2e). Handbook §140 (dark/light Obsidian-inspired graph) is kept.

## 1. Visual system breakdown of the references

What the references share, and what we take from each. The references' names, logos, images
and copy are not used.

| Element | Dashboard A (navy dark + light) | Dashboard B (black trading) | Hero C (black marketing) | Finwoven choice |
|---|---|---|---|---|
| Surfaces | Deep navy page, slightly lighter navy cards; light variant is cool grey page, white cards | Pure black page, near-black bordered tiles | Black, glow behind subject | Navy family (A). Black is too harsh for long RM sessions and fights the graph colours. |
| Accent | Blue to indigo gradient, used sparingly (hero card, primary button, active chart) | Green/red only for gain/loss | Neon green glow and primary button | One accent: blue to indigo (A). Green/red only as status (B's discipline). Glow idea from C, recoloured blue. |
| Layout | Floating left sidebar of stacked cards: brand, greeting card with date and theme toggle, nav card, promo card at the bottom; content sits in one large rounded panel | Left nav, centre content, right summary rail | Full-bleed hero, pill nav top centre, one primary + one secondary button | Sidebar from A. Right rail from B only where pages already have a side panel (graph inspector, customer header). Hero from C on the home page. |
| Radius | Large (about 16 to 20 px) cards, 10 px buttons and chips | 12 to 16 px tiles | Pill nav, 10 px buttons | Cards 16 px (`rounded-2xl`), controls 10 px (`rounded-lg`), chips and segmented nav fully round. |
| Type | Bold greeting 24 to 28 px, card titles 16 to 18 px medium, big numbers 24 to 28 px, small 12 px meta | KPIs 32 to 40 px, light labels | Display headline 56 to 72 px, tight leading | Scale below. |
| Components | Stat chips (small rounded pills with icon + value), square icon button top right of each card, segmented light/dark toggle, active nav row as filled pill | Segmented range selector, "View all" links, list rows with icon tile | Pill segmented nav, glowing primary | Stat chip, card corner action, segmented toggle, pill tabs, icon tile. |
| States | Hover lightens surface; active nav filled; focus not shown | Selected segment filled white | Primary filled, secondary outlined | Every control gets hover, active/selected, focus-visible ring, disabled and loading. |

### 1.1 Palette (tokens in `apps/web/src/index.css`)

Dark (default look of the references), in OKLCH so contrast stays predictable:

| Token | Dark | Light | Use |
|---|---|---|---|
| `--background` | navy 0.16 / hue 265 | cool grey 0.97 / 255 | page |
| `--sidebar` | navy 0.14 | grey 0.955 | sidebar column behind the floating cards |
| `--card` | navy 0.205 | white | cards, panels |
| `--surface-2` (new) | navy 0.245 | grey 0.965 | inset rows, chips, table header, segmented track |
| `--border` | navy 0.30 | grey 0.91 | hairlines |
| `--primary` | blue-indigo 0.68 / 268 | blue-indigo 0.52 / 268 | buttons, links, active nav, focus ring |
| `--brand-from` / `--brand-to` (new) | blue 0.62/255 to indigo 0.55/280 | same, slightly lighter | gradient hero card, logo mark, home glow |
| `--success` / `--destructive` | green / red, used for gain/loss and status only | | |
| `--warning`, `--info` | amber, cyan-blue | | status only |

Contrast targets: body text and muted text at least 4.5:1 on card and background in both themes;
primary button text at least 4.5:1. The e2e axe checks enforce this on the sign-in page,
portfolio and health pages.

### 1.2 Type scale (system font stack, Inter first if installed; no font download)

| Step | Size / line height / weight | Where |
|---|---|---|
| Display | 48 to 64 px / 1.05 / 700, tracking tight | home hero |
| H1 | 28 px / 1.2 / 650 | page titles (`PageHeader`), customer name |
| H2 | 17 px / 1.3 / 600 | card and section titles |
| KPI | 30 px / 1.1 / 650, tabular numerals | `StatCard` values |
| Body | 14 px / 1.5 / 400 | default |
| Small | 12 px / 1.4 / 500 | meta, chips, table headers (uppercase, wide tracking) |

### 1.3 Grid and spacing

- 4 px base; card padding 20 px (p-5); gap between cards 16 px (gap-4) on dashboards, 24 px
  between page sections.
- App shell: 264 px floating sidebar (12 px outer margin), content panel with 16 px margin and
  24 to 32 px inner padding, max content width 1440 px.
- Dashboards use a 12-column grid at `lg`, collapsing to 2 then 1 column; KPI row is 4 across
  at `lg`, 2 across below.
- Home page: 1200 px container, 12 columns, hero copy spans 7 columns at `lg`.

### 1.4 Component states

| Component | Rest | Hover | Active / selected | Focus-visible | Disabled |
|---|---|---|---|---|---|
| Button primary | gradient-free solid `primary`, white text, soft shadow | `primary-hover` | pressed scale 0.98 | 3 px ring `ring/50` + offset | 50% opacity, no pointer |
| Button outline / secondary | `card` or `surface-2`, border | `surface-2` / accent | same | ring | 50% |
| Nav row | muted text | `surface-2` bg, foreground text | filled pill: `primary/12` bg, primary icon, foreground text, `aria-current` | ring | n/a |
| Pill tabs (customer sections) | muted text in a `surface-2` track | foreground | `card` pill with shadow | ring | n/a |
| Input / select / textarea | `card` bg, `input` border, 40 px tall | border darkens | n/a | ring + border `ring` | 50% |
| Card | `card`, hairline border, no shadow in dark, xs shadow in light | n/a (links: border `primary/40`) | n/a | ring on linked cards | n/a |
| Table row | transparent | `surface-2/60` | `surface-2` | ring on the row link | n/a |
| Chip (Badge) | rounded-full, tinted bg by tone | n/a | n/a | ring | n/a |

## 2. Where it applies (inventory from the Graphify graph and code search)

Found with the Graphify graph (`graph.json`, 73 web source files) and checked with grep. Pages
use the shared tokens and primitives heavily (213 uses of `text-muted-foreground`, 55 of
`border`), so most of the restyle lands through tokens and primitives.

1. Tokens and base: `src/index.css` (palette, surface-2, brand gradient, type helpers, form
   controls that are plain `<select>`/`<textarea>` in 15 files).
2. Primitives: `components/ui/button.tsx`, `card.tsx`, `badge.tsx`, `input.tsx`, `table.tsx`,
   `alert.tsx`.
3. Shared blocks: `components/common.tsx` (`PageHeader`, `StatCard`, `Section`, `EmptyState`,
   `ErrorState`, `LoadingBlock`, `AttentionBadge`), `PurposeSelect.tsx`.
4. App shell: `components/Layout.tsx` (floating sidebar with greeting card, segmented theme
   toggle, grouped nav, synthetic-data card; top bar inside the content panel; compact nav on
   small screens).
5. New public pages: `pages/HomePage.tsx` (new), `pages/LoginPage.tsx` (split layout), routes in
   `App.tsx`.
6. Page-level touches: `CustomerPage.tsx` (header card + pill tabs), `PortfolioPage.tsx`
   (hero summary card), `HealthPage.tsx`, graph canvas colours in
   `CustomerGraphCanvas.tsx` (selection colour follows the new primary; node palette kept,
   Obsidian look kept).
7. Every other page (customers list, actions, research, wealth tabs, review queues, rules,
   identity, team, gaps, erasure) inherits the system through 2 to 4 above; no logic edits.

## 3. Routes

| Path | Before | After |
|---|---|---|
| `/` | signed-in redirect to the role home | public home page (shows "Open workspace" when signed in) |
| `/login` | sign-in | redesigned sign-in, link back home; signed-in users go to `/app` |
| `/app` | (none) | signed-in redirect to the role home (portfolio, health or plan review) |
| unknown paths | `/` | `/` |
| all platform routes | unchanged | unchanged |

Sign-out still lands on `/login` (e2e relies on it). FastAPI's SPA fallback already serves
`index.html` for `/` and `/app`.

## 4. Home page content (static, honest)

Hero: "Every relationship, woven into one living picture." Primary button "Log in", secondary
"How it works" (anchor). Badges: "Synthetic data only", "Human review on every action". Feature
grid (six cards): Customer 360, living relationship graph, evidence-backed insights and actions,
governed assistant, wealth awareness (marked illustrative, behind a flag), privacy and audit.
How-it-works strip (ingest and resolve, project the graph, review with evidence). A product
illustration drawn with CSS shapes, labelled as an illustration, with no figures. Footer note:
research prototype on synthetic data; not financial advice.

## 5. Verification

- `npm run lint`, `npm run typecheck`, `npm test`, `npm run build` in `apps/web`.
- e2e (`playwright test`) needs PostgreSQL, Neo4j and seeded users; run in CI. Update the e2e for
  the new home route (home page loads, axe-clean, Log in link reaches sign-in).
- Screenshots in light and dark of home, sign-in, portfolio, customers list, customer overview,
  graph and health, saved to project files `ui-redesign/`.

## 6. Decision record

ADR-072 (proposed): public home route at `/`, platform entry at `/app`, and the visual system
above as the single source for tokens. Owner approval needed before it is marked accepted.

## 7. Round 2 (owner request 2026-12-10)

Asked: remove the sidebar "Synthetic data only" box; more smooth animation, imagery and symbols;
charts wherever they help; minimal scrollbars; an info icon with hover help on features; editing
of field data and thresholds based on the user's role (owner chose to include correction requests
for bank records).

- Motion: `animate-fade-up` / `animate-fade-in` utilities, staggered card grids, page fade on
  section change, floating chips and a pulse ring on the home illustration; all disabled under
  `prefers-reduced-motion`.
- Scrollbars: thin, token-coloured (`scrollbar-width: thin` plus WebKit rules).
- Help: `InfoTip` (button with `aria-label` "About X", tooltip on hover, focus or click, Escape
  closes) wired into `PageHeader`, `Section` and `StatCard` from one dictionary
  (`lib/help.ts`), so the text says what the feature does and how, without new claims.
- Charts (`components/charts.tsx`, SVG, no new dependency): `Donut` with legend and values,
  `BarList` with values, `AnimatedNumber` with the real value for screen readers.
- Editing: Rule sets "Edit thresholds" (users with rules:write) saves a draft for approval by a
  different compliance user; correction requests per ADR-073.
