// Browser speech: Web Speech API for speech-to-text and text-to-speech (Chrome/Edge).

export function makeRecognizer(onText, onState) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition
  if (!SR) return null
  const r = new SR()
  r.lang = 'en-US'
  r.interimResults = false
  r.maxAlternatives = 1
  r.onresult = (e) => onText(e.results[0][0].transcript)
  r.onend = () => onState(false)
  r.onerror = () => onState(false)
  return r
}

// Speak the whole reply. Long utterances can stall in Chrome, so queue it sentence by sentence
// instead of cutting it off.
export function speak(text) {
  if (!window.speechSynthesis) return
  const clean = text.replace(/[*_`#]/g, '').replace(/\s+/g, ' ').trim()
  const parts = clean.match(/[^.!?]+[.!?]*/g) || [clean]
  window.speechSynthesis.cancel()
  for (const p of parts) {
    if (p.trim()) window.speechSynthesis.speak(new SpeechSynthesisUtterance(p.trim()))
  }
}
