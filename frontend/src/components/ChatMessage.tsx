'use client'

import { Message } from '@/app/chat/page'
import { BookOpen, Check, Copy, RotateCcw } from 'lucide-react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import CitationCard from './CitationCard'
import { formatLatency } from '@/lib/format'
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'

interface ChatMessageProps {
  message: Message
  /** The question this answers, for retrying it. */
  question?: string
  onRetry: (question: string, replaceId: string) => void
}

const LANG_LABEL: Record<string, string> = {
  en: 'English',
  ur: 'Roman Urdu',
  mixed: 'Mixed',
}

/** Small mono chip used across the metadata row. */
function MetaChip({ children }: { children: React.ReactNode }) {
  return (
    <span className="rounded-sm bg-neutral-100 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-tighter2 text-neutral-500">
      {children}
    </span>
  )
}

const ACTION =
  'flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-tighter2 text-muted ' +
  'transition-colors hover:text-primary-600'

const CITE_HREF = '#cite-'

/** Turn the model's "[1]" / "[1, 2]" markers into links the renderer can intercept. */
function linkCitations(text: string, known: Set<number>): string {
  return text.replace(/\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g, (marker, list: string) => {
    const refs = list.split(',').map(Number)
    if (!refs.every(n => known.has(n))) return marker
    return refs.map(n => `[${n}](${CITE_HREF}${n})`).join(' ')
  })
}

const MARKDOWN: Components = {
  p: ({ node, ...props }) => <p className="mb-3 last:mb-0" {...props} />,
  h1: ({ node, ...props }) => <h3 className="mb-2 mt-4 font-semibold first:mt-0" {...props} />,
  h2: ({ node, ...props }) => <h3 className="mb-2 mt-4 font-semibold first:mt-0" {...props} />,
  h3: ({ node, ...props }) => <h3 className="mb-2 mt-4 font-semibold first:mt-0" {...props} />,
  ul: ({ node, ...props }) => (
    <ul className="mb-3 list-outside list-disc space-y-1.5 pl-5 last:mb-0" {...props} />
  ),
  ol: ({ node, ...props }) => (
    <ol className="mb-3 list-outside list-decimal space-y-1.5 pl-5 last:mb-0" {...props} />
  ),
  li: ({ node, ...props }) => <li className="text-neutral-700" {...props} />,
  strong: ({ node, ...props }) => (
    <strong className="font-semibold text-neutral-900" {...props} />
  ),
  em: ({ node, ...props }) => <em className="italic text-neutral-600" {...props} />,
  code: ({ node, ...props }) => (
    <code
      className="rounded-sm bg-neutral-200/70 px-1.5 py-0.5 font-mono text-[13px] text-neutral-800"
      {...props}
    />
  ),
  // Fee tables are wider than a phone: scroll the table, not the page.
  table: ({ node, ...props }) => (
    <div className="mb-3 overflow-x-auto rounded-sm border border-neutral-200 bg-white last:mb-0">
      <table className="w-full border-collapse text-left text-[14px]" {...props} />
    </div>
  ),
  th: ({ node, ...props }) => (
    <th
      className="border-b border-neutral-200 bg-neutral-100 px-3 py-2 font-medium text-neutral-900"
      {...props}
    />
  ),
  td: ({ node, ...props }) => (
    <td className="border-t border-neutral-100 px-3 py-2 align-top" {...props} />
  ),
}

