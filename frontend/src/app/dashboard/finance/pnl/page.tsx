'use client'

import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { Suspense, useCallback, useEffect, useRef, useState } from 'react'

import { FormError } from '@/components/AuthForm'
import { DateRangePicker, FilterBar, FilterButton, FilterField, selectClass } from '@/components/filters'
import { type BusinessExpenses, type Statement, StatementTable } from '@/components/pnl-statement'
import { ProductsView } from '@/components/products-pnl'
import {
  BankHintBox,
  type CalcParams,
  type Coverage,
  type DataSource,
  type DayPnL,
  DayChart,
  ManualTotal,
  OzonApiStatus,
  PROFILE_PARAMS,
  ParamsPanel,
  SourceNote,
} from '@/components/finance'
import {
  type FiguresData,
  MissingCostTable,
  type OzonPrice,
  type PnL,
  PnLFigures,
  PnLTable,
  type ReportDetail,
  type ReportSummary,
  type ReportType,
  Warnings,
  fmtDay,
  periodLabel,
  reportFigures,
  rub,
  rubSigned,
} from '@/components/reports'
import { Badge, EmptyState, HelpTip, PageHeader, Panel, Skeleton, StatGrid, Tabs, buttonClass } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import { PRESETS, type Preset, type Range, daysCount, daysWord, monthTitle, presetRange, todayMsk } from '@/lib/period'

type PeriodPnL = {
  date_from: string
  date_to: string
  data_source: DataSource
  coverage: Coverage
  reports: { id: string; period: string; period_start: string; period_end: string; manual_total_applied: boolean }[]
  auto_total: string | null
  revenue_base: string | null
  cost_sales: string | null
  by_type: Record<string, string>
  ozon_price: OzonPrice | null
  missing_cost: ReportSummary['missing_cost']
  pnl: PnL | null
  warnings: string[]
  calculated_at: string
  from_snapshot: boolean
  business: BusinessExpenses | null // null — «Планирование» выключено: своих расходов в P&L нет
  statement: Statement | null // P&L строками с расходами бизнеса (10.22)
}

type PeriodsReport = { id: string; report_type: ReportType; period: string; period_start: string; period_end: string }
type PnLPeriods = {
  reports: PeriodsReport[]
  months: { month: string; date_from: string; date_to: string; xlsx_days: number; api_days: number; missing_days: number }[]
}

const TYPE_SHORT: Record<ReportType, string> = { accrual: 'Начисления', realization: 'Реализация' }
const DAY = /^\d{4}-\d{2}-\d{2}$/

/** День графика → «По товарам» за этот день. */
const dayProductsHref = (day: string) => `/dashboard/finance/pnl?period=custom&from=${day}&to=${day}&tab=products`

/** «Налог не задан» уже видно в цифрах — в списке предупреждений не повторяем. */
const shown = (warnings: string[]) => warnings.filter((w) => !w.startsWith('Налог не задан') && !w.startsWith('Учтены ручные суммы'))

/** Параметры расчёта → query для /pnl. */
function calcQuery(c: CalcParams): Record<string, string> {
  const q: Record<string, string> = {}
  if (c.vat_multiplier !== null) q.vat_multiplier = c.vat_multiplier
  if (c.tax_rate !== null) {
    q.tax_rate = c.tax_rate
    q.tax_base = c.tax_base ?? 'profit'
  }
  return q
}

export default function FinancePage() {
  return (
    <Suspense>
      <Finance />
    </Suspense>
  )
}

