'use client'

import { useEffect, useRef, useState } from 'react'

interface RevealProps {
  children: React.ReactNode
  className?: string
  /** ms to hold before animating in — for staggering siblings */
  delay?: number
  /** how far into the viewport the element must come before firing */
  threshold?: number
  /** Above-the-fold content: animate from first paint in pure CSS, instead of
   *  staying invisible until the page's JavaScript has loaded. */
  immediate?: boolean
  as?: 'div' | 'section' | 'li' | 'header'
}

/**
 * Fades + lifts its children into place the first time they scroll into
 * view. One IntersectionObserver per instance, disconnected on first hit,
 * so nothing keeps running once a section has been revealed.
 */
export default function Reveal({
  children,
  className = '',
  delay = 0,
  threshold = 0.15,
  immediate = false,
  as: Tag = 'div',
}: RevealProps) {
  const ref = useRef<HTMLElement>(null)
  const [visible, setVisible] = useState(false)

  useEffect(() => {
    const el = ref.current
    if (!el || immediate) return

    const observer = new IntersectionObserver(
      entries => {
        if (entries[0].isIntersecting) {
          setVisible(true)
          observer.disconnect()
        }
      },
      { threshold, rootMargin: '0px 0px -8% 0px' },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [threshold, immediate])

  return (
    <Tag
      ref={ref as never}
      className={`${immediate ? 'animate-in-up' : `reveal ${visible ? 'is-visible' : ''}`} ${className}`}
      style={immediate ? { animationDelay: `${delay}ms` } : { transitionDelay: `${delay}ms` }}
    >
      {children}
    </Tag>
  )
}
