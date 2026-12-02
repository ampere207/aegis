"use client"

import React, { useCallback, useEffect, useState } from 'react'
import { useParams } from 'next/navigation'
import Link from 'next/link'
import { ArrowLeft, Bot, ExternalLink, GitBranch, Loader2, Radar, Route, ShieldAlert, Wifi, WifiOff } from 'lucide-react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import GraphExplorer from '@/components/intelligence/GraphExplorer'
import AnalysisHistoryTimeline from '@/components/intelligence/AnalysisHistoryTimeline'
import PRAnalysisWorkspace from '@/components/intelligence/PRAnalysisWorkspace'
import FindingsPanel from '@/components/intelligence/FindingsPanel'
import AttackPaths from '@/components/intelligence/AttackPaths'
import CodeExplorer from '@/components/intelligence/CodeExplorer'
import SemanticSearch from '@/components/intelligence/SemanticSearch'
import { SeverityCounts, StatusPill } from '@/components/intelligence/SeverityBadge'
import { useAnalysisSocket } from '@/hooks/useAnalysisSocket'
import { api } from '@/lib/api'
import type { AnalysisEvent, AnalysisSummary, AttackPath, FindingsResponse, RepoDetails } from '@/lib/types'
import { cn } from '@/lib/utils'

export default function RepoDetailPage() {
  const params = useParams()
  const repoId = Number(params.id)

  const [repo, setRepo] = useState<RepoDetails | null>(null)
  const [loading, setLoading] = useState(true)
  const [notFound, setNotFound] = useState(false)
  const [findings, setFindings] = useState<FindingsResponse | null>(null)
  const [paths, setPaths] = useState<AttackPath[]>([])
  const [scan, setScan] = useState<AnalysisEvent | null>(null)
  const [prEvent, setPrEvent] = useState<AnalysisEvent | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [tab, setTab] = useState('overview')
  const [codeTarget, setCodeTarget] = useState<{ path: string; line?: number | null; nonce: number } | null>(null)
  const [selectedAnalysis, setSelectedAnalysis] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const loadRepo = useCallback(async () => {
    try {
      setRepo(await api.repo(repoId))
    } catch (e: any) {
      if (e.status === 404 || e.status === 401) setNotFound(true)
    } finally {
      setLoading(false)
    }
  }, [repoId])

  const loadResults = useCallback(
    async (analysisId?: number | null) => {
      const [f, p] = await Promise.all([api.findings(repoId, analysisId || undefined).catch(() => null), api.attackPaths(repoId).catch(() => null)])
      setFindings(f)
      setPaths(p?.paths || [])
    },
    [repoId],
  )

  useEffect(() => {
    if (!repoId) return
    loadRepo()
    loadResults()
  }, [repoId, loadRepo, loadResults])

  const connected = useAnalysisSocket(repoId, (event) => {
    if (event.analysis_type === 'PR') {
      setPrEvent(event)
      if (event.type === 'completed' || event.type === 'failed') loadRepo()
      return
    }
    setScan(event)
    if (event.type === 'completed') {
      setSelectedAnalysis(null)
      loadRepo()
      loadResults()
      setReloadKey((k) => k + 1)
    } else if (event.type === 'failed' || event.stage === 'queued') {
      loadRepo()
    }
  })

  const triggerScan = async () => {
    setError(null)
    setScan({ type: 'progress', stage: 'queued', message: 'Requesting analysis...', progress: 0 })
    try {
      await api.analyze(repoId)
    } catch (e: any) {
      setError(e.message)
      setScan(null)
    }
  }

  const openLocation = useCallback((path: string, line?: number | null) => {
    setCodeTarget({ path, line, nonce: Date.now() })
    setTab('code')
  }, [])

  const selectAnalysis = (a: AnalysisSummary) => {
    if (a.analysis_type === 'PR') return
    setSelectedAnalysis(a.id)
    loadResults(a.id)
    setTab('overview')
  }

  if (loading) return <div className="p-8 text-muted-foreground animate-pulse">Loading workspace...</div>
  if (notFound || !repo) return <div className="p-8 text-red-400">Repository not found.</div>

  const latest = repo.analyses.find((a) => a.analysis_type !== 'PR')
  const scanning = (scan && !['completed', 'failed'].includes(scan.stage)) || ['pending', 'running'].includes(latest?.status || '')
  const progress = scan?.progress ?? latest?.progress ?? 0
  const summary = findings?.summary || {}

  return (
    <div className="max-w-7xl mx-auto space-y-6">
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 border-b border-border pb-6">
        <div className="space-y-1">
          <Link href="/dashboard" className="flex items-center gap-1 text-sm text-muted-foreground hover:text-primary mb-2">
            <ArrowLeft className="h-3 w-3" /> Dashboard
          </Link>
          <h2 className="text-3xl font-extrabold tracking-tight">{repo.full_name}</h2>
          <p className="text-muted-foreground text-sm max-w-2xl">{repo.description}</p>
          <p className="text-xs text-muted-foreground flex items-center gap-3 pt-1">
            <span className="flex items-center gap-1"><GitBranch className="h-3 w-3" /> {repo.default_branch || 'default branch'}</span>
            {repo.last_commit_sha && <span className="font-mono">{repo.last_commit_sha.slice(0, 10)}</span>}
            <span className={cn('flex items-center gap-1', connected ? 'text-emerald-400' : 'text-muted-foreground')}>
              {connected ? <Wifi className="h-3 w-3" /> : <WifiOff className="h-3 w-3" />} {connected ? 'live' : 'offline'}
            </span>
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Button variant="outline" size="sm" asChild>
            <a href={repo.html_url} target="_blank" rel="noreferrer">GitHub <ExternalLink className="h-3 w-3 ml-1" /></a>
          </Button>
          <Button onClick={triggerScan} disabled={scanning} size="sm">
            {scanning ? <><Loader2 className="h-4 w-4 mr-2 animate-spin" /> Scanning</> : <><Radar className="h-4 w-4 mr-2" /> Full system scan</>}
          </Button>
        </div>
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}

      {(scanning || scan?.stage === 'failed') && (
        <Card className={cn(scan?.stage === 'failed' ? 'border-red-500/40' : 'border-primary/30')}>
          <CardContent className="py-4 space-y-2">
            <div className="flex items-center justify-between text-sm">
              <span className="font-medium capitalize flex items-center gap-2">
                {scan?.stage !== 'failed' && <span className="h-2 w-2 rounded-full bg-primary animate-ping" />}
                {scan?.stage || latest?.stage || 'queued'}
              </span>
              <span className="text-xs text-muted-foreground">{progress}%</span>
            </div>
            <div className="h-1.5 rounded-full bg-muted overflow-hidden">
              <div className={cn('h-full transition-all duration-500', scan?.stage === 'failed' ? 'bg-red-500' : 'bg-primary')} style={{ width: `${Math.max(progress, 4)}%` }} />
            </div>
            <p className={cn('text-xs', scan?.stage === 'failed' ? 'text-red-400' : 'text-muted-foreground')}>{scan?.message || 'Waiting for a worker...'}</p>
          </CardContent>
        </Card>
      )}

      <Tabs value={tab} onValueChange={setTab} className="w-full">
        <TabsList className="mb-6 flex-wrap h-auto">
          <TabsTrigger value="overview">Findings</TabsTrigger>
          <TabsTrigger value="graph">Security graph</TabsTrigger>
          <TabsTrigger value="paths">Attack paths {paths.length ? `(${paths.length})` : ''}</TabsTrigger>
          <TabsTrigger value="code">Code</TabsTrigger>
          <TabsTrigger value="pr">PR reviews</TabsTrigger>
          <TabsTrigger value="search">Semantic search</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="space-y-6">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <Stat label="Entry points" value={summary.routes} hint={summary.unauthenticated_routes !== undefined ? `${summary.unauthenticated_routes} without auth` : undefined} icon={<Route className="h-4 w-4" />} />
            <Stat label="Attack paths" value={(summary.attack_paths || []).length} icon={<ShieldAlert className="h-4 w-4" />} />
            <Stat label="Files analysed" value={summary.files_analyzed} hint={summary.incremental ? `${summary.files_reused} reused (incremental)` : undefined} />
            <Stat label="AI reasoning" value={summary.llm_enabled ? `${summary.llm_findings ?? 0} insights` : 'off'} hint={summary.llm_error ? 'error, see logs' : summary.llm_enabled ? undefined : 'set GEMINI_API_KEY'} icon={<Bot className="h-4 w-4" />} />
          </div>
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <div>
                <CardTitle>Findings</CardTitle>
                <CardDescription>
                  {findings?.analysis
                    ? `${findings.analysis.analysis_type === 'INCREMENTAL' ? 'Incremental' : 'Full'} analysis #${findings.analysis.id}${selectedAnalysis ? ' (historical)' : ' (latest)'}`
                    : 'No completed analysis yet.'}
                </CardDescription>
              </div>
              <div className="flex items-center gap-2">
                {findings?.analysis && <SeverityCounts counts={findings.analysis.finding_counts} compact />}
                {selectedAnalysis && <Button variant="outline" size="sm" onClick={() => { setSelectedAnalysis(null); loadResults() }}>Show latest</Button>}
              </div>
            </CardHeader>
            <CardContent>
              <FindingsPanel findings={findings?.findings || []} onOpenLocation={openLocation} emptyText={findings?.analysis ? 'No findings. 🎉' : 'Run a full system scan to see findings.'} />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="graph">
          <GraphExplorer repoId={repoId} reloadKey={reloadKey} onOpenLocation={openLocation} />
        </TabsContent>

        <TabsContent value="paths">
          <Card>
            <CardHeader>
              <CardTitle>Attack paths</CardTitle>
              <CardDescription>Shortest call chains from HTTP entry points to databases, command execution and other dangerous sinks.</CardDescription>
            </CardHeader>
            <CardContent><AttackPaths paths={paths} onOpenLocation={openLocation} /></CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="code">
          <CodeExplorer repoId={repoId} reloadKey={reloadKey} target={codeTarget} />
        </TabsContent>

        <TabsContent value="pr">
          <PRAnalysisWorkspace repoId={repoId} lastEvent={prEvent} onOpenLocation={openLocation} />
        </TabsContent>

        <TabsContent value="search">
          <Card>
            <CardHeader>
              <CardTitle>Semantic search</CardTitle>
              <CardDescription>Find code by meaning across routes, sinks, controls and functions.</CardDescription>
            </CardHeader>
            <CardContent><SemanticSearch repoId={repoId} onOpenLocation={openLocation} /></CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="history">
          <div className="max-w-2xl space-y-3">
            <p className="text-sm text-muted-foreground">Select a completed scan to view its findings.</p>
            <AnalysisHistoryTimeline analyses={repo.analyses} selectedId={selectedAnalysis ?? findings?.analysis?.id} onSelect={selectAnalysis} />
          </div>
        </TabsContent>
      </Tabs>

      <div className="text-xs text-muted-foreground flex items-center gap-2">
        Latest scan: <StatusPill status={latest?.status} stage={latest?.stage} />
        {latest?.status === 'failed' && latest.error_message && <span className="text-red-400">{latest.error_message}</span>}
      </div>
    </div>
  )
}

function Stat({ label, value, hint, icon }: { label: string; value: React.ReactNode; hint?: string; icon?: React.ReactNode }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription className="flex items-center gap-1.5">{icon}{label}</CardDescription>
        <CardTitle className="text-2xl">{value ?? '—'}</CardTitle>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </CardHeader>
    </Card>
  )
}
