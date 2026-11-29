import { useEffect, useRef, useState } from 'react'
import { Btn, Panel } from './ui.jsx'
import { drawArm, makeProjector } from './virtualArm.js'

const BOX = '#22d3ee'
const GRID = 'rgba(74, 222, 128, 0.35)'
const GRID_MAJOR = 'rgba(74, 222, 128, 0.85)'

const partNames = (dets) => Object.fromEntries((dets?.items || []).map((it) => [it.cls, it.name]))

// What a click on the camera image does in each calibration mode.
const MODES = {
  corners: 'Click the 4 corners of the table, in any order.',
  base: 'Click where the arm’s base sits on the table.',
  spot: 'Click a spot on the table to mark it.',
}

// The simulation: live from the camera, or a captured copy of the table that the simulated arm can act on.
function SimView({ src, sb, calibrated, act }) {
  const [msg, setMsg] = useState('')
  const active = !!sb?.active
  const run = async (path, body) => {
    const r = await act(path, body)
    if (r.ok && r.message) setMsg(r.message)
    else if (!r.ok) setMsg('')
  }
  const click = (e) => {
    if (!active) return
    const b = e.currentTarget.getBoundingClientRect()
    run('/api/twin/click', { u: (e.clientX - b.left) / b.width, v: (e.clientY - b.top) / b.height })
  }
  useEffect(() => { if (!active) setMsg('') }, [active])
  const wasBusy = useRef(false)
  useEffect(() => { if (wasBusy.current && !sb?.busy) setMsg(''); wasBusy.current = !!sb?.busy }, [sb?.busy])
  return (
    <figure className="border-t border-neutral-800 bg-black">
      <div className="flex flex-wrap items-center gap-2 bg-neutral-900 px-3 py-1.5">
        {!active ? (
          <>
            <Btn size="sm" variant="primary" disabled={!calibrated} onClick={() => run('/api/twin/capture')}
              title="Copy the parts the camera sees into a simulation you can try the arm on">Capture into simulation</Btn>
            <span className="text-xs text-neutral-400">
              {calibrated ? 'Freezes the table as it is now, so you can try moves with a simulated arm without moving the real one.'
                : 'Calibrate the table first.'}
            </span>
          </>
        ) : (
          <>
            <Btn size="sm" variant="primary" disabled={!sb.selected || sb.busy || !!sb.holding}
              onClick={() => run('/api/twin/fetch', { id: sb.selected?.id })}>Fetch to hand-off</Btn>
            <Btn size="sm" disabled={!sb.holding || sb.busy} onClick={() => run('/api/twin/release')}>Release</Btn>
            <Btn size="sm" disabled={sb.busy} onClick={() => run('/api/twin/home')}>Home</Btn>
            {sb.busy && <Btn size="sm" variant="danger" onClick={() => run('/api/twin/stop')}>Stop</Btn>}
            <Btn size="sm" variant="ghost" onClick={() => run('/api/twin/reset')}>Reset</Btn>
            <Btn size="sm" variant="ghost" onClick={() => run('/api/twin/capture')} title="Capture the table again">Recapture</Btn>
            <Btn size="sm" variant="ghost" onClick={() => run('/api/twin/live')}>Back to live</Btn>
          </>
        )}
      </div>
      {active && (
        <p className="bg-neutral-900 px-3 pb-1.5 text-xs text-amber-100" aria-live="polite">
          {msg || (sb.holding ? `Holding the ${sb.holding}. Click a spot to put it there, or Release.`
            : sb.selected ? `Selected the ${sb.selected.name}. Click a spot to move it there, or Fetch to hand-off.`
              : 'Click a part to select it, then click where the arm should put it. The real arm stays still.')}
        </p>
      )}
      <img src={src} onClick={click} alt="Simulation of the table: the parts the camera found, at their real positions, and the arm"
        className={`block h-auto w-full ${active ? 'cursor-crosshair' : ''}`} />
    </figure>
  )
}

