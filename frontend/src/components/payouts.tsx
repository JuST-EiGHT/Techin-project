'use client'
// Блоки страницы «Выплаты и расчёты с Ozon» (шаги 3.6, 10.23): график выплат по неделям, таблицы, настройка графика;
// расчёты за период — баланс, начисления по статьям, выплаты и поступления на счёт, расхождения.
import Link from 'next/link'
import { useEffect, useState } from 'react'
import { Bar, CartesianGrid, Cell, ComposedChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { FormError } from '@/components/AuthForm'
import { type Drill, MoreLink, TipBox, useDrill } from '@/components/charts'
import { compact, useTokenColors } from '@/components/finance'
import { Badge, fmtDay, rub } from '@/components/reports'
import { api, errorMessage } from '@/lib/api'
import { saveFile } from '@/lib/download'
import { addDays as addDaysIso, parseDay } from '@/lib/period'
import { SortTh, num, useSort } from '@/components/table'

export type Mode = 'auto' | 'standard' | 'daily' | 'weekly' | 'custom'

export type Schedule = {
  mode: 'daily' | 'weekly' | 'irregular'
  weekday: number | null
  lag_weeks: number | null
  fee_pct: string
  source: 'auto' | 'standard' | 'user'
  confidence: 'high' | 'medium' | 'low' | null
  payouts_used: number
  title: string
}

export type ForecastItem = {
  date: string
  amount: string | null
  kind: 'schedule' | 'estimate'
  week_from: string | null
  week_to: string | null
}

export type PayoutFact = {
  date: string
  amount: string
  week_from: string | null
  week_to: string | null
  expected: string | null
  diff: string | null
}

export type WeekBar = { week_from: string; paid: string; schedule: string; estimate: string }

export type Payouts = {
  has_data: boolean
  last_day: string | null
  balance: string | null
  paid_30d: string | null
  schedule: Schedule
  detected: Omit<Schedule, 'source' | 'payouts_used'> | null
  next_payout: ForecastItem | null
  forecast: ForecastItem[]
  history: PayoutFact[]
  overdue: string[]
  weeks: WeekBar[]
  warnings: string[]
}

type SettingsRow = { effective_from: string; mode: Mode; weekday: number | null; lag_weeks: number | null; fee_pct: string | null }
type SettingsState = { current: SettingsRow | null; history: SettingsRow[]; standard: Schedule; created: boolean | null }

const WEEKDAYS = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье']
const ON_DAYS = ['по понедельникам', 'по вторникам', 'по средам', 'по четвергам', 'по пятницам', 'по субботам', 'по воскресеньям']
const SHORT_DAYS = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб']

/** «2026-10-21» → «21.10». */
export const dayMonth = (iso: string) => fmtDay(iso).slice(0, 5)
/** «2026-10-21» → «ср». */
export const weekdayShort = (iso: string) => SHORT_DAYS[parseDay(iso).getUTCDay()]
export const weekText = (from: string | null, to: string | null) => (from && to ? `${dayMonth(from)}–${dayMonth(to)}` : '—')

/** Понедельник недели дня: «2026-10-21» → «2026-10-19». */
export function mondayOf(iso: string): string {
  const d = parseDay(iso)
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7))
  return d.toISOString().slice(0, 10)
}

/** Товары за неделю продаж, за которую выплата: «Финансы → По товарам». */
export const salesHref = (from: string, to: string) => `/dashboard/finance/pnl?period=custom&from=${from}&to=${to}&tab=products`

/** «за продажи 28.09–04.10» — ссылкой на товары этой недели. */
function SalesWeek({ from, to, testid }: { from: string | null; to: string | null; testid?: string }) {
  if (!from || !to) return <>—</>
  return (
    <Link href={salesHref(from, to)} className="text-accent hover:underline" data-testid={testid}>
      {weekText(from, to)}
    </Link>
  )
}

const rowTone = (hit: boolean) => (hit ? 'bg-accent/10' : '')

const pct = (v: string | null) => (v === null ? '' : `${Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 2 })} %`.replace('-', '−'))

// ---------- график по неделям ----------

type ChartRow = { week: string; label: string; paid: number; schedule: number; estimate: number }

function WeekTooltip({ active, payload, drill }: { active?: boolean; payload?: { payload: ChartRow }[]; drill: Drill<ChartRow> }) {
  if (!active || !payload?.length) return null
  const r = payload[0].payload
  const to = parseDay(r.week)
  to.setUTCDate(to.getUTCDate() + 6)
  return (
    <TipBox href={drill.hrefFor(r)} touch={drill.touch}>
      <div className="mb-1 font-semibold">
        Неделя {dayMonth(r.week)}–{dayMonth(to.toISOString().slice(0, 10))}
      </div>
      <div className="space-y-0.5 tabular-nums">
        {r.paid > 0 && <div className="text-ok">Выплачено: {rub(String(r.paid))}</div>}
        {r.schedule > 0 && <div className="text-accent">Ожидается по графику: {rub(String(r.schedule))}</div>}
        {r.estimate > 0 && <div className="text-muted">Оценка: {rub(String(r.estimate))}</div>}
        {r.paid + r.schedule + r.estimate === 0 && <div className="text-muted">выплат нет</div>}
      </div>
    </TipBox>
  )
}

