import { useEffect, useState } from 'react'
import { Btn, Panel } from './ui.jsx'

export default function SettingsPanel({ state, overlay, setOverlay, speakOn, setSpeakOn, act }) {
  const [open, setOpen] = useState(false)
  const [speed, setSpeed] = useState(50)
  const [minConf, setMinConf] = useState(0.6)
  const [confirmCal, setConfirmCal] = useState(false)
  const s = state?.settings

  useEffect(() => {
    if (s) { setSpeed(s.speed); setMinConf(s.min_conf) }
  }, [s?.speed, s?.min_conf]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Panel title="Settings" right={<Btn variant="ghost" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'}</Btn>}>
      {open && (
        <div className="grid gap-4 p-3 text-sm sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className="text-neutral-400">Movement speed: <b className="text-neutral-100">{speed}%</b></span>
            <input type="range" min="10" max="100" step="5" value={speed}
              onChange={(e) => setSpeed(+e.target.value)}
              onPointerUp={() => act('/api/settings', { speed })} onKeyUp={() => act('/api/settings', { speed })} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-neutral-400">Min. detection confidence for pickup: <b className="text-neutral-100">{Math.round(minConf * 100)}%</b></span>
            <input type="range" min="0.3" max="0.95" step="0.05" value={minConf}
              onChange={(e) => setMinConf(+e.target.value)}
              onPointerUp={() => act('/api/settings', { min_conf: minConf })} onKeyUp={() => act('/api/settings', { min_conf: minConf })} />
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={overlay} onChange={(e) => setOverlay(e.target.checked)} />
            Show detection overlay
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={speakOn} onChange={(e) => setSpeakOn(e.target.checked)} />
            Read replies aloud (voice)
          </label>
          <label className="flex items-center gap-2">
            <span className="text-neutral-400">Guidance style</span>
            <select className="rounded bg-neutral-800 px-2 py-1" value={s?.style ?? 'teacher'}
              onChange={(e) => act('/api/settings', { style: e.target.value })}>
              <option value="teacher">Teacher (explain why)</option>
              <option value="expert">Expert (concise)</option>
            </select>
          </label>
          <div className="flex items-center gap-2">
            {!confirmCal
              ? <Btn onClick={() => setConfirmCal(true)}>Calibrate table…</Btn>
              : <>
                  <span className="text-amber-300">All 4 markers visible?</span>
                  <Btn variant="primary" onClick={() => { setConfirmCal(false); act('/api/calibrate/table') }}>Calibrate</Btn>
                  <Btn variant="ghost" onClick={() => setConfirmCal(false)}>Cancel</Btn>
                </>}
          </div>
          <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
            <span className="text-neutral-400" title="MANUAL mode: go to a pad, jog the claw tip onto the dot, Record; repeat, then Fit">Arm calibration</span>
            {(state?.layout?.pads || []).map((_, i) => (
              <Btn key={i} onClick={() => act('/api/calibrate/arm/goto', { pad: i })}>P{i + 1}</Btn>
            ))}
            <Btn onClick={() => act('/api/calibrate/arm/record')}>Record</Btn>
            <Btn variant="primary" onClick={() => act('/api/calibrate/arm/fit')}>Fit offsets</Btn>
          </div>
        </div>
      )}
    </Panel>
  )
}
