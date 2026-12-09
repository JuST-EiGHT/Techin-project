'use client'

// Цена для покупателя и СПП (шаг 4.3b): одна ячейка во всех таблицах с ценой товара — «232,20 ₽», под ней серым
// «СПП 57 %» (DESIGN.md §7a: значение + вторая строка). Только для показа: прибыль и маржа считаются от вашей цены.
import { CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { TipBox } from '@/components/charts'
import { compact, useTokenColors } from '@/components/finance'
import { fmtDateTime, fmtDay } from '@/components/reports'
import { HelpTip, Sub } from '@/components/ui'
import type { CustomerPriceBlock, CustomerPriceDay } from '@/lib/products'

/** Поля строки из API: нет снимка — всё null (нет данных, не 0). */
export type CustomerPriceFields = {
  customer_price: string | null
  customer_price_at: string | null
  spp_pct: number | null
  spp_higher: boolean
}

export const CUSTOMER_PRICE_LABEL = 'Для покупателя'

export const CUSTOMER_PRICE_WHY =
  'Цена, которую покупатель видит на сайте Ozon сейчас: со скидкой за счёт Ozon и с акциями — как «Цена на сайте» в ' +
  'кабинете Ozon. Загружается вместе с ценами товаров; Ozon отдаёт её только магазинам с подпиской Premium Pro. ' +
  'На прибыль и маржу не влияет: скидку за свой счёт оплачивает Ozon, вы получаете деньги от вашей цены.'

export const SPP_WHY =
  'СПП — скидка Ozon за свой счёт, в процентах от вашей цены: (ваша цена − цена для покупателя) / ваша цена × 100, ' +
  'до целого процента. Нет одной из цен — «—».'

export const HIGHER_WHY =
  'Цена для покупателя выше вашей — скидки Ozon сейчас нет. Так бывает, если Ozon ещё не обновил цену на сайте ' +
  'после её изменения или добавил к цене свою наценку. Отрицательную скидку не показываем.'

const money = (v: string) => `${Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 2 })} ₽`

/** Подпись под ценой: «СПП 57 %», «СПП —» с пояснением, ничего — если цены нет. */
export function SppText({ r, testid = 'spp' }: { r: CustomerPriceFields; testid?: string }) {
  if (r.customer_price === null) return null
  if (r.spp_higher)
    return (
      <span className="inline-flex items-center gap-1" data-testid={testid}>
        СПП — <HelpTip label="Почему нет СПП">{HIGHER_WHY}</HelpTip>
      </span>
    )
  return <span data-testid={testid}>СПП {r.spp_pct === null ? '—' : `${r.spp_pct} %`}</span>
}

/** Содержимое ячейки: цена для покупателя и СПП под ней. Нет данных — «—». */
export function CustomerPrice({ r, testid = 'customer-price' }: { r: CustomerPriceFields; testid?: string }) {
  if (r.customer_price === null)
    return (
      <span className="text-faint" title="Ozon не прислал цену для покупателя" data-testid={testid}>
        —
      </span>
    )
  return (
    <div data-testid={testid}>
      {money(r.customer_price)}
      <Sub>
        <SppText r={r} />
      </Sub>
    </div>
  )
}

export const HELP_LABEL = 'Что такое цена для покупателя и СПП'

/** Текст «?» у колонки: что за цена и как считается СПП (правило 15). В `SortTh` — через `help`. */
export function CustomerPriceHelp() {
  return (
    <>
      <span className="block">{CUSTOMER_PRICE_WHY}</span>
      <span className="mt-2 block">{SPP_WHY}</span>
    </>
  )
}

/** Заголовок колонки без сортировки — подпись и «?». */
export function CustomerPriceHead({ label = CUSTOMER_PRICE_LABEL }: { label?: string }) {
  return (
    <span className="inline-flex items-center gap-1">
      {label}
      <HelpTip label={HELP_LABEL}>
        <CustomerPriceHelp />
      </HelpTip>
    </span>
  )
}

/** В одну строку для списков без колонок («Цены списком»): «для покупателя: 232,2 ₽ · СПП 57 %». Нет данных — ничего. */
export function CustomerPriceInline({ r, testid = 'customer-price-inline' }: { r: CustomerPriceFields; testid?: string }) {
  if (r.customer_price === null) return null
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1 text-xs text-faint" data-testid={testid}>
      для покупателя: {money(r.customer_price)} · <SppText r={r} />
    </span>
  )
}

// ── страница товара: «Цена для покупателя» в «Юнит-экономике» ──
type ChartRow = { label: string; day: CustomerPriceDay; price: number | null; customer: number | null; bridge: Record<number, number> }

function DayTip({ active, payload }: { active?: boolean; payload?: { payload: ChartRow }[] }) {
  if (!active || !payload?.length) return null
  const { day } = payload[0].payload
  return (
    <TipBox href={null} touch={false}>
      <div className="mb-1 font-semibold">{fmtDay(day.date)}</div>
      <div>
        Для покупателя: <b>{day.customer_price === null ? 'нет данных' : money(day.customer_price)}</b>
      </div>
      <div className="text-muted">Ваша цена: {day.price === null ? 'нет данных' : money(day.price)}</div>
      <div className="text-muted">
        СПП: {day.spp_higher ? '— (цена для покупателя выше вашей)' : day.spp_pct === null ? '—' : `${day.spp_pct} %`}
      </div>
    </TipBox>
  )
}

