import dynamic from 'next/dynamic'

/**
 * The charts, loaded separately from the page. recharts is larger than the rest
 * of the dashboard put together, so the header, KPIs and tables should not have
 * to wait for it. The placeholders match the real cards' heights to the pixel
 * so nothing moves when a chart arrives.
 */
export function ChartSkeleton({ plotHeight }: { plotHeight: number }) {
  return (
    <div className="animate-pulse rounded-sm border border-neutral-200 bg-white" aria-hidden="true">
      <div className="h-[77px] border-b border-neutral-100 px-5 py-5">
        <div className="h-3 w-32 rounded-sm bg-neutral-100" />
        <div className="mt-3 h-2.5 w-48 rounded-sm bg-neutral-100" />
      </div>
      <div className="p-5">
        <div className="rounded-sm bg-neutral-50" style={{ height: plotHeight }} />
      </div>
    </div>
  )
}

export const VOLUME_HEIGHT = 220
export const BAR_HEIGHT = 200

const loadVolume = () => import('./QueryVolumeChart')
const loadLanguage = () => import('./LanguageChart')
const loadTopic = () => import('./TopicChart')

/** Start the download alongside the data request instead of after it. */
export function preloadCharts() {
  // A failure here is not final: rendering the chart requests it again.
  Promise.all([loadVolume(), loadLanguage(), loadTopic()]).catch(() => {})
}

export const QueryVolumeChart = dynamic(loadVolume, {
  ssr: false,
  loading: () => <ChartSkeleton plotHeight={VOLUME_HEIGHT} />,
})
export const LanguageChart = dynamic(loadLanguage, {
  ssr: false,
  loading: () => <ChartSkeleton plotHeight={BAR_HEIGHT} />,
})
export const TopicChart = dynamic(loadTopic, {
  ssr: false,
  loading: () => <ChartSkeleton plotHeight={BAR_HEIGHT} />,
})
