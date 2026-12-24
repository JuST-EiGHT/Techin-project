'use client'
// «Аналитика продаж» (шаг 10.8; с 10.8a — по заказам, как в кабинете Ozon, решение владельца 18.12.2026): заказано,
// отменено, возвращено, выкуплено — по дню заказа, к прошлому периоду; график с событиями (цена, акция, нет остатка,
// снова в наличии), список событий периода, таблица заказов по товарам с поиском, фильтрами, сортировкой и Excel.
// Показатели и фильтры — общие (components/analytics.tsx, outcomes=1); таблица и события — GET /analytics/sales, /sales/events.
import Link from 'next/link'
import { useEffect, useMemo, useState } from 'react'

import { CopyText } from '@/components/copy'
import { FormError } from '@/components/AuthForm'
import { FilterBar, SearchBox } from '@/components/filters'
import { SearchMiss } from '@/components/search-miss'
import { type ChartEvent, EVENT_MARK, MetricChart } from '@/components/analytics'
import { Change, Hint } from '@/components/dashboard'
import { Card } from '@/components/home'
import { SortTh, sortRows } from '@/components/table'
import { QuickTabs } from '@/components/ui'
import { type AnalyticsFilter, METRICS, type MetricKey, type Metrics, formatMetric } from '@/lib/analytics'
import { api, errorMessage } from '@/lib/api'
import { saveFile } from '@/lib/download'
import { daysWord } from '@/lib/period'
import { useReturnState } from '@/lib/return-to'

type Ref = { id: string | null; offer_id: string; name: string | null; sku?: string | null; barcode?: string | null }
/** Чем закончились заказы — по дню заказа; отправления за период не загружены — null. */
type Outcome = {
  ordered: number | null
  ordered_sum: string | null
  cancelled: number | null
  cancelled_after_ship: number | null
  cancel_share: string | null
  returned: number | null
  return_share: string | null
  bought: number | null
  bought_share: string | null
  in_transit: number | null
  avg_price: string | null
}
export type SalesRow = Outcome & {
  product: Ref
  prev_ordered: number | null
  expected: string | null
  change_pct: string | null
  direction: 'up' | 'down' | null
}
export type SalesTableData = {
  date_from: string
  date_to: string
  previous: { date_from: string; date_to: string }
  days: number
  prev_days: number
  compared: boolean
  items: SalesRow[]
  totals: Outcome & { lost_sum: string; postings: number }
}
export type SalesEvent = ChartEvent & { count: number; link: string; items: { product: Ref; text: string; link: string }[] }