function Finance() {
  const params = useSearchParams()
  const router = useRouter()
  const [today] = useState(todayMsk)
  const [periods, setPeriods] = useState<PnLPeriods | null>(null)

  const reportId = params.get('report')
  const raw = params.get('period')
  const preset: Preset = PRESETS.some((p) => p.value === raw) ? (raw as Preset) : 'month'
  let range: Range = presetRange(preset === 'custom' ? 'month' : preset, today)
  if (preset === 'custom') {
    const from = params.get('from') ?? ''
    const to = params.get('to') ?? ''
    if (DAY.test(from) && DAY.test(to)) range = { from, to }
  }

  useEffect(() => {
    api
      .get<PnLPeriods>('/pnl/periods')
      .then((r) => setPeriods(r.data))
      .catch(() => undefined)
  }, [])

  const tab: 'pnl' | 'products' = params.get('tab') === 'products' ? 'products' : 'pnl'
  const open = (query: string, t = tab) => {
    const q = [query, t === 'products' ? 'tab=products' : ''].filter(Boolean).join('&')
    router.replace(`/dashboard/finance/pnl${q ? `?${q}` : ''}`, { scroll: false })
  }
  const go = (query: string) => open(query)
  const goRange = (r: Range) => go(`period=custom&from=${r.from}&to=${r.to}`)
  const current = reportId ? `report=${reportId}` : preset === 'custom' ? `period=custom&from=${range.from}&to=${range.to}` : `period=${preset}`
  const report = periods?.reports.find((r) => r.id === reportId)
  const productsHref = `/dashboard/finance/pnl?${current}&tab=products` // «Подробнее →» у графика по дням

  return (
    <div className={`mx-auto ${tab === 'products' ? 'max-w-7xl' : 'max-w-5xl'}`}>
      <PageHeader
        title="P&L — прибыль и убытки"
        description={
          <span className="inline-flex flex-wrap items-center gap-1.5">
            По начислениям Ozon: за что заработано, а не когда деньги пришли на счёт
            <HelpTip label="Что входит в P&L">
              Выручка и удержания Ozon — по начислениям за период; себестоимость — по справочнику; прочие расходы бизнеса
              (аренда, зарплата …) — из «Операций», статьи с отметкой «в P&amp;L»; налог — по налоговому профилю. Деньги на
              счетах (ДДС) — в разделе «Планирование».
            </HelpTip>
          </span>
        }
      >
        <Tabs
          value={tab}
          onChange={(v) => open(current, v)}
          label="Что показать"
          items={[
            { value: 'pnl', label: 'P&L за период' },
            { value: 'products', label: 'По товарам' },
          ]}
          itemTestid={(v) => `tab-${v}`}
        />

        {/* правка 11.11: период — одной кнопкой; загруженный отчёт — в «Фильтрах» */}
        <FilterBar
          end={
            <FilterButton count={reportId ? 1 : 0} onReset={() => go(`period=${preset}`)}>
              <FilterField label="Загруженный отчёт" hint="P&L по одному отчёту Ozon вместо периода">
                <select
                  value={reportId ?? ''}
                  onChange={(e) => go(e.target.value ? `report=${e.target.value}` : `period=${preset}`)}
                  className={selectClass}
                  aria-label="Открыть загруженный отчёт"
                  data-testid="report-select"
                >
                  <option value="">Нет — за период</option>
                  {periods?.reports.map((r) => (
                    <option key={r.id} value={r.id}>
                      {TYPE_SHORT[r.report_type]} · {periodLabel(r)}
                    </option>
                  ))}
                </select>
              </FilterField>
            </FilterButton>
          }
        >
          <DateRangePicker
            value={report?.period_start && report.period_end ? { from: report.period_start, to: report.period_end } : range}
            preset={reportId || preset === 'custom' ? null : preset}
            presets={PRESETS.filter((p) => p.value !== 'custom').map((p) => ({
              value: p.value,
              label: p.label,
              range: presetRange(p.value as Exclude<Preset, 'custom'>, today),
            }))}
            maxDays={366}
            onChange={({ range: r, preset: p }) => (p ? go(`period=${p}`) : goRange(r))}
          />
          {reportId && (
            <span className="text-sm text-muted" data-testid="report-mode">
              {report ? `Отчёт: ${TYPE_SHORT[report.report_type]} · ${periodLabel(report)}` : 'Отчёт'}
            </span>
          )}
        </FilterBar>
      </PageHeader>

      <div className="space-y-5">
        {tab === 'products' ? (
          reportId ? (
            <>
              <div className="flex flex-wrap items-center gap-3 text-sm">
                <span className="font-semibold" data-testid="range-label">
                  {report ? `${report.report_type === 'accrual' ? 'Отчёт по начислениям' : 'Отчёт о реализации'} · ${periodLabel(report)}` : 'Отчёт'}
                </span>
                <button type="button" onClick={() => go(`period=${preset}`)} className="ml-auto text-muted hover:text-fg" data-testid="close-report">
                  ✕ Закрыть отчёт
                </button>
              </div>
              {report?.report_type === 'realization' ? (
                <section className="rounded-xl border border-line bg-card p-5 text-sm text-muted shadow-card" data-testid="realization-note">
                  В отчёте о реализации нет удержаний Ozon по товарам (комиссии, логистики) — прибыль по товарам считается по отчётам
                  по начислениям и данным Ozon API. Продажи и себестоимость по товарам этого отчёта —{' '}
                  <Link href={`/dashboard/analytics/reports/${reportId}`} className="text-accent hover:underline">
                    на странице отчёта
                  </Link>
                  .
                </section>
              ) : (
                <ProductsView key={reportId} query={{ report_id: reportId }} showSource={false} pnlHref={`/dashboard/finance/pnl?report=${reportId}`} />
              )}
            </>
          ) : (
            <>
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                <span>
                  <span className="font-semibold" data-testid="range-label">
                    {fmtDay(range.from)} – {fmtDay(range.to)}
                  </span>
                  <span className="text-muted"> · {daysWord(daysCount(range))}</span>
                </span>
                <Link
                  href={`/dashboard/analytics/profit?period=custom&from=${range.from}&to=${range.to}`}
                  className="ml-auto text-accent hover:underline"
                  data-testid="products-analytics-link"
                  title="Структура расходов, товары в минус и с низкой маржой, исходные строки начислений"
                >
                  Аналитика прибыльности →
                </Link>
              </div>
              <ProductsView
                key={`${range.from}:${range.to}`}
                query={{ date_from: range.from, date_to: range.to }}
                showSource
                pnlHref={`/dashboard/finance/pnl?${current}`}
              />
            </>
          )
        ) : reportId ? (
          <ReportView key={reportId} id={reportId} onClose={() => go(`period=${preset}`)} productsHref={productsHref} />
        ) : (
          <PeriodView
            key={`${range.from}:${range.to}`}
            range={range}
            periods={periods}
            onRange={goRange}
            onReport={(id) => go(`report=${id}`)}
            productsHref={productsHref}
          />
        )}
      </div>
    </div>
  )
}

