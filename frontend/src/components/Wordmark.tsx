// The "neel dhaga" wordmark (M6 plan, Task 6 design; approved mockup: docs/design/needle-wordmark.html).
// It's an SVG built from the loaded font, so the needle can follow each letter of "dhaga".
// Plain SVG and requestAnimationFrame: no animation library.
import { useEffect, useRef } from 'react'
import './Wordmark.css'

const NS = 'http://www.w3.org/2000/svg'
const FONT = '"Fraunces Variable"'
const clamp = (x: number) => Math.min(1, Math.max(0, x))
const easeInOut = (x: number) => (x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2)

type Pt = [number, number]
// How a hand would sew each letter, in letter space: u runs 0..1 across the letter's box; v is
// height with the baseline at 0 and the x-height at 1. A is the ascender and D the descender, in
// x-heights. Each letter is a list of strokes; strokes are joined by a pull of the thread.
const LETTERS: Record<string, (A: number, D: number) => Pt[][]> = {
  d: (A) => [
    [[0.72, 0.84], [0.47, 1.0], [0.2, 0.84], [0.1, 0.5], [0.2, 0.14], [0.47, 0.0], [0.72, 0.14]],
    [[0.8, 0.02], [0.8, A * 0.5], [0.8, A * 0.97]],
  ],
  h: (A) => [
    [[0.2, A * 0.97], [0.2, A * 0.5], [0.2, 0.02]],
    [[0.2, 0.68], [0.4, 0.96], [0.64, 0.95], [0.78, 0.7], [0.79, 0.02]],
  ],
  a: () => [
    [[0.18, 0.78], [0.38, 0.98], [0.62, 0.97], [0.76, 0.74], [0.77, 0.3], [0.84, 0.02]],
    [[0.76, 0.56], [0.45, 0.5], [0.18, 0.36], [0.16, 0.1], [0.42, 0.0], [0.74, 0.18]],
  ],
  // Fraunces' g is two-storey: a small upper bowl, a link, a closed lower loop, and an ear.
  g: (_A, D) => [
    [[0.68, 0.92], [0.44, 1.0], [0.22, 0.86], [0.17, 0.62], [0.27, 0.4], [0.47, 0.33], [0.68, 0.44], [0.73, 0.68], [0.68, 0.92]],
    [[0.33, 0.35], [0.2, 0.18], [0.36, 0.05], [0.68, 0.03], [0.88, D * 0.25], [0.84, D * 0.72], [0.5, D * 0.97], [0.16, D * 0.8], [0.12, D * 0.42], [0.3, D * 0.1]],
    [[0.7, 0.9], [0.84, 1.0], [0.95, 0.98]],
  ],
}

function el<K extends keyof SVGElementTagNameMap>(name: K, attrs: Record<string, string | number>, parent?: Element) {
  const node = document.createElementNS(NS, name)
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v))
  parent?.appendChild(node)
  return node
}

// Catmull-Rom through the points, as cubic Bezier segments (without the leading move).
function smooth(pts: Pt[]): string {
  let d = `${pts[0][0]} ${pts[0][1]}`
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] ?? pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] ?? p2
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6]
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6]
    d += ` C${c1[0]} ${c1[1]} ${c2[0]} ${c2[1]} ${p2[0]} ${p2[1]}`
  }
  return d
}

function fontMetrics(F: number) {
  const c = document.createElement('canvas').getContext('2d')!
  c.font = `600 ${F}px ${FONT}`
  return {
    xh: c.measureText('x').actualBoundingBoxAscent,
    asc: c.measureText('d').actualBoundingBoxAscent,
    desc: c.measureText('g').actualBoundingBoxDescent,
  }
}

type Mark = { frame: (time: number) => void; total: number }

