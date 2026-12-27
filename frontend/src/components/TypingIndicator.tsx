'use client'

import { useEffect, useState } from 'react'

/** Past this, silence starts to look like a hang. */
const SLOW_AFTER_MS = 8000

export default function TypingIndicator({ foundSources }: { foundSources: boolean }) {
  const [slow, setSlow] = useState(false)

  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), SLOW_AFTER_MS)
    return () => clearTimeout(timer)
  }, [])

  const label = slow
    ? 'Still working, this one is taking longer than usual'
    : foundSources
      ? 'Writing the answer'
      : 'Searching official documents'

  return (
    <div className="message-enter">
      <p className="mb-2 font-mono text-[11px] uppercase tracking-tighter2 text-primary-600">
        Assistant
      </p>
      <div className="flex items-center gap-3 rounded-sm border border-l-2 border-neutral-200 border-l-primary-400 bg-neutral-50 px-4 py-3">
        <span className="flex items-center gap-1.5" aria-hidden="true">
          <span className="typing-dot h-1.5 w-1.5 rounded-full bg-neutral-400" />
          <span className="typing-dot h-1.5 w-1.5 rounded-full bg-neutral-400" />
          <span className="typing-dot h-1.5 w-1.5 rounded-full bg-neutral-400" />
        </span>
        <span className="text-[14px] leading-[1.7] text-neutral-500">{label}</span>
      </div>
    </div>
  )
}