/** Цифры, таблица, график — общее для периода и отчёта. */
function PnLBody({
  figures,
  manual,
  byType,
  revenue,
  price,
  manualBlock,
  paramsBlock,
  days,
  warnings,
  missing,
  busy,
  productsHref,
  statement,
}: {
  figures: FiguresData
  manual: boolean
  byType: Record<string, string>
  revenue: string | null
  price: OzonPrice | null
  manualBlock: React.ReactNode
  paramsBlock: React.ReactNode
  days: DayPnL[] | null
  warnings: string[]
  missing: ReportSummary['missing_cost']
  busy: boolean
  productsHref: string
  /** P&L строками (период, 10.22); тогда «Начисления по типам» — раскрываются под ним. */
  statement?: React.ReactNode
}) {
  return (
    <div className={`space-y-5 transition-opacity ${busy ? 'opacity-60' : ''}`} aria-busy={busy}>
      <PnLFigures data={figures} />
      <Warnings items={shown(warnings)} />
      {manualBlock}
      {paramsBlock}
      {statement ? (
        <>
          {statement}
          <details className="rounded-xl border border-line bg-card shadow-card" data-testid="by-type-details">
            <summary className="cursor-pointer px-5 py-4 text-sm text-muted hover:text-fg">Начисления Ozon по типам — как в отчёте</summary>
            <div className="border-t border-line pt-2">
              <PnLTable byType={byType} pnl={figures.pnl} revenue={revenue} price={price} manual={manual} />
            </div>
          </details>
        </>
      ) : (
        <Panel flush title="Начисления по типам и P&amp;L" className="overflow-visible">
          <PnLTable byType={byType} pnl={figures.pnl} revenue={revenue} price={price} manual={manual} />
        </Panel>
      )}
      {days && <DayChart days={days} dayHref={dayProductsHref} moreHref={productsHref} />}
      <MissingCostTable items={missing} />
    </div>
  )
}

