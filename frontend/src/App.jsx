import { useCallback, useEffect, useState } from 'react'
import { post } from './api.js'
import { useJarvis } from './useJarvis.js'
import CameraPanel from './components/CameraPanel.jsx'
import ChatPanel from './components/ChatPanel.jsx'
import LogsModal from './components/LogsModal.jsx'
import ManualPanel from './components/ManualPanel.jsx'
import SettingsPanel from './components/SettingsPanel.jsx'
import SimPanel from './components/SimPanel.jsx'
import TopBar from './components/TopBar.jsx'

export default function App() {
  const { state, chat, dets, logs, connected, highlight, wsStop } = useJarvis()
  const [overlay, setOverlay] = useState(true)
  const [speakOn, setSpeakOn] = useState(false)
  const [logsOpen, setLogsOpen] = useState(false)
  const [selected, setSelected] = useState(null)
  const [toastMsg, setToastMsg] = useState(null)

  const toast = useCallback((m) => {
    setToastMsg(m)
    setTimeout(() => setToastMsg((cur) => (cur === m ? null : cur)), 4500)
  }, [])

  const act = useCallback(async (path, body) => {
    const r = await post(path, body)
    if (!r.ok && r.message) toast(r.message)
    return r
  }, [toast])

  const stop = useCallback(() => {
    wsStop()
    post('/api/arm/stop')
  }, [wsStop])

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') stop() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [stop])

  return (
    <div className="flex h-full flex-col">
      <TopBar state={state} connected={connected} onStop={stop} onLogs={() => setLogsOpen(!logsOpen)} />
      {!state ? (
        <div className="grid flex-1 place-items-center text-neutral-400">Connecting to JARVIS backend…</div>
      ) : (
        <main className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,1.35fr)_minmax(22rem,1fr)] lg:overflow-hidden">
          <div className="flex min-h-0 flex-col gap-3 lg:overflow-y-auto">
            <CameraPanel state={state} dets={dets} highlight={highlight} overlay={overlay}
              selected={selected} setSelected={setSelected} act={act} />
            <SettingsPanel state={state} overlay={overlay} setOverlay={setOverlay}
              speakOn={speakOn} setSpeakOn={setSpeakOn} act={act} />
            {state.sim && <SimPanel state={state} act={act} />}
          </div>
          <ChatPanel state={state} chat={chat} act={act} toast={toast} speakOn={speakOn} setSpeakOn={setSpeakOn} />
        </main>
      )}
      <ManualPanel state={state} act={act} />
      {logsOpen && <LogsModal logs={logs} onClose={() => setLogsOpen(false)} />}
      {toastMsg && (
        <div className="fixed bottom-20 left-1/2 z-50 -translate-x-1/2 rounded bg-amber-500 px-4 py-2 text-sm font-medium text-black shadow-lg" role="status">
          {toastMsg}
        </div>
      )}
    </div>
  )
}
