'use client'
import { useEffect, useRef, useState } from 'react'
import { wsUrl } from '@/lib/api'
import type { AnalysisEvent } from '@/lib/types'

/** Subscribes to live analysis events for a repository, reconnecting with backoff. */
export function useAnalysisSocket(repoId: number | null, onEvent: (e: AnalysisEvent) => void) {
  const handler = useRef(onEvent)
  handler.current = onEvent
  const [connected, setConnected] = useState(false)

  useEffect(() => {
    if (!repoId) return
    let ws: WebSocket | null = null
    let closed = false
    let attempt = 0
    let timer: ReturnType<typeof setTimeout> | undefined

    const connect = () => {
      ws = new WebSocket(wsUrl(`/api/ws/analysis/${repoId}`))
      ws.onopen = () => {
        attempt = 0
        setConnected(true)
      }
      ws.onmessage = (msg) => {
        try {
          handler.current(JSON.parse(msg.data))
        } catch {
          /* ignore malformed */
        }
      }
      ws.onclose = (ev) => {
        setConnected(false)
        // 4403 = not authorized for this repository: do not retry.
        if (closed || ev.code === 4403 || ev.code === 1008) return
        attempt += 1
        timer = setTimeout(connect, Math.min(15000, 1000 * 2 ** attempt))
      }
    }
    connect()
    return () => {
      closed = true
      if (timer) clearTimeout(timer)
      ws?.close()
    }
  }, [repoId])

  return connected
}