function PeriodView({
  range,
  periods,
  onRange,
  onReport,
  productsHref,
}: {
  range: Range
  periods: PnLPeriods | null
  onRange: (r: Range) => void
  onReport: (id: string) => void
  productsHref: string
}) {
  const [calc, setCalc] = useState<CalcParams>(PROFILE_PARAMS)
  const [manual, setManual] = useState<string | null>(null)
  const [data, setData] = useState<PeriodPnL | null>(null)
  const [base, setBase] = useState<string | null>(null) // сколько пришло без своей суммы (с ручными суммами отчётов)
  const [days, setDays] = useState<DayPnL[] | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [version, setVersion] = useState(0) // «Загрузить новые данные» закончилась — перечитать
  const reloaded = useCallback(() => setVersion((v) => v + 1), [])
  const seq = useRef(0)

  useEffect(() => {
    const id = ++seq.current
    setBusy(true)
    const query = { date_from: range.from, date_to: range.to, ...calcQuery(calc), ...(manual !== null ? { manual_total: manual } : {}) }
    api
      .get<PeriodPnL>('/pnl', { params: query })
      .then((r) => {
        if (id !== seq.current) return
        setData(r.data)
        setError(null)
        if (manual === null) setBase(r.data.pnl?.effective_total ?? null)
      })
      .catch((err) => id === seq.current && setError(errorMessage(err)))
      .finally(() => id === seq.current && setBusy(false))
  }, [range.from, range.to, calc, manual, version])

  useEffect(() => {
    const vat = calc.vat_multiplier
    api
      .get<{ days: DayPnL[] }>('/pnl/by-day', { params: { date_from: range.from, date_to: range.to, ...(vat ? { vat_multiplier: vat } : {}) } })
      .then((r) => setDays(r.data.days))
      .catch(() => setDays(null))
  }, [range.from, range.to, calc.vat_multiplier, version])

  const st = data?.statement ?? null
  // расходы бизнеса есть — налог, чистая прибыль и рентабельность в цифрах — с ними (как последняя строка P&L)
  const final =
    st && st.business !== null && Number(st.business) !== 0
      ? { tax: st.tax, vat: st.vat, net: st.net, margin: st.margin, profit_before_tax: st.profit_before_tax, business: st.business }
      : undefined
  const pnl = data?.pnl ?? null
  const applied = data?.reports.filter((r) => r.manual_total_applied) ?? []
  return (
    <>
      <div className="space-y-2">
        <div className="text-sm">
          <span className="font-semibold" data-testid="range-label">
            {fmtDay(range.from)} – {fmtDay(range.to)}
          </span>
          <span className="text-muted"> · {daysWord(daysCount(range))}</span>
          {data?.from_snapshot && <span className="text-faint"> · сохранённый итог закрытого месяца</span>}
        </div>
        {data && <SourceNote source={data.data_source} coverage={data.coverage} />}
        <OzonApiStatus range={range} coverage={data?.coverage} onLoaded={reloaded} />
      </div>
      <FormError message={error} />
      {!data && !error && <Loading />}
      {data && pnl === null && <Empty data={data} periods={periods} onRange={onRange} onReport={onReport} />}
      {data && pnl !== null && base !== null && (
        <PnLBody
          figures={{
            revenue: data.revenue_base,
            revenueHint: 'начисления «Сумма реализации»',
            received: pnl.effective_total,
            receivedHint:
              manual !== null
                ? `по начислениям ${rub(base)}`
                : applied.length > 0
                  ? `по начислениям ${rub(data.auto_total)}`
                  : 'по начислениям',
            receivedManual: manual !== null || applied.length > 0,
            costSales: data.cost_sales,
            missingCostCount: data.missing_cost.length,
            pnl,
            final,
          }}
          statement={st && <StatementTable statement={st} business={data.business} range={range} price={data.ozon_price} />}
          manual={manual !== null}
          byType={data.by_type}
          revenue={data.revenue_base}
          price={data.ozon_price}
          manualBlock={
            <ManualTotal
              auto={base}
              manual={manual}
              onChange={setManual}
              autoLabel={applied.length > 0 ? 'с ручными суммами отчётов' : 'по начислениям Ozon'}
              autoHint={applied.length > 0 ? 'Своей суммы для периода нет — в расчёте ручные суммы отчётов, ниже' : undefined}
              note="Только для этого расчёта — сохранить можно в отчёте за этот период."
            >
              {applied.length > 0 && (
                <AppliedManual reports={applied} auto={data.auto_total} withManual={base} onReport={onReport} />
              )}
            </ManualTotal>
          }
          paramsBlock={<ParamsPanel pnl={pnl} value={calc} onChange={setCalc} note="Только для этого расчёта — профиль не меняется." />}
          days={days}
          warnings={data.warnings}
          missing={data.missing_cost}
          busy={busy}
          productsHref={productsHref}
        />
      )}
    </>
  )
}

