export const STATE_STYLE = {
  verified: 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/40',
  pending: 'bg-amber-500/15 text-amber-300 ring-amber-500/40',
  failed: 'bg-red-500/15 text-red-300 ring-red-500/40',
  inconclusive: 'bg-slate-500/20 text-slate-300 ring-slate-400/40',
  waiting: 'bg-neutral-800 text-neutral-400 ring-neutral-700',
}

export function Badge({ state }) {
  const s = state || 'waiting'
  return (
    <span className={`inline-flex items-center rounded px-2 py-0.5 text-xs font-semibold uppercase tracking-wide ring-1 ${STATE_STYLE[s] || STATE_STYLE.waiting}`}>
      {s}
    </span>
  )
}

export function Chip({ ok, children, title }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-xs ring-1 ${ok ? 'text-neutral-200 ring-neutral-700' : 'text-red-300 ring-red-500/50 bg-red-500/10'}`}>
      <span className={`h-2 w-2 rounded-full ${ok ? 'bg-emerald-400' : 'bg-red-500'}`} />
      {children}
    </span>
  )
}

export function Btn({ children, onClick, disabled, variant = 'default', className = '', title, type = 'button' }) {
  const v = {
    default: 'bg-neutral-800 hover:bg-neutral-700 text-neutral-100 ring-1 ring-neutral-700',
    primary: 'bg-cyan-600 hover:bg-cyan-500 text-white',
    danger: 'bg-red-600 hover:bg-red-500 text-white',
    ghost: 'hover:bg-neutral-800 text-neutral-300',
  }[variant]
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled}
      className={`rounded px-3 py-1.5 text-sm disabled:opacity-40 disabled:cursor-not-allowed ${v} ${className}`}>
      {children}
    </button>
  )
}

export function Panel({ title, right, children, className = '' }) {
  return (
    <section className={`rounded-lg border border-neutral-800 bg-neutral-900 ${className}`}>
      {title && (
        <header className="flex items-center gap-2 border-b border-neutral-800 px-3 py-2">
          <h2 className="text-sm font-semibold text-neutral-300">{title}</h2>
          <div className="ml-auto flex items-center gap-2">{right}</div>
        </header>
      )}
      {children}
    </section>
  )
}

export function modeInfo(state) {
  const a = state?.arm
  if (!a?.connected) return { label: 'OFFLINE', cls: 'bg-red-600 text-white' }
  if (a.estop) return { label: 'E-STOP', cls: 'bg-red-600 text-white' }
  if (a.paused) return { label: 'PAUSED', cls: 'bg-amber-500 text-black' }
  if (a.needs_rehome) return { label: `${a.mode} · RE-HOME`, cls: 'bg-amber-500 text-black' }
  return a.mode === 'AUTO'
    ? { label: 'AUTO', cls: 'bg-emerald-500 text-black' }
    : { label: 'MANUAL', cls: 'bg-sky-500 text-black' }
}