const short = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`
const num = (v: string | number) => Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 1 }).replace('-', '−')

function params(f: AnalyticsFilter) {
  return {
    date_from: f.range.from,
    date_to: f.range.to,
    ...(f.product ? { product_id: f.product } : {}),
    ...(f.category !== null ? { category_id: f.category } : {}),
  }
}

/** Таблица по товарам и события периода — по тем же фильтрам, что показатели. */
export function useSalesData(filter: AnalyticsFilter) {
  const [table, setTable] = useState<SalesTableData | null>(null)
  const [events, setEvents] = useState<SalesEvent[]>([])
  const [error, setError] = useState<string | null>(null)
  const { from, to } = filter.range
  useEffect(() => {
    let alive = true
    setError(null)
    const p = params(filter)
    Promise.all([api.get<SalesTableData>('/analytics/sales', { params: p }), api.get<SalesEvent[]>('/analytics/sales/events', { params: p })])
      .then(([t, e]) => {
        if (!alive) return
        setTable(t.data)
        setEvents(e.data)
      })
      .catch((err) => alive && setError(errorMessage(err)))
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, to, filter.product, filter.category])
  return { table, events, error }
}

const pct = (part: number | null, whole: number | null) =>
  part === null || !whole ? null : `${((part / whole) * 100).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} %`
const rub = (v: string | number | null) => formatMetric(v, 'rub')

/** Заказано, отменено, возвращено, выкуплено — как в кабинете Ozon, по дню заказа, с изменением к прошлому периоду. */
export function SalesFigures({ data }: { data: Metrics }) {
  const t = data.totals
  const prev = data.previous?.totals ?? null
  const ch = data.changes
  const against = data.previous ? `к ${short(data.previous.date_from)}–${short(data.previous.date_to)}` : ''
  const was = (k: MetricKey) => (prev === null || prev[k] === null ? null : `было ${formatMetric(prev[k], METRICS[k].format)}`)
  const ordered = t.ordered_units
  if (ordered === null) {
    return (
      <p className="rounded-xl border border-line bg-card p-4 text-sm text-muted" data-testid="sales-figures-empty">
        Заказов за период не видно: отправления Ozon не загружены. Они загружаются по ключу Ozon («Аккаунт → Интеграции») —
        после загрузки здесь будут заказано, отменено, возвращено и выкуплено, как в кабинете Ozon.
      </p>
    )
  }
  const share = (n: number | null) => pct(n, ordered)
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="sales-figures">
      <Card href={null} label="Заказано" value={formatMetric(ordered, 'qty')} testid="figure-ordered_units"
        help="Все штуки, которые заказали за период, вместе с отменёнными — как «Заказано» в кабинете Ozon. День — день заказа.">
        {ch && <Change pct={ch.ordered_units} against={against} />}
        <Hint>на сумму: {rub(t.ordered_sum)}</Hint>
        {was('ordered_units') && <Hint>{was('ordered_units')}</Hint>}
      </Card>
      <Card href={null} label="Отменено" value={formatMetric(t.cancelled_units, 'qty')} testid="figure-cancelled_units"
        help="Отменённые отправления: отменили до отправки, в пути или не забрали в пункте выдачи (это — «после отправки»).">
        {ch && <Change pct={ch.cancelled_units} against={against} upIsBad />}
        <Hint>
          {share(t.cancelled_units) ?? '—'} от заказанного
          {t.cancelled_after_ship ? ` · после отправки: ${t.cancelled_after_ship} шт.` : ''}
        </Hint>
        {was('cancelled_units') && <Hint>{was('cancelled_units')}</Hint>}
      </Card>
      <Card href={null} label="Возвращено" value={formatMetric(t.order_returns, 'qty')} testid="figure-order_returns"
        help="Покупку из заказов этого периода вернули — по начислению Ozon «Возврат выручки» на это отправление, в любой день после заказа.">
        {ch && <Change pct={ch.order_returns} against={against} upIsBad />}
        <Hint>{share(t.order_returns) ?? '—'} от заказанного</Hint>
        {was('order_returns') && <Hint>{was('order_returns')}</Hint>}
      </Card>
      <Card href={null} label="Выкуплено" value={formatMetric(t.bought_units, 'qty')} testid="figure-bought_units"
        help="Как у Ozon: заказано − отменено − возвращено. Сюда входят и заказы, которые ещё едут: их пока не отменили — число «в пути».">
        {ch && <Change pct={ch.bought_units} against={against} />}
        <Hint>
          {share(t.bought_units) ?? '—'} от заказанного{t.in_transit ? ` · в пути: ${t.in_transit} шт.` : ''}
        </Hint>
        {was('bought_units') && <Hint>{was('bought_units')}</Hint>}
      </Card>
    </div>
  )
}

/** Под цифрами: потеря оборота и пропуски — дни без загруженных отправлений (это не ноль). */
export function OrdersNote({ data }: { data: Metrics }) {
  const t = data.totals
  if (t.ordered_units === null) return null
  const lost = Number(t.cancelled_sum ?? 0) + Number(t.order_returns_sum ?? 0)
  const missing = data.coverage.orders_missing_days
  return (
    <p className="text-xs text-faint" data-testid="orders-note">
      {lost > 0 && <span data-testid="lost-sum">Потеря оборота: {rub(lost)} — отменено и возвращено по цене заказа. </span>}
      {missing > 0 && <>Отправления не загружены за {daysWord(missing)} — на графике там пунктир, это не ноль. </>}
      Считаем по дню заказа, как в кабинете Ozon; выручка по начислениям — в «Аналитике прибыльности».
    </p>
  )
}

const CHART: { key: MetricKey; label: string; title: string }[] = [
  { key: 'ordered_units', label: 'Заказано', title: 'Заказано, шт. — по дню заказа' },
  { key: 'bought_units', label: 'Выкуплено', title: 'Выкуплено, шт. — из заказов дня' },
  { key: 'cancelled_units', label: 'Отменено', title: 'Отменено, шт. — из заказов дня' },
  { key: 'order_returns', label: 'Возвращено', title: 'Возвращено, шт. — из заказов дня' },
  { key: 'ordered_sum', label: 'На сумму', title: 'Заказано на сумму — по дню заказа' },
  { key: 'order_avg_price', label: 'Средняя цена', title: 'Средняя цена заказа' },
]

/** Один график с переключателем показателя и метками событий; точка — заказы за этот день, неделю или месяц. */
export function SalesChart({ data, events }: { data: Metrics; events: SalesEvent[] }) {
  const [metric, setMetric] = useState<MetricKey>('ordered_units')
  const current = CHART.find((c) => c.key === metric) ?? CHART[0]
  return (
    <div className="space-y-2">
      {/* переносится на телефоне, а не прокручивается вбок (правка 21.11) */}
      <div className="flex flex-wrap gap-2" role="group" aria-label="Показатель на графике" data-testid="sales-metric">
        {CHART.map((c) => (
          <button
            key={c.key}
            type="button"
            onClick={() => setMetric(c.key)}
            aria-pressed={metric === c.key}
            className={`rounded-lg border px-3 py-1 text-sm ${metric === c.key ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:text-fg'}`}
            data-testid={`sales-metric-${c.key}`}
          >
            {c.label}
          </button>
        ))}
      </div>
      <MetricChart
        data={data}
        metric={metric}
        title={current.title}
        events={events}
        pointHref={(p) => `/dashboard/analytics/sales?period=custom&from=${p.date_from}&to=${p.date_to}`}
      />
    </div>
  )
}

