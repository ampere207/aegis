'use client'

import React, { useCallback, useEffect, useMemo, useState } from 'react'
import dagre from 'dagre'
import {
  Background, BackgroundVariant, Controls, Edge, MarkerType, MiniMap, Node, Panel, ReactFlow, useEdgesState, useNodesState,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Crosshair, FileCode, Loader2, Lock, Unlock, X } from 'lucide-react'
import { api } from '@/lib/api'
import { ENTITY_COLORS, ENTITY_LABELS } from '@/lib/severity'
import type { GraphEdge, GraphNode } from '@/lib/types'

const NODE_W = 210
const NODE_H = 44

function layout(nodes: GraphNode[], edges: GraphEdge[]) {
  const g = new dagre.graphlib.Graph()
  g.setGraph({ rankdir: 'LR', nodesep: 18, ranksep: 70 })
  g.setDefaultEdgeLabel(() => ({}))
  nodes.forEach((n) => g.setNode(n.id, { width: NODE_W, height: NODE_H }))
  edges.forEach((e) => g.setEdge(e.source, e.target))
  dagre.layout(g)
  return nodes.map((n) => {
    const p = g.node(n.id) || { x: 0, y: 0 }
    return { id: n.id, x: p.x - NODE_W / 2, y: p.y - NODE_H / 2 }
  })
}

interface Props {
  repoId: number
  reloadKey?: number
  onOpenLocation?: (path: string, line?: number) => void
}

