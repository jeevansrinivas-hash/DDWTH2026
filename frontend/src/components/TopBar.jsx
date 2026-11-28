import { useEffect, useRef, useState } from 'react'
import { Btn, Icon } from './ui.jsx'

// Each system: ok = working, by design = deliberately off (shown neutral, not as a failure).
function systems(state, connected) {
  const a = state?.arm
  const b = state?.board
  const v = state?.vision
  const ai = state?.ai
  return [
    { key: 'backend', label: 'JARVIS backend', ok: connected, value: connected ? 'Connected' : 'Offline, reconnecting…' },
    { key: 'arm', label: 'DUM-E arm', ok: !!a?.connected, value: a?.connected ? `Connected · ${a.port}` : `Offline · ${a?.port ?? 'unknown port'}` },
    { key: 'board', label: 'Project board', ok: !!b?.connected, value: b?.connected ? `Connected · ${b.chip ?? b.port}` : `Offline · ${b?.port ?? 'unknown port'}` },
    { key: 'camera', label: 'Camera', ok: !v?.camera_error, value: v?.camera_error ? v.camera_error : `${v?.camera ?? '?'} · ${v?.fps ?? 0} fps` },
    ai?.online
      ? { key: 'ai', label: 'Assistant', ok: true, value: `GPT · ${ai.model}` }
      : { key: 'ai', label: 'Assistant', ok: true, byDesign: true, value: 'Offline mode: demo project and direct commands' },
  ]
}

function SystemsMenu({ state, connected }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  const list = systems(state, connected)
  const down = list.filter((s) => !s.ok)

  useEffect(() => {
    if (!open) return undefined
    const away = (e) => { if (!ref.current?.contains(e.target)) setOpen(false) }
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [open])

  const summary = down.length === 0 ? 'All systems ready'
    : down.length === 1 ? `${down[0].label} offline`
      : `${down.length} systems offline`

  return (
    <div ref={ref} className="relative">
      <Btn variant="ghost" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="systems-list"
        className={down.length ? 'bg-red-500/15 text-red-100 ring-1 ring-red-500/50 hover:bg-red-500/25' : 'ring-1 ring-neutral-700'}>
        <span className={`h-2 w-2 rounded-full ${down.length ? 'bg-red-400' : 'bg-emerald-400'}`} aria-hidden="true" />
        {summary}
        <Icon name={open ? 'chevronUp' : 'chevronDown'} />
      </Btn>
      {open && (
        <ul id="systems-list" className="absolute left-0 top-full z-40 mt-1 w-80 space-y-2 rounded-lg border border-neutral-700 bg-neutral-900 p-3 text-sm shadow-xl shadow-black/50">
          {list.map((s) => (
            <li key={s.key} className="flex items-baseline gap-2">
              <span className={`h-2 w-2 shrink-0 translate-y-[-1px] rounded-full ${s.byDesign ? 'bg-neutral-400' : s.ok ? 'bg-emerald-400' : 'bg-red-400'}`} aria-hidden="true" />
              <span className="w-28 shrink-0 text-neutral-300">{s.label}</span>
              <span className={s.ok ? 'text-neutral-100' : 'font-semibold text-red-200'}>{s.value}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

export default function TopBar({ state, connected, onStop, onLogs, logsOpen }) {
  return (
    <header className="flex flex-wrap items-center gap-3 border-b border-neutral-800 bg-neutral-900 px-4 py-2">
      <h1 className="text-lg font-semibold tracking-wide">
        JARVIS <span className="text-neutral-400">&amp;</span> DUM-E
      </h1>
      <SystemsMenu state={state} connected={connected} />
      {state?.sim && (
        <span className="rounded bg-fuchsia-500/15 px-2 py-0.5 text-xs font-semibold tracking-wide text-fuchsia-200 ring-1 ring-fuchsia-500/40"
          title="Camera, arm or board are simulated">SIMULATOR</span>
      )}
      <div className="ml-auto flex items-center gap-2">
        <Btn onClick={onLogs} aria-expanded={logsOpen} aria-controls="logs-panel">Logs</Btn>
        <button type="button" onClick={onStop} aria-keyshortcuts="Escape" title="Stop all arm motion (Esc)"
          className="rounded bg-red-600 px-5 py-1.5 text-sm font-bold tracking-wider text-white hover:bg-red-500 active:bg-red-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-300">
          STOP <span className="ml-1 text-xs font-semibold opacity-80">Esc</span>
        </button>
      </div>
    </header>
  )
}
