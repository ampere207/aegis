import { sev, severityStyles, SEVERITY_ORDER } from '@/lib/severity'
import type { Severity } from '@/lib/types'
import { cn } from '@/lib/utils'

export function SeverityBadge({ severity, className }: { severity?: string | null; className?: string }) {
  const s = sev(severity)
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide', severityStyles[s].badge, className)}>
      <span className={cn('h-1.5 w-1.5 rounded-full', severityStyles[s].dot)} />
      {s}
    </span>
  )
}

export function SeverityCounts({ counts, compact = false }: { counts?: Partial<Record<Severity, number>>; compact?: boolean }) {
  const entries = SEVERITY_ORDER.filter((s) => counts && counts[s])
  if (!entries.length) return <span className="text-xs text-muted-foreground">No findings</span>
  return (
    <div className="flex flex-wrap gap-1.5">
      {entries.map((s) => (
        <span key={s} className={cn('inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium', severityStyles[s].badge)}>
          {counts![s]} {compact ? s[0].toUpperCase() : s}
        </span>
      ))}
    </div>
  )
}

export function StatusPill({ status, stage }: { status?: string; stage?: string | null }) {
  const styles: Record<string, string> = {
    completed: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30',
    running: 'bg-sky-500/10 text-sky-300 border-sky-500/30',
    pending: 'bg-slate-500/10 text-slate-300 border-slate-500/30',
    failed: 'bg-red-500/10 text-red-400 border-red-500/30',
  }
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize', styles[status || 'pending'] || styles.pending)}>
      {status === 'running' && <span className="h-1.5 w-1.5 rounded-full bg-sky-400 animate-pulse" />}
      {status === 'running' && stage ? stage : status || 'never analysed'}
    </span>
  )
}
