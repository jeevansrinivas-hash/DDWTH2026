// Side (r-z) and top (x-y) views of the arm from live joint telemetry. Works for the sim and the real arm.
export default function ArmView({ arm, layout }) {
  if (!arm?.pose || !layout) return null
  const p = arm.pose
  const S = 0.62
  const sx = (r) => 14 + r * S
  const sz = (z) => 200 - z * S
  const T = 0.26
  const tx = (x) => (x - layout.table_x[0]) * T
  const ty = (y) => (layout.table_y[1] - y) * T
  const [bx1, by1, bx2, by2] = layout.build_zone
  return (
    <div className="flex flex-wrap gap-3">
      <svg viewBox="0 0 300 210" className="h-36 w-auto rounded bg-neutral-950 ring-1 ring-neutral-800" aria-label="Arm side view">
        <line x1="0" y1={sz(0)} x2="300" y2={sz(0)} stroke="#404040" />
        <line x1={sx(layout.ring_r)} y1={sz(0) - 4} x2={sx(layout.ring_r)} y2={sz(0) + 4} stroke="#22d3ee" />
        <text x={sx(layout.ring_r) - 18} y={sz(0) + 9} fill="#22d3ee" fontSize="7">pickup ring</text>
        <rect x={sx(-20)} y={sz(55)} width={40 * S} height={55 * S} fill="#525252" />
        <line x1={sx(0)} y1={sz(55)} x2={sx(0)} y2={sz(p.shoulder_h)} stroke="#a3a3a3" strokeWidth="5" />
        <line x1={sx(0)} y1={sz(p.shoulder_h)} x2={sx(p.elbow_rz[0])} y2={sz(p.elbow_rz[1])} stroke="#d4d4d4" strokeWidth="4" />
        <line x1={sx(p.elbow_rz[0])} y1={sz(p.elbow_rz[1])} x2={sx(p.tip_rz[0])} y2={sz(p.tip_rz[1])} stroke="#22d3ee" strokeWidth="3" />
        <circle cx={sx(0)} cy={sz(p.shoulder_h)} r="4" fill="#fafafa" />
        <text x="6" y="12" fill="#a3a3a3" fontSize="9">side · θ {p.theta}° · tip z {p.tip[2]} mm</text>
      </svg>
      <svg viewBox={`0 0 ${(layout.table_x[1] - layout.table_x[0]) * T} ${(layout.table_y[1] - layout.table_y[0]) * T}`} className="h-36 w-auto rounded bg-neutral-950 ring-1 ring-neutral-800" aria-label="Arm top view">
        <rect x={tx(bx1)} y={ty(by2)} width={(bx2 - bx1) * T} height={(by2 - by1) * T} fill="none" stroke="#4d7c0f" strokeDasharray="3 2" />
        <text x={tx(bx1) + 3} y={ty(by2) + 9} fill="#65a30d" fontSize="7">BUILD (keep-out)</text>
        {layout.pads.map(([x, y], i) => (
          <g key={i}>
            <circle cx={tx(x)} cy={ty(y)} r={30 * T} fill="none" stroke="#737373" />
            <text x={tx(x) + 8} y={ty(y) - 6} fill="#a3a3a3" fontSize="7">P{i + 1}</text>
          </g>
        ))}
        <rect x={tx(layout.handoff[0] - 35)} y={ty(layout.handoff[1] + 35)} width={70 * T} height={70 * T} fill="none" stroke="#fb923c" />
        <circle cx={tx(0)} cy={ty(0)} r={32 * T} fill="#525252" />
        <line x1={tx(0)} y1={ty(0)} x2={tx(p.tip[0])} y2={ty(p.tip[1])} stroke="#22d3ee" strokeWidth="3" />
        <text x="4" y="10" fill="#a3a3a3" fontSize="8">top · φ {p.phi}°</text>
      </svg>
    </div>
  )
}
