import { useEffect, useRef, useState } from 'react'
import { postForm } from '../api.js'
import { makeRecognizer, speak } from '../voice.js'
import { Badge, Btn, Icon, STATE_STYLE, partName } from './ui.jsx'

// No project yet: type what you want to build in the chat box below. These are the shortcuts.
function IntakeForm({ act, toast }) {
  const [busy, setBusy] = useState(false)
  const upload = async (file) => {
    if (!file) return
    setBusy(true)
    const f = new FormData()
    f.append('text', '')
    f.append('file', file)
    const r = await postForm('/api/project', f)
    setBusy(false)
    if (!r.ok) toast(r.message || r.detail || 'Couldn’t read that manual. Check the backend, then try again.')
  }
  return (
    <div className="flex flex-wrap items-center gap-2 px-4 py-3">
      <label className="cursor-pointer rounded bg-neutral-800 px-3 py-1.5 text-sm ring-1 ring-neutral-600 hover:bg-neutral-700 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-cyan-300">
        {busy ? 'Reading manual…' : 'Attach manual (PDF, text, photo)'}
        <input type="file" className="sr-only" accept=".pdf,.txt,.md,.png,.jpg,.jpeg,.webp" disabled={busy}
          onChange={(e) => { upload(e.target.files[0]); e.target.value = '' }} />
      </label>
      <Btn onClick={() => act('/api/project/ideas')} title="Octo looks at the parts on the table and suggests projects">
        What can I build with these parts?
      </Btn>
      <Btn variant="ghost" onClick={() => act('/api/project/demo')}>Load demo kit</Btn>
    </div>
  )
}

// Parts for this step that the arm can bring: on a pickup pad right now (the virtual arm reaches anywhere
// outside the build area).
function fetchable(step, dets, rows, virtual) {
  const seen = new Map()
  for (const it of dets?.items || []) {
    const reachable = it.zone?.startsWith('pad') || (virtual && (it.zone === 'loose' || it.zone === 'handoff'))
    if (!reachable || !step.parts_needed.includes(it.cls) || seen.has(it.cls)) continue
    seen.set(it.cls, { cls: it.cls, name: partName(it.cls, rows), pad: it.zone.startsWith('pad') ? `P${it.zone.slice(3)}` : null })
  }
  return [...seen.values()]
}

