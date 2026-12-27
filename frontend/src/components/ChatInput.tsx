'use client'

import { useState, useRef, useEffect } from 'react'
import { ArrowUp, Square } from 'lucide-react'

interface ChatInputProps {
  onSendMessage: (message: string) => void
  onStop: () => void
  /** An answer is in flight. Typing stays possible; sending waits. */
  isBusy: boolean
  placeholder?: string
}

export default function ChatInput({ onSendMessage, onStop, isBusy, placeholder }: ChatInputProps) {
  const [input, setInput] = useState('')
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto'
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 180)}px`
    }
  }, [input])

  // Ready to type on arrival, except on touch where it would pop the keyboard.
  useEffect(() => {
    if (window.matchMedia('(pointer: fine)').matches) textareaRef.current?.focus()
  }, [])

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (input.trim() && !isBusy) {
      onSendMessage(input.trim())
      setInput('')
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // isComposing: Enter is confirming an IME suggestion, not sending.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      handleSubmit(e)
    }
  }

  const canSend = input.trim().length > 0 && !isBusy

  return (
    <form onSubmit={handleSubmit}>
      <div
        className="flex items-end gap-2 rounded-sm border border-neutral-300 bg-white
                   transition-colors duration-150 focus-within:border-neutral-900"
      >
        <textarea
          ref={textareaRef}
          value={input}
          onChange={e => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder ?? 'Type your message…'}
          aria-label="Your question"
          rows={1}
          className="flex-1 resize-none bg-transparent px-4 py-3.5 text-base text-neutral-900
                     placeholder-neutral-400 focus:outline-none sm:text-[15px]"
          style={{ maxHeight: '180px' }}
        />
        <div className="flex-shrink-0 p-2">
          {isBusy ? (
            <button
              type="button"
              onClick={onStop}
              aria-label="Stop generating"
              className="flex h-9 w-9 items-center justify-center rounded-sm bg-neutral-900 text-white
                         transition-colors duration-150 hover:bg-neutral-700"
            >
              <Square className="h-3 w-3 fill-current" />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!canSend}
              aria-label="Send message"
              className={`flex h-9 w-9 items-center justify-center rounded-sm transition-colors duration-150 ${
                canSend
                  ? 'bg-primary-300 text-neutral-900 hover:bg-primary-400'
                  : 'cursor-not-allowed bg-neutral-100 text-neutral-400'
              }`}
            >
              <ArrowUp className="h-4 w-4" strokeWidth={2.5} />
            </button>
          )}
        </div>
      </div>
    </form>
  )
}
