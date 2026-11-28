import { Btn, Chip, modeInfo } from './ui.jsx'

export default function TopBar({ state, connected, onStop, onLogs }) {
  const m = modeInfo(state)
  const a = state?.arm
  const b = state?.board
  return (
    <header className="flex flex-wrap items-center gap-2 border-b border-neutral-800 bg-neutral-900 px-4 py-2">
      <h1 className="mr-2 text-base font-semibold tracking-wide">
        JARVIS <span className="text-neutral-500">&amp;</span> DUM-E
      </h1>
      <span className={`rounded px-2.5 py-1 text-xs font-bold tracking-wider ${m.cls}`} title="Arm mode">{m.label}</span>
      <Chip ok={connected}>{connected ? 'Backend' : 'Backend offline'}</Chip>
      <Chip ok={!!a?.connected} title="DUM-E arm link">Arm · {a?.port ?? '?'}</Chip>
      <Chip ok={!!b?.connected} title="Project board (verifier firmware)">Board · {b?.chip ?? b?.port ?? '?'}</Chip>
      <Chip ok={!!state?.ai?.online} title="OpenAI GPT">{state?.ai?.online ? `GPT · ${state.ai.model}` : 'GPT offline'}</Chip>
      {state?.sim && <span className="rounded bg-fuchsia-500/15 px-2 py-0.5 text-xs text-fuchsia-300 ring-1 ring-fuchsia-500/40">SIMULATOR</span>}
      <div className="ml-auto flex items-center gap-2">
        <Btn onClick={onLogs}>Open Logs</Btn>
        <button onClick={onStop} title="Stop all arm motion (Esc)"
          className="rounded bg-red-600 px-5 py-1.5 text-sm font-bold tracking-wider text-white hover:bg-red-500 active:bg-red-700">
          STOP
        </button>
      </div>
    </header>
  )
}
