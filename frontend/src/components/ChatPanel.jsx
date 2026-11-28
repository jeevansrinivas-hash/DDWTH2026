import { useEffect, useRef, useState } from 'react'
import { postForm } from '../api.js'
import { makeRecognizer, speak } from '../voice.js'
import { Badge, Btn, STATE_STYLE } from './ui.jsx'

function IntakeForm({ act, toast }) {
  const [text, setText] = useState('')
  const [file, setFile] = useState(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    if (!text.trim() && !file) return
    setBusy(true)
    const f = new FormData()
    f.append('text', text)
    if (file) f.append('file', file)
    const r = await postForm('/api/project', f)
    if (!r.ok) toast(r.message || r.detail || 'Upload failed')
    setBusy(false)
    setText('')
    setFile(null)
  }
  return (
    <form onSubmit={submit} className="space-y-2 border-b border-neutral-800 p-3">
      <p className="text-sm text-neutral-300">What do you want to build?</p>
      <textarea className="h-16 w-full resize-none rounded bg-neutral-800 p-2 text-sm outline-none ring-cyan-500 focus:ring-1"
        placeholder="e.g. A button that turns on an LED with my ESP32" value={text} onChange={(e) => setText(e.target.value)} />
      <div className="flex flex-wrap items-center gap-2">
        <label className="cursor-pointer rounded bg-neutral-800 px-3 py-1.5 text-sm ring-1 ring-neutral-700 hover:bg-neutral-700">
          {file ? file.name : 'Attach manual (PDF, text, photo)'}
          <input type="file" className="hidden" accept=".pdf,.txt,.md,.png,.jpg,.jpeg,.webp" onChange={(e) => setFile(e.target.files[0] || null)} />
        </label>
        <Btn type="submit" variant="primary" disabled={busy}>{busy ? 'Planning…' : 'Start'}</Btn>
        <Btn variant="ghost" onClick={() => act('/api/project/demo')}>Load demo kit</Btn>
      </div>
    </form>
  )
}

function StepCard({ project, style, act }) {
  const [why, setWhy] = useState(false)
  if (project.complete) {
    return (
      <div className="border-b border-neutral-800 p-3">
        <div className="rounded bg-emerald-500/10 p-3 text-emerald-300 ring-1 ring-emerald-500/40">
          <b>{project.title}</b>: all {project.steps.length} steps verified.
        </div>
      </div>
    )
  }
  const s = project.steps[project.current]
  const st = s.status || {}
  return (
    <div className="space-y-2 border-b border-neutral-800 p-3">
      <div className="flex items-center gap-2">
        <span className="text-xs text-neutral-400">Step {s.index + 1}/{project.steps.length}</span>
        <div className="flex gap-1">
          {project.steps.map((x) => (
            <span key={x.id} className={`h-1.5 w-5 rounded ${x.status?.state === 'verified' ? 'bg-emerald-400' : x.index === project.current ? 'bg-cyan-400' : 'bg-neutral-700'}`} />
          ))}
        </div>
        <span className="ml-auto"><Badge state={st.state} /></span>
      </div>
      <h3 className="font-semibold">{s.title}</h3>
      <p className="text-sm text-neutral-200">{s.instruction}</p>
      {s.schematic_url && <img src={s.schematic_url} alt="Wiring schematic" className="max-h-44 w-auto max-w-full rounded ring-1 ring-neutral-800" />}
      {st.message && <p className={`rounded px-2 py-1 text-sm ring-1 ${STATE_STYLE[st.state] || STATE_STYLE.waiting}`}>{st.message}</p>}
      {st.evidence && <p className="text-xs text-neutral-500">Evidence: {st.evidence}</p>}
      {s.explain && (style === 'teacher' || why) && <p className="text-sm text-neutral-400">{s.explain}</p>}
      <div className="flex gap-2">
        {style !== 'teacher' && s.explain && <Btn variant="ghost" onClick={() => setWhy(!why)}>{why ? 'Hide why' : 'Why?'}</Btn>}
        <Btn variant="ghost" onClick={() => act('/api/step/recheck')}>Check again</Btn>
        {s.check === 'manual' && <Btn onClick={() => act('/api/step/confirm')}>Mark done</Btn>}
      </div>
    </div>
  )
}

