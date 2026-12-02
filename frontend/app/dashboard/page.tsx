"use client"
import React, { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { formatDistanceToNow } from 'date-fns'
import { Lock, Globe, RefreshCw, Trash2 } from 'lucide-react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { SeverityCounts, StatusPill } from '@/components/intelligence/SeverityBadge'
import { useRepoStore } from '@/store/repoStore'
import { api } from '@/lib/api'

export default function Dashboard() {
  const { importedRepos, setImportedRepos } = useRepoStore()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setImportedRepos(await api.importedRepos())
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [setImportedRepos])

  useEffect(() => {
    load()
  }, [load])

  // Keep statuses fresh while anything is queued or running.
  useEffect(() => {
    const active = importedRepos.some((r) => ['pending', 'running'].includes(r.latest_analysis?.status || ''))
    if (!active) return
    const t = setInterval(() => api.importedRepos().then(setImportedRepos).catch(() => {}), 5000)
    return () => clearInterval(t)
  }, [importedRepos, setImportedRepos])

  const remove = async (id: number, name: string) => {
    if (!confirm(`Remove ${name} from Aegis? Its analyses, graph and index will be deleted.`)) return
    try {
      await api.deleteRepo(id)
      load()
    } catch (e: any) {
      alert(e.message)
    }
  }

  const totals = importedRepos.reduce(
    (acc, r) => {
      const c = r.latest_analysis?.finding_counts || {}
      acc.critical += c.critical || 0
      acc.high += c.high || 0
      return acc
    },
    { critical: 0, high: 0 },
  )

  return (
    <div className="max-w-7xl mx-auto space-y-8">
      <div className="flex justify-between items-center">
        <div>
          <h2 className="text-3xl font-bold tracking-tight">Dashboard</h2>
          <p className="text-muted-foreground text-sm mt-1">Architectural security posture across your repositories.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="icon" onClick={load} aria-label="Refresh">
            <RefreshCw className={loading ? 'h-4 w-4 animate-spin' : 'h-4 w-4'} />
          </Button>
          <Button asChild>
            <Link href="/dashboard/import">Import repositories</Link>
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Card><CardHeader className="pb-2"><CardDescription>Repositories</CardDescription><CardTitle className="text-3xl">{importedRepos.length}</CardTitle></CardHeader></Card>
        <Card><CardHeader className="pb-2"><CardDescription>Critical findings</CardDescription><CardTitle className="text-3xl text-red-400">{totals.critical}</CardTitle></CardHeader></Card>
        <Card><CardHeader className="pb-2"><CardDescription>High findings</CardDescription><CardTitle className="text-3xl text-orange-400">{totals.high}</CardTitle></CardHeader></Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Imported repositories</CardTitle>
          <CardDescription>Latest full analysis per repository.</CardDescription>
        </CardHeader>
        <CardContent>
          {error && <p className="text-sm text-red-400 mb-4">{error}</p>}
          {loading && importedRepos.length === 0 ? (
            <div className="py-6 text-center text-muted-foreground">Loading repositories...</div>
          ) : importedRepos.length === 0 ? (
            <div className="text-center py-12 border-2 border-dashed rounded-lg">
              <h3 className="text-lg font-semibold mb-2">No repositories imported yet</h3>
              <p className="text-muted-foreground mb-4">Import a repository to map its security architecture.</p>
              <Button variant="outline" asChild>
                <Link href="/dashboard/import">Import a repository</Link>
              </Button>
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Repository</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Findings</TableHead>
                  <TableHead>Last analysed</TableHead>
                  <TableHead className="w-10" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {importedRepos.map((r) => {
                  const a = r.latest_analysis
                  return (
                    <TableRow key={r.id}>
                      <TableCell>
                        <Link href={`/dashboard/repo/${r.id}`} className="font-semibold text-primary hover:underline flex items-center gap-2">
                          {r.visibility === 'private' ? <Lock className="h-3.5 w-3.5 text-muted-foreground" /> : <Globe className="h-3.5 w-3.5 text-muted-foreground" />}
                          {r.full_name}
                        </Link>
                        <p className="text-xs text-muted-foreground mt-0.5 line-clamp-1">{r.description || 'No description'}</p>
                      </TableCell>
                      <TableCell>
                        <StatusPill status={a?.status} stage={a?.stage} />
                      </TableCell>
                      <TableCell>{a?.status === 'completed' ? <SeverityCounts counts={a.finding_counts} compact /> : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {a?.completed_at ? formatDistanceToNow(new Date(a.completed_at + 'Z'), { addSuffix: true }) : '—'}
                      </TableCell>
                      <TableCell>
                        <Button variant="ghost" size="icon" onClick={() => remove(r.id, r.full_name)} aria-label={`Remove ${r.full_name}`}>
                          <Trash2 className="h-4 w-4 text-muted-foreground" />
                        </Button>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
