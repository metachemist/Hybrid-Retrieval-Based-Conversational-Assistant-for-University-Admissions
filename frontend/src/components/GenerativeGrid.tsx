'use client'

import { useEffect, useRef } from 'react'
import { useAnimationLoop } from '@/lib/useAnimationLoop'

const DEFAULT_CHARS = [' ', '.', ':', '-', '+', '*', '#', '%', '@']

/**
 * Preset for using the grid as page-level background texture. Heavy generative
 * detail belongs inside labeled panels; behind real content the field has to
 * stay sparse and light or drifting noise regions wash out the type.
 */
export const AMBIENT_FIELD = {
  chars: [' ', '.', '.', ':', '-', '+'],
  threshold: 0.72,
  minOpacity: 0.05,
  maxOpacity: 0.2,
  intervalMs: 140,
}

interface GenerativeGridProps {
  className?: string
  /** rgb triple, e.g. "218, 250, 156" */
  accent?: string
  /** density ramp, light -> heavy. Noise magnitude picks a glyph off this ramp
   *  (rather than a random one), so the field reads as organic light/dark
   *  regions instead of scattered flicker. */
  chars?: string[]
  cell?: number
  fontSize?: number
  minOpacity?: number
  maxOpacity?: number
  /** ms between full-field recomputes — lower = more frantic */
  intervalMs?: number
  /** max random px offset applied to each glyph, for a subtle vibrating /
   *  distorted feel rather than perfectly grid-locked text */
  jitter?: number
  /** probability a cell flashes a random ramp glyph instead of its mapped
   *  one — a light static-like flicker on top of the noise field */
  glitchChance?: number
  /** noise values below this are left blank, so empty regions read as true
   *  black instead of a uniform haze */
  threshold?: number
  /** horizontal opacity mask, as a fraction of canvas width (0-1) marking
   *  where the dense field fades down to `quietOpacity` — for keeping a
   *  content column (e.g. hero copy) calm while the rest of the canvas runs
   *  at full density, matching how the reference composites busy generative
   *  panels beside (not underneath) body text. Pass 0 to disable. */
  quietUntil?: number
  quietOpacity?: number
}

/** The non-empty pixels of one rasterised glyph, relative to its cell centre. */
interface GlyphMask {
  dx: number[]
  dy: number[]
  /** coverage, 0-1 */
  alpha: number[]
}

interface Field {
  ctx: CanvasRenderingContext2D
  image: ImageData
  glyphs: GlyphMask[]
  dpr: number
  cols: number
  rows: number
}

function rasterise(glyph: string, fontPx: number): GlyphMask {
  const mask: GlyphMask = { dx: [], dy: [], alpha: [] }
  const size = Math.ceil(fontPx * 1.5)
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = size
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  if (!ctx) return mask
  ctx.font = `${fontPx}px monospace`
  ctx.textBaseline = 'middle'
  ctx.textAlign = 'center'
  ctx.fillText(glyph, size / 2, size / 2)
  const { data } = ctx.getImageData(0, 0, size, size)
  const half = Math.floor(size / 2)
  for (let i = 0; i < size * size; i++) {
    const alpha = data[i * 4 + 3]
    if (alpha < 8) continue
    mask.dx.push((i % size) - half)
    mask.dy.push(Math.floor(i / size) - half)
    mask.alpha.push(alpha / 255)
  }
  return mask
}

/**
 * Full-field generative character grid, driven by cheap procedural noise.
 *
 * Glyphs are rasterised once, then stamped into a single pixel buffer that is
 * uploaded once per repaint. Drawing each cell through the canvas API instead
 * (thousands of fillText or drawImage calls) blocked the main thread.
 */