/** Выплаты по неделям: прошлые — сплошные, прогноз — штриховкой (по графику — акцентом, оценка — серым).
 * Столбец ведёт к выплатам этой недели (weekHref), «Подробнее →» — на страницу выплат; selected — выделенная неделя. */
export function WeekChart({
  weeks,
  today,
  weekHref,
  moreHref,
  selected,
}: {
  weeks: WeekBar[]
  today: string
  weekHref?: (weekFrom: string) => string
  moreHref?: string
  selected?: string | null
}) {
  const colors = useTokenColors()
  const drill = useDrill<ChartRow>(weekHref ? (r) => weekHref(r.week) : undefined)
  if (weeks.length === 0 || !colors) return null
  const rows: ChartRow[] = weeks.map((w) => ({
    week: w.week_from,
    label: dayMonth(w.week_from),
    paid: Number(w.paid),
    schedule: Number(w.schedule),
    estimate: Number(w.estimate),
  }))
  const current = [...rows].reverse().find((r) => r.week <= today)
  const hatch = (id: string, color: string) => (
    <pattern id={id} patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(45)">
      <rect width="6" height="6" fill={color} fillOpacity={0.12} />
      <line x1="0" y1="0" x2="0" y2="6" stroke={color} strokeWidth="2.5" />
    </pattern>
  )
  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="payout-chart">
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1">
        <h2 className="text-sm font-semibold">Выплаты по неделям</h2>
        <span className="flex items-center gap-1.5 text-xs text-muted">
          <span className="inline-block h-2.5 w-2.5 rounded-sm bg-ok" /> выплачено
        </span>
        <span className="flex items-center gap-1.5 text-xs text-muted">
          <span className="inline-block h-2.5 w-2.5 rounded-sm border border-accent bg-accent/20" /> по графику
        </span>
        <span className="flex items-center gap-1.5 text-xs text-muted">
          <span className="inline-block h-2.5 w-2.5 rounded-sm border border-muted bg-muted/20" /> оценка
        </span>
        <MoreLink href={moreHref} testid="payouts-more" />
      </div>
      <div className={`h-60 ${drill.boxProps.className}`} onPointerDown={drill.boxProps.onPointerDown}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} onClick={drill.onClick}>
            <defs>
              {hatch('hatch-schedule', colors.accent)}
              {hatch('hatch-estimate', colors.muted)}
            </defs>
            <CartesianGrid vertical={false} stroke={colors.line} />
            <XAxis dataKey="label" tick={{ fill: colors.muted, fontSize: 11 }} tickLine={false} axisLine={{ stroke: colors.line }} minTickGap={8} />
            <YAxis tick={{ fill: colors.muted, fontSize: 11 }} tickFormatter={compact} tickLine={false} axisLine={false} width={64} />
            {current && <ReferenceLine x={current.label} stroke={colors.faint} strokeDasharray="3 3" />}
            <Tooltip content={<WeekTooltip drill={drill} />} cursor={{ fill: colors.line, opacity: 0.4 }} {...drill.tooltipProps} />
            {(
              [
                ['paid', colors.ok, undefined],
                ['schedule', 'url(#hatch-schedule)', colors.accent],
                ['estimate', 'url(#hatch-estimate)', colors.muted],
              ] as const
            ).map(([key, fill, stroke]) => (
              <Bar key={key} dataKey={key} stackId="w" fill={fill} stroke={stroke} isAnimationActive={false}>
                {rows.map((r) => (
                  // выделенная неделя — ярко, остальные приглушены
                  <Cell key={r.week} opacity={selected && r.week !== selected ? 0.35 : 1} />
                ))}
              </Bar>
            ))}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <p className="mt-2 text-xs text-faint">Неделя — по дню выплаты, пунктир — текущая неделя.</p>
    </section>
  )
}

// ---------- таблицы ----------

