import { useEffect, useState } from 'react'
import ArmView from './ArmView.jsx'
import { Btn, Disclosure, Segmented, partName } from './ui.jsx'

const JOINTS = ['J0 Base', 'J1 Shoulder', 'J2 Claw', 'J3 Roll']

// The four stages of a fetch, keyed by the controller's move labels (backend/jarvis/arm/controller.py).
const FETCH_STAGES = ['Reach the pad', 'Grip', 'Check the grip', 'Bring to handoff']
const STAGE_OF = {
  raise: 0, 'rotate to pad': 0, approach: 0, descend: 0,
  grip: 1, lift: 1,
  inspect: 2,
  'to handoff': 3,
}
const MOVE_TEXT = {
  raise: 'Lifting clear', 'rotate to pad': 'Turning to the pad', approach: 'Approaching the part',
  descend: 'Lowering the claw', grip: 'Closing the claw', lift: 'Lifting the part', inspect: 'Checking the grip',
  'to handoff': 'Moving to the handoff pad', rotate: 'Turning', point: 'Pointing', home: 'Returning home',
  homing: 'Returning home', release: 'Opening the claw', 'open claw': 'Opening the claw',
}

function describe(a, rows) {
  const name = (cls) => (cls === 'item' ? 'your wire' : `the ${partName(cls, rows)}`)
  const move = MOVE_TEXT[a.status] || null
  const handWait = a.status?.startsWith('waiting: hand')

  if (!a.connected) return { tone: 'bad', title: 'The arm is offline', detail: 'The arm isn’t answering. See the banner above.' }
  if (a.estop) return { tone: 'bad', title: 'Emergency stop is on', detail: 'Servo power is cut. See the banner above.' }
  if (a.needs_rehome) return { tone: 'warn', title: 'The arm needs to re-home', detail: 'It won’t move until it re-homes. See the banner above.' }

  const act = a.action || ''
  let title = null
  let stage = null
  if (act.startsWith('fetch ')) {
    title = `Fetching ${name(act.slice(6))}`
    stage = STAGE_OF[a.status] ?? 0
  } else if (act.startsWith('point ')) title = `Pointing at ${name(act.slice(6))}`
  else if (act === 'to handoff') { title = `Bringing ${name(a.holding)} to the handoff pad`; stage = 3 }
  else if (act === 'hold') title = 'Getting ready to hold a wire'
  else if (act === 'grip') title = 'Gripping'
  else if (act === 'release') title = 'Letting go'
  else if (act === 'home') title = 'Returning home'
  else if (act.startsWith('jog ')) title = `Moving ${JOINTS[+act.slice(5)] ?? 'a joint'}`

  if (a.paused) return { tone: 'warn', title: `Paused${title ? `: ${title.charAt(0).toLowerCase()}${title.slice(1)}` : ''}`, detail: 'Press Resume or say “resume” to carry on.', stage }
  if (title) {
    return {
      tone: handWait ? 'warn' : 'busy', title, stage,
      detail: handWait ? 'Waiting: your hand is near where the arm is reaching.' : move,
    }
  }

  // Not moving: describe what the arm holds, if anything.
  if (a.hold_state === 'handoff') {
    return a.virtual
      ? { tone: 'hold', title: `Showing you ${name(a.holding)}`, detail: 'Pick up the real one from the table, then press Release or say “release”.' }
      : { tone: 'hold', title: `Holding ${name(a.holding)} at the handoff pad`, detail: 'Take it, then press Release or say “release”.' }
  }
  if (a.hold_state === 'inspect') return { tone: 'warn', title: `Can’t confirm the grip on ${name(a.holding)}`, detail: 'Check the claw. Continue brings it to you; Release drops it here.' }
  if (a.hold_state === 'wire_open') return { tone: 'hold', title: 'Claw open at the handoff pad', detail: 'Place the wire between the jaws, then press Grip or say “grip”.' }
  if (a.hold_state === 'wire') return { tone: 'hold', title: 'Holding your wire', detail: 'Press Release or say “release” when you’re done.' }

  const last = { stopped: 'Last move was stopped.', aborted: 'Last move was cancelled.', error: 'Last move failed. See the chat for why.' }[a.status]
  return {
    tone: 'idle', title: 'Ready',
    detail: last || (a.mode === 'AUTO'
      ? (a.virtual ? 'In AUTO, the arm shows you each step’s parts on the camera, one at a time.' : 'In AUTO, the arm fetches each step’s parts from the pickup pads.')
      : 'In MANUAL, the arm moves only when you ask.'),
  }
}

const TONE = {
  idle: 'text-neutral-50',
  busy: 'text-cyan-200',
  hold: 'text-emerald-200',
  warn: 'text-amber-200',
  bad: 'text-red-200',
}

function FetchTrack({ stage }) {
  return (
    <ol className="flex flex-wrap gap-x-1 gap-y-1 text-sm" aria-label="Fetch progress">
      {FETCH_STAGES.map((label, i) => {
        const state = i < stage ? 'done' : i === stage ? 'now' : 'next'
        return (
          <li key={label} aria-current={state === 'now' ? 'step' : undefined}
            className={`flex items-center gap-1.5 rounded px-2 py-1 ${
              state === 'now' ? 'bg-cyan-500/15 font-semibold text-cyan-100 ring-1 ring-cyan-400/50'
                : state === 'done' ? 'text-neutral-300' : 'text-neutral-400'}`}>
            <span className={`h-2 w-2 rounded-full ${state === 'now' ? 'bg-cyan-300' : state === 'done' ? 'bg-neutral-300' : 'border border-neutral-500'}`} />
            {label}
          </li>
        )
      })}
    </ol>
  )
}

