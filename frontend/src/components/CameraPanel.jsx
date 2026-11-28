import { useEffect, useRef, useState } from 'react'
import { Btn, Panel } from './ui.jsx'

const BOX = '#22d3ee'

export default function CameraPanel({ state, dets, highlight, overlay, selected, setSelected, act }) {
  const imgRef = useRef(null)
  const canvasRef = useRef(null)
  const [src, setSrc] = useState(null)

  // Start the endless MJPEG stream only after page load, so the page itself finishes loading.
  useEffect(() => {
    const go = () => setSrc('/video.mjpg')
    if (document.readyState === 'complete') { go(); return undefined }
    window.addEventListener('load', go, { once: true })
    return () => window.removeEventListener('load', go)
  }, [])

  useEffect(() => {
    const img = imgRef.current
    const c = canvasRef.current
    if (!img || !c) return
    const w = img.clientWidth
    const h = img.clientHeight
    if (c.width !== w) c.width = w
    if (c.height !== h) c.height = h
    const ctx = c.getContext('2d')
    ctx.clearRect(0, 0, w, h)
    if (!overlay || !dets || !w) return
    const sx = w / dets.w
    const sy = h / dets.h
    ctx.font = '11px ui-sans-serif, system-ui'
    for (const it of dets.items) {
      const [x1, y1, x2, y2] = it.bbox
      const hl = highlight && highlight.id === it.id && Date.now() < highlight.until
      const sel = it.id === selected
      ctx.strokeStyle = hl ? '#fde047' : sel ? '#ffffff' : BOX
      ctx.lineWidth = hl || sel ? 3 : 1.5
      ctx.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy)
      const label = `${it.name} ${Math.round(it.conf * 100)}%${it.confirmed ? ' ✓' : ''}`
      const tw = ctx.measureText(label).width + 6
      ctx.fillStyle = 'rgba(10,10,10,0.75)'
      ctx.fillRect(x1 * sx, y1 * sy - 15, tw, 14)
      ctx.fillStyle = hl ? '#fde047' : sel ? '#ffffff' : BOX
      ctx.fillText(label, x1 * sx + 3, y1 * sy - 4)
    }
    ctx.setLineDash([5, 4])
    ctx.strokeStyle = '#f59e0b'
    ctx.lineWidth = 2
    for (const [x1, y1, x2, y2] of dets.hands) {
      ctx.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy)
    }
    ctx.setLineDash([])
  }, [dets, overlay, selected, highlight])

  const onClick = (e) => {
    if (!dets) return
    const r = canvasRef.current.getBoundingClientRect()
    const fx = ((e.clientX - r.left) / r.width) * dets.w
    const fy = ((e.clientY - r.top) / r.height) * dets.h
    const hit = dets.items.find((it) => fx >= it.bbox[0] - 4 && fx <= it.bbox[2] + 4 && fy >= it.bbox[1] - 4 && fy <= it.bbox[3] + 4)
    setSelected(hit ? hit.id : null)
  }

  const v = state?.vision
  const sel = dets?.items.find((it) => it.id === selected)
  const counts = Object.entries(dets?.counts || {}).sort()
  const blocked = (dets?.hands?.length || 0) > 0

  return (
    <Panel title="Camera" right={<span className="text-xs text-neutral-500">click a box to select a part</span>}>
      <div className="relative min-h-48 bg-black">
        {src && <img ref={imgRef} src={src} alt="Workspace camera" className="block h-auto w-full" />}
        <canvas ref={canvasRef} onClick={onClick} className="absolute inset-0 h-full w-full cursor-crosshair" />
        {v?.camera_error && (
          <div className="absolute inset-x-0 top-0 bg-red-600/90 px-3 py-1 text-sm">{v.camera_error}</div>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-neutral-800 px-3 py-2 text-xs text-neutral-400">
        <span>Camera <b className="text-neutral-200">{v?.camera}</b></span>
        <span>Detector <b className="text-neutral-200">{v?.detector}</b> · {v?.fps ?? 0} fps</span>
        <span>Calibration <b className={v?.calibration === 'none' ? 'text-red-400' : 'text-neutral-200'}>{v?.calibration}</b></span>
        <span>Tracking <b className="text-neutral-200">{dets?.items.length ?? 0}</b> parts</span>
        {blocked && <span className="font-semibold text-amber-400">Hand in view: some checks paused</span>}
        {v?.warning && <span className="font-semibold text-red-400">{v.warning}</span>}
      </div>
      <div className="flex flex-wrap gap-1.5 px-3 pb-2">
        {counts.length === 0 && <span className="text-xs text-neutral-500">No parts detected</span>}
        {counts.map(([cls, n]) => (
          <span key={cls} className="rounded bg-neutral-800 px-2 py-0.5 text-xs text-neutral-200">{cls.replace('_', ' ')} ×{n}</span>
        ))}
      </div>
      {sel && (
        <div className="flex flex-wrap items-center gap-2 border-t border-neutral-800 px-3 py-2 text-sm">
          <span className="text-neutral-300">Selected: <b>{sel.name}</b> ({Math.round(sel.conf * 100)}%, {sel.zone}{sel.stable ? '' : ', settling'})</span>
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
