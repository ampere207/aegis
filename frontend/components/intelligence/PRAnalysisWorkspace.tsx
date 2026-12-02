'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { ExternalLink, FileCode, GitPullRequest, Loader2, MessageSquarePlus, RefreshCw, ShieldAlert } from 'lucide-react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import FindingsPanel from './FindingsPanel';
import AttackPaths from './AttackPaths';
import { SeverityCounts, StatusPill } from './SeverityBadge';
import { api } from '@/lib/api';
import type { AnalysisEvent, FindingsResponse, PullRequestInfo } from '@/lib/types';
import { cn } from '@/lib/utils';

interface PRAnalysisWorkspaceProps {
  repoId: number;
  lastEvent?: AnalysisEvent | null;
  onOpenLocation?: (path: string, line?: number | null) => void;
}

export default function PRAnalysisWorkspace({ repoId, lastEvent, onOpenLocation }: PRAnalysisWorkspaceProps) {
  const [pulls, setPulls] = useState<PullRequestInfo[]>([]);
  const [state, setState] = useState<'open' | 'all'>('open');
  const [loadingPulls, setLoadingPulls] = useState(true);
  const [selected, setSelected] = useState<number | null>(null);
  const [manual, setManual] = useState('');
  const [result, setResult] = useState<FindingsResponse | null>(null);
  const [progress, setProgress] = useState<AnalysisEvent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [posting, setPosting] = useState(false);
  const [postedUrl, setPostedUrl] = useState<string | null>(null);

  const loadPulls = useCallback(() => {
    setLoadingPulls(true);
    api
      .pulls(repoId, state)
      .then((p) => {
        setPulls(p);
        setError(null);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoadingPulls(false));
  }, [repoId, state]);

  useEffect(loadPulls, [loadPulls]);

  const loadResult = useCallback(
    (pr: number) => {
      api.prAnalysis(repoId, pr).then(setResult).catch(() => setResult(null));
    },
    [repoId],
  );

  useEffect(() => {
    if (selected) {
      setPostedUrl(null);
      setProgress(null);
      loadResult(selected);
    }
  }, [selected, loadResult]);

  // Live progress for the selected PR; refresh results when its analysis finishes.
  useEffect(() => {
    if (!lastEvent || lastEvent.analysis_type !== 'PR') return;
    if (lastEvent.pr_number === selected) {
      setProgress(lastEvent);
      if (lastEvent.type === 'completed' || lastEvent.type === 'failed') {
        loadResult(selected!);
        loadPulls();
      }
    }
  }, [lastEvent, selected, loadResult, loadPulls]);

  const analyze = async () => {
    if (!selected) return;
    setError(null);
    setProgress({ type: 'progress', stage: 'queued', message: 'Queued', progress: 0 });
    try {
      await api.analyzePR(repoId, selected);
    } catch (e: any) {
      setError(e.message);
      setProgress(null);
    }
  };

  const postComment = async () => {
    if (!selected || !result?.analysis) return;
    if (!confirm(`Post this review as a comment on PR #${selected}? It will be visible to everyone with access to the repository.`)) return;
    setPosting(true);
    try {
      const r = await api.commentOnPR(repoId, selected, result.analysis.id);
      setPostedUrl(r.html_url);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setPosting(false);
    }
  };

  const running = progress && !['completed', 'failed'].includes(progress.stage);
  const summary = result?.summary || {};
  const delta = summary.delta || {};
  const pr = pulls.find((p) => p.number === selected);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[340px_1fr] gap-6">
      <Card className="h-fit">
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <CardTitle className="text-sm font-medium flex items-center gap-2"><GitPullRequest className="h-4 w-4 text-primary" /> Pull requests</CardTitle>
            <div className="flex items-center gap-1">
              <select value={state} onChange={(e) => setState(e.target.value as any)} className="bg-transparent text-xs border border-border rounded px-1 py-0.5">
                <option value="open">Open</option>
                <option value="all">All</option>
              </select>
              <Button variant="ghost" size="icon" className="h-7 w-7" onClick={loadPulls} aria-label="Refresh pull requests">
                <RefreshCw className={cn('h-3.5 w-3.5', loadingPulls && 'animate-spin')} />
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const n = parseInt(manual, 10);
              if (n > 0) setSelected(n);
            }}
            className="flex gap-2"
          >
            <input value={manual} onChange={(e) => setManual(e.target.value.replace(/\D/g, ''))} placeholder="PR number" className="flex-1 bg-transparent border border-border rounded-md px-2 h-8 text-xs" />
            <Button size="sm" variant="outline" className="h-8">Open</Button>
          </form>
          <ul className="space-y-1 max-h-[520px] overflow-y-auto">
            {loadingPulls && !pulls.length && <li className="text-xs text-muted-foreground py-2">Loading pull requests...</li>}
            {!loadingPulls && !pulls.length && <li className="text-xs text-muted-foreground py-2">No {state === 'open' ? 'open ' : ''}pull requests.</li>}
            {pulls.map((p) => (
              <li key={p.number}>
                <button
                  onClick={() => setSelected(p.number)}
                  className={cn('w-full text-left rounded-md p-2 hover:bg-accent transition-colors', selected === p.number && 'bg-primary/10 ring-1 ring-primary/40')}
                >
                  <p className="text-sm font-medium line-clamp-2">#{p.number} {p.title}</p>
                  <p className="text-[11px] text-muted-foreground mt-0.5">{p.author} · {p.head_ref} → {p.base_ref}{p.draft ? ' · draft' : ''}</p>
                  {p.latest_analysis && <div className="mt-1"><StatusPill status={p.latest_analysis.status} stage={p.latest_analysis.stage} /></div>}
                </button>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <div className="space-y-6">
        {error && <p className="text-sm text-red-400">{error}</p>}
        {!selected ? (
          <div className="h-64 flex items-center justify-center border border-dashed rounded-xl text-sm text-muted-foreground">Select a pull request to review its architectural security impact.</div>
        ) : (
          <>
            <Card className="border-primary/20 bg-primary/5">
              <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0">
                <div className="min-w-0">
                  <CardTitle className="text-lg font-bold flex items-center gap-2">
                    PR #{selected} {pr && <span className="font-normal text-muted-foreground truncate">{pr.title}</span>}
                  </CardTitle>
                  <CardDescription>
                    Re-extracts changed files at the PR head, diffs the security graph against the last full scan, and reviews the change.
                    {pr && (
                      <a href={pr.html_url} target="_blank" rel="noreferrer" className="ml-2 inline-flex items-center gap-1 text-primary hover:underline">
                        GitHub <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </CardDescription>
                </div>
                <div className="flex gap-2 shrink-0">
                  {result?.analysis?.status === 'completed' && (
                    <Button variant="outline" size="sm" onClick={postComment} disabled={posting}>
                      {posting ? <Loader2 className="h-4 w-4 animate-spin" /> : <MessageSquarePlus className="h-4 w-4 mr-1" />} Post to PR
                    </Button>
                  )}
                  <Button onClick={analyze} disabled={!!running} size="sm">
                    {running ? <><Loader2 className="mr-2 h-4 w-4 animate-spin" /> Analyzing</> : <><ShieldAlert className="mr-2 h-4 w-4" /> {result?.analysis ? 'Re-run review' : 'Run review'}</>}
                  </Button>
                </div>
              </CardHeader>
              {(running || progress?.stage === 'failed') && (
                <CardContent>
                  <div className="h-1.5 rounded-full bg-muted overflow-hidden">
                    <div className={cn('h-full transition-all', progress?.stage === 'failed' ? 'bg-red-500' : 'bg-primary')} style={{ width: `${progress?.progress || 5}%` }} />
                  </div>
                  <p className={cn('text-xs mt-2', progress?.stage === 'failed' ? 'text-red-400' : 'text-muted-foreground')}>{progress?.message}</p>
                </CardContent>
              )}
              {postedUrl && (
                <CardContent className="pt-0 text-xs">
                  Posted: <a className="text-primary hover:underline" href={postedUrl} target="_blank" rel="noreferrer">{postedUrl}</a>
                </CardContent>
              )}
            </Card>

            {result?.analysis && result.analysis.status === 'completed' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  <Card>
                    <CardHeader className="pb-2"><CardDescription>Summary</CardDescription></CardHeader>
                    <CardContent className="text-sm space-y-2">
                      <p>{summary.summary}</p>
                      <SeverityCounts counts={result.analysis.finding_counts} />
                      {!summary.baseline_available && <p className="text-xs text-yellow-300">No full scan yet: the delta is computed against an empty baseline.</p>}
                      {summary.llm_enabled === false && <p className="text-xs text-muted-foreground">AI reasoning disabled (no GEMINI_API_KEY); graph rules only.</p>}
                    </CardContent>
                  </Card>
                  <Card>
                    <CardHeader className="pb-2"><CardDescription>Security-relevant files ({(summary.impacted_files || []).length})</CardDescription></CardHeader>
                    <CardContent>
                      <ul className="space-y-1 max-h-40 overflow-y-auto">
                        {(summary.impacted_files || []).map((f: string) => (
                          <li key={f} className="flex items-center gap-2 text-xs font-mono"><FileCode className="h-3 w-3 text-primary shrink-0" /><span className="truncate">{f}</span></li>
                        ))}
                        {!(summary.impacted_files || []).length && <li className="text-xs text-muted-foreground">None</li>}
                      </ul>
                    </CardContent>
                  </Card>
                  <Card>
                    <CardHeader className="pb-2"><CardDescription>Structural delta</CardDescription></CardHeader>
                    <CardContent className="text-xs space-y-1">
                      <p>+{(delta.added || []).length} entities · −{(delta.removed || []).length} · ~{(delta.modified || []).length} modified</p>
                      {(delta.new_routes || []).map((r: any) => (
                        <p key={r.name} className="font-mono">+ {r.name} {r.auth_required ? '🔒' : <span className="text-red-400">🔓 public</span>}</p>
                      ))}
                      {(delta.auth_changes || []).map((c: any) => (
                        <p key={c.route} className={c.after ? 'text-emerald-400' : 'text-red-400'}>{c.route}: auth {c.before ? 'on' : 'off'} → {c.after ? 'on' : 'off'}</p>
                      ))}
                    </CardContent>
                  </Card>
                </div>
                {(summary.new_attack_paths || []).length > 0 && (
                  <Card>
                    <CardHeader><CardTitle className="text-base">Attack paths introduced by this PR</CardTitle></CardHeader>
                    <CardContent><AttackPaths paths={summary.new_attack_paths} onOpenLocation={onOpenLocation} /></CardContent>
                  </Card>
                )}
                <Card>
                  <CardHeader><CardTitle className="text-base">Findings</CardTitle></CardHeader>
                  <CardContent>
                    <FindingsPanel findings={result.findings} onOpenLocation={onOpenLocation} emptyText="No security issues introduced by this change. ✅" />
                  </CardContent>
                </Card>
              </>
            )}
            {result?.analysis?.status === 'failed' && !running && <p className="text-sm text-red-400">Last review failed: {result.analysis.error_message}</p>}
          </>
        )}
      </div>
    </div>
  );
}