const KIND_LABEL: Record<string, string> = { price: 'Цена', promo_in: 'Акция', promo_out: 'Акция', stockout: 'Нет остатка', restock: 'Поставка' }
const SHOWN = 8

/** События периода — то, что могло повлиять на продажи; каждое ведёт к товару, истории цен или акции. */
export function EventsList({ events }: { events: SalesEvent[] }) {
  const [all, setAll] = useState(false)
  const shown = all ? events : events.slice(0, SHOWN)
  return (
    <section className="rounded-xl border border-line bg-card" data-testid="sales-events">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line px-4 py-3">
        <h2 className="font-semibold">События периода</h2>
        <span className="text-xs text-muted">на графике: ₽ — цена, % — акция, 0 — нет остатка, ↑ — снова в наличии</span>
      </div>
      {events.length === 0 ? (
        <p className="px-4 py-3 text-sm text-muted" data-testid="sales-events-empty">
          Событий нет: цены не менялись, в акции не входили и не выходили, остатки не заканчивались.
        </p>
      ) : (
        <ul className="divide-y divide-line">
          {shown.map((e, i) => (
            <li key={`${e.day}-${e.kind}-${i}`} className="px-4 py-2.5 text-sm sm:flex sm:items-start sm:gap-3" data-testid="sales-event" data-kind={e.kind}>
              {/* на телефоне дата и вид — строкой над событием, шире — колонками слева */}
              <div className="flex shrink-0 items-baseline gap-3 sm:w-36">
                <span className="w-11 tabular-nums text-muted">{short(e.day)}</span>
                <span className="text-xs text-warn">
                  {EVENT_MARK[e.kind]} {KIND_LABEL[e.kind]}
                </span>
              </div>
              <div className="mt-0.5 min-w-0 flex-1 sm:mt-0">
                <Link href={e.link} className="hover:text-accent">
                  {e.title}
                </Link>
                {e.count > 1 && (
                  <p className="mt-0.5 text-xs text-faint">
                    {e.items.map((it, j) => (
                      <span key={j}>
                        {j > 0 && ', '}
                        <Link href={it.link} className="inline-flex max-w-full min-w-0 align-bottom hover:text-accent">
                          <CopyText value={it.product.offer_id} label="артикул" />
                        </Link>{' '}
                        {it.text}
                      </span>
                    ))}
                    {e.count > e.items.length && ` и ещё ${e.count - e.items.length}`}
                  </p>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {!all && events.length > SHOWN && (
        <button type="button" onClick={() => setAll(true)} className="block w-full border-t border-line px-4 py-2.5 text-left text-sm text-accent hover:underline" data-testid="sales-events-more">
          Показать все ({events.length})
        </button>
      )}
    </section>
  )
}

type SortKey = 'offer_id' | 'ordered' | 'cancelled' | 'returned' | 'bought' | 'ordered_sum' | 'avg_price' | 'change_pct'
type Quick = 'all' | 'cancelled' | 'returned' | 'up' | 'down'
const QUICK: { value: Quick; label: string }[] = [
  { value: 'all', label: 'Все' },
  { value: 'cancelled', label: 'С отменами' },
  { value: 'returned', label: 'С возвратами' },
  { value: 'up', label: 'Растут' },
  { value: 'down', label: 'Падают' },
]
const COLUMNS: { key: SortKey; label: string; right?: boolean }[] = [
  { key: 'offer_id', label: 'Товар' },
  { key: 'ordered', label: 'Заказано', right: true },
  { key: 'cancelled', label: 'Отменено', right: true },
  { key: 'returned', label: 'Возвращено', right: true },
  { key: 'bought', label: 'Выкуплено', right: true },
  { key: 'ordered_sum', label: 'На сумму', right: true },
  { key: 'avg_price', label: 'Ср. цена', right: true },
  { key: 'change_pct', label: 'К прошлому', right: true },
]

function value(r: SalesRow, key: SortKey): number | string | null {
  if (key === 'offer_id') return r.product.offer_id.toLowerCase()
  const v = r[key]
  return v === null ? null : Number(v)
}

/** Итог по строкам — как на сервере (`sales_analytics.table`): нет данных у строки — не прибавляем. */
function totalsOf(rows: SalesRow[]): Outcome {
  const sum = (k: 'ordered' | 'cancelled' | 'cancelled_after_ship' | 'returned' | 'bought' | 'in_transit') =>
    rows.reduce((a, r) => a + (r[k] ?? 0), 0)
  const ordered = sum('ordered')
  const total = rows.reduce((a, r) => a + Number(r.ordered_sum ?? 0), 0)
  const share = (n: number) => (ordered ? ((n / ordered) * 100).toFixed(1) : null)
  return {
    ordered,
    ordered_sum: total.toFixed(2),
    cancelled: sum('cancelled'),
    cancelled_after_ship: sum('cancelled_after_ship'),
    cancel_share: share(sum('cancelled')),
    returned: sum('returned'),
    return_share: share(sum('returned')),
    bought: sum('bought'),
    bought_share: share(sum('bought')),
    in_transit: sum('in_transit'),
    avg_price: ordered ? (total / ordered).toFixed(2) : null,
  }
}

function ChangeCell({ r }: { r: SalesRow }) {
  if (r.prev_ordered === null || r.expected === null) return <span className="text-faint">—</span>
  const tone = r.direction === 'up' ? 'text-ok' : r.direction === 'down' ? 'text-bad' : 'text-muted'
  const text =
    r.change_pct === null
      ? r.direction === 'up' ? 'с нуля' : '—'
      : Number(r.change_pct) === 0 ? '0 %' : `${Number(r.change_pct) > 0 ? '+' : ''}${num(r.change_pct)} %`.replace('-', '−') // без «−0 %»
  return (
    <span className={tone} title={`было заказано: ${r.prev_ordered} шт., ожидали: ${num(r.expected)} шт.${r.direction ? '' : ' — в пределах обычных колебаний'}`}>
      {r.direction === 'up' ? '▲ ' : r.direction === 'down' ? '▼ ' : ''}
      {text}
    </span>
  )
}

/** Число и под ним — доля от заказанного (§7a: значение + серая строка). */
function QtyShare({ n, share, tone }: { n: number | null; share: string | null; tone?: 'warn' }) {
  if (n === null) return <span className="text-faint">—</span>
  return (
    <>
      {n}
      {share !== null && n > 0 && <span className={`block text-xs ${tone === 'warn' ? 'text-warn' : 'text-faint'}`}>{num(share)} %</span>}
    </>
  )
}

/** Заказы по товарам: поиск, быстрые фильтры, сортировка по колонкам, итог и Excel. */
export function SalesTable({ table, filter, onPick }: {
  table: SalesTableData
  filter: AnalyticsFilter
  /** Найден один товар — показать его на карточках и графике страницы (общий фильтр товара). */
  onPick?: (id: string) => void
}) {
  const [search, setSearch] = useReturnState('salesOrders.search', '')
  const [quick, setQuick] = useReturnState<Quick>('salesOrders.quick', 'all')
  const [sort, setSort] = useReturnState<{ key: SortKey; desc: boolean }>('salesOrders.sort', { key: 'ordered', desc: true })
  const [error, setError] = useState<string | null>(null)
  const counts: Record<Quick, number> = {
    all: table.items.length,
    cancelled: table.items.filter((r) => (r.cancelled ?? 0) > 0).length,
    returned: table.items.filter((r) => (r.returned ?? 0) > 0).length,
    up: table.items.filter((r) => r.direction === 'up').length,
    down: table.items.filter((r) => r.direction === 'down').length,
  }
  const rows = useMemo(() => {
    const q = search.trim().toLowerCase()
    const picked = table.items.filter((r) => {
      // правка 16.11: как общий фильтр товара — артикул, название, SKU, штрихкод
      if (q && ![r.product.offer_id, r.product.name, r.product.sku, r.product.barcode].some((v) => (v ?? '').toLowerCase().includes(q))) return false
      if (quick === 'cancelled') return (r.cancelled ?? 0) > 0
      if (quick === 'returned') return (r.returned ?? 0) > 0
      if (quick === 'up' || quick === 'down') return r.direction === quick
      return true
    })
    // пустые значения — в конце в обе стороны (components/table.tsx)
    return sortRows(picked, sort.desc ? 'desc' : 'asc', (r) => value(r, sort.key))
  }, [table.items, search, quick, sort])

  async function exportXlsx() {
    setError(null)
    try {
      await saveFile(api.get('/analytics/sales/export', { params: params(filter), responseType: 'blob' }), 'sales.xlsx')
    } catch (err) {
      setError(errorMessage(err, 'Не получилось выгрузить — попробуйте ещё раз'))
    }
  }

  // правка 16.11: поиск или быстрый фильтр — «Итого» по найденным строкам, итог периода — подписью
  const narrowed = search.trim() !== '' || quick !== 'all'
  const t = narrowed ? totalsOf(rows) : table.totals
  const single = narrowed && rows.length === 1 && rows[0].product.id && !filter.product ? rows[0].product : null
  return (
    <section className="rounded-xl border border-line bg-card" data-testid="sales-table">
      <div className="space-y-2 border-b border-line px-4 py-3">
        <h2 className="font-semibold">Заказы по товарам</h2>
        <QuickTabs
          items={QUICK.map((f) => ({ value: f.value, label: f.label, count: counts[f.value] }))}
          value={quick}
          onChange={setQuick}
          testid="sales-quick"
        />
        <FilterBar
          end={
            <button type="button" onClick={exportXlsx} className="h-9 rounded-lg border border-line px-3 text-sm hover:border-accent hover:text-accent" data-testid="sales-export">
              Excel
            </button>
          }
        >
          <SearchBox value={search} onChange={setSearch} testid="sales-search" className="w-full sm:w-72" />
          {narrowed && (
            <span className="text-xs text-muted" data-testid="sales-found">
              найдено {rows.length} из {table.items.length}
              {single && onPick && (
                <>
                  {' · '}
                  <button type="button" onClick={() => onPick(single.id as string)} className="text-accent hover:underline" data-testid="sales-pick">
                    показать {single.offer_id} на графике и в цифрах →
                  </button>
                </>
              )}
            </span>
          )}
        </FilterBar>
      </div>
      <FormError message={error} />
      {!table.compared && table.days > 0 && (
        <p className="border-b border-line px-4 py-2 text-xs text-faint">
          «К прошлому» — когда в обоих периодах не меньше 7 дней с загруженными отправлениями (сейчас: {table.days}, тогда: {table.prev_days}).
        </p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[820px] text-sm">
          <thead>
            <tr className="border-b border-line text-xs text-muted">
              {COLUMNS.map((c) => (
                <SortTh
                  key={c.key}
                  active={sort.key === c.key ? (sort.desc ? 'desc' : 'asc') : null}
                  onSort={(dir) => setSort(dir ? { key: c.key, desc: dir === 'desc' } : { key: 'ordered', desc: true })}
                  resettable={c.key !== 'ordered'}
                  kind={c.key === 'offer_id' ? 'text' : 'number'}
                  align={c.right ? 'right' : 'left'}
                  className="px-3 py-2 font-medium"
                  testid={`sales-sort-${c.key}`}
                >
                  {c.label}
                </SortTh>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((r) => (
              <tr key={r.product.offer_id} data-testid="sales-row">
                <td className="max-w-[16rem] px-3 py-2">
                  {r.product.id ? (
                    <Link href={`/dashboard/products/${r.product.id}`} className="block min-w-0 font-medium hover:text-accent">
                      <CopyText value={r.product.offer_id} label="артикул" />
                    </Link>
                  ) : (
                    <CopyText value={r.product.offer_id} label="артикул" className="font-medium" />
                  )}
                  {r.product.name && <CopyText value={r.product.name} label="название" className="text-xs text-faint" />}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{r.ordered ?? <span className="text-faint">—</span>}</td>
                <td className="px-3 py-2 text-right tabular-nums">
                  <QtyShare n={r.cancelled} share={r.cancel_share} tone="warn" />
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  <QtyShare n={r.returned} share={r.return_share} tone="warn" />
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  <QtyShare n={r.bought} share={r.bought_share} />
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{rub(r.ordered_sum)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{rub(r.avg_price)}</td>
                <td className="px-3 py-2 text-right tabular-nums" data-testid="sales-change">
                  <ChangeCell r={r} />
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={COLUMNS.length} className="px-3 py-4 text-center text-sm text-muted" data-testid="sales-none">
                  {search.trim() && quick === 'all' ? <SearchMiss search={search.trim()} what="заказов" /> : table.days === 0 ? 'Отправления за период не загружены — заказов не видно.' : 'Нет товаров по этому фильтру'}
                </td>
              </tr>
            )}
          </tbody>
          <tfoot className={rows.length === 0 ? 'hidden' : ''}>
            <tr className="border-t border-line font-medium" data-testid="sales-total">
              <td className="px-3 py-2">
                {narrowed ? `Итого по найденным: ${rows.length} тов.` : 'Итого'}
                {narrowed && (
                  <span className="block whitespace-nowrap text-xs font-normal text-muted">
                    всего за период: {formatMetric(table.totals.ordered, 'qty')}, {rub(table.totals.ordered_sum)}
                  </span>
                )}
              </td>
              <td className="px-3 py-2 text-right tabular-nums">{t.ordered ?? '—'}</td>
              <td className="px-3 py-2 text-right tabular-nums"><QtyShare n={t.cancelled} share={t.cancel_share} tone="warn" /></td>
              <td className="px-3 py-2 text-right tabular-nums"><QtyShare n={t.returned} share={t.return_share} tone="warn" /></td>
              <td className="px-3 py-2 text-right tabular-nums"><QtyShare n={t.bought} share={t.bought_share} /></td>
              <td className="px-3 py-2 text-right tabular-nums">{rub(t.ordered_sum)}</td>
              <td className="px-3 py-2 text-right tabular-nums">{rub(t.avg_price)}</td>
              <td />
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  )
}
