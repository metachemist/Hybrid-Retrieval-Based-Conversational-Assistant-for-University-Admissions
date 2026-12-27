import { RefObject, useEffect, useRef } from 'react'

/**
 * Calls `paint` every `intervalMs`, but only while the element is on screen
 * and the tab is visible. Decorative animation that nobody can see must cost
 * nothing: several of these run on the landing page at once.
 *
 * With reduced motion requested, `paint` runs once and the loop never starts.
 * `paint` may change between renders without restarting the loop.
 */
export function useAnimationLoop(
  ref: RefObject<Element>,
  paint: (now: number) => void,
  intervalMs: number
) {
  const paintRef = useRef(paint)
  useEffect(() => {
    paintRef.current = paint
  })

  useEffect(() => {
    const el = ref.current
    if (!el) return

    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      paintRef.current(performance.now())
      return
    }

    let raf = 0
    let last = -Infinity
    let onScreen = false

    const tick = (now: number) => {
      raf = requestAnimationFrame(tick)
      if (now - last < intervalMs) return
      last = now
      paintRef.current(now)
    }
    const sync = () => {
      const shouldRun = onScreen && !document.hidden
      if (shouldRun && !raf) raf = requestAnimationFrame(tick)
      if (!shouldRun && raf) {
        cancelAnimationFrame(raf)
        raf = 0
      }
    }

    const observer = new IntersectionObserver(entries => {
      onScreen = entries[entries.length - 1].isIntersecting
      sync()
    })
    observer.observe(el)
    document.addEventListener('visibilitychange', sync)

    return () => {
      cancelAnimationFrame(raf)
      observer.disconnect()
      document.removeEventListener('visibilitychange', sync)
    }
  }, [ref, intervalMs])
}
