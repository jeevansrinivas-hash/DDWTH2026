import { useCallback, useEffect, useState } from 'react'
import { post } from './api.js'
import { useJarvis } from './useJarvis.js'
import CameraPanel from './components/CameraPanel.jsx'
import ChatPanel from './components/ChatPanel.jsx'
import DumePanel from './components/DumePanel.jsx'
import LogsModal from './components/LogsModal.jsx'
import SafetyBanner from './components/SafetyBanner.jsx'
import SettingsPanel from './components/SettingsPanel.jsx'
import SimPanel from './components/SimPanel.jsx'
import TopBar from './components/TopBar.jsx'
import TrainingPanel from './components/TrainingPanel.jsx'
import { Icon } from './components/ui.jsx'

export default function App() {
  const { state, chat, dets, logs, connected, highlight, wsStop } = useJarvis()
  const [overlay, setOverlay] = useState(true)
  const [speakOn, setSpeakOn] = useState(false)
  const [logsOpen, setLogsOpen] = useState(false)
  const [selected, setSelected] = useState(null)
  const [toastMsg, setToastMsg] = useState(null)

  // Problems stay on screen until dismissed, so nobody misses one mid-demo.
  const toast = useCallback((m) => setToastMsg(m), [])

  const act = useCallback(async (path, body) => {
    const r = await post(path, body)
    if (!r.ok && r.message) toast(r.message)
    return r
  }, [toast])

  const stop = useCallback(() => {
    wsStop()
    post('/api/arm/stop')
  }, [wsStop])

  // Esc is the STOP shortcut on every screen (a brand commitment), so nothing else claims it.
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') stop() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [stop])

  return (
    <div className="flex h-full flex-col">
      <TopBar state={state} connected={connected} onStop={stop} logsOpen={logsOpen} onLogs={() => setLogsOpen(!logsOpen)} />
      {state && <SafetyBanner arm={state.arm} act={act} />}
      {!state ? (
        <div className="grid flex-1 place-items-center text-base text-neutral-300" role="status">
          {connected ? 'Loading the workbench…' : 'Connecting to the Octo backend…'}
        </div>
      ) : (
        <main className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,1.35fr)_minmax(24rem,1fr)] lg:overflow-hidden">
          <div className="flex min-h-0 flex-col gap-3 lg:overflow-y-auto">
            <DumePanel state={state} act={act} />
            <CameraPanel state={state} dets={dets} highlight={highlight} overlay={overlay}
              selected={selected} setSelected={setSelected} act={act} />
            <SettingsPanel state={state} overlay={overlay} setOverlay={setOverlay} act={act} />
            {!state.sim_camera && <TrainingPanel state={state} act={act} />}
            {state.sim && <SimPanel state={state} act={act} />}
          </div>
          <ChatPanel state={state} chat={chat} dets={dets} act={act} toast={toast}
            speakOn={speakOn} setSpeakOn={setSpeakOn} onLogs={() => setLogsOpen(true)} />
        </main>
      )}
      {logsOpen && <LogsModal logs={logs} onClose={() => setLogsOpen(false)} />}
      {toastMsg && (
        <div role="alert" className="fixed bottom-4 left-1/2 z-50 flex max-w-[min(40rem,calc(100vw-2rem))] -translate-x-1/2 items-start gap-3 rounded-lg border border-red-500/60 bg-red-950 px-4 py-3 text-base text-red-50 shadow-xl shadow-black/50">
          <Icon name="alert" className="mt-0.5 h-5 w-5 text-red-300" />
          <p className="min-w-0 flex-1">{toastMsg}</p>
          <button type="button" onClick={() => setToastMsg(null)} aria-label="Dismiss message"
            className="rounded p-0.5 text-red-200 hover:bg-red-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-300">
            <Icon name="x" className="h-5 w-5" />
          </button>
        </div>
      )}
    </div>
  )
}
