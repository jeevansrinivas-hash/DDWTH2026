import { useEffect, useState } from 'react'
import { Btn, Disclosure, Panel } from './ui.jsx'
import CalibrationSettings from './CalibrationSettings.jsx'

export default function SettingsPanel({ state, overlay, setOverlay, act }) {
  const [open, setOpen] = useState(false)
  const [speed, setSpeed] = useState(50)
  const [minConf, setMinConf] = useState(0.6)
  const s = state?.settings
  const manual = state?.arm?.mode === 'MANUAL'

  useEffect(() => {
    if (s) { setSpeed(s.speed); setMinConf(s.min_conf) }
  }, [s?.speed, s?.min_conf]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Panel title="Settings" labelledBy="settings-title"
      right={<Disclosure open={open} onToggle={() => setOpen(!open)} controls="settings-body">{open ? 'Hide' : 'Show'}</Disclosure>}>
      {open && (
        <div id="settings-body" className="grid gap-4 p-4 text-sm sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className="text-neutral-300">Arm speed: <b className="text-neutral-50">{speed}%</b></span>
            <input type="range" min="10" max="100" step="5" value={speed} className="accent-cyan-500"
              onChange={(e) => setSpeed(+e.target.value)}
              onPointerUp={() => act('/api/settings', { speed })} onKeyUp={() => act('/api/settings', { speed })} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-neutral-300">Only pick up parts detected with at least <b className="text-neutral-50">{Math.round(minConf * 100)}%</b> confidence</span>
            <input type="range" min="0.3" max="0.95" step="0.05" value={minConf} className="accent-cyan-500"
              onChange={(e) => setMinConf(+e.target.value)}
              onPointerUp={() => act('/api/settings', { min_conf: minConf })} onKeyUp={() => act('/api/settings', { min_conf: minConf })} />
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="accent-cyan-500" checked={overlay} onChange={(e) => setOverlay(e.target.checked)} />
            Show detection boxes on the camera
          </label>
          <label className="flex items-center gap-2">
            <span className="text-neutral-300">Guidance style</span>
            <select className="rounded bg-neutral-800 px-2 py-1 ring-1 ring-neutral-600" value={s?.style ?? 'teacher'}
              onChange={(e) => act('/api/settings', { style: e.target.value })}>
              <option value="teacher">Teacher (explains why)</option>
              <option value="expert">Expert (concise)</option>
            </select>
          </label>

          <CalibrationSettings state={state} act={act} />

          <div className="space-y-2 sm:col-span-2">
            <h3 className="font-semibold text-neutral-200">Arm calibration</h3>
            <p className="text-neutral-300">
              In MANUAL: send the arm to a pad, jog the claw tip onto the pad’s dot with Manual controls, then press Record.
              Do this for all four pads, then press Save calibration.
            </p>
            {!manual && <p className="text-amber-200">Switch the arm to MANUAL first.</p>}
            <div className="flex flex-wrap items-center gap-2">
              {(state?.layout?.pads || []).map((_, i) => (
                <Btn key={i} disabled={!manual} onClick={() => act('/api/calibrate/arm/goto', { pad: i })}>Go to P{i + 1}</Btn>
              ))}
              <Btn disabled={!manual} onClick={() => act('/api/calibrate/arm/record')}>Record this pad</Btn>
              <Btn variant="primary" disabled={!manual} onClick={() => act('/api/calibrate/arm/fit')}>Save calibration</Btn>
            </div>
          </div>
        </div>
      )}
    </Panel>
  )
}