export default function CameraPanel({ state, dets, highlight, overlay, selected, setSelected, act }) {
  const imgRef = useRef(null)
  const canvasRef = useRef(null)
  const [src, setSrc] = useState(null)
  const [mode, setMode] = useState(null)
  const [clicks, setClicks] = useState([])
  const [spotName, setSpotName] = useState('')
  const [showGrid, setShowGrid] = useState(true)
  const [showArm, setShowArm] = useState(true)
  const [view, setView] = useState(null) // camera | sim | both
  const [twinSrc, setTwinSrc] = useState(null)
  const live = useRef({})
  const tipRef = useRef({})
  const [busy, setBusy] = useState(false)
  const cal = state?.calibration
  const ov = state?.calib_overlay

  // Default: both views when the arm is virtual (the simulation is where it shows best), else the camera.
  useEffect(() => {
    if (view === null && state) setView(state.virtual_arm ? 'both' : 'camera')
  }, [state, view])
  useEffect(() => {
    if (view && view !== 'camera' && !twinSrc) setTwinSrc('/twin.mjpg')
  }, [view, twinSrc])

  // Start the endless MJPEG stream only after page load, so the page itself finishes loading.
  useEffect(() => {
    const go = () => setSrc('/video.mjpg')
    if (document.readyState === 'complete') { go(); return undefined }
    window.addEventListener('load', go, { once: true })
    return () => window.removeEventListener('load', go)
  }, [])

  // Frame size in camera pixels: everything from the backend (boxes, grid, clicks) uses these units.
  const frameSize = () => {
    const img = imgRef.current
    if (img?.naturalWidth) return [img.naturalWidth, img.naturalHeight]
    if (dets?.w) return [dets.w, dets.h]
    if (ov?.w) return [ov.w, ov.h]
    return null
  }

  const paint = (now) => {
    const { dets, overlay, selected, highlight, ov, showGrid, showArm, mode, clicks, cal, varm, vgeo, names } = live.current
    const img = imgRef.current
    const c = canvasRef.current
    if (!img || !c) return
    const w = img.clientWidth
    const h = img.clientHeight
    if (c.width !== w) c.width = w
    if (c.height !== h) c.height = h
    const ctx = c.getContext('2d')
    ctx.clearRect(0, 0, w, h)
    const fs = frameSize()
    if (!fs || !w) return
    const sx = w / fs[0]
    const sy = h / fs[1]
    const P = ([x, y]) => [x * sx, y * sy]
    const seg = (a, b) => { ctx.beginPath(); ctx.moveTo(...P(a)); ctx.lineTo(...P(b)); ctx.stroke() }
    const dot = (p, r, fill) => { ctx.beginPath(); ctx.arc(...P(p), r, 0, Math.PI * 2); ctx.fillStyle = fill; ctx.fill() }
    const tag = (p, text, color) => {
      const [x, y] = P(p)
      const tw = ctx.measureText(text).width + 6
      ctx.fillStyle = 'rgba(10,10,10,0.75)'
      ctx.fillRect(x + 6, y - 16, tw, 14)
      ctx.fillStyle = color
      ctx.fillText(text, x + 9, y - 5)
    }
    ctx.font = '11px ui-sans-serif, system-ui'

    // table grid (50 mm squares; brighter lines go through the arm base)
    if (showGrid && ov) {
      for (const [a, b, major] of ov.grid) {
        ctx.strokeStyle = major ? GRID_MAJOR : GRID
        ctx.lineWidth = major ? 1.5 : 1
        seg(a, b)
      }
      ctx.strokeStyle = '#4ade80'
      ctx.lineWidth = 2
      ctx.beginPath()
      ov.quad.forEach((p, i) => (i ? ctx.lineTo(...P(p)) : ctx.moveTo(...P(p))))
      ctx.closePath()
      ctx.stroke()
      for (const [i, p] of (ov.points?.pads || []).entries()) {
        ctx.strokeStyle = '#a3a3a3'
        ctx.lineWidth = 1
        ctx.beginPath(); ctx.arc(...P(p), 6, 0, Math.PI * 2); ctx.stroke()
        tag(p, `P${i + 1}`, '#d4d4d4')
      }
      const build = ov.points?.build
      if (build) {
        ctx.setLineDash([6, 5])
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.9)'
        ctx.lineWidth = 1.5
        ctx.beginPath()
        build.forEach((p, i) => (i ? ctx.lineTo(...P(p)) : ctx.moveTo(...P(p))))
        ctx.closePath()
        ctx.stroke()
        ctx.setLineDash([])
        tag(build[0], 'Build area', '#7dd3fc')
      }
      dot(ov.base, 7, '#16a34a')
      tag(ov.base, 'Arm base (0, 0)', '#4ade80')
      for (const s of ov.spots) {
        dot(s.px, 5, '#f472b6')
        tag(s.px, `${s.name} (${s.x}, ${s.y} mm)`, '#f9a8d4')
      }
    }

    // detection boxes
    if (overlay && dets) {
      const dx = w / dets.w
      const dy = h / dets.h
      for (const it of dets.items) {
        const [x1, y1, x2, y2] = it.bbox
        const hl = highlight && highlight.id === it.id && Date.now() < highlight.until
        const sel = it.id === selected
        const pending = it.cls === 'unidentified'
        ctx.setLineDash(pending ? [4, 3] : [])
        ctx.strokeStyle = hl ? '#fde047' : sel ? '#ffffff' : pending ? '#a3a3a3' : BOX
        ctx.lineWidth = hl || sel ? 3 : 1.5
        ctx.strokeRect(x1 * dx, y1 * dy, (x2 - x1) * dx, (y2 - y1) * dy)
        const pos = cal?.source !== 'none' && cal?.source ? ` · ${Math.round(it.x)}, ${Math.round(it.y)} mm` : ''
        const label = pending ? 'identifying…'
          : `${it.name}${it.detail ? ` · ${it.detail}` : ''} ${Math.round(it.conf * 100)}%${it.confirmed ? ' ✓' : ''}${pos}`
        const tw = ctx.measureText(label).width + 6
        ctx.fillStyle = 'rgba(10,10,10,0.75)'
        ctx.fillRect(x1 * dx, y1 * dy - 15, tw, 14)
        ctx.fillStyle = hl ? '#fde047' : sel ? '#ffffff' : pending ? '#d4d4d4' : BOX
        ctx.fillText(label, x1 * dx + 3, y1 * dy - 4)
        ctx.setLineDash([])
      }
      ctx.setLineDash([5, 4])
      ctx.strokeStyle = '#f59e0b'
      ctx.lineWidth = 2
      for (const [x1, y1, x2, y2] of dets.hands) {
        ctx.strokeRect(x1 * dx, y1 * dy, (x2 - x1) * dx, (y2 - y1) * dy)
      }
      ctx.setLineDash([])
    }

    // corners clicked so far in manual calibration
    if (mode === 'corners') {
      ctx.strokeStyle = '#fbbf24'
      ctx.lineWidth = 2
      clicks.forEach((p, i) => {
        if (i) seg(clicks[i - 1], p)
        dot(p, 6, '#fbbf24')
        tag(p, `${i + 1}`, '#fde68a')
      })
    }

    // the virtual arm, eased toward where the backend says the claw is going
    if (showArm && varm && vgeo && ov?.hinv) {
      const target = varm.tip
      const prev = tipRef.current
      const dt = Math.min(0.1, (now - (prev.t || now)) / 1000)
      const k = 1 - Math.exp(-dt / 0.22)
      const cur = prev.p ? prev.p.map((v, i) => v + (target[i] - v) * k) : target
      tipRef.current = { p: cur, t: now }
      const proj = makeProjector(ov.hinv, sx, sy)
      const handoff = proj([vgeo.handoff[0], vgeo.handoff[1], 0])
      ctx.strokeStyle = 'rgba(253, 224, 71, 0.8)'
      ctx.lineWidth = 2
      ctx.beginPath(); ctx.arc(handoff[0], handoff[1], 14 * Math.max(0.5, sx), 0, Math.PI * 2); ctx.stroke()
      tag([vgeo.handoffPx[0], vgeo.handoffPx[1]], 'Hand-off', '#fde68a')
      drawArm(ctx, proj, vgeo, cur, { ...varm, name: names[varm.holding] }, Math.min(sx, sy) * (fs[0] / 960))
    }
  }

  // Redraw every animation frame (the virtual arm moves smoothly between updates); reads the latest props.
  live.current = { dets, overlay, selected, highlight, ov, showGrid, showArm, mode, clicks, cal,
    varm: state?.arm?.virtual, vgeo: state?.virtual_arm && ov?.points?.handoff
      ? { ...state.virtual_arm, handoffPx: ov.points.handoff[0] } : state?.virtual_arm, names: partNames(dets) }
  const paintRef = useRef(paint)
  paintRef.current = paint
  useEffect(() => {
    let raf = 0
    const loop = (t) => { paintRef.current(t); raf = requestAnimationFrame(loop) }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const framePoint = (e) => {
    const fs = frameSize()
    if (!fs) return null
    const r = canvasRef.current.getBoundingClientRect()
    return [((e.clientX - r.left) / r.width) * fs[0], ((e.clientY - r.top) / r.height) * fs[1]]
  }

  const startMode = (m) => { setMode(mode === m ? null : m); setClicks([]) }

  const onClick = async (e) => {
    const p = framePoint(e)
    if (!p) return
    if (mode === 'corners') {
      const next = [...clicks, p]
      if (next.length < 4) { setClicks(next); return }
      setClicks(next)
      setBusy(true)
      const r = await act('/api/calibrate/manual', { corners: next })
      setBusy(false)
      setClicks([])
      setMode(r.ok ? 'base' : null)  // straight on to the arm base
      return
    }
    if (mode === 'base') {
      const r = await act('/api/calibrate/base', { point: p })
      if (r.ok) setMode(null)
      return
    }
    if (mode === 'spot') {
      const r = await act('/api/calibrate/spot', { point: p, name: spotName })
      if (r.ok) setSpotName('')
      return
    }
    if (!dets) return
    const fx = p[0] * (dets.w / (frameSize()?.[0] || dets.w))
    const fy = p[1] * (dets.h / (frameSize()?.[1] || dets.h))
    const hit = dets.items.find((it) => fx >= it.bbox[0] - 4 && fx <= it.bbox[2] + 4 && fy >= it.bbox[1] - 4 && fy <= it.bbox[3] + 4)
    setSelected(hit ? hit.id : null)
  }

  const auto = async () => {
    setBusy(true)
    setMode(null)
    await act('/api/calibrate/table')
    setBusy(false)
  }

  const v = state?.vision
  const sel = dets?.items.find((it) => it.id === selected)
  const counts = Object.entries(dets?.counts || {}).sort()
  const blocked = (dets?.hands?.length || 0) > 0
  const calibrated = cal && cal.source !== 'none'
  const trackText = !calibrated ? 'not calibrated' : cal.locked ? 'grid locked (camera fixed)'
    : cal.tracking === 'lost' ? 'lost the table'
      : cal.tracking === 'locked' ? `following the table (${cal.quality} matches)` : 'checking…'

  return (
    <Panel title="Camera" right={<span className="text-xs text-neutral-500">{mode ? MODES[mode] : 'click a box to select a part'}</span>}>
      <div className="flex items-center gap-1 border-b border-neutral-800 px-3 py-1.5" role="group" aria-label="View">
        {[['camera', 'Camera'], ['sim', 'Simulation'], ['both', 'Both']].map(([v, label]) => (
          <Btn key={v} size="sm" variant={view === v ? 'primary' : 'ghost'} aria-pressed={view === v} onClick={() => setView(v)}>{label}</Btn>
        ))}
        <span className="ml-2 text-xs text-neutral-400">
          {view === 'camera' ? 'live camera' : 'simulation = your real parts from the camera, with the arm acting on them'}
        </span>
      </div>
      <div className={view === 'sim' ? 'hidden' : ''}>
      <div className="relative min-h-48 bg-black">
        {src && <img ref={imgRef} src={src} alt="Workspace camera" className="block h-auto w-full" />}
        <canvas ref={canvasRef} onClick={onClick}
          className={`absolute inset-0 h-full w-full ${mode ? 'cursor-copy' : 'cursor-crosshair'}`} />
        {v?.camera_error && (
          <div className="absolute inset-x-0 top-0 bg-red-600/90 px-3 py-1 text-sm">{v.camera_error}</div>
        )}
        {!mode && cal && !calibrated && v?.calibration !== 'sim' && (
          <div className="absolute inset-x-0 bottom-0 flex flex-wrap items-center gap-2 bg-neutral-950/80 px-3 py-2 text-sm">
            <span className="text-neutral-200">
              No grid yet. Looking for the table: move the phone so all four table corners are in view.
            </span>
            <div className="ml-auto flex gap-2">
              <Btn size="sm" onClick={() => startMode('corners')}>Click corners</Btn>
            </div>
          </div>
        )}
        {mode && (
          <div className="absolute inset-x-0 bottom-0 flex flex-wrap items-center gap-2 bg-neutral-950/85 px-3 py-2 text-sm">
            <span className="font-semibold text-amber-200">{MODES[mode]}</span>
            {mode === 'corners' && <span className="text-neutral-300">{clicks.length}/4</span>}
            {mode === 'spot' && (
              <input value={spotName} onChange={(e) => setSpotName(e.target.value)} placeholder="name (optional)"
                className="w-40 rounded bg-neutral-800 px-2 py-0.5 text-neutral-100 ring-1 ring-neutral-600" />
            )}
            <div className="ml-auto flex gap-2">
              {mode === 'base' && <Btn size="sm" onClick={() => setMode(null)}>Skip (use default)</Btn>}
              <Btn size="sm" variant="ghost" onClick={() => { setMode(null); setClicks([]) }}>{mode === 'spot' ? 'Done' : 'Cancel'}</Btn>
            </div>
          </div>
        )}
      </div>
      </div>
      {view !== 'camera' && twinSrc && <SimView src={twinSrc} sb={state?.sandbox} calibrated={calibrated} act={act} />}

      <div className="flex flex-wrap items-center gap-2 border-t border-neutral-800 px-3 py-2">
        <span className="text-sm text-neutral-300">Table:</span>
        <Btn size="sm" variant="primary" disabled={busy} onClick={auto}
          title="Find the table by computer vision (or the vision model) and lay a grid over it">
          {busy ? 'Working…' : 'Auto-calibrate'}
        </Btn>
        <Btn size="sm" onClick={() => startMode('corners')} disabled={busy}
          title="Click the four table corners yourself">Click corners</Btn>
        <Btn size="sm" onClick={() => startMode('base')} disabled={!calibrated}
          title="Click where the arm's base is; positions are measured from there">Set arm base</Btn>
        <Btn size="sm" onClick={() => startMode('spot')} disabled={!calibrated}
          title="Mark a spot; it stays on the same place on the table even if the camera moves">Mark spot</Btn>
        <Btn size="sm" onClick={() => act('/api/calibrate/rotate')} disabled={!calibrated}
          title="Turn the grid 90° if the arm's side of the table is wrong">Turn grid</Btn>
        <Btn size="sm" disabled={!calibrated} aria-pressed={!!cal?.locked}
          variant={cal?.locked ? 'primary' : undefined}
          onClick={() => act('/api/calibrate/lock', { on: !cal?.locked })}
          title={cal?.locked ? 'The grid is pinned. Unlock it if you move the camera.'
            : 'Pin the grid in place. Use this when the camera is on a fixed stand.'}>
          {cal?.locked ? 'Grid locked' : 'Lock grid'}
        </Btn>
        <label className="ml-auto flex items-center gap-1.5 text-xs text-neutral-300">
          <input type="checkbox" className="accent-cyan-500" checked={showGrid} onChange={(e) => setShowGrid(e.target.checked)} />
          Show grid
        </label>
        {state?.virtual_arm && (
          <label className="flex items-center gap-1.5 text-xs text-neutral-300">
            <input type="checkbox" className="accent-amber-500" checked={showArm} onChange={(e) => setShowArm(e.target.checked)} />
            Show virtual arm
          </label>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-neutral-800 px-3 py-2 text-xs text-neutral-400">
        <span>Camera <b className="text-neutral-200">{v?.camera}</b></span>
        <span>Detector <b className="text-neutral-200">{v?.detector}</b> · {v?.fps ?? 0} fps</span>
        <span>Calibration <b className={calibrated ? 'text-neutral-200' : 'text-red-400'}>{v?.calibration}</b></span>
        {cal && v?.calibration !== 'sim' && (
          <span>Tracking <b className={cal.tracking === 'lost' ? 'text-red-400' : 'text-neutral-200'}>{trackText}</b></span>
        )}
        {calibrated && cal.size && <span>Table <b className="text-neutral-200">{cal.size[0]} × {cal.size[1]} mm</b></span>}
        <span>Tracking <b className="text-neutral-200">{dets?.items.length ?? 0}</b> parts</span>
        {blocked && <span className="font-semibold text-amber-400">Hand in view: some checks paused</span>}
        {v?.warning && <span className="font-semibold text-red-400">{v.warning}</span>}
      </div>
      <div className="flex flex-wrap gap-1.5 px-3 pb-2">
        {counts.length === 0 && <span className="text-xs text-neutral-500">No parts detected</span>}
        {counts.map(([cls, n]) => (
          <span key={cls} className="rounded bg-neutral-800 px-2 py-0.5 text-xs text-neutral-200">{cls.replaceAll('_', ' ')} ×{n}</span>
        ))}
      </div>
      {sel && (
        <div className="flex flex-wrap items-center gap-2 border-t border-neutral-800 px-3 py-2 text-sm">
          <span className="text-neutral-300">
            Selected: <b>{sel.name}</b>{sel.detail && sel.cls !== 'unidentified' ? <span className="text-neutral-400"> ({sel.detail})</span> : null} ({Math.round(sel.conf * 100)}%, {sel.zone}{sel.stable ? '' : ', settling'})
            {calibrated && <> at <b>x {Math.round(sel.x)}, y {Math.round(sel.y)} mm</b></>}
          </span>
          <div className="ml-auto flex gap-2">
            <Btn onClick={() => act('/api/arm/point', { track_id: sel.id })}>Point</Btn>
            <Btn onClick={() => act('/api/arm/fetch', { track_id: sel.id })}>Fetch</Btn>
            <Btn onClick={() => act('/api/identify', { track_id: sel.id })} title="Ask GPT to identify this part from the image">What is this?</Btn>
          </div>
        </div>
      )}
    </Panel>
  )
}