function buildMark(host: HTMLElement, F: number): Mark {
  host.textContent = ''
  const svg = el('svg', { role: 'img', 'aria-label': 'Neel Dhaga' }, host)
  const { xh, asc, desc } = fontMetrics(F)
  const A = asc / xh, D = -desc / xh

  const x0 = 1, base = asc + F * 0.08
  const neel = el('text', { x: x0, y: base, 'font-size': F, class: 'neel' }, svg)
  neel.textContent = 'neel'
  const dx = x0 + neel.getComputedTextLength() + F * 0.26
  // Measure each letter of "dhaga" inside the whole word, so kerning stays as the font sets it.
  const probe = el('text', { x: dx, y: base, 'font-size': F, class: 'ink', opacity: 0 }, svg)
  probe.textContent = 'dhaga'
  const boxes = [...'dhaga'].map((_, i) => ({ x: probe.getStartPositionOfChar(i).x, w: probe.getExtentOfChar(i).width }))
  const dhagaW = probe.getComputedTextLength()
  probe.remove()

  const uy = base + F * 0.26
  const W = dx + dhagaW + F * 0.5, top = -F * 0.55, H = uy + F * 0.2 - top
  svg.setAttribute('viewBox', `0 ${top} ${W} ${H}`)
  svg.setAttribute('width', String(W))
  svg.setAttribute('height', String(H))
  const id = Math.random().toString(36).slice(2, 7)
  const defs = el('defs', {}, svg)

  // The stitched underline is part of the finished mark, so it's there from the start.
  const dash = `${(F * 0.12).toFixed(2)} ${(F * 0.08).toFixed(2)}`
  el('line', { x1: x0, y1: uy, x2: dx + dhagaW, y2: uy, class: 'under', 'stroke-width': Math.max(1, F * 0.03), 'stroke-dasharray': dash }, svg)

  const letters = [...'dhaga'].map((ch, i) => {
    const box = boxes[i]
    const toXY = ([u, v]: Pt): Pt => [box.x + box.w * (0.04 + u * 0.92), base - v * xh]
    const parts = LETTERS[ch](A, D).map((stroke) => smooth(stroke.map(toXY)))
    // The needle's path joins the strokes; between strokes it passes under the cloth, so no stitches.
    const d = 'M' + parts.join(' L'), dStitch = 'M' + parts.join(' M')
    const fill = el('text', { x: box.x, y: base, 'font-size': F, class: 'ink', opacity: 0 }, svg)
    fill.textContent = ch
    const geo = el('path', { d, fill: 'none', stroke: 'none' }, defs)
    const len = geo.getTotalLength()
    // Black running stitches along the path, revealed by a mask that grows with the needle.
    const mask = el('mask', { id: `m${i}${id}`, maskUnits: 'userSpaceOnUse', x: 0, y: top, width: W, height: H }, defs)
    const reveal = el('path', { d, fill: 'none', stroke: '#fff', 'stroke-width': F * 0.08, 'stroke-linecap': 'round', 'stroke-dasharray': `${len} ${len}`, 'stroke-dashoffset': len }, mask)
    const stitch = el('path', { d: dStitch, class: 'stitch', 'stroke-width': Math.max(1, F * 0.03), 'stroke-dasharray': `${(F * 0.07).toFixed(2)} ${(F * 0.05).toFixed(2)}`, mask: `url(#m${i}${id})` }, svg)
    return { geo, len, reveal, stitch, fill, start: geo.getPointAtLength(0), end: geo.getPointAtLength(len) }
  })

  // Between letters the needle lifts over the fabric to the next letter's first stitch.
  const hops = letters.slice(1).map((next, i) => {
    const a = letters[i].end, b = next.start, cy = base - A * xh * 1.15
    const geo = el('path', { d: `M${a.x} ${a.y} Q${(a.x + b.x) / 2} ${cy} ${b.x} ${b.y}`, fill: 'none' }, defs)
    return { geo, len: geo.getTotalLength() }
  })

  // The timeline: constant sewing speed per pixel, so a run takes the same time at any size.
  const SEW = (0.27 * 1000) / F, HOP = (0.16 * 1000) / F
  type Seg = { sew: boolean; geo: SVGPathElement; len: number; t0: number; t1: number; letter?: (typeof letters)[number] }
  const segs: Seg[] = []
  let t = 120
  letters.forEach((letter, i) => {
    segs.push({ sew: true, geo: letter.geo, len: letter.len, letter, t0: t, t1: (t += letter.len * SEW) })
    const hop = hops[i]
    if (hop) segs.push({ sew: false, geo: hop.geo, len: hop.len, t0: t, t1: (t += hop.len * HOP) })
  })
  const travelEnd = t, FILL = 220, EXIT = 360
  const total = travelEnd + Math.max(EXIT, FILL + 200)

  // The needle: tip at the origin, eye along +x; rotated so the eye sits up and behind.
  const Ln = F * 0.75, w = F * 0.032
  const thread = el('path', { class: 'thread', 'stroke-width': Math.max(1, F * 0.022) }, svg)
  const needle = el('g', {}, svg)
  el('path', { class: 'needle', d: `M0 0 L${Ln} ${-w} Q${Ln + w * 1.6} 0 ${Ln} ${w} Z` }, needle)
  el('ellipse', { class: 'eye', cx: Ln * 0.88, cy: 0, rx: F * 0.04, ry: F * 0.011 }, needle)

  function pointAt(time: number) {
    if (time <= segs[0].t0) return { p: letters[0].start, dir: 0, sewing: false, l: 0 }
    for (const s of segs) {
      if (time <= s.t1) {
        const k = (time - s.t0) / (s.t1 - s.t0)
        const l = (s.sew ? k : easeInOut(k)) * s.len
        const p = s.geo.getPointAtLength(l), p2 = s.geo.getPointAtLength(Math.min(s.len, l + 1))
        return { p, dir: Math.atan2(p2.y - p.y, p2.x - p.x), sewing: s.sew, l }
      }
    }
    return { p: letters[letters.length - 1].end, dir: 0, sewing: false, l: 0 }
  }

  function frame(time: number) {
    // Stitches drawn so far, and each letter's fill once its stitching is done.
    for (const s of segs) {
      if (!s.letter) continue
      s.letter.reveal.setAttribute('stroke-dashoffset', String(s.len * (1 - clamp((time - s.t0) / (s.t1 - s.t0)))))
      s.letter.fill.setAttribute('opacity', String(clamp((time - s.t1) / FILL)))
      s.letter.stitch.style.opacity = String(1 - clamp((time - s.t1 - 120) / FILL))
    }
    const { p, dir, sewing, l } = pointAt(time)
    const e = clamp((time - travelEnd) / EXIT)
    // The needle goes in and out of the cloth along its own axis, once per stitch.
    const ang = ((180 + 62 + (sewing ? Math.cos(dir) * 8 : 0)) * Math.PI) / 180
    const dip = sewing ? (Math.sin((l / (F * 0.12)) * Math.PI) * 0.5 + 0.5) * F * 0.09 : 0
    const tx = p.x - Math.cos(ang) * dip + e * F * 0.3, ty = p.y - Math.sin(ang) * dip - e * F * 0.8
    needle.setAttribute('transform', `translate(${tx} ${ty}) rotate(${(ang * 180) / Math.PI})`)
    needle.style.opacity = String(1 - e)
    // The black thread runs from the last stitch up through the eye.
    const eyeX = tx + Math.cos(ang) * Ln * 0.88, eyeY = ty + Math.sin(ang) * Ln * 0.88
    thread.setAttribute('d', `M${p.x} ${p.y} Q${(p.x + eyeX) / 2 - F * 0.15} ${(p.y + eyeY) / 2 + F * 0.1} ${eyeX} ${eyeY}`)
    thread.style.opacity = String(time < 120 ? 0 : 1 - e)
  }
  return { frame, total }
}

