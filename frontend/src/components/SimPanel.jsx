import { useState } from 'react'
import { Btn, Disclosure, Panel } from './ui.jsx'

const CLASSES = ['push_button', 'slide_switch', 'led', 'resistor', 'buzzer']

function Group({ title, children }) {
  return (
    <div className="space-y-1.5">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-neutral-300">{title}</h3>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </div>
  )
}

// Rehearsal controls: play the user / a judge and inject faults into the simulated workbench.
export default function SimPanel({ state, act }) {
  const [open, setOpen] = useState(true)
  const [cls, setCls] = useState('push_button')
  const [pin, setPin] = useState('32')
  const sim = (a, extra = {}) => act(`/api/sim/${a}`, { cls, ...extra })
  return (
    <Panel title="Simulator (rehearsal only)" labelledBy="sim-title"
      right={<Disclosure open={open} onToggle={() => setOpen(!open)} controls="sim-body">{open ? 'Hide' : 'Show'}</Disclosure>}>
      {open && (
        <div id="sim-body" className="space-y-4 p-4 text-sm">
          <Group title="Act as the builder or a judge">
            <label className="flex items-center gap-2">
              <span className="text-neutral-300">Part</span>
              <select className="rounded bg-neutral-800 px-2 py-1 ring-1 ring-neutral-600" value={cls} onChange={(e) => setCls(e.target.value)}>
                {CLASSES.map((c) => <option key={c} value={c}>{c.replace('_', ' ')}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2">
              <span className="text-neutral-300">on GPIO</span>
              <input inputMode="numeric" className="w-14 rounded bg-neutral-800 px-2 py-1 ring-1 ring-neutral-600" value={pin} onChange={(e) => setPin(e.target.value)} />
            </label>
            <Btn onClick={() => sim('install', { pin: pin === '' ? null : +pin })} title="The builder places the part in the build area, wired to this GPIO">Install / rewire</Btn>
            <Btn onClick={() => sim('remove')} title="A judge takes the part off the table">Remove from table</Btn>
            <Btn onClick={() => sim('nudge')} title="Move the part slightly">Nudge</Btn>
            <Btn onClick={() => sim('occlude', { secs: 3 })} title="A hand covers the part for 3 s">Hand over part</Btn>
            <Btn onClick={() => sim('press')}>Press / toggle switch</Btn>
          </Group>
          <Group title="Inject a fault">
            <Btn onClick={() => sim('fail_grip')}>Fail next grip</Btn>
            {state?.sim_arm && <Btn onClick={() => sim('drop_comms', { secs: 2 })}>Drop arm comms 2 s</Btn>}
            {state?.sim_arm && <Btn variant={state?.arm?.estop ? 'default' : 'danger'} onClick={() => sim('estop', { on: !state?.arm?.estop })}>{state?.arm?.estop ? 'Release E-stop' : 'Press E-stop'}</Btn>}
          </Group>
          <Group title="Reset">
            <Btn variant="ghost" onClick={() => sim('restore')} title="Put every simulated part back where it started">Reset table</Btn>
          </Group>
        </div>
      )}
    </Panel>
  )
}
