'use client'

import { useEffect, useRef, useState } from 'react'
import { api, DocumentInfo } from '@/lib/api'
import { Upload, Trash2, RefreshCw, FileText, Loader2, X } from 'lucide-react'

const LABEL = 'label-mono mb-1.5 block text-[12px]'

const INPUT =
  'h-11 w-full rounded-sm border border-neutral-300 bg-white px-3 text-base text-neutral-900 ' +
  'placeholder-neutral-400 transition-colors focus:border-neutral-900 focus:outline-none sm:text-[14px]'

const ROW_ACTION =
  'flex h-9 w-9 items-center justify-center rounded-sm text-muted transition-colors ' +
  'hover:bg-neutral-100 hover:text-neutral-900'

const formatDate = (iso: string) =>
  new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })

export default function DocumentsPage() {
  const [docs, setDocs] = useState<DocumentInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const fileRef = useRef<HTMLInputElement>(null)
  const [title, setTitle] = useState('')
  const [year, setYear] = useState('')
  const [uploading, setUploading] = useState(false)
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)

  /** Row awaiting a second click before it is deleted. */
  const [confirming, setConfirming] = useState<string | null>(null)
  /** What each busy row is doing. A map, so rows can work independently. */
  const [busy, setBusy] = useState<Record<string, 'delete' | 'reindex'>>({})

  const fetchDocs = async () => {
    setLoading(true)
    setError(null)
    try {
      setDocs(await api.listDocuments())
    } catch (err: any) {
      setError(err.message || 'Failed to load documents')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchDocs()
  }, [])

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault()
    const file = fileRef.current?.files?.[0]
    if (!file) return
    setUploading(true)
    setNotice(null)
    try {
      const result = await api.uploadDocument(
        file,
        title || undefined,
        year ? parseInt(year) : undefined
      )
      setNotice({
        ok: true,
        text: `Uploaded "${result.title}" (${result.chunks_created} chunks created).`,
      })
      setTitle('')
      setYear('')
      if (fileRef.current) fileRef.current.value = ''
      await fetchDocs()
    } catch (err: any) {
      setNotice({ ok: false, text: `Upload failed: ${err.message}` })
    } finally {
      setUploading(false)
    }
  }

  const runOnRow = async (id: string, action: 'delete' | 'reindex', work: () => Promise<string>) => {
    setBusy(prev => ({ ...prev, [id]: action }))
    setNotice(null)
    try {
      setNotice({ ok: true, text: await work() })
    } catch (err: any) {
      const what = action === 'delete' ? 'Delete' : 'Re-index'
      setNotice({ ok: false, text: `${what} failed: ${err.message}` })
    } finally {
      setBusy(({ [id]: _done, ...rest }) => rest)
    }
  }

  const handleDelete = (doc: DocumentInfo) => {
    setConfirming(null)
    return runOnRow(doc.id, 'delete', async () => {
      await api.deleteDocument(doc.id)
      setDocs(prev => prev.filter(d => d.id !== doc.id))
      return `Deleted "${doc.title}".`
    })
  }

  const handleReindex = (doc: DocumentInfo) =>
    runOnRow(doc.id, 'reindex', async () => {
      const { chunks_reindexed } = await api.reindexDocument(doc.id)
      setDocs(prev =>
        prev.map(d => (d.id === doc.id ? { ...d, chunk_count: chunks_reindexed } : d))
      )
      return `Re-indexed "${doc.title}" (${chunks_reindexed} chunks).`
    })

  return (
    <div className="min-h-full p-4 py-6 sm:p-10">
      <p className="label-mono mb-3">Admin console</p>
      <h1 className="display-lg text-[clamp(1.75rem,3.2vw,2.5rem)] text-neutral-900">Documents</h1>

      {/* ══ Upload ═══════════════════════════════════════════ */}
      <form
        onSubmit={handleUpload}
        className="mt-8 rounded-sm border border-neutral-200 bg-white"
      >
        <div className="border-b border-neutral-100 px-5 py-4">
          <h2 className="text-[15px] font-medium text-neutral-900">Upload a document</h2>
          <p className="label-mono mt-1">PDFs are chunked and indexed automatically</p>
        </div>
        <div className="grid grid-cols-1 gap-4 p-5 md:grid-cols-[1.4fr_1.2fr_0.6fr_auto] md:items-end">
          <div>
            <label htmlFor="doc-file" className={LABEL}>
              PDF file
            </label>
            <input
              id="doc-file"
              ref={fileRef}
              type="file"
              accept=".pdf"
              required
              className="block w-full cursor-pointer rounded-sm border border-neutral-300 text-[13px]
                         text-neutral-600 file:mr-3 file:h-[42px] file:cursor-pointer file:border-0
                         file:bg-neutral-100 file:px-3 file:text-[13px] file:font-medium
                         file:text-neutral-800 hover:file:bg-neutral-200"
            />
          </div>
          <div>
            <label htmlFor="doc-title" className={LABEL}>
              Title (optional)
            </label>
            <input
              id="doc-title"
              type="text"
              value={title}
              onChange={e => setTitle(e.target.value)}
              placeholder="From filename"
              className={INPUT}
            />
          </div>
          <div>
            <label htmlFor="doc-year" className={LABEL}>
              Year (optional)
            </label>
            <input
              id="doc-year"
              type="number"
              value={year}
              onChange={e => setYear(e.target.value)}
              placeholder="2026"
              min={2000}
              max={2099}
              className={INPUT}
            />
          </div>
          <button
            type="submit"
            disabled={uploading}
            className="flex h-11 items-center justify-center gap-2 rounded-sm bg-primary-300 px-5 text-[14px]
                       font-medium text-neutral-900 transition-colors hover:bg-primary-400
                       disabled:cursor-not-allowed disabled:opacity-60"
          >
            {uploading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Upload className="h-4 w-4" />
            )}
            {uploading ? 'Indexing…' : 'Upload'}
          </button>
        </div>
      </form>

      <div role="status">
        {notice && (
          <div
            className={`mt-5 flex items-start justify-between gap-4 rounded-sm border px-4 py-3 text-[14px] ${
              notice.ok
                ? 'border-primary-400 bg-primary-50 text-primary-800'
                : 'border-red-200 bg-red-50 text-red-700'
            }`}
          >
            <span className="[overflow-wrap:anywhere]">{notice.text}</span>
            <button onClick={() => setNotice(null)} aria-label="Dismiss" className="p-0.5">
              <X className="h-4 w-4" />
            </button>
          </div>
        )}
      </div>

      {/* ══ List ═════════════════════════════════════════════ */}
      <section className="mt-5 rounded-sm border border-neutral-200 bg-white">
        <div className="flex items-center justify-between border-b border-neutral-100 px-5 py-4">
          <div>
            <h2 className="text-[15px] font-medium text-neutral-900">Indexed documents</h2>
            <p className="label-mono mt-1">
              {loading && !docs.length ? 'Loading' : `${docs.length} in the knowledge base`}
            </p>
          </div>
          <button onClick={fetchDocs} disabled={loading} aria-label="Refresh" className={ROW_ACTION}>
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>

        {error && (
          <div role="alert" className="border-b border-red-200 bg-red-50 px-5 py-3 text-[14px] text-red-700">
            {error}{' '}
            <button onClick={fetchDocs} className="font-medium underline underline-offset-2">
              Try again
            </button>
          </div>
        )}

        {!docs.length ? (
          loading ? (
            <div className="animate-pulse divide-y divide-neutral-100" aria-hidden="true">
              {[...Array(5)].map((_, i) => (
                <div key={i} className="px-5 py-5">
                  <div className="h-3 w-2/3 rounded-sm bg-neutral-100" />
                  <div className="mt-3 h-2.5 w-40 rounded-sm bg-neutral-100" />
                </div>
              ))}
            </div>
          ) : (
            !error && (
              <div className="px-5 py-12 text-center">
                <FileText className="mx-auto h-6 w-6 text-neutral-400" />
                <p className="mt-3 text-[14px] text-neutral-700">
                  No documents yet. Upload a PDF above to get started.
                </p>
              </div>
            )
          )
        ) : (
          <ul className="divide-y divide-neutral-100">
            {docs.map(doc => (
              <li
                key={doc.id}
                className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-5 py-3.5
                           transition-colors hover:bg-neutral-50"
              >
                <div className="min-w-0 flex-1 basis-52">
                  <p className="text-[14px] font-medium text-neutral-800 [overflow-wrap:anywhere]">
                    {doc.title}
                  </p>
                  <p className="mt-1 flex flex-wrap gap-x-4 font-mono text-[11px] uppercase tracking-tighter2 text-muted">
                    {doc.year && <span>{doc.year}</span>}
                    <span>{doc.chunk_count} chunks</span>
                    <span>Added {formatDate(doc.ingested_at)}</span>
                  </p>
                </div>

                {confirming === doc.id ? (
                  <div className="flex items-center gap-2 text-[13px]">
                    <span className="text-neutral-600">Delete permanently?</span>
                    <button
                      onClick={() => handleDelete(doc)}
                      className="h-9 rounded-sm bg-red-600 px-3 font-medium text-white hover:bg-red-700"
                    >
                      Delete
                    </button>
                    <button
                      autoFocus
                      onClick={() => setConfirming(null)}
                      className="h-9 rounded-sm border border-neutral-300 px-3 text-neutral-700 hover:bg-neutral-100"
                    >
                      Cancel
                    </button>
                  </div>
                ) : busy[doc.id] ? (
                  <span className="flex h-9 items-center gap-2 text-[13px] text-neutral-500">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    {busy[doc.id] === 'delete' ? 'Deleting…' : 'Re-indexing…'}
                  </span>
                ) : (
                  <div className="flex items-center gap-1">
                    <button
                      onClick={() => handleReindex(doc)}
                      aria-label={`Re-index ${doc.title}`}
                      title="Re-index"
                      className={ROW_ACTION}
                    >
                      <RefreshCw className="h-4 w-4" />
                    </button>
                    <button
                      onClick={() => setConfirming(doc.id)}
                      aria-label={`Delete ${doc.title}`}
                      title="Delete"
                      className={`${ROW_ACTION} hover:!text-red-600`}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