function Finale({ project, onLogs, onNew }) {
  return (
    <div className="space-y-3 p-4">
      <div className="flex items-center gap-2 text-emerald-200">
        <Icon name="check" className="h-6 w-6" />
        <p className="text-2xl font-semibold">Build verified</p>
      </div>
      <p className="text-base text-neutral-200">{project.title}: all {project.steps.length} steps checked against the camera and the project board.</p>
      <ol className="space-y-1.5">
        {project.steps.map((s) => (
          <li key={s.id} className="flex gap-2 text-sm">
            <Icon name="check" className="mt-0.5 h-4 w-4 text-emerald-300" />
            <span>
              <span className="font-semibold text-neutral-100">{s.title}</span>
              {s.status?.evidence && <span className="text-neutral-300"> · {s.status.evidence}</span>}
            </span>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-2 pt-1">
        <Btn onClick={onLogs}>Show the full log</Btn>
        <Btn variant="ghost" onClick={onNew}>Start a new project</Btn>
      </div>
    </div>
  )
}

function StepCard({ project, style, act, dets, rows, arm }) {
  const [why, setWhy] = useState(false)
  const s = project.steps[project.current]
  const st = s.status || {}
  const canFetch = arm?.connected && !arm.busy && !arm.holding && !arm.needs_rehome && !arm.estop
  const bring = st.state === 'verified' ? [] : fetchable(s, dets, rows, arm?.virtual)
  const showWhy = s.explain && (style === 'teacher' || why)
  return (
    <div className="flex min-h-0 flex-col">
      {/* Long steps scroll here; the faded bottom edge signals more below, and the actions stay pinned. */}
      <div className="min-h-0 space-y-3 overflow-y-auto px-4 pt-3 pb-5 [mask-image:linear-gradient(to_bottom,black_calc(100%-1.25rem),transparent)]">
        <div className="flex items-center gap-2">
          <span className="text-sm text-neutral-300">Step {s.index + 1} of {project.steps.length}</span>
          <div className="flex gap-1" aria-hidden="true">
            {project.steps.map((x) => (
              <span key={x.id} className={`h-1.5 w-5 rounded ${x.status?.state === 'verified' ? 'bg-emerald-400' : x.index === project.current ? 'bg-cyan-300' : 'bg-neutral-700'}`} />
            ))}
          </div>
          <span className="ml-auto"><Badge state={st.state} /></span>
        </div>
        <h3 className="text-2xl font-semibold leading-tight text-balance">{s.title}</h3>
        <p className="max-w-[65ch] text-lg leading-snug text-neutral-100 text-pretty">{s.instruction}</p>
        {s.safety?.length > 0 && (
          <div className="rounded bg-amber-500/10 px-3 py-2 ring-1 ring-amber-500/40">
            <p className="text-sm font-semibold text-amber-200">Safety for this step</p>
            <ul className="list-disc space-y-0.5 pl-5 text-sm text-amber-100">
              {s.safety.map((n, i) => <li key={i} className={n.startsWith('STOP') ? 'font-semibold text-red-300' : ''}>{n}</li>)}
            </ul>
          </div>
        )}
        {s.schematic_url && <img src={s.schematic_url} alt={`Wiring schematic for: ${s.title}`} className="max-h-40 w-auto max-w-full rounded ring-1 ring-neutral-800" />}
        {st.message && <p role="status" className={`rounded px-3 py-2 text-base ring-1 ${STATE_STYLE[st.state] || STATE_STYLE.waiting}`}>{st.message}</p>}
        {st.evidence && <p className="text-sm text-neutral-300"><span className="font-semibold text-neutral-200">Evidence:</span> {st.evidence}</p>}
        {showWhy && <p className="max-w-[65ch] text-base text-neutral-300 text-pretty">{s.explain}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2 border-t border-neutral-800/70 px-4 py-2.5">
        {bring.map((p) => (
          <Btn key={p.cls} variant="primary" disabled={!canFetch} onClick={() => act('/api/arm/fetch', { cls: p.cls })}
            title={canFetch ? `The arm picks the ${p.name} up${p.pad ? ` from pad ${p.pad}` : ''} and brings it to the handoff ${arm?.virtual ? 'spot' : 'pad'}` : 'The arm is busy or holding something'}>
            {p.pad ? `Fetch the ${p.name} from ${p.pad}` : `Show me the ${p.name}`}
          </Btn>
        ))}
        {s.check === 'manual' && <Btn variant={bring.length ? 'default' : 'primary'} onClick={() => act('/api/step/confirm')}>Mark step done</Btn>}
        <Btn onClick={() => act('/api/step/recheck')}>Check again</Btn>
        <Btn onClick={() => act('/api/step/look')} title="Octo looks at a photo of the build area and points out mistakes (an AI opinion; it never marks a step done)">
          Check my wiring (photo)
        </Btn>
        {style !== 'teacher' && s.explain && <Btn variant="ghost" aria-expanded={why} onClick={() => setWhy(!why)}>{why ? 'Hide why' : 'Why?'}</Btn>}
      </div>
    </div>
  )
}

const PART_ICON = { ok: 'check', missing: 'x', short: 'alert', unchecked: 'dot' }
const PART_COLOR = { ok: 'text-emerald-300', missing: 'text-red-300', short: 'text-amber-300', unchecked: 'text-neutral-400' }
const PART_SR = { ok: 'present', missing: 'missing', short: 'not enough', unchecked: 'not checked' }

function PartsList({ rows }) {
  const problems = rows?.filter((r) => r.status === 'missing' || r.status === 'short') || []
  const unchecked = rows?.filter((r) => r.status === 'unchecked') || []
  const [open, setOpen] = useState(false)
  useEffect(() => { if (problems.length) setOpen(true) }, [problems.length])
  if (!rows?.length) return null
  const summary = problems.length
    ? <span className="text-red-200">{problems.map((r) => r.name).join(', ')} {problems.length === 1 ? 'is' : 'are'} missing</span>
    : unchecked.length
      ? <span className="text-neutral-300">{rows.length - unchecked.length} present, {unchecked.length} not checkable by camera</span>
      : <span className="text-emerald-200">All {rows.length} present</span>
  return (
    <div className="border-t border-neutral-800 px-4 py-2">
      <button type="button" aria-expanded={open} aria-controls="parts-list" onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 rounded text-left text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-300">
        <span className="font-semibold text-neutral-200">Parts</span>
        {summary}
        <Icon name={open ? 'chevronUp' : 'chevronDown'} className="ml-auto h-4 w-4 text-neutral-300" />
      </button>
      {open && (
        <ul id="parts-list" className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-0.5 text-sm">
          {rows.map((r) => (
            <li key={r.cls} className="flex items-center gap-1.5" title={r.note || undefined}>
              <span className={PART_COLOR[r.status]}><Icon name={PART_ICON[r.status]} /></span>
              <span className="sr-only">{PART_SR[r.status]}:</span>
              <span className="min-w-0 truncate">{r.name}{r.spec ? <span className="text-neutral-400"> ({r.spec}{r.note ? ', unverified' : ''})</span> : null}</span>
              <span className="ml-auto tabular-nums text-neutral-300">{r.have ?? '?'}/{r.need}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function Message({ m, state, act, project }) {
  if (m.role === 'user') {
    return <div className="ml-10 self-end rounded-lg bg-cyan-800/50 px-3 py-2 text-sm whitespace-pre-wrap">{m.text}</div>
  }
  const base = 'mr-6 rounded-lg px-3 py-2 text-sm whitespace-pre-wrap'
  if (m.kind === 'step') {
    // The step card above shows the full step; the transcript keeps a one-line marker.
    const isCurrent = project && !project.complete && m.data?.step === project.current
    return (
      <div className={`${base} bg-neutral-800/60 ring-1 ring-cyan-500/30`}>
        <span className="font-semibold">{m.text.split('\n')[0]}</span>
        {isCurrent && <span className="text-neutral-300"> · shown above</span>}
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
            <Btn variant="primary" onClick={() => act('/api/offer/accept')}>Use the {m.data.substitute_name}</Btn>
            <Btn onClick={() => act('/api/offer/decline')}>No, wait for the original</Btn>
          </div>
        )}
      </div>
    )
  }
  if (m.kind === 'ideas') {
    return (
      <div className={`${base} space-y-2 bg-neutral-800`}>
        <p>{m.text}</p>
        <ul className="grid gap-2">
          {(m.data?.ideas || []).map((i, k) => (
            <li key={k} className="whitespace-normal rounded bg-neutral-900/70 p-2.5 ring-1 ring-neutral-700">
              <div className="flex flex-wrap items-baseline gap-2">
                <b className="text-base text-neutral-100">{i.title}</b>
                {i.difficulty && <span className="text-xs text-neutral-400">{i.difficulty}</span>}
              </div>
              {i.summary && <p className="text-neutral-300">{i.summary}</p>}
              {i.uses?.length > 0 && <p className="text-xs text-neutral-400">Uses: {i.uses.join(', ')}</p>}
              {i.extra_parts?.length > 0 && (
                <p className="text-xs text-amber-200">Also needs: {i.extra_parts.map((e) => `${e.name}${e.why ? ` (${e.why})` : ''}`).join('; ')}</p>
              )}
              {!project && (
                <Btn size="sm" variant="primary" className="mt-1.5" onClick={() => {
                  const f = new FormData()
                  f.append('text', i.request)
                  postForm('/api/project', f)
                }}>Plan this one</Btn>
              )}
            </li>
          ))}
        </ul>
      </div>
    )
  }
  if (m.kind === 'safety') {
    return <div className={`${base} bg-amber-500/10 ring-1 ring-amber-500/40 text-amber-50`}>{m.text}</div>
  }
  if (m.kind === 'tip') {
    return <div className={`${base} bg-emerald-500/10 ring-1 ring-emerald-500/30`}>{m.text}</div>
  }
  if (m.kind === 'identify') {
    return (
      <div className={`${base} bg-neutral-800 ring-1 ring-violet-500/40`}>
        {m.text}
        <div className="mt-2 flex gap-2">
          {m.data?.part_class && <Btn onClick={() => act('/api/identify/confirm', { track_id: m.data.track_id, cls: m.data.part_class })}>Yes, that’s right</Btn>}
          <Btn variant="ghost" onClick={() => act('/api/chat', { text: "That's not right" })}>Not right</Btn>
        </div>
      </div>
    )
  }
  const tone = m.kind === 'warn' ? 'bg-amber-500/10 ring-1 ring-amber-500/30' : m.kind === 'question' ? 'bg-cyan-500/10 ring-1 ring-cyan-500/40' : 'bg-neutral-800'
  return <div className={`${base} ${tone}`}>{m.text}</div>
}

export default function ChatPanel({ state, chat, dets, act, toast, speakOn, setSpeakOn, onLogs }) {
  const [text, setText] = useState('')
  const [listening, setListening] = useState(false)
  const [confirmNew, setConfirmNew] = useState(false)
  const recRef = useRef(null)
  const endRef = useRef(null)
  const spokenRef = useRef(null)
  const project = state?.project

  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end' }) }, [chat.length])
  useEffect(() => { setConfirmNew(false) }, [project?.id])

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
    await act('/api/chat', { text: msg })
  }

  const mic = () => {
    if (listening) { recRef.current?.stop(); return }
    const r = makeRecognizer((t) => send(t), setListening)
    if (!r) { toast('Speech recognition needs Chrome or Edge. You can still type commands.'); return }
    recRef.current = r
    setListening(true)
    r.start()
  }

  const startOver = () => { setConfirmNew(false); act('/api/project/reset') }

  return (
    <section aria-labelledby="octo-title" className="flex min-h-0 flex-col rounded-lg border border-neutral-800 bg-neutral-900">
      <header className="flex flex-wrap items-center gap-2 border-b border-neutral-800 px-4 py-2">
        <h2 id="octo-title" className="text-sm font-semibold tracking-wide text-neutral-300">Octo</h2>
        {project && <span className="min-w-0 truncate text-sm text-neutral-300">{project.title}</span>}
        <div className="ml-auto flex items-center gap-1">
          {!confirmNew && (
            <>
              <Btn variant="ghost" size="sm" aria-pressed={speakOn} onClick={() => setSpeakOn(!speakOn)}
                title="Read Octo’s replies aloud">
                Read aloud: <b className={speakOn ? 'text-emerald-200' : 'text-neutral-300'}>{speakOn ? 'On' : 'Off'}</b>
              </Btn>
              {project && <Btn variant="ghost" size="sm" onClick={() => setConfirmNew(true)}>New project</Btn>}
            </>
          )}
          {confirmNew && (
            <>
              <span className="text-sm text-amber-200">Start over? This clears the current build’s progress.</span>
              <Btn variant="danger" size="sm" onClick={startOver}>Start over</Btn>
              <Btn variant="ghost" size="sm" onClick={() => setConfirmNew(false)}>Keep building</Btn>
            </>
          )}
        </div>
      </header>

      <div className="flex max-h-[68%] min-h-0 shrink-0 flex-col">
        {!project && <IntakeForm act={act} toast={toast} />}
        {project && !project.complete && (
          <StepCard project={project} style={state.settings?.style} act={act} dets={dets} rows={state.parts} arm={state.arm} />
        )}
        {project?.complete && <Finale project={project} onLogs={onLogs} onNew={() => setConfirmNew(true)} />}
        {project && !project.complete && <PartsList rows={state.parts} />}
      </div>

      <div className="min-h-24 flex-1 overflow-y-auto border-t border-neutral-800">
        <div className="flex flex-col gap-2 p-3" role="log" aria-live="polite" aria-label="Conversation with Octo">
          {chat.map((m) => <Message key={m.id} m={m} state={state} act={act} project={project} />)}
          <div ref={endRef} />
        </div>
      </div>
      {state?.pending_question && (
        <div className="border-t border-cyan-500/40 bg-cyan-500/10 px-4 py-1.5 text-sm text-cyan-100">Answering: {state.pending_question}</div>
      )}
      <form className="flex gap-2 border-t border-neutral-800 p-2" onSubmit={(e) => { e.preventDefault(); send() }}>
        <Btn onClick={mic} aria-pressed={listening} title="Speak a command or question"
          className={listening ? 'bg-red-700 text-white ring-red-500 hover:bg-red-600' : ''}>
          <Icon name="mic" />
          {listening ? 'Listening…' : 'Speak'}
        </Btn>
        <label htmlFor="chat-input" className="sr-only">Message Octo</label>
        <input id="chat-input" className="min-w-0 flex-1 rounded bg-neutral-800 px-3 py-2 text-base outline-none ring-1 ring-neutral-700 placeholder:text-neutral-400 focus:ring-2 focus:ring-cyan-400"
          placeholder={project ? 'Ask anything, or say "fetch the LED", "hold this wire", "release"' : 'Tell Octo what you want to build, e.g. a button that turns on an LED with my ESP32'} value={text} onChange={(e) => setText(e.target.value)} />
        <Btn type="submit" variant="primary" disabled={!text.trim()}>Send</Btn>
      </form>
    </section>
  )
}
