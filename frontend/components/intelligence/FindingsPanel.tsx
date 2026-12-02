'use client'
import React, { useMemo, useState } from 'react'
import { Bot, ChevronDown, ChevronRight, FileCode, ScanSearch } from 'lucide-react'
import { SeverityBadge } from './SeverityBadge'
import { SEVERITY_ORDER, sev, severityStyles } from '@/lib/severity'
import type { Finding, Severity } from '@/lib/types'
import { cn } from '@/lib/utils'

interface Props {
  findings: Finding[]
  onOpenLocation?: (path: string, line?: number | null) => void
  emptyText?: string
}

export default function FindingsPanel({ findings, onOpenLocation, emptyText = 'No findings.' }: Props) {
  const [severity, setSeverity] = useState<Severity | 'all'>('all')
  const [source, setSource] = useState<'all' | 'rules' | 'llm'>('all')
  const [open, setOpen] = useState<number | null>(0)

  const counts = useMemo(() => {
    const c: Partial<Record<Severity, number>> = {}
    findings.forEach((f) => (c[sev(f.severity)] = (c[sev(f.severity)] || 0) + 1))
    return c
  }, [findings])

  const visible = findings.filter((f) => (severity === 'all' || sev(f.severity) === severity) && (source === 'all' || f.source === source))

  if (!findings.length) {
    return <div className="text-center py-10 text-sm text-muted-foreground border border-dashed rounded-lg">{emptyText}</div>
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <FilterChip active={severity === 'all'} onClick={() => setSeverity('all')}>All {findings.length}</FilterChip>
        {SEVERITY_ORDER.filter((s) => counts[s]).map((s) => (
          <FilterChip key={s} active={severity === s} onClick={() => setSeverity(s)} className={severity === s ? severityStyles[s].badge : ''}>
            <span className={cn('h-1.5 w-1.5 rounded-full', severityStyles[s].dot)} /> {s} {counts[s]}
          </FilterChip>
        ))}
        <span className="mx-1 h-4 w-px bg-border" />
        <FilterChip active={source === 'all'} onClick={() => setSource('all')}>Any source</FilterChip>
        <FilterChip active={source === 'rules'} onClick={() => setSource('rules')}><ScanSearch className="h-3 w-3" /> Graph rules</FilterChip>
        <FilterChip active={source === 'llm'} onClick={() => setSource('llm')}><Bot className="h-3 w-3" /> AI reasoning</FilterChip>
      </div>

      <div className="space-y-2">
        {visible.map((f, i) => {
          const s = sev(f.severity)
          const expanded = open === i
          return (
            <div key={`${f.title}-${i}`} className={cn('rounded-lg border border-border/60 border-l-4 bg-card/60', severityStyles[s].border)}>
              <button className="w-full flex items-start gap-3 p-3 text-left" onClick={() => setOpen(expanded ? null : i)}>
                {expanded ? <ChevronDown className="h-4 w-4 mt-0.5 shrink-0" /> : <ChevronRight className="h-4 w-4 mt-0.5 shrink-0" />}
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <SeverityBadge severity={s} />
                    <span className="text-[10px] uppercase tracking-wide text-muted-foreground">{(f.type || '').replace(/_/g, ' ')}</span>
                    {f.source === 'llm' && <span className="text-[10px] flex items-center gap-1 text-violet-300"><Bot className="h-3 w-3" /> AI</span>}
                  </div>
                  <p className="font-medium text-sm mt-1">{f.title}</p>
                </div>
              </button>
              {expanded && (
                <div className="px-10 pb-4 space-y-3 text-sm">
                  <p className="text-muted-foreground leading-relaxed whitespace-pre-wrap">{f.description}</p>
                  {f.recommendation && (
                    <div className="rounded-md bg-emerald-500/5 border border-emerald-500/20 p-3">
                      <p className="text-xs font-semibold text-emerald-400 mb-1">Recommendation</p>
                      <p className="text-muted-foreground">{f.recommendation}</p>
                    </div>
                  )}
                  {f.file_path && (
                    <button
                      onClick={() => onOpenLocation?.(f.file_path!, f.line_start)}
                      className="inline-flex items-center gap-1.5 text-xs font-mono text-primary hover:underline disabled:no-underline disabled:text-muted-foreground"
                      disabled={!onOpenLocation}
                    >
                      <FileCode className="h-3.5 w-3.5" /> {f.file_path}{f.line_start ? `:${f.line_start}` : ''}
                    </button>
                  )}
                </div>
              )}
            </div>
          )
        })}
        {!visible.length && <p className="text-sm text-muted-foreground py-4 text-center">No findings match the filters.</p>}
      </div>
    </div>
  )
}

function FilterChip({ active, onClick, children, className }: { active: boolean; onClick: () => void; children: React.ReactNode; className?: string }) {
  return (
    <button
      onClick={onClick}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs capitalize transition-colors',
        active ? 'border-primary/50 bg-primary/10 text-foreground' : 'border-border text-muted-foreground hover:text-foreground',
        className,
      )}
    >
      {children}
    </button>
  )
}
