# Build Finwoven
Read this and inspect references/01 through 16 before editing. Integrate into the existing platform using its routes, framework, permissions and data layer. Preserve existing working flows. Rebuild every screen with semantic components. Keep references and preview out of the deployed bundle. Never use a screenshot as a UI layer. Treat depicted figures, names, permissions and dates as illustrative. Use existing verified values or clearly labelled local fixtures. Never seed live records from these images.

## Shared shell
Copy brand, icons, fonts, styles and art together preserving paths. Load styles/finwoven.css and apply fw to the root. See preview.html for examples. Use wordmark-light.svg on white, wordmark-dark.svg on pine, mark-light-32.png for favicon. Logo width 165px. Use inline SVG icons at 20px to inherit currentColor. Use person-01 for Ananya and person-03 for Meera in demo mode. Real accounts use authorized photos or initials.

At 1440px use a 72px header with search, notifications and avatar, 232px sidebar and 32px content inset. Use a single navigation model per role across all screens. Active link in mint. Headings 32px bold, section titles 20px, labels 13px. Collapse rail below 1024px and use a drawer below 760px. Stack columns on mobile, allow local table scrolling. Make rows keyboard accessible, label icons, restore focus after drawers close and respect reduced motion. Use 180ms transitions. Handle loading, empty, error, stale and permission-denied states.

## Screen map
01 Home • fw-hero with live white headline “See the whole relationship.” on left, 64px desktop. Link both calls to action to sign in. Feature icons layers, trend, shield.
02 Login • 46% fw-login panel with reverse logo. Right form max 420px. Password reveal, bank SSO, submission errors. Route by authenticated role.
03 RM home • clients, tasks, calendar cards link to filtered lists. Client row opens 04.
04 Customer 360 • profile, account totals, balance history and interaction timeline. Link to 09 and 11.
05 RM clients • secondary RM view with sortable client book and upcoming meetings.
06 Compliance • exception bars filter review queue. Review opens 13.
07 Main Manager • team filters, AUM trend, retention, reviews and authorized team drill-down.
08 Admin • connector status, failed imports and user counts link to 14–16.
09 Graph • render real nodes and links, separate effective and known dates, zoom, keyboard list alternative and evidence drawer.
10 Actions • filter by due date, select task, show evidence, complete or defer with feedback.
11 Wealth • goals, risk and reserve, allocation ring and scenario comparison. Submit for human review only. Render all charts from data with accessible values and tooltips.
12 Copilot • conversation with clickable dated sources and follow-ups. Respect access and indicate unavailable evidence.
13 Suitability • checklist, missing evidence and request changes. Block approval when incomplete.
14 Imports • separate bank and partner inputs, validation progress, quarantined rows and reconciliation.
15 Access • role and branch filters, invite, confirm permission changes.
16 Audit • time and event filters, read-only detail drawer with change history.

Check at 1440, 1024 and 390px. Verify keyboard flow and role restrictions. Use existing integrations. Clearly identify any unavailable backend features in the handoff.
