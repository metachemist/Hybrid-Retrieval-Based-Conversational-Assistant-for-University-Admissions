'use client'

import { useState, useRef, useEffect, useLayoutEffect, useCallback } from 'react'
import Link from 'next/link'
import ChatMessage from '@/components/ChatMessage'
import ChatInput from '@/components/ChatInput'
import TypingIndicator from '@/components/TypingIndicator'
import GenerativeGrid, { AMBIENT_FIELD } from '@/components/GenerativeGrid'
import {
  GraduationCap,
  LayoutDashboard,
  LogOut,
  ArrowUpRight,
  ArrowDown,
  SquarePen,
} from 'lucide-react'
import { api, ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth'

export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations?: Citation[]
  timestamp: Date
  language?: string
  latency_ms?: number
  llm_provider?: string
  /** Unset once an answer has finished normally. */
  status?: 'streaming' | 'stopped' | 'failed'
}

export interface Citation {
  index: number
  document_title: string
  section_header: string
  page_start: number
  page_end: number
  content_preview: string
}

const SUGGESTIONS = [
  'Eligibility criteria for undergraduate?',
  'Last date for form submission?',
  'Required documents for admission?',
  'Fee structure for this year?',
]

const NAV_ACTION =
  'flex items-center gap-1.5 rounded px-2.5 py-1.5 font-mono text-[12px] uppercase tracking-tighter2 ' +
  'text-muted transition-colors hover:bg-neutral-100 hover:text-neutral-900'

/** Tokens arrive far faster than markdown is worth re-parsing. */
const FLUSH_MS = 50

