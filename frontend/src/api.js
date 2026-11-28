async function parse(r) {
  let j = {}
  try { j = await r.json() } catch { /* empty body */ }
  return { ok: r.ok, ...j }
}

export async function post(path, body) {
  try {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
    })
    return parse(r)
  } catch (e) {
    return { ok: false, message: `Backend unreachable: ${e.message}` }
  }
}

export async function postForm(path, form) {
  try {
    return parse(await fetch(path, { method: 'POST', body: form }))
  } catch (e) {
    return { ok: false, message: `Backend unreachable: ${e.message}` }
  }
}
