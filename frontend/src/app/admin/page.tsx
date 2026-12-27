'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import {
  api,
  AnalyticsOverview,
  QueryVolumePoint,
  LanguageStat,
  TopicStat,
  TopQuery,
} from '@/lib/api'
import KpiCard from '@/components/admin/KpiCard'
import {
  BAR_HEIGHT,
  ChartSkeleton,
  LanguageChart,
  preloadCharts,
  QueryVolumeChart,
  TopicChart,
  VOLUME_HEIGHT,
} from '@/components/admin/charts'
import { formatLatency } from '@/lib/format'

const RANGE_OPTIONS = [
  { label: '7d', value: 7 },
  { label: '30d', value: 30 },
  { label: '90d', value: 90 },
]

/** Everything one range shows, kept together with the range it belongs to. */
interface Snapshot {
  days: number
  overview: AnalyticsOverview
  volume: QueryVolumePoint[]
  languages: LanguageStat[]
  topics: TopicStat[]
  topQueries: TopQuery[]
}

async function fetchSnapshot(days: number): Promise<Snapshot> {
  const [overview, volume, languages, topics, topQueries] = await Promise.all([
    api.getAnalyticsOverview(days),
    api.getQueryVolume(days),
    api.getLanguageStats(days),
    api.getTopicStats(days),
    api.getTopQueries(days, 10),
  ])
  return { days, overview, volume, languages, topics, topQueries }
}

