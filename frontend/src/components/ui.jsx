export const STATE_STYLE = {
  verified: 'bg-emerald-500/15 text-emerald-200 ring-emerald-500/40',
  pending: 'bg-amber-500/15 text-amber-200 ring-amber-500/40',
  failed: 'bg-red-500/15 text-red-200 ring-red-500/40',
  inconclusive: 'bg-slate-500/20 text-slate-200 ring-slate-400/40',
  waiting: 'bg-neutral-800 text-neutral-300 ring-neutral-700',
}

// Plain-language names for the verifier's step states.
export const STATE_LABEL = {
  verified: 'Verified',
  pending: 'Checking',
  failed: 'Failed',
  inconclusive: 'Can’t tell yet',
  waiting: 'Waiting',
}

export function Badge({ state }) {
  const s = state || 'waiting'
  return (
    <span className={`inline-flex items-center rounded px-2 py-0.5 text-xs font-semibold uppercase tracking-wide ring-1 ${STATE_STYLE[s] || STATE_STYLE.waiting}`}>
      {STATE_LABEL[s] || s}
    </span>
  )
}

// One consistent 16px stroke icon set (no glyphs standing in for icons).
const PATHS = {
  check: 'M4 10.5l4 4 8-9',
  x: 'M5 5l10 10M15 5L5 15',
  alert: 'M10 3l8 14H2L10 3zm0 5v4m0 2.5v.5',
  chevronDown: 'M5 8l5 5 5-5',
  chevronUp: 'M5 12l5-5 5 5',
  mic: 'M10 3a2.5 2.5 0 0 0-2.5 2.5v4a2.5 2.5 0 0 0 5 0v-4A2.5 2.5 0 0 0 10 3zM5 9.5a5 5 0 0 0 10 0M10 14.5V17',
  dot: 'M10 10h.01',
}

export function Icon({ name, className = 'h-4 w-4' }) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"
      strokeLinejoin="round" className={`shrink-0 ${className}`} aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  )
}

const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-300'

export function Btn({ children, onClick, disabled, variant = 'default', size = 'md', className = '', type = 'button', ...rest }) {
  const v = {
    default: 'bg-neutral-800 hover:bg-neutral-700 active:bg-neutral-600 text-neutral-100 ring-1 ring-neutral-600',
    primary: 'bg-cyan-700 hover:bg-cyan-600 active:bg-cyan-800 text-white',
    danger: 'bg-red-700 hover:bg-red-600 active:bg-red-800 text-white',
    ghost: 'hover:bg-neutral-800 active:bg-neutral-700 text-neutral-200',
  }[variant]
  const s = { sm: 'px-2.5 py-1 text-sm', md: 'px-3 py-1.5 text-sm', lg: 'px-4 py-2 text-base font-semibold' }[size]
  return (
    <button type={type} onClick={onClick} disabled={disabled} {...rest}
      className={`inline-flex items-center justify-center gap-1.5 rounded ${s} disabled:cursor-not-allowed disabled:opacity-40 ${FOCUS} ${v} ${className}`}>
      {children}
    </button>
  )
}

export function Panel({ title, right, children, className = '', labelledBy }) {
  return (
    <section aria-labelledby={labelledBy} className={`rounded-lg border border-neutral-800 bg-neutral-900 ${className}`}>
      {title && (
        <header className="flex items-center gap-2 border-b border-neutral-800 px-3 py-2">
          <h2 id={labelledBy} className="text-sm font-semibold text-neutral-200">{title}</h2>
          <div className="ml-auto flex items-center gap-2">{right}</div>
        </header>
      )}
      {children}
    </section>
  )
}

// Disclosure toggle used by every collapsible panel, so they all look and behave the same.
export function Disclosure({ open, onToggle, controls, children }) {
  return (
    <Btn variant="ghost" size="sm" onClick={onToggle} aria-expanded={open} aria-controls={controls}>
      {children}
      <Icon name={open ? 'chevronUp' : 'chevronDown'} />
    </Btn>
  )
}

// Two-option segmented control with real pressed state.
export function Segmented({ label, options, value, onChange, disabled }) {
  return (
    <div role="group" aria-label={label} className="flex overflow-hidden rounded ring-1 ring-neutral-600">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} disabled={disabled}
          onClick={() => onChange(o.value)}
          className={`px-3 py-1.5 text-sm font-semibold tracking-wide ${FOCUS} disabled:cursor-not-allowed disabled:opacity-40 ${
            value === o.value ? 'bg-neutral-100 text-black' : 'bg-neutral-800 text-neutral-300 hover:bg-neutral-700'}`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

export const partName = (cls, rows) =>
  rows?.find((r) => r.cls === cls)?.name ?? String(cls ?? '').replace(/_/g, ' ')