export default function ChatPage() {
  // Chat is public — no sign-in required. Auth only surfaces the admin
  // controls for a signed-in admin.
  const { user, logout, isLoading: authLoading } = useAuth()
  const [messages, setMessages] = useState<Message[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [showJump, setShowJump] = useState(false)

  const scrollRef = useRef<HTMLDivElement>(null)
  /** Follow the answer as it grows, until the reader scrolls away. */
  const followRef = useRef(true)
  const lastTopRef = useRef(0)
  /** The request in flight, if any. */
  const abortRef = useRef<AbortController | null>(null)

  useLayoutEffect(() => {
    const el = scrollRef.current
    if (!el) return
    // Instant, not smooth: smooth scrolls restarted on every token never catch
    // up with the text and stutter.
    if (followRef.current) el.scrollTop = el.scrollHeight
    else setShowJump(el.scrollHeight - el.scrollTop - el.clientHeight > 80)
  }, [messages])

  useEffect(() => () => abortRef.current?.abort(), [])

  const handleScroll = () => {
    const el = scrollRef.current
    if (!el) return
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    const movedUp = el.scrollTop < lastTopRef.current
    lastTopRef.current = el.scrollTop

    if (distance <= 2) followRef.current = true
    else if (movedUp) followRef.current = false
    else if (distance < 40) followRef.current = true
    setShowJump(!followRef.current && distance > 80)
  }

  const jumpToLatest = () => {
    const el = scrollRef.current
    el?.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }

  // Stable identity, so memoised messages do not re-render on every token.
  const sendMessage = useCallback(async (query: string, replaceId?: string) => {
    if (!query.trim() || abortRef.current) return
    const controller = new AbortController()
    abortRef.current = controller
    followRef.current = true
    setShowJump(false)
    setIsLoading(true)

    const userId = crypto.randomUUID?.() ?? `u${Date.now()}`
    const assistantId = `${userId}-answer`
    setMessages(prev => {
      // Retrying replaces the failed answer and the question above it.
      const at = replaceId ? prev.findIndex(m => m.id === replaceId) : -1
      const kept = at > 0 ? prev.filter((_, i) => i !== at && i !== at - 1) : prev
      return [
        ...kept,
        { id: userId, role: 'user', content: query, timestamp: new Date() },
        {
          id: assistantId,
          role: 'assistant',
          content: '',
          timestamp: new Date(),
          status: 'streaming',
        },
      ]
    })

    const patch = (fields: Partial<Message>) =>
      setMessages(prev => prev.map(m => (m.id === assistantId ? { ...m, ...fields } : m)))

    let streamed = ''
    let failure = ''
    let timer: ReturnType<typeof setTimeout> | undefined
    const flush = () => {
      timer = undefined
      patch({ content: streamed })
    }

    try {
      await api.chatStream(
        { query, top_k: 10, use_hybrid: true },
        {
          onMeta: ({ language, citations }) => patch({ language, citations }),
          onToken: text => {
            streamed += text
            timer ??= setTimeout(flush, FLUSH_MS)
          },
          onDone: ({ latency_ms, llm_provider }) => patch({ latency_ms, llm_provider }),
          onError: message => {
            failure = message
          },
        },
        controller.signal
      )
      if (!streamed && !failure) {
        failure = "I couldn't produce a response. Please try rephrasing your question."
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        console.error('Error sending message:', err)
        failure =
          err instanceof ApiError && err.status === 429
            ? 'Too many questions in a short time. Please wait a minute and try again.'
            : streamed
              ? 'The response was cut off. Please try again.'
              : err instanceof ApiError
                ? 'Something went wrong on our side. Please try again in a moment.'
                : "Couldn't reach Rehnuma. Check your connection and try again."
      }
    } finally {
      clearTimeout(timer)
      if (failure) {
        patch({ content: streamed ? `${streamed}\n\n${failure}` : failure, status: 'failed' })
      } else {
        const stopped = controller.signal.aborted
        patch({
          content: streamed || (stopped ? 'Stopped before an answer was written.' : ''),
          status: stopped ? 'stopped' : undefined,
        })
      }
      // "New chat" may already have cleared this and started another request.
      if (abortRef.current === controller) {
        abortRef.current = null
        setIsLoading(false)
      }
    }
  }, [])

  const stop = () => abortRef.current?.abort()

  const newChat = () => {
    abortRef.current?.abort()
    abortRef.current = null
    followRef.current = true
    setIsLoading(false)
    setShowJump(false)
    setMessages([])
  }

  return (
    <main className="flex h-dvh flex-col overflow-hidden bg-white">
      {/* ══ Nav rail - squared, matching the landing header ══ */}
      <header className="flex-shrink-0 border-b border-neutral-200 bg-white">
        <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-sm bg-neutral-900">
              <GraduationCap className="h-4 w-4 text-primary-300" strokeWidth={2} />
            </span>
            <span className="display-lg text-[15px] leading-none text-neutral-900">
              Rehnuma
            </span>
          </Link>

          {/* Auth controls are admin-only. A normal visitor uses the chatbot
              anonymously and sees nothing here — the sign-in entry point lives
              in the landing page footer. */}
          <div className="flex items-center gap-1">
            {messages.length > 0 && (
              <button onClick={newChat} aria-label="New chat" className={NAV_ACTION}>
                <SquarePen className="h-3.5 w-3.5" />
                <span className="max-sm:hidden">New chat</span>
              </button>
            )}
            {!authLoading && user?.role === 'admin' && (
              <Link href="/admin" className={NAV_ACTION}>
                <LayoutDashboard className="h-3.5 w-3.5" />
                <span className="max-sm:hidden">Dashboard</span>
              </Link>
            )}
            {!authLoading && user && (
              <button
                onClick={logout}
                title={user.email ? `Signed in as ${user.email}` : 'Sign out'}
                className={NAV_ACTION}
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="max-sm:hidden">Sign out</span>
              </button>
            )}
          </div>
        </div>
      </header>

      {/* ══ Messages ═════════════════════════════════════════ */}
      <div className="relative min-h-0 flex-1">
        <div
          ref={scrollRef}
          onScroll={handleScroll}
          className="h-full overflow-y-auto overscroll-contain [scrollbar-gutter:stable_both-edges]"
        >
          {messages.length === 0 ? (
            // Everything inside scales with vh so it stays whole on short
            // viewports; min-h-full lets it scroll rather than clip when even
            // that is not enough (a phone with its keyboard open).
            <div className="flex min-h-full items-center justify-center py-[clamp(0.5rem,2vh,1.5rem)]">
              {/* Same max-w + padding as the header and composer, so the panel's
                  edges land on the one shared content column */}
              <div className="mx-auto w-full max-w-4xl px-4 sm:px-6">
                <div className="relative max-h-full overflow-hidden rounded-sm bg-ink text-white">
                  <GenerativeGrid
                    className="pointer-events-none absolute inset-0 h-full w-full"
                    {...AMBIENT_FIELD}
                  />

                  <div className="relative z-10 px-7 py-[clamp(1.25rem,4vh,3rem)] sm:px-12">
                    <p className="label-mono mb-[clamp(0.5rem,2vh,1.25rem)]">Ready when you are</p>
                    <h2 className="display-xl text-[min(clamp(1.9rem,4.6vw,3rem),5.5vh)]">
                      Ask me anything.
                    </h2>
                    <p
                      className="mt-[clamp(0.5rem,2vh,1.25rem)] max-w-md text-[15px] leading-[1.7]
                               text-neutral-400 [@media(max-height:620px)]:hidden"
                    >
                      Rehnuma has access to official University of Karachi admission documents. Try
                      asking about eligibility, fees, deadlines, or required materials.
                    </p>

                    {/* Suggestions as a numbered index, not pills */}
                    <div className="mt-[clamp(1rem,3.2vh,2.25rem)] border-t border-white/15">
                      {SUGGESTIONS.map((q, i) => (
                        <button
                          key={q}
                          onClick={() => sendMessage(q)}
                          className="group flex w-full items-center gap-4 border-b border-white/15 text-left
                                   py-[clamp(0.5rem,1.7vh,0.875rem)]
                                   transition-colors hover:bg-white/[0.04]"
                        >
                          <span className="font-mono text-[12px] tracking-tighter2 text-primary-300">
                            0{i + 1}
                          </span>
                          <span className="flex-1 text-[14px] text-neutral-300 transition-colors group-hover:text-white">
                            {q}
                          </span>
                          <ArrowUpRight
                            className="h-4 w-4 flex-shrink-0 text-muted transition-all
                                     group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-primary-300"
                          />
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <div role="log" className="mx-auto max-w-4xl space-y-7 px-4 py-8 sm:px-6">
              {messages.map((message, i) =>
                message.role === 'assistant' && !message.content ? (
                  message.status === 'streaming' && (
                    <TypingIndicator key={message.id} foundSources={!!message.citations?.length} />
                  )
                ) : (
                  <ChatMessage
                    key={message.id}
                    message={message}
                    question={message.role === 'assistant' ? messages[i - 1]?.content : undefined}
                    onRetry={sendMessage}
                  />
                )
              )}
            </div>
          )}
        </div>

        {showJump && (
          <button
            onClick={jumpToLatest}
            aria-label="Jump to latest message"
            className="animate-in-pop absolute inset-x-0 bottom-4 mx-auto flex h-9 w-9 items-center
                       justify-center rounded-full border border-neutral-300 bg-white text-neutral-700
                       shadow-md transition-colors hover:bg-neutral-100"
          >
            <ArrowDown className="h-4 w-4" />
          </button>
        )}
      </div>

      {/* ══ Composer ═════════════════════════════════════════ */}
      <div className="flex-shrink-0 border-t border-neutral-200 bg-white">
        <div className="mx-auto max-w-4xl px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3 sm:px-6 sm:pt-4">
          <ChatInput
            onSendMessage={sendMessage}
            onStop={stop}
            isBusy={isLoading}
            placeholder="Ask about fees, deadlines…"
          />
          <p className="label-mono mt-2.5 text-center text-[11px]">
            Sourced from official documents · Always verify with the admissions office
          </p>
        </div>
      </div>
    </main>
  )
}