export default function AdminDashboard() {
  const [days, setDays] = useState(30)
  // Labels read `data.days`, not `days`: until a new range has loaded, the
  // figures on screen still belong to the old one.
  const [data, setData] = useState<Snapshot | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  /** Ranges already seen: shown at once on return, then refreshed. */
  const cache = useRef(new Map<number, Snapshot>())
  const latest = useRef(0)

  const load = useCallback(async (range: number) => {
    const request = ++latest.current
    const cached = cache.current.get(range)
    if (cached) setData(cached)
    setLoading(true)
    setError(null)
    try {
      const snapshot = await fetchSnapshot(range)
      cache.current.set(range, snapshot)
      if (request === latest.current) setData(snapshot)
    } catch (err: any) {
      if (request === latest.current) setError(err.message || 'Failed to load analytics')
    } finally {
      if (request === latest.current) setLoading(false)
    }
  }, [])

  useEffect(preloadCharts, [])

  useEffect(() => {
    load(days)
  }, [days, load])

  // Dim only when what is shown is for a different range than the one picked.
  const stale = !!data && data.days !== days

  return (
    <div className="min-h-full p-4 py-6 sm:p-10">
      {/* ══ Page header ══════════════════════════════════════ */}
      <div className="flex flex-wrap items-end justify-between gap-5">
        <div>
          <p className="label-mono mb-3">Admin console</p>
          <h1 className="display-lg text-[clamp(1.75rem,3.2vw,2.5rem)] text-neutral-900">
            Analytics
          </h1>
        </div>

        {/* One filter row above everything it scopes */}
        <div className="flex items-center gap-2">
          <div
            role="group"
            aria-label="Date range"
            className="flex items-center gap-0.5 rounded-sm border border-neutral-200 bg-white p-1"
          >
            {RANGE_OPTIONS.map(opt => (
              <button
                key={opt.value}
                onClick={() => setDays(opt.value)}
                aria-pressed={days === opt.value}
                className={`rounded-sm px-3.5 py-1.5 font-mono text-[12px] uppercase tracking-tighter2 transition-colors ${
                  days === opt.value
                    ? 'bg-neutral-900 text-white'
                    : 'text-muted hover:bg-neutral-100 hover:text-neutral-900'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <button
            onClick={() => load(days)}
            disabled={loading}
            aria-label="Refresh"
            className="flex h-10 w-10 items-center justify-center rounded-sm border border-neutral-200
                       bg-white text-muted transition-colors hover:text-neutral-900"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="mt-8 flex flex-wrap items-center justify-between gap-3 rounded-sm border border-red-200
                     bg-red-50 px-4 py-3 text-[14px] text-red-700"
        >
          <span>
            {error}
            {stale && `. Still showing the last ${data.days} days.`}
          </span>
          <button
            onClick={() => load(days)}
            className="font-medium underline underline-offset-2 hover:text-red-900"
          >
            Try again
          </button>
        </div>
      )}

      <div
        className={`mt-8 space-y-5 transition-opacity duration-200 ${
          stale ? 'opacity-50' : 'opacity-100'
        }`}
      >
        {/* ══ KPI row ════════════════════════════════════════ */}
        {!data ? (
          loading && (
            <div className="space-y-5" role="status" aria-label="Loading analytics">
              <div className="grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4">
                {[...Array(4)].map((_, i) => (
                  <div key={i} className="animate-pulse rounded-sm border border-neutral-200 bg-white p-5">
                    <div className="mb-5 h-2.5 w-24 rounded-sm bg-neutral-100" />
                    <div className="mb-3 h-8 w-20 rounded-sm bg-neutral-100" />
                    <div className="h-2 w-16 rounded-sm bg-neutral-100" />
                  </div>
                ))}
              </div>
              <ChartSkeleton plotHeight={VOLUME_HEIGHT} />
              <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                <ChartSkeleton plotHeight={BAR_HEIGHT} />
                <ChartSkeleton plotHeight={BAR_HEIGHT} />
              </div>
            </div>
          )
        ) : (
          <div className="grid grid-cols-2 gap-3 sm:gap-5 lg:grid-cols-4">
            <KpiCard
              label="Total queries"
              value={data.overview.total_queries.toLocaleString()}
              sub={`Last ${data.days} days`}
            />
            <KpiCard
              label="Avg response time"
              value={formatLatency(data.overview.avg_latency_ms)}
              sub="End-to-end latency"
            />
            <KpiCard
              label="Cache hit rate"
              value={`${data.overview.cache_hit_rate_pct.toFixed(1)}%`}
              sub="Responses from cache"
            />
            <KpiCard
              label="Success rate"
              value={`${data.overview.success_rate_pct.toFixed(1)}%`}
              sub="Answered from documents"
            />
          </div>
        )}

        {data && (
          <>
            <QueryVolumeChart data={data.volume} days={data.days} />

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              <LanguageChart data={data.languages} />
              <TopicChart data={data.topics} />
            </div>

            {/* ══ Top questions ══════════════════════════════ */}
            {data.topQueries.length > 0 && (
              <div className="overflow-hidden rounded-sm border border-neutral-200 bg-white">
                <div className="border-b border-neutral-100 px-5 py-4">
                  <h3 className="text-[15px] font-medium text-neutral-900">Top questions</h3>
                  <p className="label-mono mt-1">Most frequently asked queries</p>
                </div>
                <table className="w-full text-[14px]">
                  <thead>
                    <tr className="border-b border-neutral-200 text-left">
                      <th className="w-12 px-5 py-2.5 font-mono text-[11px] font-medium uppercase tracking-tighter2 text-muted">
                        #
                      </th>
                      <th className="px-3 py-2.5 font-mono text-[11px] font-medium uppercase tracking-tighter2 text-muted">
                        Query
                      </th>
                      <th className="px-5 py-2.5 text-right font-mono text-[11px] font-medium uppercase tracking-tighter2 text-muted">
                        Count
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.topQueries.map((q, i) => (
                      <tr
                        key={i}
                        className="border-b border-neutral-100 transition-colors last:border-0 hover:bg-neutral-50"
                      >
                        <td className="px-5 py-3 font-mono text-[12px] tabular-nums text-muted">
                          {String(i + 1).padStart(2, '0')}
                        </td>
                        <td className="px-3 py-3 text-neutral-700 [overflow-wrap:anywhere] sm:pr-8">{q.query}</td>
                        <td className="px-5 py-3 text-right tabular-nums text-neutral-900">
                          {q.count.toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
