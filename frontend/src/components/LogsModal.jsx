import { useEffect, useRef, useState } from 'react'
import { Icon } from './ui.jsx'

const KINDS = ['detect', 'cmd', 'hw', 'verify', 'ai', 'info', 'error']
const COLOR = {
  detect: 'text-cyan-300', cmd: 'text-sky-300', hw: 'text-neutral-200', verify: 'text-emerald-300',
  ai: 'text-violet-300', info: 'text-neutral-300', error: 'text-red-300',
}

// Non-modal log panel: the rest of the UI (and STOP) stays usable while it is open.
export default function LogsModal({ logs, onClose }) {
  const [off, setOff] = useState(new Set())
  const endRef = useRef(null)
  const closeRef = useRef(null)
  const shown = logs.filter((e) => !off.has(e.kind))
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end' }) }, [shown.length])

  // Move focus into the panel on open and hand it back to the opener on close.
  useEffect(() => {
    const opener = document.activeElement
    closeRef.current?.focus()
    return () => { if (opener instanceof HTMLElement) opener.focus() }
  }, [])

  const toggle = (k) => setOff((s) => { const n = new Set(s); n.has(k) ? n.delete(k) : n.add(k); return n })
  return (
    <section id="logs-panel" aria-label="Logs"
      className="fixed inset-x-3 bottom-3 z-40 flex max-h-[60vh] flex-col rounded-lg border border-neutral-700 bg-neutral-950 shadow-2xl shadow-black/60 sm:left-auto sm:w-[46rem]">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-neutral-800 px-3 py-2">
        <h2 className="mono mr-2 text-sm text-neutral-200">dum-e://logs</h2>
        <span className="sr-only">Show or hide log types:</span>
        {KINDS.map((k) => (
          <button key={k} type="button" aria-pressed={!off.has(k)} onClick={() => toggle(k)}
            className={`mono rounded px-1.5 py-0.5 text-xs ring-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-300 ${
              off.has(k) ? 'text-neutral-500 line-through ring-neutral-800' : `${COLOR[k]} ring-neutral-600`}`}>{k}</button>
        ))}
        <button ref={closeRef} type="button" onClick={onClose} aria-label="Close logs"
          className="ml-auto rounded p-1 text-neutral-300 hover:bg-neutral-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-300">
          <Icon name="x" />
        </button>
      </div>
      <div className="mono min-h-0 flex-1 overflow-y-auto px-3 py-2 text-xs leading-relaxed">
        {shown.length === 0 && <p className="text-neutral-400">No log entries{off.size ? ' for the selected types' : ' yet'}.</p>}
        {shown.map((e) => (
          <div key={e.id} className="flex gap-2">
            <span className="tabular-nums text-neutral-400">{new Date(e.t * 1000).toLocaleTimeString()}</span>
            <span className={`w-12 shrink-0 ${COLOR[e.kind] || ''}`}>{e.kind}</span>
            <span className="whitespace-pre-wrap text-neutral-100">{e.msg}</span>
          </div>
        ))}
        <div ref={endRef} />
      </div>
    </section>
  )
}