function ChatMessage({ message, question, onRetry }: ChatMessageProps) {
  const [showCitations, setShowCitations] = useState(false)
  /** Source picked from an inline marker; `nonce` lets the same one be picked twice. */
  const [picked, setPicked] = useState<{ index: number; nonce: number } | null>(null)
  const [copied, setCopied] = useState(false)
  const sourcesRef = useRef<HTMLDivElement>(null)
  const isUser = message.role === 'user'
  const isStreaming = message.status === 'streaming'
  const { citations, content } = message

  const openSource = useCallback((index: number) => {
    setShowCitations(true)
    setPicked(prev => ({ index, nonce: (prev?.nonce ?? 0) + 1 }))
  }, [])

  useEffect(() => {
    if (!picked) return
    sourcesRef.current
      ?.querySelector(`[data-source="${picked.index}"]`)
      ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [picked])

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), 1800)
    return () => clearTimeout(timer)
  }, [copied])

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(content)
      setCopied(true)
    } catch {
      // Clipboard blocked (insecure origin or denied): leave the label as is.
    }
  }

  const markdown = useMemo(
    () => linkCitations(content, new Set(citations?.map(c => c.index))),
    [content, citations]
  )
  const components = useMemo<Components>(
    () => ({
      ...MARKDOWN,
      a: ({ node, href, children, ...props }) =>
        href?.startsWith(CITE_HREF) ? (
          <button
            type="button"
            onClick={() => openSource(Number(href.slice(CITE_HREF.length)))}
            aria-label={`Show source ${href.slice(CITE_HREF.length)}`}
            className="mx-0.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-sm
                       bg-primary-200 px-1 align-[1px] font-mono text-[11px] font-medium leading-none
                       text-primary-800 transition-colors hover:bg-primary-400"
          >
            {children}
          </button>
        ) : (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary-700 underline underline-offset-2"
            {...props}
          >
            {children}
          </a>
        ),
    }),
    [openSource]
  )

  return (
    <div className="message-enter">
      {/* Role label — mono, negative tracking, sitting above the block */}
      <p
        className={`mb-2 font-mono text-[11px] uppercase tracking-tighter2 ${
          isUser ? 'text-right text-neutral-400' : 'text-primary-600'
        }`}
      >
        {isUser ? 'You' : 'Assistant'}
      </p>

      <div className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
        <div className={isUser ? 'max-w-[85%]' : 'w-full min-w-0'}>
          {/* Body */}
          <div
            className={`rounded-sm px-4 py-3 text-[15px] leading-[1.7] ${
              isUser
                ? 'bg-neutral-900 text-white'
                : message.status === 'failed'
                  ? 'border border-red-200 border-l-2 border-l-red-400 bg-red-50 text-neutral-800'
                  : 'border border-neutral-200 border-l-2 border-l-primary-400 bg-neutral-50 text-neutral-800'
            }`}
          >
            {isUser ? (
              <p className="whitespace-pre-wrap break-words">{message.content}</p>
            ) : (
              <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
                {markdown}
              </ReactMarkdown>
            )}
          </div>

          {/* Metadata */}
          <div
            className={`mt-2 flex flex-wrap items-center gap-1.5 ${
              isUser ? 'justify-end' : 'justify-start'
            }`}
          >
            <span className="font-mono text-[10px] uppercase tracking-tighter2 text-neutral-400">
              {message.timestamp.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
            </span>
            {!isUser && message.latency_ms != null && (
              <MetaChip>{formatLatency(message.latency_ms)}</MetaChip>
            )}
            {!isUser && message.status === 'stopped' && <MetaChip>Stopped</MetaChip>}
            {!isUser && message.llm_provider && message.status !== 'failed' && (
              <MetaChip>{message.llm_provider}</MetaChip>
            )}
            {!isUser && message.language && (
              <span className="rounded-sm bg-primary-100 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-tighter2 text-primary-700">
                {LANG_LABEL[message.language] ?? message.language}
              </span>
            )}
          </div>

          {/* Actions, held back until the answer has settled */}
          {!isUser && !isStreaming && (
            <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
              {!!citations?.length && (
                <button
                  onClick={() => setShowCitations(!showCitations)}
                  aria-expanded={showCitations}
                  className={ACTION}
                >
                  <BookOpen className="h-3 w-3" />
                  {showCitations ? 'Hide' : 'Show'} {citations.length} source
                  {citations.length !== 1 ? 's' : ''}
                </button>
              )}
              {message.status !== 'failed' && (
                <button onClick={copy} className={ACTION}>
                  {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                  {copied ? 'Copied' : 'Copy'}
                </button>
              )}
              {message.status && question && (
                <button onClick={() => onRetry(question, message.id)} className={ACTION}>
                  <RotateCcw className="h-3 w-3" />
                  Try again
                </button>
              )}
            </div>
          )}

          {/* Sources */}
          {!isUser && showCitations && !!citations?.length && (
            <div ref={sourcesRef} className="mt-3 space-y-2">
              {citations.map(citation => (
                <CitationCard
                  key={citation.index}
                  citation={citation}
                  openSignal={picked?.index === citation.index ? picked.nonce : 0}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default memo(ChatMessage)