function PartsList({ rows }) {
  const allOk = rows?.every((r) => r.status === 'ok')
  const [open, setOpen] = useState(!allOk)
  useEffect(() => { if (!allOk) setOpen(true) }, [allOk])
  if (!rows?.length) return null
  const icon = { ok: '✓', missing: '✗', short: '!', unchecked: '?' }
  const color = { ok: 'text-emerald-400', missing: 'text-red-400', short: 'text-amber-400', unchecked: 'text-neutral-400' }
  return (
    <div className="border-b border-neutral-800 px-3 py-2">
      <button className="text-xs font-semibold text-neutral-400" onClick={() => setOpen(!open)}>
        Parts {open ? '▾' : '▸'} {rows.filter((r) => r.status !== 'ok').length ? <span className="text-red-400">· missing items</span> : <span className="text-emerald-400">· all present</span>}
      </button>
      {open && (
        <ul className="mt-1 grid grid-cols-2 gap-x-4 text-sm">
          {rows.map((r) => (
            <li key={r.cls} className="flex items-baseline gap-1.5" title={r.note || ''}>
              <span className={color[r.status]}>{icon[r.status]}</span>
              <span>{r.name}{r.spec ? <span className="text-neutral-500"> ({r.spec}{r.note ? ', unverified' : ''})</span> : null}</span>
              <span className="ml-auto text-neutral-500">{r.have ?? '?'}/{r.need}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function Message({ m, state, act }) {
  if (m.role === 'user') {
    return <div className="ml-10 self-end rounded-lg bg-cyan-700/40 px-3 py-2 text-sm whitespace-pre-wrap">{m.text}</div>
  }
  const base = 'mr-6 rounded-lg px-3 py-2 text-sm whitespace-pre-wrap'
  if (m.kind === 'step') {
    return (
      <div className={`${base} bg-neutral-800 ring-1 ring-cyan-500/30`}>
        {m.text}
        {m.data?.schematic && <img src={m.data.schematic} alt="Wiring schematic" className="mt-2 max-h-32 w-auto max-w-full rounded" />}
        {m.data?.explain && <p className="mt-1 text-neutral-400">{m.data.explain}</p>}
      </div>
    )
  }
  if (m.kind === 'verify') {
    const st = m.data?.state
    return <div className={`${base} ring-1 ${STATE_STYLE[st] || STATE_STYLE.waiting}`}>{m.text}</div>
  }
  if (m.kind === 'offer') {
    const live = state?.offer && m.data && state.offer.id === m.data.id
    return (
      <div className={`${base} bg-amber-500/10 ring-1 ring-amber-500/40`}>
        {m.text}
        {live && (
          <div className="mt-2 flex gap-2">
            <Btn variant="primary" onClick={() => act('/api/offer/accept')}>Use {m.data.substitute_name}</Btn>
            <Btn onClick={() => act('/api/offer/decline')}>No, wait</Btn>
          </div>
        )}
      </div>
    )
  }
  if (m.kind === 'identify') {
    return (
      <div className={`${base} bg-neutral-800 ring-1 ring-violet-500/40`}>
        {m.text}
        <div className="mt-2 flex gap-2">
          {m.data?.part_class && <Btn onClick={() => act('/api/identify/confirm', { track_id: m.data.track_id, cls: m.data.part_class })}>Yes, confirm</Btn>}
          <Btn variant="ghost" onClick={() => act('/api/chat', { text: "That's not right" })}>Not right</Btn>
        </div>
      </div>
    )
  }
  const tone = m.kind === 'warn' ? 'bg-amber-500/10 ring-1 ring-amber-500/30' : m.kind === 'question' ? 'bg-cyan-500/10 ring-1 ring-cyan-500/40' : 'bg-neutral-800'
  return <div className={`${base} ${tone}`}>{m.text}</div>
}

export default function ChatPanel({ state, chat, act, toast, speakOn, setSpeakOn }) {
  const [text, setText] = useState('')
  const [listening, setListening] = useState(false)
  const recRef = useRef(null)
  const endRef = useRef(null)
  const spokenRef = useRef(null)
  const project = state?.project

  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end' }) }, [chat.length])

  useEffect(() => {
    if (!chat.length) return
    const last = chat[chat.length - 1]
    if (spokenRef.current === null) { spokenRef.current = last.id; return }
    if (last.id > spokenRef.current) {
      spokenRef.current = last.id
      if (speakOn && last.role === 'assistant') speak(last.text)
    }
  }, [chat, speakOn])

  const send = async (t) => {
    const msg = (t ?? text).trim()
    if (!msg) return
    setText('')
    const r = await act('/api/chat', { text: msg })
    if (!r.ok) toast(r.message || 'Message failed')
  }

  const mic = () => {
    if (listening) { recRef.current?.stop(); return }
    const r = makeRecognizer((t) => send(t), setListening)
    if (!r) { toast('Speech recognition is not supported in this browser (use Chrome or Edge).'); return }
    recRef.current = r
    setListening(true)
    r.start()
  }

  return (
    <section className="flex min-h-0 flex-col rounded-lg border border-neutral-800 bg-neutral-900">
      <header className="flex items-center gap-2 border-b border-neutral-800 px-3 py-2">
        <h2 className="text-sm font-semibold text-neutral-300">JARVIS</h2>
        {project && <span className="truncate text-xs text-neutral-500">{project.title}</span>}
        <div className="ml-auto flex items-center gap-1">
          <Btn variant="ghost" title="Read replies aloud" onClick={() => setSpeakOn(!speakOn)}>{speakOn ? 'Voice: on' : 'Voice: off'}</Btn>
          {project && <Btn variant="ghost" onClick={() => act('/api/project/reset')}>New project</Btn>}
        </div>
      </header>
      <div className="max-h-[55%] shrink-0 overflow-y-auto">
        {!project && <IntakeForm act={act} toast={toast} />}
        {project && <StepCard project={project} style={state.settings?.style} act={act} />}
        {project && <PartsList rows={state.parts} />}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="flex flex-col gap-2 p-3">
          {chat.map((m) => <Message key={m.id} m={m} state={state} act={act} />)}
          <div ref={endRef} />
        </div>
      </div>
      {state?.pending_question && (
        <div className="border-t border-cyan-500/40 bg-cyan-500/10 px-3 py-1.5 text-xs text-cyan-200">Answering: {state.pending_question}</div>
      )}
      <form className="flex gap-2 border-t border-neutral-800 p-2" onSubmit={(e) => { e.preventDefault(); send() }}>
        <button type="button" onClick={mic} title="Speak (speech-to-text)"
          className={`rounded px-3 text-sm ${listening ? 'bg-red-600 text-white' : 'bg-neutral-800 ring-1 ring-neutral-700 hover:bg-neutral-700'}`}>
          {listening ? '● Listening' : 'Mic'}
        </button>
        <input className="min-w-0 flex-1 rounded bg-neutral-800 px-3 py-2 text-sm outline-none ring-cyan-500 focus:ring-1"
          placeholder='Ask anything, or "fetch the LED", "hold this wire", "release"…' value={text} onChange={(e) => setText(e.target.value)} />
        <Btn type="submit" variant="primary">Send</Btn>
      </form>
    </section>
  )
}