// Measure only once the exact face is loaded: fonts.ready alone can resolve before it's requested.
const fontLoaded = () => document.fonts.load(`600 16px ${FONT}`).then(() => document.fonts.ready)

// The intro plays once per page load (the plan's design rule), not each time the picker returns.
let introPlayed = false

export function Wordmark({ size, animate = false }: { size: number; animate?: boolean }) {
  const host = useRef<HTMLSpanElement>(null)

  useEffect(() => {
    let cancelled = false, frameId = 0, timer = 0
    fontLoaded().then(() => {
      const node = host.current
      if (cancelled || !node) return
      const mark = buildMark(node, size * (window.innerWidth <= 600 ? 0.72 : 1))
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      if (!animate || introPlayed || reduce) {
        mark.frame(mark.total)
        return
      }
      const start = performance.now()
      const finish = () => {
        introPlayed = true
        mark.frame(mark.total)
      }
      const tick = (now: number) => {
        const elapsed = now - start
        if (elapsed >= mark.total) return finish()
        mark.frame(elapsed)
        frameId = requestAnimationFrame(tick)
      }
      mark.frame(0)
      frameId = requestAnimationFrame(tick)
      // If animation frames never run (a hidden tab), still end on the finished mark.
      timer = window.setTimeout(() => {
        cancelAnimationFrame(frameId)
        finish()
      }, mark.total + 400)
    })
    return () => {
      cancelled = true
      cancelAnimationFrame(frameId)
      clearTimeout(timer)
    }
  }, [size, animate])

  // React renders no children here, so the SVG built into it is never touched by React. The
  // height is reserved up front so nothing moves when the font arrives.
  // A span, so the mark can sit inside a heading.
  return <span className="wordmark" ref={host} style={{ ['--mark-size' as string]: `${size}px` }} />
}
