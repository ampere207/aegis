"use client"
import React, { useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { ArrowLeft, Check, Github, Loader2, Lock, Search } from 'lucide-react'
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { api, ApiError } from '@/lib/api'
import type { AvailableRepo } from '@/lib/types'

export default function ImportPage() {
  const [repos, setRepos] = useState<AvailableRepo[]>([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [importing, setImporting] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const router = useRouter()

  useEffect(() => {
    api
      .availableRepos()
      .then(setRepos)
      .catch((e) => (e instanceof ApiError && e.status === 401 ? router.push('/') : setError(e.message)))
      .finally(() => setLoading(false))
  }, [router])

  const handleImport = async (repo: AvailableRepo) => {
    setImporting(repo.full_name)
    setError(null)
    try {
      const { repo_id } = await api.importRepo(repo.full_name)
      router.push(`/dashboard/repo/${repo_id}`)
    } catch (e: any) {
      setError(`${repo.full_name}: ${e.message}`)
      setImporting(null)
    }
  }

  const filtered = useMemo(() => {
    const q = search.toLowerCase()
    return repos.filter((r) => r.full_name.toLowerCase().includes(q) || (r.description || '').toLowerCase().includes(q))
  }, [repos, search])

  return (
    <div className="max-w-5xl mx-auto space-y-6">
      <div className="flex items-center gap-4">
        <Button variant="ghost" size="icon" asChild>
          <Link href="/dashboard" aria-label="Back to dashboard">
            <ArrowLeft className="h-5 w-5" />
          </Link>
        </Button>
        <div>
          <h2 className="text-3xl font-bold tracking-tight">Import repositories</h2>
          <p className="text-sm text-muted-foreground">Importing clones the default branch and runs a full analysis.</p>
        </div>
      </div>

      <div className="relative">
        <Search className="absolute left-3 top-3.5 h-4 w-4 text-muted-foreground" />
        <Input placeholder="Search repositories..." className="pl-10 h-11" value={search} onChange={(e) => setSearch(e.target.value)} suppressHydrationWarning />
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}

      {loading ? (
        <div className="flex flex-col items-center justify-center py-20 gap-4">
          <Loader2 className="h-10 w-10 animate-spin text-primary" />
          <p className="text-muted-foreground">Fetching your GitHub repositories...</p>
        </div>
      ) : filtered.length === 0 ? (
        <div className="text-center py-20 border-2 border-dashed rounded-lg text-muted-foreground">No repositories found.</div>
      ) : (
        <div className="grid gap-3">
          {filtered.map((repo) => (
            <Card key={repo.full_name} className="hover:border-primary/40 transition-colors">
              <CardHeader className="flex flex-row items-center justify-between space-y-0 py-4">
                <div className="space-y-1 min-w-0">
                  <CardTitle className="text-base font-semibold flex items-center gap-2">
                    <Github className="h-4 w-4 shrink-0" />
                    <span className="truncate">{repo.full_name}</span>
                    {repo.private && <Lock className="h-3.5 w-3.5 text-muted-foreground" />}
                    {repo.language && <span className="text-xs font-normal text-muted-foreground">· {repo.language}</span>}
                  </CardTitle>
                  <CardDescription className="line-clamp-1">{repo.description || 'No description provided.'}</CardDescription>
                </div>
                {repo.imported ? (
                  <span className="flex items-center gap-1 text-sm text-emerald-400 shrink-0">
                    <Check className="h-4 w-4" /> Imported
                  </span>
                ) : (
                  <Button onClick={() => handleImport(repo)} disabled={importing !== null} className="shrink-0">
                    {importing === repo.full_name ? (
                      <>
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Importing...
                      </>
                    ) : (
                      'Import'
                    )}
                  </Button>
                )}
              </CardHeader>
            </Card>
          ))}
        </div>
      )}
    </div>
  )
}
