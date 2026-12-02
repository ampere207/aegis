'use client'
import React from 'react'
import { ArrowRight, Lock, Unlock } from 'lucide-react'
import { SeverityBadge } from './SeverityBadge'
import { ENTITY_COLORS } from '@/lib/severity'
import type { AttackPath } from '@/lib/types'

export default function AttackPaths({ paths, onOpenLocation }: { paths: AttackPath[]; onOpenLocation?: (path: string, line?: number) => void }) {
  if (!paths.length) {
    return <div className="text-center py-10 text-sm text-muted-foreground border border-dashed rounded-lg">No route reaches a dangerous sink. 🎉</div>
  }
  return (
    <div className="space-y-2">
      {paths.map((p, i) => (
        <div key={i} className="rounded-lg border border-border/60 bg-card/60 p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <SeverityBadge severity={p.severity} />
            <span className="text-xs text-muted-foreground flex items-center gap-1">
              {p.authenticated ? <Lock className="h-3 w-3 text-emerald-400" /> : <Unlock className="h-3 w-3 text-red-400" />}
              {p.authenticated ? 'authenticated entry point' : 'public entry point'} → {p.label}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {p.path.map((n, j) => (
              <React.Fragment key={n.id + j}>
                {j > 0 && <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" />}
                <button
                  onClick={() => onOpenLocation?.(n.file_path, n.line_start)}
                  title={`${n.file_path}:${n.line_start}`}
                  className="rounded-md border px-2 py-1 text-xs font-mono hover:brightness-125 transition"
                  style={{ borderColor: (ENTITY_COLORS[n.type] || '#475569') + '99', background: (ENTITY_COLORS[n.type] || '#475569') + '22' }}
                >
                  {n.name}
                </button>
              </React.Fragment>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}
