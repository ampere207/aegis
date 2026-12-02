// Thin API client. All requests go through the Next.js /api rewrite (same origin), carry the session
// cookie, and send the X-Requested-With header the backend requires on state-changing requests (CSRF).
import type {
  AttackPath, AvailableRepo, FindingsResponse, GraphEdge, GraphNode, PullRequestInfo, Repo, RepoDetails, User, Entity,
} from './types'

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: 'include',
    headers: {
      'X-Requested-With': 'aegis',
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init.headers || {}),
    },
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body)
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, detail || `Request failed (${res.status})`)
  }
  return res.json() as Promise<T>
}

const get = <T>(path: string) => request<T>(path)
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

export const api = {
  me: () => get<{ authenticated: boolean; user?: User }>('/api/auth/me'),
  logout: () => post<{ status: string }>('/api/auth/logout'),

  availableRepos: (q?: string) => get<AvailableRepo[]>(`/api/repos/available${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  importedRepos: () => get<Repo[]>('/api/repos/imported'),
  importRepo: (full_name: string) => post<{ repo_id: number; analysis_id: number }>('/api/repos/import', { full_name }),
  deleteRepo: (id: number) => request<{ status: string }>(`/api/repos/${id}`, { method: 'DELETE' }),

  repo: (id: number) => get<RepoDetails>(`/api/repos/${id}`),
  analyze: (id: number) => post<{ analysis_id: number }>(`/api/repos/${id}/analyze`),
  findings: (id: number, analysisId?: number) =>
    get<FindingsResponse>(`/api/repos/${id}/findings${analysisId ? `?analysis_id=${analysisId}` : ''}`),
  analysis: (id: number, analysisId: number) =>
    get<FindingsResponse['analysis'] & { summary: Record<string, any>; findings: FindingsResponse['findings'] }>(
      `/api/repos/${id}/analyses/${analysisId}`,
    ),

  graph: (id: number, includeFunctions = true) =>
    get<{ nodes: GraphNode[]; edges: GraphEdge[]; source: string }>(`/api/repos/${id}/graph?include_functions=${includeFunctions}`),
  blastRadius: (id: number, nodeId: string, direction: 'downstream' | 'upstream' = 'downstream', depth = 3) =>
    get<{ affected_nodes: GraphNode[] }>(
      `/api/repos/${id}/blast-radius/${encodeURIComponent(nodeId)}?direction=${direction}&depth=${depth}`,
    ),
  attackPaths: (id: number) => get<{ paths: AttackPath[]; source: string }>(`/api/repos/${id}/attack-paths`),

  files: (id: number) => get<{ path: string; language: string; entities: number; risky_entities: number }[]>(`/api/repos/${id}/files`),
  file: (id: number, path: string) =>
    get<{ path: string; language: string | null; content: string; entities: Entity[] }>(
      `/api/repos/${id}/file?path=${encodeURIComponent(path)}`,
    ),
  search: (id: number, q: string) =>
    get<{ query: string; provider: string | null; results: (Entity & { score: number; snippet?: string })[] }>(
      `/api/repos/${id}/search?q=${encodeURIComponent(q)}`,
    ),

  pulls: (id: number, state = 'open') => get<PullRequestInfo[]>(`/api/repos/${id}/pulls?state=${state}`),
  analyzePR: (id: number, pr: number) => post<{ analysis_id: number }>(`/api/repos/${id}/pr/${pr}/analyze`),
  prAnalysis: (id: number, pr: number) => get<FindingsResponse>(`/api/repos/${id}/pr/${pr}/analysis`),
  commentOnPR: (id: number, pr: number, analysisId?: number) =>
    post<{ html_url: string }>(`/api/repos/${id}/pr/${pr}/comment`, { analysis_id: analysisId }),
}

export function wsUrl(path: string): string {
  const configured = process.env.NEXT_PUBLIC_WS_URL
  if (configured) return configured.replace(/\/$/, '') + path
  const apiUrl = process.env.NEXT_PUBLIC_API_URL
  if (apiUrl) return apiUrl.replace(/^http/, 'ws').replace(/\/$/, '') + path
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${window.location.hostname}:8000${path}`
}