function JointRow({ i, value, limits, disabled, act }) {
  const [v, setV] = useState(value)
  useEffect(() => setV(value), [value])
  const [lo, hi] = limits
  const id = `joint-${i}`
  return (
    <div className="flex items-center gap-2 text-sm">
      <label htmlFor={id} className="w-24 text-neutral-300">{JOINTS[i]}</label>
      <span className="mono w-14 text-right tabular-nums">{value?.toFixed(1)}°</span>
      {[-5, -1, 1, 5].map((d) => (
        <Btn key={d} size="sm" disabled={disabled} aria-label={`${JOINTS[i]} ${d > 0 ? '+' : ''}${d} degrees`}
          onClick={() => act('/api/arm/jog', { joint: i, delta: d })}>{d > 0 ? `+${d}` : d}</Btn>
      ))}
      <input id={id} type="range" min={lo} max={hi} step="1" value={v} disabled={disabled} className="min-w-0 flex-1 accent-cyan-500"
        onChange={(e) => setV(+e.target.value)}
        onPointerUp={() => act('/api/arm/set', { joint: i, value: v })}
        onKeyUp={(e) => { if (e.key.startsWith('Arrow') || e.key === 'Home' || e.key === 'End') act('/api/arm/set', { joint: i, value: v }) }} />
    </div>
  )
}

// the arm's live state, the controls that fit this moment, its mode, and the manual jog controls.
export default function DumePanel({ state, act }) {
  const [manualOpen, setManualOpen] = useState(false)
  const a = state?.arm
  if (!a) return null
  const d = describe(a, state.parts)
  const manual = a.mode === 'MANUAL'
  const jogDisabled = !manual || a.busy || !a.connected || a.needs_rehome
  // While the arm can't move, the banner owns recovery; no arm buttons here that would only fail.
  const live = a.connected && !a.estop && !a.needs_rehome

  return (
    <section aria-labelledby="dume-title" className="rounded-lg border border-neutral-800 bg-neutral-900">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-3 px-4 py-3">
        <div className="min-w-0 flex-1 space-y-1.5" aria-live="polite">
          <h2 id="dume-title" className="text-sm font-semibold tracking-wide text-neutral-300">
            Robot arm{a.virtual && <span className="ml-2 rounded bg-amber-500/15 px-1.5 py-0.5 text-xs font-medium text-amber-200 ring-1 ring-amber-500/40">virtual: shown on the camera</span>}
          </h2>
          <p className={`text-2xl font-semibold leading-tight text-balance ${TONE[d.tone]}`}>{d.title}</p>
          {d.detail && <p className="text-base text-neutral-300 text-pretty">{d.detail}</p>}
          {d.stage != null && <FetchTrack stage={d.stage} />}
        </div>
        <div className="flex flex-col items-end gap-2">
          <Segmented label="Arm mode" value={a.mode} onChange={(m) => act('/api/mode', { mode: m })}
            options={[{ value: 'AUTO', label: 'AUTO' }, { value: 'MANUAL', label: 'MANUAL' }]} />
          <div className={`flex flex-wrap justify-end gap-2 ${live ? '' : 'hidden'}`}>
            {a.paused
              ? <Btn variant="primary" size="lg" onClick={() => act('/api/arm/resume')}>Resume</Btn>
              : a.busy && <Btn size="lg" onClick={() => act('/api/arm/pause')}>Pause</Btn>}
            {a.hold_state === 'inspect' && !a.busy && <Btn size="lg" onClick={() => act('/api/arm/continue')}>Continue</Btn>}
            {a.hold_state === 'wire_open' && !a.busy && <Btn variant="primary" size="lg" onClick={() => act('/api/arm/grip')}>Grip</Btn>}
            {a.hold_state && a.hold_state !== 'wire_open' && !a.busy && (
              <Btn variant="primary" size="lg" onClick={() => act('/api/arm/release')}>Release</Btn>
            )}
          </div>
        </div>
      </div>

      <div className="border-t border-neutral-800 px-2 py-1">
        <Disclosure open={manualOpen} onToggle={() => setManualOpen(!manualOpen)} controls="dume-manual">
          Manual controls
        </Disclosure>
      </div>
      {manualOpen && (
        <div id="dume-manual" className="grid gap-4 border-t border-neutral-800 px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto]">
          <div className="space-y-2">
            {!manual && <p className="text-sm text-amber-200">Switch the arm to MANUAL to jog joints.</p>}
            {a.joints.map((v, i) => <JointRow key={i} i={i} value={v} limits={a.limits[i]} disabled={jogDisabled} act={act} />)}
            <div className="flex flex-wrap gap-2 pt-1">
              <Btn disabled={jogDisabled} onClick={() => act('/api/arm/claw', { open: true })}>Open claw</Btn>
              <Btn disabled={jogDisabled} onClick={() => act('/api/arm/claw', { open: false })}>Close claw</Btn>
              <Btn disabled={a.busy || !a.connected || a.needs_rehome} onClick={() => act('/api/arm/home', { confirm: false })}>Home</Btn>
              <Btn disabled={a.busy || !!a.holding} onClick={() => act('/api/arm/hold')}>Hold a wire</Btn>
              <Btn disabled={a.busy} onClick={() => act('/api/arm/grip')}>Grip</Btn>
            </div>
          </div>
          <ArmView arm={a} layout={state.layout} />
        </div>
      )}
    </section>
  )
}