export default function GenerativeGrid({
  className = '',
  accent = '218, 250, 156', // primary-300 (#dafa9c)
  chars = DEFAULT_CHARS,
  cell = 10,
  fontSize = 8,
  minOpacity = 0.07,
  maxOpacity = 0.65,
  intervalMs = 90,
  jitter = 1,
  glitchChance = 0.03,
  threshold = 0.48,
  quietUntil = 0,
  quietOpacity = 0.1,
}: GenerativeGridProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const fieldRef = useRef<Field | null>(null)
  const ramp = chars.join('')

  function paint(now: number) {
    const field = fieldRef.current
    if (!field) return
    const { ctx, image, glyphs, dpr, cols, rows } = field
    const { data, width, height } = image
    const t = now / 1000

    // Colour is constant, so only the alpha bytes ever change.
    for (let i = 3; i < data.length; i += 4) data[i] = 0

    // Layered sines at different scales give contiguous light/dark regions
    // rather than static. Every term depends on x, y or x+y alone (the third
    // is split with cos(a-b) = cos a cos b + sin a sin b), so the trig is done
    // once per row/column instead of once per cell.
    const colA = new Float32Array(cols)
    const colCos = new Float32Array(cols)
    const colSin = new Float32Array(cols)
    const mask = new Float32Array(cols)
    for (let c = 0; c < cols; c++) {
      colA[c] = Math.sin(c * 0.035 + t * 0.35) * 1.2
      colCos[c] = Math.cos(c * 0.06 + t * 0.1) * 0.5
      colSin[c] = Math.sin(c * 0.06 + t * 0.1) * 0.5
      const ramped = (c / cols - quietUntil + 0.06) / 0.12
      mask[c] =
        quietUntil > 0
          ? quietOpacity + Math.min(1, Math.max(0, ramped)) * (1 - quietOpacity)
          : 1
    }
    const diagonal = new Float32Array(cols + rows)
    for (let d = 0; d < diagonal.length; d++) diagonal[d] = Math.sin(d * 0.02 + t * 0.15) * 0.9

    for (let r = 0; r < rows; r++) {
      const rowA = Math.cos(r * 0.045 - t * 0.25)
      const rowCos = Math.cos(r * 0.05)
      const rowSin = Math.sin(r * 0.05)

      for (let c = 0; c < cols; c++) {
        const raw = (colA[c] * rowA + diagonal[c + r] + colCos[c] * rowCos + colSin[c] * rowSin) / 2.6
        // push toward the extremes so mid-grey noise collapses into clear
        // black-or-dense regions instead of an even haze
        const n = Math.min(1, (Math.sign(raw) * Math.pow(Math.abs(raw), 0.6) + 1) / 2)
        if (n < threshold) continue

        const strength = (n - threshold) / (1 - threshold)
        const glyph =
          Math.random() < glitchChance
            ? Math.floor(Math.random() * ramp.length)
            : Math.min(ramp.length - 1, Math.floor(strength * ramp.length))
        if (ramp[glyph] === ' ') continue

        const opacity = (minOpacity + strength * (maxOpacity - minOpacity)) * mask[c] * 255
        const x = Math.round(((c + 0.5) * cell + (Math.random() - 0.5) * jitter) * dpr)
        const y = Math.round(((r + 0.5) * cell + (Math.random() - 0.5) * jitter) * dpr)
        const { dx, dy, alpha } = glyphs[glyph]
        for (let i = 0; i < alpha.length; i++) {
          const px = x + dx[i]
          const py = y + dy[i]
          if (px < 0 || py < 0 || px >= width || py >= height) continue
          const at = (py * width + px) * 4 + 3
          // source-over, so overlapping glyphs build up into solid regions
          data[at] += alpha[i] * opacity * (1 - data[at] / 255)
        }
      }
    }
    ctx.putImageData(image, 0, 0)
  }

  useEffect(() => {
    const canvas = canvasRef.current
    const parent = canvas?.parentElement
    const ctx = canvas?.getContext('2d')
    if (!canvas || !parent || !ctx) return

    // This is texture, not text: rendering it at full retina density
    // quadruples the pixels for no visible gain.
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5)
    const glyphs = Array.from(ramp, glyph => rasterise(glyph, fontSize * dpr))
    const [red, green, blue] = accent.split(',').map(Number)

    const resize = () => {
      const width = parent.clientWidth
      const height = parent.clientHeight
      if (!width || !height) {
        fieldRef.current = null // hidden at this breakpoint
        return
      }
      canvas.width = Math.round(width * dpr)
      canvas.height = Math.round(height * dpr)
      const image = ctx.createImageData(canvas.width, canvas.height)
      for (let i = 0; i < image.data.length; i += 4) {
        image.data[i] = red
        image.data[i + 1] = green
        image.data[i + 2] = blue
      }
      fieldRef.current = {
        ctx,
        image,
        glyphs,
        dpr,
        cols: Math.ceil(width / cell),
        rows: Math.ceil(height / cell),
      }
      // Resizing clears the canvas; repaint now so it never flashes empty.
      paint(performance.now())
    }

    const observer = new ResizeObserver(resize)
    observer.observe(parent)
    return () => observer.disconnect()
    // `paint` reads only refs and the same props listed here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accent, ramp, cell, fontSize])

  useAnimationLoop(canvasRef, paint, intervalMs)

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />
}