/** Сейчас (цена, СПП, когда обновлено) и график за период рядом с вашей ценой. Пропуски — пунктиром, не ноль. */
export function CustomerPriceBlockView({ block }: { block: CustomerPriceBlock }) {
  const colors = useTokenColors()
  const now = block.now
  const rows: ChartRow[] = block.days.map((d) => ({
    label: fmtDay(d.date).slice(0, 5),
    day: d,
    price: d.price === null ? null : Number(d.price),
    customer: d.customer_price === null ? null : Number(d.customer_price),
    bridge: {},
  }))
  // пропуски цены для покупателя: линия не рвётся — точечный пунктир от последней точки до следующей (как MetricChart)
  const gaps: number[] = []
  let last = -1
  rows.forEach((r, i) => {
    if (r.customer === null) return
    if (last >= 0 && i - last > 1) {
      const k = gaps.length
      gaps.push(k)
      rows[last].bridge[k] = rows[last].customer as number
      r.bridge[k] = r.customer
    }
    last = i
  })
  const hasPoints = rows.some((r) => r.customer !== null)
  const single = (i: number) => rows[i].customer !== null && rows[i - 1]?.customer == null && rows[i + 1]?.customer == null
  return (
    <div className="mt-5 border-t border-line pt-4" data-testid="customer-price-block">
      <h3 className="flex items-center gap-1.5 text-sm font-semibold">
        Цена для покупателя
        <HelpTip label={HELP_LABEL}>
          <CustomerPriceHelp />
        </HelpTip>
      </h3>
      {!block.known ? (
        <p className="mt-2 text-sm text-muted" data-testid="customer-price-empty">
          Ozon пока не присылал цену для покупателя — нет данных. Она загружается вместе с ценами товаров и доступна магазинам с
          подпиской Premium Pro. На прибыль и маржу не влияет.
        </p>
      ) : (
        <>
          <div className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm" data-testid="customer-price-now">
            <span className="text-lg font-semibold tabular-nums">{now.customer_price === null ? 'нет данных' : money(now.customer_price)}</span>
            {now.customer_price !== null && (
              <span className="text-muted">
                <SppText r={now} testid="customer-price-now-spp" />
              </span>
            )}
            {now.customer_price_at && <span className="text-xs text-faint">обновлено {fmtDateTime(now.customer_price_at)}</span>}
          </div>
          {colors && hasPoints && (
            <>
              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
                <span className="flex items-center gap-1.5">
                  <span className="inline-block h-0 w-5 border-t-2 border-accent" /> для покупателя
                </span>
                <span className="flex items-center gap-1.5">
                  <span className="inline-block h-0 w-5 border-t-2 border-dashed border-muted" /> ваша цена
                </span>
                {(gaps.length > 0 || rows.some((r) => r.customer === null)) && (
                  <span className="flex items-center gap-1.5" data-testid="customer-gap-legend">
                    <span className="inline-block h-0 w-5 border-t-2 border-dotted border-accent/60" /> нет данных
                  </span>
                )}
              </div>
              <div className="mt-2 h-44" data-testid="customer-price-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
                    <CartesianGrid vertical={false} stroke={colors.line} />
                    <XAxis dataKey="label" tick={{ fill: colors.faint, fontSize: 11 }} tickLine={false} axisLine={false} minTickGap={12} />
                    <YAxis tick={{ fill: colors.faint, fontSize: 11 }} tickFormatter={compact} tickLine={false} axisLine={false} width={64} domain={['auto', 'auto']} />
                    <Tooltip content={<DayTip />} cursor={{ stroke: colors.faint, strokeDasharray: '3 3' }} isAnimationActive={false} wrapperStyle={{ pointerEvents: 'none', zIndex: 10 }} />
                    <Line type="monotone" dataKey="price" stroke={colors.muted} strokeDasharray="4 3" strokeWidth={2} dot={false} activeDot={false} connectNulls={false} isAnimationActive={false} />
                    {gaps.map((k) => (
                      <Line
                        key={`gap-${k}`}
                        type="linear"
                        dataKey={(r: ChartRow) => r.bridge[k] ?? null}
                        stroke={colors.accent}
                        strokeOpacity={0.55}
                        strokeWidth={2}
                        strokeDasharray="2 4"
                        dot={false}
                        activeDot={false}
                        connectNulls
                        isAnimationActive={false}
                        legendType="none"
                      />
                    ))}
                    <Line
                      type="monotone"
                      dataKey="customer"
                      stroke={colors.accent}
                      strokeWidth={2.5}
                      dot={(props: { cx?: number; cy?: number; index?: number }) => (
                        <circle
                          key={props.index}
                          cx={props.cx}
                          cy={props.cy}
                          r={2.5}
                          fill={colors.accent}
                          display={props.cx == null || !(rows.length <= 16 || single(props.index ?? 0)) || rows[props.index ?? 0]?.customer == null ? 'none' : undefined}
                        />
                      )}
                      activeDot={{ r: 5, strokeWidth: 2, stroke: colors.card }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </>
          )}
          {!hasPoints && <p className="mt-2 text-xs text-faint">За выбранный период цены для покупателя нет — нет данных.</p>}
        </>
      )}
    </div>
  )
}
