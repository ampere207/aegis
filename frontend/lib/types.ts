export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'info'

export interface User {
  id: number
  login: string
  name?: string | null
  email?: string | null
  avatar_url?: string | null
}

export interface AnalysisSummary {
  id: number
  status: 'pending' | 'running' | 'completed' | 'failed'
  analysis_type: 'FULL' | 'INCREMENTAL' | 'PR' | string
  pr_number?: number | null
  stage?: string | null
  progress?: number | null
  error_message?: string | null
  head_sha?: string | null
  created_at?: string | null
  started_at?: string | null
  completed_at?: string | null
  finding_counts: Partial<Record<Severity, number>>
}

export interface Repo {
  id: number
  owner: string
  name: string
  full_name: string
  html_url: string
  description?: string | null
  visibility?: string | null
  default_branch?: string | null
  latest_analysis?: AnalysisSummary | null
}

export interface RepoDetails extends Repo {
  last_commit_sha?: string | null
  analyses: AnalysisSummary[]
}

export interface AvailableRepo extends Repo {
  imported: boolean
  private?: boolean
  language?: string | null
  pushed_at?: string | null
}

export interface Finding {
  id?: number
  title: string
  description: string
  severity: Severity
  type?: string | null
  source?: 'rules' | 'llm' | string | null
  file_path?: string | null
  line_start?: number | null
  recommendation?: string | null
}

export interface PathNode {
  id: string
  name: string
  type: string
  file_path: string
  line_start: number
}

export interface AttackPath {
  source: PathNode
  sink: PathNode
  authenticated: boolean
  severity: Severity
  label: string
  category?: string | null
  path: PathNode[]
}

export interface FindingsResponse {
  analysis: AnalysisSummary | null
  summary: Record<string, any>
  findings: Finding[]
}

export interface GraphNode {
  id: string
  entity_id: string
  label: string
  type: string
  file_path: string
  line_start?: number
  line_end?: number
  metadata: Record<string, any>
  distance?: number
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  label: string
  reason?: string
}

export interface PullRequestInfo {
  number: number
  title: string
  state: string
  author?: string
  html_url: string
  head_ref: string
  base_ref: string
  head_sha: string
  updated_at?: string
  draft?: boolean
  latest_analysis?: AnalysisSummary | null
}

export interface Entity {
  id: string
  name: string
  type: string
  file_path: string
  line_start: number
  line_end: number
  metadata: Record<string, any>
}

export interface AnalysisEvent {
  type: 'progress' | 'completed' | 'failed' | 'snapshot'
  stage: string
  message?: string
  progress?: number
  analysis_id?: number
  analysis_type?: string
  pr_number?: number | null
  repo_id?: number
  findings?: Finding[]
  impacted_files?: string[]
  summary?: Record<string, any>
}
