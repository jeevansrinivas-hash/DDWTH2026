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

export function speak(text) {
  if (!window.speechSynthesis) return
  const u = new SpeechSynthesisUtterance(text.replace(/[*_`#]/g, '').slice(0, 400))
  window.speechSynthesis.cancel()
  window.speechSynthesis.speak(u)
}
