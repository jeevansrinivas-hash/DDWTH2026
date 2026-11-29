import { useState } from 'react'
import { Btn, Icon } from './ui.jsx'

// Full-width alert for the states where the arm cannot move: E-stop, lost link, or waiting to re-home.
// Each one says what happened and the exact recovery, in order.
export default function SafetyBanner({ arm, act }) {
  const [confirm, setConfirm] = useState(false)
  if (!arm) return null

  let tone, title, steps
  if (arm.estop) {
    tone = 'red'
    title = 'Emergency stop is pressed. The arm’s servo power is cut.'
    steps = ['Make sure nothing is in the arm’s way.', 'Release the E-stop button.', 'Re-home the arm.']
  } else if (!arm.connected) {
    tone = 'red'
    title = 'The arm is offline. Its watchdog has frozen the arm.'
    steps = ['Check the arm’s USB cable and servo power.', 'Wait for the Arm status to come back.', 'Re-home the arm.']
  } else if (arm.needs_rehome) {
    tone = 'amber'
    title = 'The arm must re-home before it can move again.'
    steps = null
  } else {
    return null
  }

  const canHome = arm.connected && !arm.estop
  const box = tone === 'red'
    ? 'border-red-500/60 bg-red-950 text-red-50'
    : 'border-amber-500/60 bg-amber-950 text-amber-50'

  return (
    <div role="alert" className={`flex flex-wrap items-center gap-x-6 gap-y-2 border-b px-4 py-3 ${box}`}>
      <div className="flex min-w-0 items-start gap-2.5">
        <Icon name="alert" className="mt-0.5 h-5 w-5" />
        <div>
          <p className="text-base font-semibold">{title}</p>
          {steps && (
            <ol className="mt-1 flex list-inside list-decimal flex-wrap gap-x-5 text-sm opacity-90">
              {steps.map((s) => <li key={s}>{s}</li>)}
            </ol>
          )}
        </div>
      </div>
      <div className="ml-auto flex items-center gap-2">
        {!canHome && (
          <span className="text-sm font-semibold opacity-90">
            {arm.estop ? 'Re-home becomes available once the E-stop is released.' : 'Re-home becomes available once the arm reconnects.'}
          </span>
        )}
        {canHome && !confirm && (
          <Btn size="lg" onClick={() => setConfirm(true)}>Re-home the arm…</Btn>
        )}
        {canHome && confirm && (
          <>
            <span className="text-base font-semibold">Is the area around the arm clear?</span>
            <Btn variant="primary" size="lg" disabled={!canHome}
              onClick={() => { setConfirm(false); act('/api/arm/home', { confirm: true }) }}>Yes, re-home</Btn>
            <Btn variant="ghost" size="lg" onClick={() => setConfirm(false)}>Cancel</Btn>
          </>
        )}
      </div>
    </div>
  )
}
