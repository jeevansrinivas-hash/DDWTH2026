import { useEffect, useRef, useState } from 'react'
import { Btn, Disclosure, Panel } from './ui.jsx'

const GOAL = 80 // photos per part type that usually trains well

// Save camera photos with labelled boxes, to train your own fast GPU detector with train.bat.
export default function TrainingPanel({ state, act }) {
  const [open, setOpen] = useState(false)
  const [auto, setAuto] = useState(false)
  const [busy, setBusy] = useState(false)
  const [stamp, setStamp] = useState(0)
  const busyRef = useRef(false)
  const ds = state?.dataset
  const online = state?.ai?.online

  const capture = async () => {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    const r = await act('/api/dataset/capture')
    busyRef.current = false
    setBusy(false)
    if (r.ok) setStamp(Date.now())
    else setAuto(false)
  }

  useEffect(() => {
    if (!auto) return undefined
    const t = setInterval(capture, 6000)
    return () => clearInterval(t)
  }, [auto]) // eslint-disable-line react-hooks/exhaustive-deps

  const parts = Object.entries(ds?.parts || {})

  return (
    <Panel title="Training photos" labelledBy="training-title"
      right={<Disclosure open={open} onToggle={() => setOpen(!open)} controls="training-body">{open ? 'Hide' : 'Show'}</Disclosure>}>
      {open && (
        <div id="training-body" className="grid gap-3 p-4 text-sm">
          <p className="text-neutral-300">
            Teach a fast detector that runs on your GPU. Put parts on the table, save a photo, move them around,
            save again. {online ? 'Each photo is labelled by the vision model.' : 'Without an API key, the live detector’s boxes are saved.'} Aim
            for about {GOAL} photos of each part in different spots, angles and lighting, then double-click <code>train.bat</code>.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Btn variant="primary" disabled={busy} onClick={capture}>{busy ? 'Labelling…' : 'Save photo'}</Btn>
            <label className="flex items-center gap-1.5 text-neutral-300">
              <input type="checkbox" className="accent-cyan-500" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
              Save one every 6 s
            </label>
            <Btn variant="ghost" disabled={!ds?.photos} onClick={async () => { await act('/api/dataset/undo'); setStamp(Date.now()) }}>
              Remove last
            </Btn>
            <span className="ml-auto text-neutral-400"><b className="text-neutral-100">{ds?.photos ?? 0}</b> photos</span>
          </div>
          {parts.length > 0 && (
            <ul className="grid gap-1 sm:grid-cols-2">
              {parts.map(([cls, n]) => (
                <li key={cls} className="flex items-center gap-2">
                  <span className="w-32 truncate text-neutral-300">{cls.replaceAll('_', ' ')}</span>
                  <span className="h-1.5 flex-1 rounded bg-neutral-800">
                    <span className={`block h-1.5 rounded ${n >= GOAL ? 'bg-emerald-500' : 'bg-cyan-600'}`}
                      style={{ width: `${Math.min(100, (n / GOAL) * 100)}%` }} />
                  </span>
                  <span className="w-10 text-right text-xs text-neutral-400">{n}</span>
                </li>
              ))}
            </ul>
          )}
          {ds?.last && (
            <figure className="space-y-1">
              <img src={`/api/dataset/last.jpg?t=${stamp || ds.last}`} alt="Last saved training photo with its labelled boxes"
                className="w-full rounded ring-1 ring-neutral-800" />
              <figcaption className="text-xs text-neutral-400">
                Last photo and its boxes. If a box is wrong or missing, press Remove last. Saved in {ds.folder}
              </figcaption>
            </figure>
          )}
        </div>
      )}
    </Panel>
  )
}
