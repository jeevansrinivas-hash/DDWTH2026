import { useEffect, useState } from 'react'
import ArmView from './ArmView.jsx'
import { Btn, modeInfo } from './ui.jsx'

const JOINTS = ['J0 Base', 'J1 Shoulder', 'J2 Claw', 'J3 Roll']

function JointRow({ i, value, limits, disabled, act }) {
  const [v, setV] = useState(value)
  useEffect(() => setV(value), [value])
  const [lo, hi] = limits
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="w-24 text-neutral-400">{JOINTS[i]}</span>
      <span className="mono w-12 text-right">{value?.toFixed(1)}°</span>
      {[-5, -1, 1, 5].map((d) => (
        <Btn key={d} disabled={disabled} className="px-2 py-0.5" onClick={() => act('/api/arm/jog', { joint: i, delta: d })}>{d > 0 ? `+${d}` : d}</Btn>
      ))}
      <input type="range" min={lo} max={hi} step="1" value={v} disabled={disabled} className="min-w-0 flex-1"
        onChange={(e) => setV(+e.target.value)}
        onPointerUp={() => act('/api/arm/set', { joint: i, value: v })} />
    </div>
  )
}

export default function ManualPanel({ state, act }) {
  const [open, setOpen] = useState(false)
  const [confirmHome, setConfirmHome] = useState(false)
  const a = state?.arm
  const m = modeInfo(state)
  if (!a) return null
  const manual = a.mode === 'MANUAL'
  const jogDisabled = !manual || a.busy || !a.connected || a.needs_rehome
  return (
    <footer className="border-t border-neutral-800 bg-neutral-900">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2">
        <Btn variant="ghost" onClick={() => setOpen(!open)}>Manual movement {open ? '▾' : '▴'}</Btn>
        <span className={`rounded px-2.5 py-1 text-xs font-bold tracking-wider ${m.cls}`}>{m.label}</span>
        <div className="flex overflow-hidden rounded ring-1 ring-neutral-700">
          {['AUTO', 'MANUAL'].map((x) => (
            <button key={x} onClick={() => act('/api/mode', { mode: x })}
              className={`px-3 py-1 text-xs font-semibold ${a.mode === x ? 'bg-neutral-200 text-black' : 'bg-neutral-800 text-neutral-300 hover:bg-neutral-700'}`}>{x}</button>
          ))}
        </div>
        <span className="text-sm text-neutral-400">
          {a.status}{a.action ? ` · ${a.action}` : ''}{a.holding ? ` · holding ${a.holding}` : ''}
        </span>
        <div className="ml-auto flex flex-wrap gap-2">
          {a.paused
            ? <Btn variant="primary" onClick={() => act('/api/arm/resume')}>Resume</Btn>
            : <Btn disabled={!a.busy} onClick={() => act('/api/arm/pause')}>Pause</Btn>}
          {a.hold_state === 'inspect' && <Btn onClick={() => act('/api/arm/continue')}>Continue to handoff</Btn>}
          {a.hold_state && <Btn variant="primary" onClick={() => act('/api/arm/release')}>Release</Btn>}
          {a.needs_rehome && !confirmHome && <Btn onClick={() => setConfirmHome(true)}>Re-home…</Btn>}
          {a.needs_rehome && confirmHome && (
            <>
              <span className="self-center text-sm text-amber-300">Area around DUM-E clear?</span>
              <Btn variant="primary" onClick={() => { setConfirmHome(false); act('/api/arm/home', { confirm: true }) }}>Yes, re-home</Btn>
              <Btn variant="ghost" onClick={() => setConfirmHome(false)}>Cancel</Btn>
            </>
          )}
        </div>
      </div>
      {open && (
        <div className="grid gap-4 border-t border-neutral-800 px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto]">
          <div className="space-y-2">
            {!manual && <p className="text-sm text-amber-300">Switch to MANUAL to jog joints.</p>}
            {a.joints.map((v, i) => <JointRow key={i} i={i} value={v} limits={a.limits[i]} disabled={jogDisabled} act={act} />)}
            <div className="flex flex-wrap gap-2 pt-1">
              <Btn disabled={jogDisabled} onClick={() => act('/api/arm/claw', { open: true })}>Open claw</Btn>
              <Btn disabled={jogDisabled} onClick={() => act('/api/arm/claw', { open: false })}>Close claw</Btn>
              <Btn disabled={a.busy || !a.connected} onClick={() => act('/api/arm/home', { confirm: false })}>Home</Btn>
              <Btn disabled={a.busy || !!a.holding} onClick={() => act('/api/arm/hold')}>Hold a wire</Btn>
              <Btn disabled={a.busy} onClick={() => act('/api/arm/grip')}>Grip</Btn>
            </div>
          </div>
          <ArmView arm={a} layout={state.layout} />
        </div>
      )}
    </footer>
  )
}