export function ForecastTable({ items, week }: { items: ForecastItem[]; week?: string | null }) {
  const s = useSort(items, { date: (f) => f.date, amount: (f) => num(f.amount), week: (f) => f.week_from, kind: (f) => (f.kind === 'schedule' ? 'по графику' : 'оценка') })
  if (items.length === 0) return null
  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="forecast-table">
      <h2 className="text-sm font-semibold">Ближайшие выплаты</h2>
      <p className="mt-0.5 text-xs text-muted">
        «По графику» — начислено за закончившуюся неделю продаж минус комиссия, но не больше, чем лежит на балансе у Ozon.
        «Оценка» — неделя продаж ещё идёт: среднее за 4 последние недели.
      </p>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted">
            <tr className="border-b border-line">
              <SortTh {...s.th('date')} kind="date" className="py-2 pr-3 font-normal">
                Дата
              </SortTh>
              <SortTh {...s.th('amount')} align="right" className="py-2 pr-3 font-normal">
                Сумма
              </SortTh>
              <SortTh {...s.th('week')} kind="date" className="hidden py-2 pr-3 font-normal sm:table-cell">
                За продажи
              </SortTh>
              <SortTh {...s.th('kind')} kind="text" className="py-2 font-normal">
                Как посчитано
              </SortTh>
            </tr>
          </thead>
          <tbody>
            {s.rows.map((f) => {
              const hit = mondayOf(f.date) === week
              // «по графику» — неделя продаж закончилась: её товары можно открыть; «оценка» — неделя ещё идёт
              const sales = f.kind === 'schedule' ? <SalesWeek from={f.week_from} to={f.week_to} /> : weekText(f.week_from, f.week_to)
              return (
              <tr key={f.date} className={`border-b border-line/60 last:border-0 ${rowTone(hit)}`} data-highlight={hit || undefined}>
                <td className="whitespace-nowrap py-2 pr-3">
                  {fmtDay(f.date)} <span className="text-faint">{weekdayShort(f.date)}</span>
                  {f.week_from && <div className="text-xs text-muted sm:hidden">за продажи {sales}</div>}
                </td>
                <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums">{f.amount === null ? '—' : rub(f.amount)}</td>
                <td className="hidden whitespace-nowrap py-2 pr-3 text-muted sm:table-cell">{sales}</td>
                <td className="py-2">
                  {f.kind === 'schedule' ? <Badge tone="accent">по графику</Badge> : <Badge tone="muted">оценка</Badge>}
                </td>
              </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function HistoryTable({ items, week }: { items: PayoutFact[]; week?: string | null }) {
  const s = useSort(items, { date: (p) => p.date, amount: (p) => num(p.amount), week: (p) => p.week_from, expected: (p) => num(p.expected), diff: (p) => num(p.diff) })
  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="history-table">
      <h2 className="text-sm font-semibold">История выплат за 12 недель</h2>
      {items.length === 0 ? (
        <p className="mt-2 text-sm text-muted">За загруженные дни выплат не было.</p>
      ) : (
        <>
          <p className="mt-0.5 text-xs text-muted">
            «По графику» — сколько ожидали: начислено за неделю продаж минус комиссия. Разница — переносы, удержания или
            выплата с баланса за прошлые недели.
          </p>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-muted">
                <tr className="border-b border-line">
                  <SortTh {...s.th('date')} kind="date" className="py-2 pr-3 font-normal">
                    Дата
                  </SortTh>
                  <SortTh {...s.th('amount')} align="right" className="py-2 pr-3 font-normal">
                    Выплачено
                  </SortTh>
                  <SortTh {...s.th('week')} kind="date" className="hidden py-2 pr-3 font-normal sm:table-cell">
                    За продажи
                  </SortTh>
                  <SortTh {...s.th('expected')} align="right" className="hidden py-2 pr-3 font-normal sm:table-cell">
                    По графику
                  </SortTh>
                  <SortTh {...s.th('diff')} align="right" className="py-2 font-normal">
                    Разница
                  </SortTh>
                </tr>
              </thead>
              <tbody>
                {s.rows.map((p) => {
                  const diff = p.diff === null ? null : Number(p.diff)
                  const hit = mondayOf(p.date) === week
                  return (
                    <tr key={p.date} className={`border-b border-line/60 last:border-0 ${rowTone(hit)}`} data-highlight={hit || undefined}>
                      <td className="whitespace-nowrap py-2 pr-3">
                        {fmtDay(p.date)} <span className="text-faint">{weekdayShort(p.date)}</span>
                        {p.week_from && (
                          <div className="text-xs text-muted sm:hidden">
                            за продажи <SalesWeek from={p.week_from} to={p.week_to} />
                          </div>
                        )}
                      </td>
                      <td className="whitespace-nowrap py-2 pr-3 text-right font-semibold tabular-nums text-ok">{rub(p.amount)}</td>
                      <td className="hidden whitespace-nowrap py-2 pr-3 text-muted sm:table-cell">
                        <SalesWeek from={p.week_from} to={p.week_to} testid="history-sales" />
                      </td>
                      <td className="hidden whitespace-nowrap py-2 pr-3 text-right tabular-nums text-muted sm:table-cell">
                        {p.expected === null ? '—' : rub(p.expected)}
                      </td>
                      <td
                        className={`whitespace-nowrap py-2 text-right tabular-nums ${
                          diff === null || Math.abs(diff) < 1 ? 'text-muted' : diff < 0 ? 'text-bad' : 'text-ok'
                        }`}
                      >
                        {diff === null ? '—' : Math.abs(diff) < 1 ? 'совпало' : `${diff > 0 ? '+' : ''}${rub(p.diff)}`}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  )
}

// ---------- график выплат: какой действует и настройка ----------

const CONFIDENCE = { high: 'высокая', medium: 'средняя', low: 'низкая' } as const

function sourceText(s: Schedule): string {
  if (s.source === 'user') return 'Ваша настройка.'
  if (s.source === 'standard') return 'Стандартный график Ozon.'
  return `Определён по выплатам за 12 недель (${s.payouts_used}), уверенность — ${CONFIDENCE[s.confidence ?? 'low']}.`
}

function settingTitle(r: SettingsRow): string {
  const fee = r.fee_pct !== null && Number(r.fee_pct) > 0 ? `, комиссия ${pct(r.fee_pct)}` : ''
  if (r.mode === 'auto') return 'Определять по выплатам'
  if (r.mode === 'standard') return 'Стандартный график Ozon'
  if (r.mode === 'daily') return `Каждый рабочий день${fee}`
  const day = r.weekday === null ? '' : ` ${ON_DAYS[r.weekday]}`
  const lag = r.mode === 'custom' && r.lag_weeks !== null ? `, за неделю продаж ${r.lag_weeks} нед. назад` : ''
  return `Раз в неделю${day}${lag}${fee}`
}

type Option = { mode: Mode; label: string; text: string }

function options(standard: Schedule): Option[] {
  return [
    {
      mode: 'auto',
      label: 'Определять по выплатам (рекомендуем)',
      text: 'Сервис сам смотрит, в какой день и за какую неделю продаж приходят деньги, и подстроится, если вы смените график в кабинете Ozon. Пока выплат мало — стандартный график.',
    },
    {
      mode: 'standard',
      label: 'Стандартный график Ozon',
      text: `${standard.title[0].toUpperCase()}${standard.title.slice(1)}, без комиссии. Подходит, если вы не подключали гибкий график выплат.`,
    },
    {
      mode: 'daily',
      label: 'Каждый рабочий день',
      text: 'Гибкий график Ozon с ежедневной выплатой. Прогноз — на каждый рабочий день: средние продажи за день минус комиссия.',
    },
    {
      mode: 'weekly',
      label: 'Раз в неделю в свой день',
      text: 'Гибкий график с выплатой раз в неделю. Укажите день — за какую неделю продаж приходят деньги, сервис определит по выплатам.',
    },
    {
      mode: 'custom',
      label: 'Свой график полностью',
      text: 'День, неделя продаж и комиссия — как в ваших условиях Ozon. Выберите, если автоматическое определение ошибается.',
    },
  ]
}

const toFee = (text: string): string | null | undefined => {
  const s = text.trim().replace(',', '.').replace('%', '').trim()
  if (s === '') return null
  return /^\d+(\.\d{1,2})?$/.test(s) ? s : undefined
}

export function ScheduleBlock({ schedule, detected, onSaved }: { schedule: Schedule; detected: Payouts['detected']; onSaved: () => void }) {
  const [state, setState] = useState<SettingsState | null>(null)
  const [editing, setEditing] = useState(false)
  const [mode, setMode] = useState<Mode>('auto')
  const [weekday, setWeekday] = useState<string>('')
  const [lag, setLag] = useState('3')
  const [fee, setFee] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    api
      .get<SettingsState>('/ozon/payout-settings')
      .then(({ data }) => setState(data))
      .catch((err) => setError(errorMessage(err)))
  }, [])

  function startEdit() {
    const cur = state?.current
    setMode(cur?.mode ?? 'auto')
    setWeekday(String(cur?.weekday ?? schedule.weekday ?? state?.standard.weekday ?? 2))
    setLag(String(cur?.lag_weeks ?? schedule.lag_weeks ?? state?.standard.lag_weeks ?? 3))
    setFee(cur?.fee_pct && Number(cur.fee_pct) > 0 ? cur.fee_pct.replace('.', ',') : '')
    setError(null)
    setMessage(null)
    setEditing(true)
  }

  async function save() {
    const feePct = toFee(fee)
    if (feePct === undefined) {
      setError('Комиссию введите числом, например 1,5')
      return
    }
    setSaving(true)
    setError(null)
    try {
      const body = {
        mode,
        weekday: mode === 'weekly' || mode === 'custom' ? Number(weekday) : null,
        lag_weeks: mode === 'custom' ? Number(lag) : null,
        fee_pct: mode === 'daily' || mode === 'weekly' || mode === 'custom' ? feePct : null,
      }
      const { data } = await api.put<SettingsState>('/ozon/payout-settings', body)
      setState(data)
      setEditing(false)
      setMessage(data.created ? 'Сохранено — прогноз пересчитан.' : 'Такой график уже действует — ничего не изменилось.')
      onSaved()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const opts = state ? options(state.standard) : []
  const needDay = mode === 'weekly' || mode === 'custom'
  const needFee = mode === 'daily' || mode === 'weekly' || mode === 'custom'
  const showDetected =
    detected !== null && schedule.source !== 'auto' && detected.mode !== 'irregular' && detected.title !== schedule.title

  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="schedule-block">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">График выплат</h2>
          <p className="mt-1 text-base font-semibold first-letter:uppercase" data-testid="schedule-title">
            {schedule.title}
          </p>
          <p className="mt-0.5 text-xs text-muted">{sourceText(schedule)}</p>
          {showDetected && (
            <p className="mt-0.5 text-xs text-faint" data-testid="schedule-detected">
              По выплатам видно: {detected.title}.
            </p>
          )}
        </div>
        {state && !editing && (
          <button
            type="button"
            onClick={startEdit}
            className="rounded-lg border border-line px-3 py-1.5 text-sm hover:border-accent hover:text-accent"
            data-testid="schedule-edit"
          >
            Изменить
          </button>
        )}
      </div>
      {message && !editing && <p className="mt-2 text-xs text-ok">{message}</p>}
      {!editing && <FormError message={error} />}

      {editing && state && (
        <div className="mt-4 space-y-4 border-t border-line pt-4" data-testid="schedule-form">
          <p className="text-xs text-muted">
            График нужен, чтобы предсказать даты и суммы следующих выплат. На сами выплаты он не влияет — меняется только
            прогноз на этой странице. Свой график в Ozon смотрите в кабинете: «Финансы → График выплат».
          </p>
          <fieldset className="space-y-2">
            <legend className="sr-only">Как определять график</legend>
            {opts.map((o) => (
              <label
                key={o.mode}
                className={`flex cursor-pointer gap-3 rounded-lg border p-3 ${mode === o.mode ? 'border-accent bg-accent/5' : 'border-line hover:border-accent/60'}`}
              >
                <input
                  type="radio"
                  name="payout-mode"
                  value={o.mode}
                  checked={mode === o.mode}
                  onChange={() => setMode(o.mode)}
                  className="mt-1 accent-accent"
                />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">{o.label}</span>
                  <span className="block text-xs text-muted">{o.text}</span>
                </span>
              </label>
            ))}
          </fieldset>

          {(needDay || needFee) && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {needDay && (
                <label className="block text-sm">
                  <span className="text-muted">День выплаты</span>
                  <select
                    value={weekday}
                    onChange={(e) => setWeekday(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-2 outline-none focus:border-accent"
                    data-testid="schedule-weekday"
                  >
                    {WEEKDAYS.map((d, i) => (
                      <option key={d} value={i}>
                        {d}
                      </option>
                    ))}
                  </select>
                  <span className="mt-1 block text-xs text-faint">Выпал на праздник — ждём в следующий рабочий день.</span>
                </label>
              )}
              {mode === 'custom' && (
                <label className="block text-sm">
                  <span className="text-muted">За неделю продаж, недель назад</span>
                  <input
                    type="number"
                    min={0}
                    max={8}
                    value={lag}
                    onChange={(e) => setLag(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-2 outline-none focus:border-accent"
                    data-testid="schedule-lag"
                  />
                  <span className="mt-1 block text-xs text-faint">
                    От этого зависит сумма: 3 — выплата за продажи с понедельника по воскресенье три недели назад (стандарт Ozon).
                  </span>
                </label>
              )}
              {needFee && (
                <label className="block text-sm">
                  <span className="text-muted">Комиссия Ozon за гибкий график, %</span>
                  <input
                    value={fee}
                    inputMode="decimal"
                    placeholder={detected && Number(detected.fee_pct) > 0 ? `по выплатам ${pct(detected.fee_pct)}` : 'необязательно'}
                    onChange={(e) => setFee(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-2 outline-none focus:border-accent"
                    data-testid="schedule-fee"
                  />
                  <span className="mt-1 block text-xs text-faint">
                    Уменьшает прогноз выплат. Не знаете — оставьте пустым: возьмём по выплатам.
                  </span>
                </label>
              )}
            </div>
          )}

          <FormError message={error} />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={save}
              disabled={saving}
              className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-on-accent hover:opacity-90 disabled:opacity-60"
              data-testid="schedule-save"
            >
              {saving ? 'Сохраняем…' : 'Сохранить'}
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="rounded-lg border border-line px-4 py-2 text-sm text-muted hover:border-accent hover:text-fg"
            >
              Отмена
            </button>
          </div>
        </div>
      )}

      {state && state.history.length > 0 && (
        <details className="mt-3 text-xs text-muted">
          <summary className="cursor-pointer select-none hover:text-fg">История настроек ({state.history.length})</summary>
          <ul className="mt-2 space-y-1">
            {state.history.map((r, i) => (
              <li key={`${r.effective_from}-${i}`}>
                с {fmtDay(r.effective_from)} — {settingTitle(r)}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

// ---------- расчёты с Ozon за период (шаг 10.23) ----------

export type SettlementStatus = 'ok' | 'diff' | 'no_bank' | 'waiting' | 'bank_only' | 'no_statements'

export type SettlementPayout = {
  status: SettlementStatus
  linked: boolean
  payout_day: string | null
  ozon_amount: string | null
  expected: string | null
  week_from: string | null
  week_to: string | null
  schedule_diff: string | null
  bank_day: string | null
  bank_amount: string | null
  diff: string | null
  account_id: string | null
  op_id: string | null
}

export type SettlementIssue = {
  kind: 'bank_missing' | 'bank_diff' | 'bank_only' | 'schedule_diff' | 'overdue' | 'ozon_report' | 'balance_gap'
  severity: 'red' | 'yellow'
  day: string
  title: string
  text: string
  amount: string | null
  payout_day: string | null
  bank_day: string | null
  week_from: string | null
  account_id: string | null
  op_id: string | null
}

export type Settlement = {
  date_from: string
  date_to: string
  has_balance: boolean
  balance: {
    opening: string | null
    opening_day: string
    accrued: string
    paid: string
    closing: string | null
    closing_day: string
    days_total: number
    missing_days: number
  } | null
  accruals: {
    rows: { key: string; title: string; amount: string; types: { name: string; amount: string }[] }[]
    total: string
    data_source: string
    missing_days: number
  } | null
  accrued_diff: string | null
  schedule: { title: string; reliable: boolean }
  payouts: SettlementPayout[]
  totals: { paid: string | null; received: string | null; count: number }
  has_bank: boolean
  bank_until: string | null
  counts: Partial<Record<SettlementStatus, number>>
  issues: SettlementIssue[]
  documents: { id: string; period_start: string; period_end: string; file_name: string | null }[]
}

const STATUS: Record<SettlementStatus, { label: string; tone: 'ok' | 'warn' | 'bad' | 'muted' }> = {
  ok: { label: 'пришло', tone: 'ok' },
  diff: { label: 'другая сумма', tone: 'warn' },
  no_bank: { label: 'не пришло', tone: 'bad' },
  waiting: { label: 'нет выписки', tone: 'muted' },
  bank_only: { label: 'нет в данных Ozon', tone: 'warn' },
  no_statements: { label: 'без банка', tone: 'muted' },
}

const signed = (v: string | number) => {
  const n = Number(v)
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${rub(String(Math.abs(n)))}`
}

/** Операция банка — «Все операции» за день поступления на счёте поступления. */
export const bankOpHref = (day: string, account: string | null) =>
  `/dashboard/operations?from=${day}&to=${day}${account ? `&account=${account}` : ''}`

const payoutAnchor = (day: string) => `payout-${day}`

/** Баланс у Ozon за период и начисления по статьям: на начало + начислено − выплачено = на конец. */
export function SettlementSummary({ data }: { data: Settlement }) {
  const [open, setOpen] = useState<string | null>(null)
  const b = data.balance
  const a = data.accruals
  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="settlement-summary">
      <h2 className="text-sm font-semibold">Расчёты с Ozon за период</h2>
      {b === null ? (
        <p className="mt-2 text-sm text-muted">Баланс у Ozon за эти дни не загружен — нужен ключ Ozon API (обновляется каждые 6 часов).</p>
      ) : (
        <>
          <div className="mt-3 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-4" data-testid="settlement-balance">
            {(
              [
                ['На начало', b.opening, `${fmtDay(b.opening_day)}`, ''],
                ['Начислено', b.accrued, 'продажи минус удержания', 'text-ok'],
                ['Выплачено', b.paid === '0.00' ? '0.00' : `-${b.paid}`, 'перечислено на счёт', 'text-bad'],
                ['На конец', b.closing, `${fmtDay(b.closing_day)}`, ''],
              ] as const
            ).map(([label, value, hint, tone]) => (
              <div key={label} className="bg-card px-3 py-2">
                <div className="text-[11px] uppercase tracking-wider text-muted">{label}</div>
                <div className={`mt-0.5 font-semibold tabular-nums ${tone}`}>{value === null ? '—' : label === 'Начислено' || label === 'Выплачено' ? signed(value) : rub(value)}</div>
                <div className="text-xs text-faint">{hint}</div>
              </div>
            ))}
          </div>
          {b.missing_days > 0 && (
            <p className="mt-2 text-xs text-warn">Баланс за {b.missing_days} дн. из {b.days_total} не загружен — суммы за период неполные (это пропуск, а не ноль).</p>
          )}
        </>
      )}
      <h3 className="mt-4 text-xs font-medium uppercase tracking-wide text-muted">Начисления и удержания по статьям</h3>
      {a === null ? (
        <p className="mt-1 text-sm text-muted">
          Начислений за период нет — загрузите отчёт по начислениям или подключите ключ Ozon API.{' '}
          <Link href="/dashboard/finance/documents" className="text-accent hover:underline">
            Отчёты →
          </Link>
        </p>
      ) : (
        <div className="mt-1 divide-y divide-line/60 text-sm" data-testid="settlement-accruals">
          {a.rows.map((r) => {
            const v = Number(r.amount)
            const many = r.types.length > 1 || (r.types.length === 1 && r.types[0].name !== r.title)
            return (
              <div key={r.key} data-testid="accrual-row" data-key={r.key}>
                <div className="flex items-center gap-2 py-1.5">
                  {many ? (
                    <button type="button" onClick={() => setOpen(open === r.key ? null : r.key)} aria-expanded={open === r.key} className="min-w-0 flex-1 truncate text-left hover:text-accent">
                      <span className="inline-block w-4 text-faint">{open === r.key ? '▾' : '▸'}</span>
                      {r.title}
                    </button>
                  ) : (
                    <span className="min-w-0 flex-1 truncate pl-4">{r.title}</span>
                  )}
                  <span className={`whitespace-nowrap tabular-nums ${v > 0 ? 'text-ok' : v < 0 ? 'text-bad' : ''}`}>{signed(r.amount)}</span>
                </div>
                {open === r.key &&
                  r.types.map((t) => (
                    <div key={t.name} className="flex gap-2 pb-1 pl-8 text-xs text-muted">
                      <span className="min-w-0 flex-1 truncate">{t.name}</span>
                      <span className="whitespace-nowrap tabular-nums">{signed(t.amount)}</span>
                    </div>
                  ))}
              </div>
            )
          })}
          <div className="flex items-center gap-2 py-1.5 font-semibold">
            <span className="min-w-0 flex-1 pl-4">Начислено к выплате</span>
            <span className="whitespace-nowrap tabular-nums">{rub(a.total)}</span>
          </div>
          {a.missing_days > 0 && <p className="pt-1.5 text-xs text-warn">Нет начислений за {a.missing_days} дн. периода — по статьям неполно.</p>}
          {data.accrued_diff !== null && Math.abs(Number(data.accrued_diff)) >= 1 && (
            <p className="pt-1.5 text-xs text-muted" data-testid="accrued-diff">
              По балансу Ozon начислено на {rub(String(Math.abs(Number(data.accrued_diff))))} {Number(data.accrued_diff) > 0 ? 'больше' : 'меньше'}, чем по
              статьям: Ozon относит часть начислений к другим дням или учитывает их в балансе позже.
            </p>
          )}
        </div>
      )}
      {data.documents.length > 0 && (
        <div className="mt-4 text-sm" data-testid="settlement-documents">
          <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Отчёты о взаиморасчётах</h3>
          <ul className="mt-1 space-y-0.5">
            {data.documents.map((d) => (
              <li key={d.id}>
                <button
                  type="button"
                  onClick={() => saveFile(api.get(`/reports/documents/${d.id}/file`, { responseType: 'blob' }), d.file_name ?? 'взаиморасчёты.xlsx')}
                  className="text-accent hover:underline"
                >
                  {fmtDay(d.period_start)} – {fmtDay(d.period_end)} · скачать
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="mt-3 text-xs text-faint">
        Отчёт о взаиморасчётах для бухгалтерии можно заказать у Ozon —{' '}
        <Link href="/dashboard/finance/documents?tab=documents" className="text-accent hover:underline">
          «Отчёты и документы» →
        </Link>
      </p>
    </section>
  )
}

/** Выплаты Ozon за период и поступления на счёт: по каждой — пришло, не пришло или пришло другой суммой. */
export function SettlementTable({ data, week }: { data: Settlement; week?: string | null }) {
  const rows = data.payouts
  const s = useSort(rows, {
    day: (r) => r.payout_day ?? r.bank_day,
    ozon: (r) => num(r.ozon_amount),
    expected: (r) => num(r.expected),
    bank: (r) => num(r.bank_amount),
    status: (r) => STATUS[r.status].label,
  })
  // ссылка уведомления «прямо к выплате» (#payout-…, шаг 10.25): строка появляется после загрузки — тогда и прокручиваем
  useEffect(() => {
    const hash = window.location.hash.slice(1)
    if (hash.startsWith('payout-')) document.getElementById(hash)?.scrollIntoView({ block: 'center' })
  }, [rows])
  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="settlement-table">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="text-sm font-semibold">Выплаты и поступления на счёт</h2>
        {data.totals.paid !== null && (
          <span className="text-xs text-muted">
            выплатил Ozon {rub(data.totals.paid)} ({data.totals.count})
            {data.totals.received !== null && ` · пришло на счёт ${rub(data.totals.received)}`}
          </span>
        )}
      </div>
      <p className="mt-0.5 text-xs text-muted">
        «По графику» — сколько ожидали: начислено за неделю продаж минус комиссия ({data.schedule.title}). На счёт — поступление от Ozon в
        выписке за 0–5 дней после выплаты.
      </p>
      {!data.has_bank && (
        <p className="mt-2 rounded-lg border border-line bg-bg px-3 py-2 text-xs text-muted" data-testid="settlement-no-bank">
          Сверка с банком — после загрузки выписки или подключения банка: сервис найдёт поступление по каждой выплате.{' '}
          <Link href="/dashboard/operations/accounts" className="text-accent hover:underline">
            Счета и выписки →
          </Link>
        </p>
      )}
      {rows.length === 0 ? (
        <p className="mt-2 text-sm text-muted">За период выплат не было.</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[34rem] text-sm">
            <thead className="text-left text-xs text-muted">
              <tr className="border-b border-line">
                <SortTh {...s.th('day')} kind="date" className="py-2 pr-3 font-normal">
                  Выплата
                </SortTh>
                <SortTh {...s.th('ozon')} align="right" className="py-2 pr-3 font-normal">
                  Выплатил Ozon
                </SortTh>
                <SortTh {...s.th('expected')} align="right" className="py-2 pr-3 font-normal">
                  По графику
                </SortTh>
                <SortTh {...s.th('bank')} className="py-2 pr-3 font-normal">
                  На счёт
                </SortTh>
                <SortTh {...s.th('status')} kind="text" className="py-2 font-normal">
                  Сверка
                </SortTh>
              </tr>
            </thead>
            <tbody>
              {s.rows.map((r) => {
                const day = r.payout_day ?? r.bank_day ?? ''
                const hit = mondayOf(day) === week
                const sd = r.schedule_diff === null ? null : Number(r.schedule_diff)
                const st = STATUS[r.status]
                return (
                  <tr key={`${r.payout_day}-${r.bank_day}`} id={r.payout_day ? payoutAnchor(r.payout_day) : undefined} className={`border-b border-line/60 align-top last:border-0 ${rowTone(hit)}`} data-highlight={hit || undefined} data-testid="settlement-row" data-status={r.status}>
                    <td className="whitespace-nowrap py-2 pr-3">
                      {r.payout_day ? (
                        <>
                          {fmtDay(r.payout_day)} <span className="text-faint">{weekdayShort(r.payout_day)}</span>
                          {r.week_from && (
                            <div className="text-xs text-muted">
                              за продажи <SalesWeek from={r.week_from} to={r.week_to} />
                            </div>
                          )}
                        </>
                      ) : (
                        <span className="text-muted">—</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap py-2 pr-3 text-right font-semibold tabular-nums">{r.ozon_amount === null ? '—' : rub(r.ozon_amount)}</td>
                    <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums text-muted">
                      {r.expected === null ? '—' : rub(r.expected)}
                      {sd !== null && Math.abs(sd) >= 1 && <div className={`text-xs ${sd < 0 ? 'text-bad' : 'text-ok'}`}>{signed(sd)}</div>}
                    </td>
                    <td className="whitespace-nowrap py-2 pr-3">
                      {r.bank_day && r.bank_amount !== null ? (
                        <Link href={bankOpHref(r.bank_day, r.account_id)} className="hover:text-accent" data-testid="settlement-bank">
                          <span className="tabular-nums">{rub(r.bank_amount)}</span> <span className="text-xs text-muted">{dayMonth(r.bank_day)}</span>
                        </Link>
                      ) : (
                        <span className="text-muted">—</span>
                      )}
                    </td>
                    <td className="py-2">
                      <Badge tone={st.tone}>{st.label}</Badge>
                      {r.status === 'diff' && r.diff !== null && <div className="mt-0.5 text-xs tabular-nums text-warn">{signed(r.diff)}</div>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {data.has_bank && data.bank_until && <p className="mt-2 text-xs text-faint">Выписки загружены по {fmtDay(data.bank_until)}.</p>}
    </section>
  )
}

/** Расхождения: что не сошлось, почему и куда перейти — к выплате, операции банка, начислениям недели. */
export function SettlementIssues({ data }: { data: Settlement }) {
  const items = data.issues
  return (
    <section className="rounded-xl border border-line bg-card" data-testid="settlement-issues">
      <div className="flex flex-wrap items-baseline gap-x-3 border-b border-line px-4 py-3">
        <h2 className="font-semibold">Расхождения</h2>
        {items.length > 0 && <span className="text-sm text-muted">{items.length}</span>}
      </div>
      {items.length === 0 ? (
        <p className="px-4 py-3 text-sm text-muted" data-testid="settlement-issues-empty">
          {data.payouts.length === 0
            ? 'За период выплат не было — сверять нечего.'
            : data.has_bank
              ? 'Расхождений нет: выплаты пришли на счёт теми же суммами и совпали с графиком.'
              : 'С графиком выплаты совпали. Сверка с банком — после загрузки выписки.'}
        </p>
      ) : (
        <ul className="divide-y divide-line">
          {items.map((i, n) => (
            <li key={`${i.kind}-${i.day}-${n}`} className="flex gap-3 px-4 py-3" data-testid="settlement-issue" data-kind={i.kind} data-severity={i.severity}>
              <span className={`w-1 shrink-0 rounded-full ${i.severity === 'red' ? 'bg-bad' : 'bg-warn'}`} aria-hidden />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <span className="font-medium">{i.title}</span>
                  {i.amount !== null && <span className="text-sm tabular-nums text-bad">под вопросом {rub(i.amount)}</span>}
                </div>
                <p className="mt-0.5 text-sm text-muted">{i.text}</p>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-sm">
                  {i.payout_day && i.kind !== 'overdue' && (
                    <a href={`#${payoutAnchor(i.payout_day)}`} className="text-accent hover:underline" data-testid="issue-payout">
                      К выплате →
                    </a>
                  )}
                  {i.bank_day && (
                    <Link href={bankOpHref(i.bank_day, i.account_id)} className="text-accent hover:underline" data-testid="issue-bank">
                      Операция банка →
                    </Link>
                  )}
                  {i.kind === 'bank_missing' && (
                    <Link href="/dashboard/operations/accounts" className="text-accent hover:underline">
                      Выписки →
                    </Link>
                  )}
                  {i.week_from && (
                    <Link href={salesHref(i.week_from, addDaysIso(i.week_from, 6))} className="text-accent hover:underline" data-testid="issue-week">
                      Начисления недели продаж →
                    </Link>
                  )}
                  {['bank_only', 'ozon_report', 'overdue', 'balance_gap'].includes(i.kind) && (
                    <Link href="/dashboard?sync=1" className="text-accent hover:underline">
                      Обновить баланс →
                    </Link>
                  )}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
