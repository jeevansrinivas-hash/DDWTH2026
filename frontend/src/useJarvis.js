import { useCallback, useEffect, useRef, useState } from 'react'

// One WebSocket carries state snapshots, chat, detections, logs and highlights.
export function useJarvis() {
  const [state, setState] = useState(null)
  const [chat, setChat] = useState([])
  const [dets, setDets] = useState(null)
  const [logs, setLogs] = useState([])
  const [connected, setConnected] = useState(false)
  const [highlight, setHighlight] = useState(null)
  const wsRef = useRef(null)

  useEffect(() => {
    let closed = false
    let timer
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${location.host}/ws`)
      wsRef.current = ws
      ws.onopen = () => {
        setConnected(true)
        fetch('/api/logs').then((r) => r.json()).then(setLogs).catch(() => {})
      }
      ws.onclose = () => {
        setConnected(false)
        if (!closed) timer = setTimeout(connect, 1000)
      }
      ws.onmessage = (ev) => {
        const m = JSON.parse(ev.data)
        if (m.type === 'hello') { setState(m.state); setChat(m.state.chat || []) }
        else if (m.type === 'state') setState(m.state)
        else if (m.type === 'chat') setChat((c) => [...c.slice(-199), m.msg])
        else if (m.type === 'detections') setDets(m)
        else if (m.type === 'log') setLogs((l) => [...l.slice(-499), m.entry])
        else if (m.type === 'highlight') setHighlight({ id: m.track_id, until: Date.now() + m.secs * 1000 })
      }
    }
    connect()
    return () => { closed = true; clearTimeout(timer); wsRef.current?.close() }
  }, [])

  const wsStop = useCallback(() => {
    try { wsRef.current?.send(JSON.stringify({ type: 'stop' })) } catch { /* fall back to REST */ }
  }, [])

  return { state, chat, dets, logs, connected, highlight, wsStop }
}
