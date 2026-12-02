'use client'
import React, { useState } from 'react'
import { Loader2, Search } from 'lucide-react'
import { api } from '@/lib/api'
import { ENTITY_COLORS, ENTITY_LABELS } from '@/lib/severity'

export default function SemanticSearch({ repoId, onOpenLocation }: { repoId: number; onOpenLocation?: (path: string, line?: number) => void }) {
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [data, setData] = useState<Awaited<ReturnType<typeof api.search>> | null>(null)

  const run = async (e: React.FormEvent) => {
    e.preventDefault()
    if (q.trim().length < 2) return
    setLoading(true)
    setError(null)
    try {
      setData(await api.search(repoId, q.trim()))
    } catch (err: any) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-4">
      <form onSubmit={run} className="flex gap-2">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder='Ask about the code, e.g. "where are passwords hashed?" or "shell commands built from input"'
            className="w-full bg-transparent border border-border rounded-md pl-9 pr-3 h-10 text-sm outline-none focus:border-primary"
          />
        </div>
        <button className="rounded-md bg-primary text-primary-foreground px-4 text-sm font-medium disabled:opacity-50" disabled={loading}>
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Search'}
        </button>
      </form>
      {error && <p className="text-sm text-red-400">{error}</p>}
      {data && (
        <div className="space-y-2">
          <p className="text-xs text-muted-foreground">{data.results.length} results{data.provider ? ` · embeddings: ${data.provider}` : ''}</p>
          {!data.provider && <p className="text-sm text-muted-foreground">Run a full scan first to build the semantic index.</p>}
          {data.results.map((r) => (
            <button key={r.id} onClick={() => onOpenLocation?.(r.file_path, r.line_start)} className="w-full text-left rounded-lg border border-border/60 bg-card/60 p-3 hover:border-primary/40">
              <div className="flex items-center gap-2 text-xs">
                <span className="h-2 w-2 rounded-sm" style={{ background: ENTITY_COLORS[r.type] || '#475569' }} />
                <span className="text-muted-foreground">{ENTITY_LABELS[r.type] || r.type}</span>
                <span className="font-mono font-semibold">{r.name}</span>
                <span className="ml-auto text-muted-foreground">{(r.score * 100).toFixed(0)}%</span>
              </div>
              <p className="text-xs font-mono text-primary mt-1">{r.file_path}:{r.line_start}</p>
              {r.snippet && <pre className="mt-2 text-[11px] text-muted-foreground whitespace-pre-wrap line-clamp-4 font-mono">{r.snippet}</pre>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