function Empty({
  data,
  periods,
  onRange,
  onReport,
}: {
  data: PeriodPnL
  periods: PnLPeriods | null
  onRange: (r: Range) => void
  onReport: (id: string) => void
}) {
  const months = (periods?.months ?? []).filter((m) => m.xlsx_days + m.api_days > 0).slice(0, 6)
  const reports = (periods?.reports ?? []).slice(0, 4)
  const chip = buttonClass('secondary', 'sm')
  const notes = shown(data.warnings).filter((w) => !w.startsWith('За период нет данных'))
  return (
    <Panel testid="empty">
      <EmptyState
        title="За этот период данных нет"
        action={
          <div className="flex flex-wrap justify-center gap-3">
            <Link href="/dashboard/analytics/reports/upload" className={buttonClass('primary')}>
              Загрузить отчёт
            </Link>
            <Link href="/dashboard/settings/integrations" className={buttonClass('secondary')}>
              Подключить ключ Ozon API
            </Link>
          </div>
        }
      >
        P&amp;L считается по начислениям Ozon: загрузите отчёт по начислениям из личного кабинета или подключите ключ Ozon API —
        начисления загрузятся сами. Это пропуск, а не ноль.
      </EmptyState>
      {(months.length > 0 || reports.length > 0) && (
        <div className="space-y-2 border-t border-line pt-4">
          {months.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-muted">Данные есть за:</span>
              {months.map((m) => (
                <button key={m.month} type="button" className={chip} onClick={() => onRange({ from: m.date_from, to: m.date_to })} data-testid="month-chip">
                  {monthTitle(m.month)}
                </button>
              ))}
            </div>
          )}
          {reports.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-muted">Отчёты:</span>
              {reports.map((r) => (
                <button key={r.id} type="button" className={chip} onClick={() => onReport(r.id)} data-testid="report-chip">
                  {TYPE_SHORT[r.report_type]} · {periodLabel(r)}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      {notes.length > 0 && (
        <ul className="mt-4 list-disc space-y-1 pl-5 text-sm text-muted">
          {notes.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      )}
    </Panel>
  )
}

/** Загрузка: заглушки той же формы — четыре цифры и таблица. */
function Loading() {
  return (
    <div className="space-y-5" aria-busy>
      <StatGrid>
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-28 rounded-xl" />
        ))}
      </StatGrid>
      <Skeleton className="h-24 rounded-xl" />
      <Skeleton className="h-96 rounded-xl" />
    </div>
  )
}

/** У периода есть отчёты с ручной суммой «сколько пришло»: какие, на сколько поправлено и где изменить. */
function AppliedManual({ reports, auto, withManual, onReport }: {
  reports: PeriodPnL['reports']
  auto: string | null
  withManual: string
  onReport: (id: string) => void
}) {
  const diff = auto === null ? null : Number(withManual) - Number(auto)
  return (
    <div className="mt-3 space-y-2 rounded-lg bg-warn/10 px-3 py-2 text-sm" data-testid="applied-manual">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <Badge tone="warn" dot>
          Поправлено вручную в {reports.length === 1 ? 'отчёте' : `${reports.length} отчётах`}
        </Badge>
        <span>
          <span className="text-muted">по начислениям </span>
          <b className="tabular-nums">{rub(auto)}</b>
        </span>
        <span>
          <span className="text-muted">с поправками </span>
          <b className="tabular-nums">{rub(withManual)}</b>
        </span>
        {diff !== null && <span className={`tabular-nums ${diff < 0 ? 'text-bad' : 'text-ok'}`}>разница {rubSigned(diff)}</span>}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {reports.map((r) => (
          <button key={r.id} type="button" onClick={() => onReport(r.id)} className="text-accent hover:underline" data-testid="applied-report">
            {periodLabel(r)} — изменить или вернуть →
          </button>
        ))}
      </div>
    </div>
  )
}

function ReportView({ id, onClose, productsHref }: { id: string; onClose: () => void; productsHref: string }) {
  const [report, setReport] = useState<ReportDetail | null>(null)
  const [days, setDays] = useState<DayPnL[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<string | null>(null)
  const seq = useRef(0)

  useEffect(() => {
    api
      .get<ReportDetail>(`/reports/${id}`)
      .then((r) => setReport(r.data))
      .catch((err) => setError(errorMessage(err)))
  }, [id])

  const accrual = report?.report_type === 'accrual'
  const vat = report?.vat_multiplier ?? null
  useEffect(() => {
    if (!accrual) return
    api
      .get<{ days: DayPnL[] }>('/pnl/by-day', { params: { report_id: id, ...(vat ? { vat_multiplier: vat } : {}) } })
      .then((r) => setDays(r.data.days))
      .catch(() => setDays(null))
  }, [id, accrual, vat])

  async function save(body: Record<string, string | null>) {
    const n = ++seq.current
    setBusy(true)
    setStatus('Сохраняем…')
    try {
      const { data } = await api.patch<ReportDetail>(`/reports/${id}`, body)
      if (n !== seq.current) return
      setReport(data)
      setError(null)
      setStatus('Сохранено в отчёте')
    } catch (err) {
      if (n !== seq.current) return
      setError(errorMessage(err))
      setStatus(null)
    } finally {
      if (n === seq.current) setBusy(false)
    }
  }

  if (error && !report) return <FormError message={error} />
  if (!report) return <Loading />
  const r = report
  return (
    <>
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0">
          <div className="text-sm">
            <span className="font-semibold" data-testid="range-label">
              {r.report_type === 'accrual' ? 'Отчёт по начислениям' : 'Отчёт о реализации'} · {periodLabel(r)}
            </span>
          </div>
          <p className="truncate text-xs text-muted">{r.filename}</p>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <Link href={`/dashboard/analytics/reports/${id}`} className={buttonClass('ghost', 'sm')}>
            Страница отчёта: товары →
          </Link>
          <button type="button" onClick={onClose} className={buttonClass('ghost', 'sm')} data-testid="close-report">
            Закрыть отчёт
          </button>
        </div>
      </div>
      <SourceNote source="xlsx" />
      <FormError message={error} />
      <PnLBody
        figures={reportFigures(r)}
        manual={r.manual_total !== null}
        byType={r.summary.by_type}
        revenue={r.revenue_base}
        price={r.summary.ozon_price}
        manualBlock={
          <ManualTotal
            auto={r.auto_total}
            manual={r.manual_total}
            onChange={(v) => save({ manual_total: v })}
            autoLabel="по отчёту Ozon"
            note="Сохраняется в отчёте — та же сумма в «Отчётах Ozon»."
            status={status}
          >
            <BankHintBox hint={r.bank_hint} manual={r.manual_total} onApply={(amount) => save({ manual_total: amount })} />
          </ManualTotal>
        }
        paramsBlock={
          <ParamsPanel
            pnl={r.pnl}
            value={{ vat_multiplier: r.vat_multiplier, tax_rate: r.tax_rate, tax_base: r.tax_base }}
            onChange={(c) => save({ vat_multiplier: c.vat_multiplier, tax_rate: c.tax_rate, tax_base: c.tax_rate === null ? null : (c.tax_base ?? 'profit') })}
            note="Сохраняется в отчёте; «↩ Как в профиле» — снова по налоговому профилю."
          />
        }
        days={accrual ? days : null}
        warnings={[...r.summary.warnings, ...r.pnl.warnings]}
        missing={r.summary.missing_cost}
        busy={busy}
        productsHref={productsHref}
      />
    </>
  )
}
