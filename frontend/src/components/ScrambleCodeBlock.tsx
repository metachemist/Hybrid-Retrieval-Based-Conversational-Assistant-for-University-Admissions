'use client'

import { useRef } from 'react'
import { useAnimationLoop } from '@/lib/useAnimationLoop'

const SCRAMBLE_CHARS = '!<>-_\\/[]{}=+*^?01#'

const SNIPPETS = [
  `async def retrieve(query: str):
    bm25 = keyword_search(query, k=20)
    vec = embed(query, model="gemini-embedding-001")
    hits = rrf_fuse(bm25, vec, k=60)
    return rank(hits)[:5]`,
  `const chunks = await hybridSearch({
  query,
  topK: 10,
  weights: { bm25: 0.5, vector: 0.5 },
})
return citeSources(chunks)`,
  `class RRFRanker:
    def fuse(self, keyword, semantic):
        scores = {}
        for rank, doc in enumerate(keyword):
            scores[doc.id] = 1 / (60 + rank)
        return sorted(scores)`,
]

const KEYWORDS = /\b(async|def|return|const|await|class|import|from|for|in|new)\b/g
const STRINGS = /"[^"]*"|'[^']*'/g
const NUMBERS = /\b\d+(\.\d+)?\b/g

function tokenColors(text: string): string[] {
  const colors = new Array(text.length).fill('#a3a3a3')
  const mark = (re: RegExp, color: string) => {
    let m: RegExpExecArray | null
    re.lastIndex = 0
    while ((m = re.exec(text))) {
      for (let i = m.index; i < m.index + m[0].length; i++) colors[i] = color
      if (m[0].length === 0) re.lastIndex++
    }
  }
  mark(STRINGS, '#fdba74')
  mark(NUMBERS, '#7dd3fc')
  mark(KEYWORDS, '#dafa9c')
  return colors
}

const randomGlyph = () => SCRAMBLE_CHARS[Math.floor(Math.random() * SCRAMBLE_CHARS.length)]

/** How long a finished snippet stays readable before the next one starts. */
const HOLD_MS = 3500

interface CharState {
  target: string
  node: Text
  revealAt: number
  /** while now < glitchUntil, show a scrambled glyph even though revealed,
   *  which keeps the block visibly "alive" between rewrites. */
  glitchUntil: number
}

/**
 * Code-editor-style block whose text continuously rewrites itself: each
 * character scrambles through random glyphs on its own randomized delay
 * before locking into place, and a steady trickle of settled characters
 * re-glitch so it never sits fully static.
 *
 * Writes to the DOM directly, touching only the characters that changed.
 * Holding this in React state re-rendered ~200 spans twenty times a second.
 */
export default function ScrambleCodeBlock({ className = '' }: { className?: string }) {
  const ref = useRef<HTMLPreElement>(null)
  const state = useRef({ chars: [] as CharState[], start: 0, end: 0, index: -1 })

  function loadSnippet(pre: HTMLPreElement, now: number) {
    const s = state.current
    s.index = (s.index + 1) % SNIPPETS.length
    s.start = now
    const target = SNIPPETS[s.index]
    const colors = tokenColors(target)

    s.chars = target.split('').map((ch, i) => ({
      target: ch,
      node: document.createTextNode(ch),
      revealAt: /\s/.test(ch) ? 0 : i * 8 + Math.random() * 250,
      glitchUntil: 0,
    }))
    s.end = Math.max(...s.chars.map(c => c.revealAt)) + HOLD_MS

    pre.replaceChildren(
      ...s.chars.map((c, i) => {
        const span = document.createElement('span')
        span.style.color = colors[i]
        span.append(c.node)
        return span
      })
    )
  }

  useAnimationLoop(
    ref,
    now => {
      const pre = ref.current
      if (!pre) return
      const s = state.current

      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        loadSnippet(pre, now)
        return
      }
      if (s.index < 0 || now - s.start > s.end) loadSnippet(pre, now)

      const elapsed = now - s.start
      for (const c of s.chars) {
        if (/\s/.test(c.target)) continue
        const settled = elapsed >= c.revealAt
        if (settled && Math.random() < 0.0025) c.glitchUntil = now + 120 + Math.random() * 200
        const next = settled && now >= c.glitchUntil ? c.target : randomGlyph()
        if (c.node.data !== next) c.node.data = next
      }
    },
    60
  )

  return (
    <pre
      ref={ref}
      className={`whitespace-pre-wrap break-words font-mono ${className}`}
      aria-hidden="true"
    />
  )
}
