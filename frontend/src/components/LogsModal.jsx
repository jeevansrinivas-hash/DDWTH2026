import { useEffect, useRef, useState } from 'react'

const KINDS = ['detect', 'cmd', 'hw', 'verify', 'ai', 'info', 'error']
const COLOR = {
  detect: 'text-cyan-300', cmd: 'text-sky-300', hw: 'text-neutral-300', verify: 'text-emerald-300',
  ai: 'text-violet-300', info: 'text-neutral-400', error: 'text-red-400',
}

export default function LogsModal({ logs, onClose }) {
  const [off, setOff] = useState(new Set())
  const endRef = useRef(null)
  const shown = logs.filter((e) => !off.has(e.kind))
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end' }) }, [shown.length])
  const toggle = (k) => setOff((s) => { const n = new Set(s); n.has(k) ? n.delete(k) : n.add(k); return n })
  return (
    <div className="fixed inset-x-3 bottom-3 z-50 flex max-h-[60vh] flex-col rounded-lg border border-neutral-700 bg-black/95 shadow-2xl sm:left-auto sm:w-[46rem]" role="dialog" aria-label="Logs">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-neutral-800 px-3 py-2">
        <span className="mono mr-2 text-sm text-neutral-300">dum-e://logs</span>
        {KINDS.map((k) => (
          <button key={k} onClick={() => toggle(k)}
            className={`mono rounded px-1.5 text-xs ring-1 ${off.has(k) ? 'text-neutral-600 ring-neutral-800' : `${COLOR[k]} ring-neutral-700`}`}>{k}</button>
        ))}
        <button onClick={onClose} className="ml-auto rounded px-2 text-neutral-400 hover:bg-neutral-800" aria-label="Close logs">✕</button>
      </div>
      <div className="mono min-h-0 flex-1 overflow-y-auto px-3 py-2 text-xs leading-relaxed">
        {shown.map((e) => (
          <div key={e.id} className="flex gap-2">
            <span className="text-neutral-600">{new Date(e.t * 1000).toLocaleTimeString()}</span>
            <span className={`w-12 shrink-0 ${COLOR[e.kind] || ''}`}>{e.kind}</span>
            <span className="whitespace-pre-wrap text-neutral-200">{e.msg}</span>
          </div>
        ))}
        <div ref={endRef} />
      </div>
    </div>
  )
}
