// Draws the arm on the live camera image when there's no physical arm.
// Everything is in table millimetres (arm base at 0,0; z up) and projected with the table calibration, so the
// arm stands on the real table and reaches the real parts. Heights use a simple "lift toward the top of the
// image" projection scaled by the local mm-to-pixel size: not a full 3D camera model, but convincing for a
// camera looking down at the table.

const LIFT = 0.55 // how much 1 mm of height moves a point up the image, relative to 1 mm along the table

export function makeProjector(hinv, sx, sy) {
  const h = (x, y) => {
    const w = hinv[2][0] * x + hinv[2][1] * y + hinv[2][2]
    return [(hinv[0][0] * x + hinv[0][1] * y + hinv[0][2]) / w, (hinv[1][0] * x + hinv[1][1] * y + hinv[1][2]) / w]
  }
  return ([x, y, z = 0]) => {
    const p = h(x, y)
    const px = h(x + 1, y)
    const py = h(x, y + 1)
    const s = (Math.hypot(px[0] - p[0], px[1] - p[1]) + Math.hypot(py[0] - p[0], py[1] - p[1])) / 2
    return [p[0] * sx, (p[1] - z * s * LIFT) * sy]
  }
}

// Two-link arm (shoulder on a post, elbow up) reaching a wrist point straight above the claw tip.
export function solveArm(geo, tip) {
  const [tx, ty, tz] = tip
  const phi = Math.atan2(ty, tx)
  const wrist = [tx, ty, tz + geo.claw]
  const r = Math.hypot(wrist[0], wrist[1])
  const dz = wrist[2] - geo.shoulder
  const L1 = geo.upper
  const L2 = geo.fore
  const d = Math.min(Math.hypot(r, dz), L1 + L2 - 1)
  const a = Math.atan2(dz, r)
  const cosB = Math.max(-1, Math.min(1, (L1 * L1 + d * d - L2 * L2) / (2 * L1 * d || 1)))
  const e = a + Math.acos(cosB)
  const er = L1 * Math.cos(e)
  const elbow = [er * Math.cos(phi), er * Math.sin(phi), geo.shoulder + L1 * Math.sin(e)]
  return { phi, shoulder: [0, 0, geo.shoulder], elbow, wrist, tip }
}

function seg(ctx, a, b, width, color) {
  ctx.strokeStyle = color
  ctx.lineWidth = width
  ctx.lineCap = 'round'
  ctx.beginPath()
  ctx.moveTo(a[0], a[1])
  ctx.lineTo(b[0], b[1])
  ctx.stroke()
}

function joint(ctx, p, r, color) {
  ctx.fillStyle = color
  ctx.beginPath()
  ctx.arc(p[0], p[1], r, 0, Math.PI * 2)
  ctx.fill()
}

function label(ctx, p, text, color, bg = 'rgba(10,10,10,0.8)') {
  ctx.font = '600 12px ui-sans-serif, system-ui'
  const w = ctx.measureText(text).width + 10
  ctx.fillStyle = bg
  ctx.fillRect(p[0] - w / 2, p[1] - 22, w, 17)
  ctx.fillStyle = color
  ctx.textAlign = 'center'
  ctx.fillText(text, p[0], p[1] - 9)
  ctx.textAlign = 'start'
}

// geo: {shoulder, upper, fore, claw}; tip: smoothed [x, y, z]; info: {claw, holding, status, action, name}
export function drawArm(ctx, P, geo, tip, info, scale) {
  const k = solveArm(geo, tip)
  const w = Math.max(4, 11 * scale) // link thickness in screen px, scaled with the view
  const ground = (q) => P([q[0], q[1], 0])

  // shadow on the table: where the arm is, from above
  ctx.globalAlpha = 0.35
  seg(ctx, ground([0, 0]), ground(k.elbow), w, '#000')
  seg(ctx, ground(k.elbow), ground(k.wrist), w * 0.85, '#000')
  joint(ctx, ground(k.tip), w * 0.7, '#000')
  ctx.globalAlpha = 1

  // a line straight down from the claw to the table, so its target is unmistakable
  ctx.setLineDash([4, 4])
  seg(ctx, P(k.tip), ground(k.tip), 1.5, 'rgba(253, 224, 71, 0.9)')
  ctx.setLineDash([])
  joint(ctx, ground(k.tip), 3, 'rgba(253, 224, 71, 0.9)')

  // base, post and links
  const base = P([0, 0, 0])
  ctx.fillStyle = '#334155'
  ctx.beginPath()
  ctx.ellipse(base[0], base[1], w * 2.4, w * 1.3, 0, 0, Math.PI * 2)
  ctx.fill()
  seg(ctx, base, P(k.shoulder), w * 1.25, '#475569')
  seg(ctx, P(k.shoulder), P(k.elbow), w, '#f59e0b')
  seg(ctx, P(k.elbow), P(k.wrist), w * 0.85, '#fbbf24')
  seg(ctx, P(k.wrist), P(k.tip), w * 0.45, '#cbd5e1')
  joint(ctx, P(k.shoulder), w * 0.75, '#1e293b')
  joint(ctx, P(k.elbow), w * 0.65, '#1e293b')

  // claw: two fingers, apart when open
  const t = P(k.tip)
  const ahead = P([k.tip[0] + 25 * Math.cos(k.phi), k.tip[1] + 25 * Math.sin(k.phi), k.tip[2]])
  const nx = -(ahead[1] - t[1])
  const ny = ahead[0] - t[0]
  const nl = Math.hypot(nx, ny) || 1
  const gap = (info.claw === 'open' ? 9 : 3) * Math.max(0.6, scale)
  for (const sgn of [-1, 1]) {
    const o = [t[0] + (sgn * gap * nx) / nl, t[1] + (sgn * gap * ny) / nl]
    seg(ctx, [o[0], o[1] - w * 1.1], o, w * 0.35, '#e2e8f0')
  }

  if (info.holding) label(ctx, [t[0], t[1] - w], info.name || info.holding, '#fde68a', 'rgba(120, 53, 15, 0.9)')
  label(ctx, [base[0], base[1] + w * 3.2], `Arm (virtual)${info.status && info.status !== 'idle' ? ` · ${info.status}` : ''}`, '#fcd34d')
}
