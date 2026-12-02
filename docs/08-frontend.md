# 8. Frontend

The frontend is a **Next.js 15 (App Router)** app written in TypeScript, styled with Tailwind v4 and Radix-based components, with Zustand for the little global state it needs. It contains no security logic; it displays what the API returns and triggers actions.

## How it talks to the backend

- **REST:** every call goes through `lib/api.ts`, which uses relative URLs (`/api/...`), sends cookies (`credentials: 'include'`), adds the `X-Requested-With: aegis` CSRF header, and turns error responses into an `ApiError` carrying the status and `detail` message.
- **The `/api` rewrite:** `next.config.js` proxies `/api/*` to the backend (`BACKEND_INTERNAL_URL`, default `http://backend:8000`, the Docker service name). The browser only ever talks to `localhost:3000`, so cookies are same-origin and CORS isn't involved.
- **WebSocket:** the dev server doesn't proxy WebSockets reliably, so the socket connects to the backend directly: `NEXT_PUBLIC_WS_URL`, or `NEXT_PUBLIC_API_URL` with `http` replaced by `ws`, or `ws://<current host>:8000`. Cookies are scoped to the host, not the port, so the session cookie is still sent, and the backend checks the page's `Origin`.

## Files

```text
frontend/
├── app/
│   ├── layout.tsx                 root layout; calls /api/auth/me once and fills the auth store
│   ├── page.tsx                   landing page; shows ?auth_error messages
│   └── dashboard/
│       ├── layout.tsx             sidebar, user card, sign out; sign-in prompt if logged out
│       ├── page.tsx               repository table, totals, status polling, delete
│       ├── import/page.tsx        GitHub repo picker
│       └── repo/[id]/page.tsx     the repository workspace (tabs below)
├── components/
│   ├── intelligence/
│   │   ├── FindingsPanel.tsx      filterable, expandable findings
│   │   ├── AttackPaths.tsx        route → … → sink chains
│   │   ├── GraphExplorer.tsx      React Flow + Dagre graph, details panel, blast radius
│   │   ├── CodeExplorer.tsx       file list + Monaco with annotations
│   │   ├── MonacoIntelligenceView.tsx  read-only editor with decorations
│   │   ├── PRAnalysisWorkspace.tsx     PR list, review results, post to GitHub
│   │   ├── SemanticSearch.tsx     natural-language search
│   │   ├── AnalysisHistoryTimeline.tsx previous analyses
│   │   └── SeverityBadge.tsx      severity badge, counts, status pill
│   └── ui/                        button, card, table, tabs, input… (shadcn style)
├── hooks/useAnalysisSocket.ts     WebSocket with reconnect/backoff
├── lib/
│   ├── api.ts                     typed API client
│   ├── types.ts                   shared TypeScript types
│   ├── severity.ts                colors and labels for severities and entity types
│   └── utils.ts                   cn() class-name helper
├── store/authStore.ts, repoStore.ts   Zustand stores
└── types/dagre.d.ts               typings for the dagre layout library
```

## Screens

### Dashboard (`/dashboard`)
Totals (repositories, critical, high), then a table with each repo's latest analysis status and severity counts, all from a single `GET /api/repos/imported`. While any analysis is pending or running, it re-polls every 5 seconds. A trash icon deletes a repo after confirmation.

### Import (`/dashboard/import`)
Lists `GET /api/repos/available` with search. Already-imported repos show a checkmark. **Import** sends only `full_name` and then opens the new repo's workspace, where the first scan is already running.

### Repository workspace (`/dashboard/repo/[id]`)
On load it fetches the repo details, the latest findings and the attack paths, and opens the WebSocket. Scan events update the progress card; a `completed` event reloads data and bumps a `reloadKey` that tells child components to refetch. PR events go to the PR tab.

| Tab | What it shows | Data source |
|---|---|---|
| **Findings** | Stats (entry points and how many are public, attack paths, files with incremental reuse, AI status), then findings filterable by severity and by source (graph rules / AI). Each expands to description, recommendation and a clickable location. | `/findings` |
| **Security graph** | The call graph laid out left-to-right with **Dagre**, colored by entity type; public routes have a red border. Toggles for functions/classes and isolated nodes. Clicking a node opens a panel with metadata, auth evidence, **Blast radius** (downstream) and **Who reaches this?** (upstream); the rest of the graph dims and the affected path animates. | `/graph`, `/blast-radius` |
| **Attack paths** | Each route → sink chain as clickable chips; clicking a chip opens that line in Code. | `/attack-paths` |
| **Code** | Files sorted by number of risky entities; **Monaco** shows the source with highlighted lines (red for sinks, public routes and secrets; green for security controls; blue otherwise) and hover explanations. | `/files`, `/file` |
| **PR reviews** | Open (or all) PRs, or a PR number typed in. Run or re-run a review, see live progress, the summary, impacted files, structural delta (new routes, auth changes), new attack paths and findings. **Post to PR** comments on GitHub after confirmation. | `/pulls`, `/pr/{n}/…` |
| **Semantic search** | A free-text query → ranked entities with code snippets. | `/search` |
| **History** | Timeline of all analyses; click a completed scan to view its findings. | repo details |

"Jump to code" works everywhere: findings, attack paths, graph nodes and search results call `openLocation(path, line)`, which switches to the Code tab and scrolls Monaco to that line.

## State management

- `authStore`: `user`, `isAuthenticated`, and `checked` (whether `/me` has answered yet, so logged-out users see a sign-in prompt instead of a flash of empty dashboard).
- `repoStore`: the imported repositories list.
- Everything else is local component state. The data is per-page, and refetching on `completed` events keeps it fresh without a global cache.

## Theming

`styles/globals.css` defines the full set of design tokens (`--background`, `--card`, `--muted`, `--primary`, `--destructive`, `--border`, `--ring`, `--radius`, …) for light and dark themes. The app runs in dark mode. Severity and entity colors are centralized in `lib/severity.ts`, so badges, graph nodes and legends always match.

Next: [9. Operations](09-operations.md)
