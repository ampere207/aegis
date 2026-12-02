import type { Severity } from './types'

export const SEVERITY_ORDER: Severity[] = ['critical', 'high', 'medium', 'low', 'info']

export const severityStyles: Record<Severity, { badge: string; dot: string; border: string; text: string }> = {
  critical: { badge: 'bg-red-500/15 text-red-400 border-red-500/30', dot: 'bg-red-500', border: 'border-l-red-500', text: 'text-red-400' },
  high: { badge: 'bg-orange-500/15 text-orange-400 border-orange-500/30', dot: 'bg-orange-500', border: 'border-l-orange-500', text: 'text-orange-400' },
  medium: { badge: 'bg-yellow-500/15 text-yellow-300 border-yellow-500/30', dot: 'bg-yellow-400', border: 'border-l-yellow-400', text: 'text-yellow-300' },
  low: { badge: 'bg-sky-500/15 text-sky-300 border-sky-500/30', dot: 'bg-sky-400', border: 'border-l-sky-400', text: 'text-sky-300' },
  info: { badge: 'bg-slate-500/15 text-slate-300 border-slate-500/30', dot: 'bg-slate-400', border: 'border-l-slate-400', text: 'text-slate-300' },
}

export function sev(s?: string | null): Severity {
  return (SEVERITY_ORDER as string[]).includes(s || '') ? (s as Severity) : 'info'
}

export const ENTITY_COLORS: Record<string, string> = {
  api_route: '#3b82f6',
  function: '#334155',
  class: '#475569',
  service_call: '#8b5cf6',
  database_operation: '#10b981',
  sensitive_operation: '#ef4444',
  security_control: '#14b8a6',
  security_issue: '#f59e0b',
  secret: '#ec4899',
}

export const ENTITY_LABELS: Record<string, string> = {
  api_route: 'Route',
  function: 'Function',
  class: 'Class',
  service_call: 'Outbound call',
  database_operation: 'Data store',
  sensitive_operation: 'Dangerous sink',
  security_control: 'Security control',
  security_issue: 'Weakness',
  secret: 'Secret',
}
