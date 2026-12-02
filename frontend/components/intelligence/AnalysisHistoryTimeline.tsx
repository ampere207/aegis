'use client'
import React from 'react'
import { format } from 'date-fns'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { SeverityCounts, StatusPill } from './SeverityBadge'
import type { AnalysisSummary } from '@/lib/types'
import { cn } from '@/lib/utils'

interface Props {
  analyses: AnalysisSummary[]
  selectedId?: number | null
  onSelect?: (a: AnalysisSummary) => void
}

const TYPE_LABEL: Record<string, string> = { FULL: 'Full scan', INCREMENTAL: 'Incremental scan', PR: 'PR review' }

export default function AnalysisHistoryTimeline({ analyses, selectedId, onSelect }: Props) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm font-medium">Analysis history</CardTitle>
      </CardHeader>
      <CardContent>
        {analyses.length === 0 ? (
          <p className="text-xs text-muted-foreground italic">No analyses yet.</p>
        ) : (
          <ol className="relative border-l border-border ml-2 space-y-4">
            {analyses.map((a) => (
              <li key={a.id} className="ml-4">
                <span
                  className={cn(
                    'absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border border-background',
                    a.status === 'completed' ? 'bg-emerald-500' : a.status === 'failed' ? 'bg-red-500' : 'bg-sky-400 animate-pulse',
                  )}
                />
                <button
                  disabled={!onSelect || a.status !== 'completed'}
                  onClick={() => onSelect?.(a)}
                  className={cn('w-full text-left rounded-md p-2 -m-2 transition-colors', onSelect && a.status === 'completed' && 'hover:bg-accent', selectedId === a.id && 'bg-accent')}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium">
                      {TYPE_LABEL[a.analysis_type] || a.analysis_type}
                      {a.pr_number ? ` #${a.pr_number}` : ''}
                    </span>
                    <StatusPill status={a.status} stage={a.stage} />
                  </div>
                  <time className="text-xs text-muted-foreground">
                    {a.created_at ? format(new Date(a.created_at + (a.created_at.endsWith('Z') ? '' : 'Z')), 'MMM d, yyyy · HH:mm') : ''}
                    {a.head_sha ? ` · ${a.head_sha.slice(0, 7)}` : ''}
                  </time>
                  {a.status === 'completed' && (
                    <div className="mt-1.5">
                      <SeverityCounts counts={a.finding_counts} compact />
                    </div>
                  )}
                  {a.status === 'failed' && a.error_message && <p className="text-xs text-red-400 mt-1 line-clamp-2">{a.error_message}</p>}
                </button>
              </li>
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  )
}