export default function GraphExplorer({ repoId, reloadKey, onOpenLocation }: Props) {
  const [raw, setRaw] = useState<{ nodes: GraphNode[]; edges: GraphEdge[] }>({ nodes: [], edges: [] })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [showFunctions, setShowFunctions] = useState(true)
  const [onlyConnected, setOnlyConnected] = useState(true)
  const [selected, setSelected] = useState<GraphNode | null>(null)
  const [blast, setBlast] = useState<{ direction: 'downstream' | 'upstream'; ids: Set<string>; nodes: GraphNode[] } | null>(null)
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])

  useEffect(() => {
    setLoading(true)
    setError(null)
    api
      .graph(repoId, showFunctions)
      .then((d) => setRaw({ nodes: d.nodes, edges: d.edges }))
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [repoId, showFunctions, reloadKey])

  const visible = useMemo(() => {
    if (!onlyConnected) return raw
    const connected = new Set<string>()
    raw.edges.forEach((e) => {
      connected.add(e.source)
      connected.add(e.target)
    })
    return { nodes: raw.nodes.filter((n) => connected.has(n.id) || n.type === 'api_route'), edges: raw.edges }
  }, [raw, onlyConnected])

  useEffect(() => {
    const positions = new Map(layout(visible.nodes, visible.edges).map((p) => [p.id, p]))
    const highlight = blast?.ids
    setNodes(
      visible.nodes.map((n) => {
        const color = ENTITY_COLORS[n.type] || '#334155'
        const publicRoute = n.type === 'api_route' && !n.metadata?.auth_required
        const dim = highlight && !highlight.has(n.id) && n.id !== selected?.id
        return {
          id: n.id,
          position: { x: positions.get(n.id)?.x || 0, y: positions.get(n.id)?.y || 0 },
          data: { label: n.label },
          sourcePosition: 'right' as any,
          targetPosition: 'left' as any,
          style: {
            width: NODE_W,
            background: color + (n.type === 'function' || n.type === 'class' ? '' : 'cc'),
            color: '#fff',
            borderRadius: 8,
            padding: '6px 10px',
            fontSize: 11,
            fontWeight: 600,
            fontFamily: 'ui-monospace, monospace',
            border: n.id === selected?.id ? '2px solid #fff' : publicRoute ? '2px solid #ef4444' : '1px solid rgba(255,255,255,0.12)',
            opacity: dim ? 0.2 : 1,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          },
        }
      }),
    )
    setEdges(
      visible.edges.map((e) => {
        const lit = highlight && highlight.has(e.source) && highlight.has(e.target)
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          animated: !!lit,
          markerEnd: { type: MarkerType.ArrowClosed, color: e.label === 'USES' ? '#14b8a6' : '#6366f1' },
          style: { stroke: e.label === 'USES' ? '#14b8a6' : '#6366f1', opacity: highlight && !lit ? 0.12 : 0.7, strokeDasharray: e.label === 'USES' ? '4 3' : undefined },
        }
      }),
    )
  }, [visible, blast, selected, setNodes, setEdges])

  const runBlast = useCallback(
    async (node: GraphNode, direction: 'downstream' | 'upstream') => {
      const res = await api.blastRadius(repoId, node.id, direction, 6)
      setBlast({ direction, ids: new Set([node.id, ...res.affected_nodes.map((n) => n.id)]), nodes: res.affected_nodes })
    },
    [repoId],
  )

  const onNodeClick = useCallback(
    (_: unknown, n: Node) => {
      const node = raw.nodes.find((x) => x.id === n.id) || null
      setSelected(node)
      setBlast(null)
    },
    [raw.nodes],
  )

  if (loading) {
    return (
      <div className="h-[640px] w-full flex items-center justify-center rounded-xl border border-border">
        <Loader2 className="h-6 w-6 animate-spin text-primary mr-2" /> <span className="text-sm text-muted-foreground">Mapping security architecture...</span>
      </div>
    )
  }
  if (error) return <div className="h-[200px] flex items-center justify-center text-sm text-red-400">{error}</div>
  if (!raw.nodes.length) {
    return <div className="h-[300px] flex items-center justify-center rounded-xl border border-dashed text-sm text-muted-foreground">The graph is empty. Run a full scan to build it.</div>
  }

  const sinks = blast?.nodes.filter((n) => ['database_operation', 'sensitive_operation', 'service_call', 'secret'].includes(n.type)) || []

  return (
    <div className="relative h-[640px] w-full border border-border rounded-xl overflow-hidden">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={onNodeClick}
        onPaneClick={() => {
          setSelected(null)
          setBlast(null)
        }}
        fitView
        minZoom={0.05}
        colorMode="dark"
        nodesConnectable={false}
      >
        <Controls />
        <MiniMap pannable zoomable nodeColor={(n) => (n.style?.background as string) || '#334155'} />
        <Background variant={BackgroundVariant.Dots} gap={14} size={1} />
        <Panel position="top-left" className="bg-background/85 backdrop-blur p-3 rounded-lg border border-border text-xs space-y-2 max-w-[260px]">
          <p className="font-semibold">{raw.nodes.length} entities · {raw.edges.length} edges</p>
          <div className="grid grid-cols-2 gap-x-3 gap-y-1">
            {Object.entries(ENTITY_LABELS).map(([type, label]) => (
              <span key={type} className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-sm" style={{ background: ENTITY_COLORS[type] }} /> {label}
              </span>
            ))}
            <span className="flex items-center gap-1.5 col-span-2"><span className="h-2.5 w-2.5 rounded-sm border-2 border-red-500" /> Public route</span>
          </div>
          <label className="flex items-center gap-2 cursor-pointer"><input type="checkbox" checked={showFunctions} onChange={(e) => setShowFunctions(e.target.checked)} /> Functions &amp; classes</label>
          <label className="flex items-center gap-2 cursor-pointer"><input type="checkbox" checked={onlyConnected} onChange={(e) => setOnlyConnected(e.target.checked)} /> Hide isolated nodes</label>
        </Panel>
      </ReactFlow>

      {selected && (
        <div className="absolute top-3 right-3 bottom-3 w-80 bg-background/95 backdrop-blur border border-border rounded-lg p-4 overflow-y-auto text-sm space-y-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="text-[10px] uppercase tracking-wide" style={{ color: ENTITY_COLORS[selected.type] }}>{ENTITY_LABELS[selected.type] || selected.type}</p>
              <p className="font-mono font-semibold break-all">{selected.label}</p>
            </div>
            <button onClick={() => setSelected(null)} aria-label="Close"><X className="h-4 w-4" /></button>
          </div>
          {selected.type === 'api_route' && (
            <p className="flex items-center gap-1.5 text-xs">
              {selected.metadata?.auth_required ? <Lock className="h-3.5 w-3.5 text-emerald-400" /> : <Unlock className="h-3.5 w-3.5 text-red-400" />}
              {selected.metadata?.auth_evidence}
            </p>
          )}
          <button onClick={() => onOpenLocation?.(selected.file_path, selected.line_start)} className="flex items-center gap-1.5 text-xs font-mono text-primary hover:underline">
            <FileCode className="h-3.5 w-3.5" /> {selected.file_path}:{selected.line_start}
          </button>
          <div className="space-y-1">
            {Object.entries(selected.metadata || {})
              .filter(([k, v]) => !['language', 'auth_evidence', 'severity_hint'].includes(k) && v !== null && v !== '' && typeof v !== 'object')
              .map(([k, v]) => (
                <div key={k} className="flex justify-between gap-2 text-xs">
                  <span className="text-muted-foreground">{k}</span>
                  <span className="font-mono text-right break-all">{String(v)}</span>
                </div>
              ))}
          </div>
          <div className="flex gap-2">
            <button onClick={() => runBlast(selected, 'downstream')} className="flex-1 flex items-center justify-center gap-1.5 rounded-md border border-red-500/40 bg-red-500/10 px-2 py-1.5 text-xs hover:bg-red-500/20">
              <Crosshair className="h-3.5 w-3.5" /> Blast radius
            </button>
            <button onClick={() => runBlast(selected, 'upstream')} className="flex-1 rounded-md border border-border px-2 py-1.5 text-xs hover:bg-accent">Who reaches this?</button>
          </div>
          {blast && (
            <div className="space-y-2">
              <p className="text-xs font-semibold">
                {blast.direction === 'downstream' ? 'If compromised, it can reach' : 'Reachable from'} {blast.nodes.length} entities
                {blast.direction === 'downstream' && sinks.length > 0 && <span className="text-red-400"> · {sinks.length} sensitive</span>}
              </p>
              <ul className="space-y-1 max-h-64 overflow-y-auto">
                {blast.nodes.map((n) => (
                  <li key={n.id} className="flex items-center gap-2 text-xs">
                    <span className="h-2 w-2 rounded-sm shrink-0" style={{ background: ENTITY_COLORS[n.type] || '#475569' }} />
                    <span className="font-mono truncate" title={n.label}>{n.label}</span>
                    <span className="ml-auto text-muted-foreground">{n.distance} hop{n.distance === 1 ? '' : 's'}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
