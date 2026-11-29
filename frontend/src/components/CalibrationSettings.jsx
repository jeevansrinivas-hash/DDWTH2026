import { useEffect, useState } from 'react'
import { Btn } from './ui.jsx'

// Camera choice and the real-world size of the table, for the marker-free calibration.
export default function CalibrationSettings({ state, act }) {
  const cal = state?.calibration
  const calibrated = cal && cal.source !== 'none'
  const [cams, setCams] = useState(null)
  const [width, setWidth] = useState('')
  const [depth, setDepth] = useState('')
  const [confirmReset, setConfirmReset] = useState(false)

  const loadCams = () => fetch('/api/cameras').then((r) => r.json()).then(setCams).catch(() => setCams(null))
  useEffect(() => { loadCams() }, [])
  useEffect(() => {
    if (cal?.size) { setWidth(String(cal.size[0])); setDepth(String(cal.size[1])) }
  }, [cal?.size?.[0], cal?.size?.[1]]) // eslint-disable-line react-hooks/exhaustive-deps

  const switchCam = async (value) => {
    await act('/api/camera', { camera: value })
    setTimeout(loadCams, 1500)
  }

  return (
    <>
      <div className="space-y-2 sm:col-span-2">
        <h3 className="font-semibold text-neutral-200">Camera</h3>
        {cams?.sim ? (
          <p className="text-neutral-300">Running the simulator. Start with <code>start.bat</code> to use a real camera.</p>
        ) : cams?.cameras?.length ? (
          <div className="flex flex-wrap items-center gap-2">
            <select className="rounded bg-neutral-800 px-2 py-1 ring-1 ring-neutral-600" value={cams.current ?? ''}
              onChange={(e) => switchCam(e.target.value)} aria-label="Camera">
              {cams.current == null && <option value="">Choose a camera…</option>}
              {cams.cameras.map((c) => <option key={c.index} value={c.index}>{c.name}</option>)}
            </select>
            <Btn size="sm" variant="ghost" onClick={loadCams}>Refresh list</Btn>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-neutral-300">Camera number:</span>
            {[0, 1, 2, 3].map((i) => (
              <Btn key={i} size="sm" variant={cams?.current === i ? 'primary' : 'default'} onClick={() => switchCam(String(i))}>{i}</Btn>
            ))}
          </div>
        )}
        <p className="text-xs text-neutral-400">
          Iriun: open the Iriun app on your phone and on the laptop first, then pick “Iriun Webcam”.
        </p>
      </div>

      <div className="space-y-2 sm:col-span-2">
        <h3 className="font-semibold text-neutral-200">Table calibration</h3>
        <p className="text-neutral-300">
          Use <b>Auto-calibrate</b> or <b>Click corners</b> under the camera. The green grid then stays fixed to the
          table, even if the phone moves. Enter the table’s real size so distances are in true millimetres.
        </p>
        <form className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => { e.preventDefault(); act('/api/calibrate/size', { width: +width, depth: +depth }) }}>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-neutral-400">Width along the top edge (mm)</span>
            <input type="number" min="50" max="5000" value={width} onChange={(e) => setWidth(e.target.value)}
              className="w-36 rounded bg-neutral-800 px-2 py-1 ring-1 ring-neutral-600" />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-neutral-400">Depth along the side edge (mm)</span>
            <input type="number" min="50" max="5000" value={depth} onChange={(e) => setDepth(e.target.value)}
              className="w-36 rounded bg-neutral-800 px-2 py-1 ring-1 ring-neutral-600" />
          </label>
          <Btn type="submit" size="sm">Save size</Btn>
        </form>
        {calibrated && (
          <p className="text-xs text-neutral-400">
            Arm base is {cal.base_from_corner[0]} mm from the grid’s left edge and {cal.base_from_corner[1]} mm down
            from its top edge{cal.base_clicked ? ' (you set it)' : ' (default; use Set arm base to change it)'}.
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Btn size="sm" disabled={!cal?.base_clicked} onClick={() => act('/api/calibrate/base', {})}>Reset arm base</Btn>
          <Btn size="sm" disabled={!cal?.spots?.length} onClick={() => act('/api/calibrate/spots/clear')}>
            Clear marked spots{cal?.spots?.length ? ` (${cal.spots.length})` : ''}
          </Btn>
          {!confirmReset
            ? <Btn size="sm" variant="ghost" disabled={!calibrated} onClick={() => setConfirmReset(true)}>Reset calibration…</Btn>
            : <>
                <span className="text-amber-200">Clear the grid, arm base and spots?</span>
                <Btn size="sm" variant="danger" onClick={() => { setConfirmReset(false); act('/api/calibrate/reset') }}>Reset</Btn>
                <Btn size="sm" variant="ghost" onClick={() => setConfirmReset(false)}>Cancel</Btn>
              </>}
        </div>
        {cal?.spots?.length > 0 && (
          <ul className="text-xs text-neutral-300">
            {cal.spots.map((s, i) => <li key={i}>{s.name}: x {s.x} mm, y {s.y} mm from the arm base</li>)}
          </ul>
        )}
      </div>
    </>
  )
}
