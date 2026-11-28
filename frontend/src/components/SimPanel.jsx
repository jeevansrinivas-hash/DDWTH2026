import { useState } from 'react'
import { Btn, Panel } from './ui.jsx'

const CLASSES = ['push_button', 'slide_switch', 'led', 'resistor', 'buzzer']

// Rehearsal controls: play the user / a judge and inject faults into the simulated workbench.
export default function SimPanel({ state, act }) {
  const [open, setOpen] = useState(true)
  const [cls, setCls] = useState('push_button')
  const [pin, setPin] = useState('32')
  const sim = (a, extra = {}) => act(`/api/sim/${a}`, { cls, ...extra })
  return (
    <Panel title="Simulator (rehearsal)" right={<Btn variant="ghost" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'}</Btn>}>
      {open && (
        <div className="space-y-2 p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <select className="rounded bg-neutral-800 px-2 py-1" value={cls} onChange={(e) => setCls(e.target.value)}>
              {CLASSES.map((c) => <option key={c} value={c}>{c.replace('_', ' ')}</option>)}
            </select>
            <span className="text-neutral-400">GPIO</span>
            <input className="w-14 rounded bg-neutral-800 px-2 py-1" value={pin} onChange={(e) => setPin(e.target.value)} />
            <Btn onClick={() => sim('install', { pin: pin === '' ? null : +pin })} title="User places the part in the build area, wired to this GPIO">Install / rewire</Btn>
            <Btn onClick={() => sim('remove')} title="A judge takes the part off the table">Remove from table</Btn>
            <Btn onClick={() => sim('nudge')}>Nudge</Btn>
            <Btn onClick={() => sim('occlude', { secs: 3 })} title="A hand covers the part for 3 s">Hand over part</Btn>
          </div>
          <div className="flex flex-wrap gap-2">
            <Btn variant="primary" onClick={() => sim('press')}>Press / toggle switch</Btn>
            <Btn onClick={() => sim('fail_grip')}>Fail next grip</Btn>
            {state?.sim_arm && <Btn onClick={() => sim('drop_comms', { secs: 2 })}>Drop arm comms 2 s</Btn>}
            {state?.sim_arm && <Btn onClick={() => sim('estop', { on: !state?.arm?.estop })}>{state?.arm?.estop ? 'Release E-stop' : 'Press E-stop'}</Btn>}
            <Btn variant="ghost" onClick={() => sim('restore')}>Reset table</Btn>
          </div>
        </div>
      )}
    </Panel>
  )
}
