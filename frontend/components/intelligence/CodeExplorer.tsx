'use client'
import React, { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, FileCode, Loader2, Search } from 'lucide-react'
import MonacoIntelligenceView, { Annotation } from './MonacoIntelligenceView'
import { api } from '@/lib/api'
import { ENTITY_COLORS, ENTITY_LABELS } from '@/lib/severity'
import type { Entity } from '@/lib/types'
import { cn } from '@/lib/utils'

interface Props {
  repoId: number
  reloadKey?: number
  target?: { path: string; line?: number | null; nonce: number } | null
}

const RISKY = new Set(['sensitive_operation', 'database_operation', 'secret', 'security_issue'])

function toAnnotation(e: Entity): Annotation | null {
  const m = e.metadata || {}
  if (e.type === 'function' || e.type === 'class' || e.type === 'logic_block') return null
  let message = `**${ENTITY_LABELS[e.type] || e.type}** \`${e.name}\``
  if (e.type === 'api_route') message += m.auth_required ? `\n\n🔒 ${m.auth_evidence}` : `\n\n🔓 **No authentication detected** (${m.auth_evidence})`
  if (m.category) message += `\n\ncategory: ${m.category}`
  if (m.dynamic_query) message += `\n\n⚠️ Query built with string interpolation`
  if (m.preview) message += `\n\nvalue: ${m.preview}`
  const type: Annotation['type'] = RISKY.has(e.type) || (e.type === 'api_route' && !m.auth_required) ? 'security' : e.type === 'security_control' ? 'auth' : 'api'
  return { line: e.line_start, endLine: e.type === 'api_route' ? e.line_start : e.line_end, message, type }
}

export default function CodeExplorer({ repoId, reloadKey, target }: Props) {
  const [files, setFiles] = useState<{ path: string; language: string; entities: number; risky_entities: number }[]>([])
  const [filter, setFilter] = useState('')
  const [path, setPath] = useState<string | null>(null)
  const [revealLine, setRevealLine] = useState<number | null>(null)
  const [file, setFile] = useState<{ content: string; language: string | null; entities: Entity[] } | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.files(repoId).then((f) => setFiles([...f].sort((a, b) => b.risky_entities - a.risky_entities || a.path.localeCompare(b.path)))).catch(() => setFiles([]))
  }, [repoId, reloadKey])

  useEffect(() => {
    if (target) {
      setPath(target.path)
      setRevealLine(target.line || null)
    }
  }, [target])

  useEffect(() => {
    if (!path) return
    setLoading(true)
    setError(null)
    api
      .file(repoId, path)
      .then((f) => setFile({ content: f.content, language: f.language, entities: f.entities }))
      .catch((e) => {
        setFile(null)
        setError(e.message)
      })
      .finally(() => setLoading(false))
  }, [repoId, path, reloadKey])

  const annotations = useMemo(() => (file?.entities || []).map(toAnnotation).filter(Boolean) as Annotation[], [file])
  const shown = files.filter((f) => f.path.toLowerCase().includes(filter.toLowerCase()))

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[300px_1fr] gap-4">
      <div className="border border-border rounded-xl overflow-hidden flex flex-col h-[640px]">
        <div className="p-2 border-b border-border relative">
          <Search className="absolute left-4 top-4 h-3.5 w-3.5 text-muted-foreground" />
          <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter files" className="w-full bg-transparent border border-border rounded-md pl-7 pr-2 py-1.5 text-xs outline-none focus:border-primary" />
        </div>
        <ul className="overflow-y-auto flex-1 text-xs">
          {shown.map((f) => (
            <li key={f.path}>
              <button
                onClick={() => {
                  setPath(f.path)
                  setRevealLine(null)
                }}
                className={cn('w-full flex items-center gap-2 px-3 py-1.5 text-left hover:bg-accent', path === f.path && 'bg-primary/10 text-primary')}
              >
                <FileCode className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="truncate font-mono" title={f.path}>{f.path}</span>
                {f.risky_entities > 0 && (
                  <span className="ml-auto flex items-center gap-0.5 text-orange-400"><AlertTriangle className="h-3 w-3" />{f.risky_entities}</span>
                )}
              </button>
            </li>
          ))}
          {!shown.length && <li className="p-4 text-muted-foreground">No analysed files yet.</li>}
        </ul>
      </div>
      <div className="space-y-2">
        {path && (
          <div className="flex items-center justify-between text-xs">
            <span className="font-mono text-muted-foreground">{path}</span>
            <span className="flex gap-3">
              {Object.entries(
                (file?.entities || []).reduce<Record<string, number>>((acc, e) => ((acc[e.type] = (acc[e.type] || 0) + 1), acc), {}),
              )
                .filter(([t]) => ENTITY_LABELS[t] && t !== 'function' && t !== 'class')
                .map(([t, n]) => (
                  <span key={t} className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm" style={{ background: ENTITY_COLORS[t] }} />{n} {ENTITY_LABELS[t]}</span>
                ))}
            </span>
          </div>
        )}
        {!path ? (
          <div className="h-[640px] flex items-center justify-center border border-dashed rounded-xl text-sm text-muted-foreground">Select a file, or click a location in a finding.</div>
        ) : loading ? (
          <div className="h-[640px] flex items-center justify-center border rounded-xl"><Loader2 className="h-5 w-5 animate-spin text-primary" /></div>
        ) : error ? (
          <div className="h-[200px] flex items-center justify-center text-sm text-red-400">{error}</div>
        ) : file ? (
          <MonacoIntelligenceView path={path} code={file.content} language={file.language || 'plaintext'} annotations={annotations} revealLine={revealLine} />
        ) : null}
      </div>
    </div>
  )
}
