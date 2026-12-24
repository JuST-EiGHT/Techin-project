// Общее для страниц отчётов: типы ответа API, форматирование, блоки итогов отчёта.
import Link from 'next/link'

import { CostTemplateButton } from '@/components/CostTemplateButton'
import { Badge, HelpTip, Panel, Stat, StatGrid, Sub } from '@/components/ui'
import { MARGIN, PROFIT } from '@/lib/profit-terms'
import { CopyText } from '@/components/copy'
import { useCostLabel } from '@/lib/settings'
import { SortTh, num, useSort } from '@/components/table'

export type ReportType = 'accrual' | 'realization'

export type ReportItem = {
  id: string
  filename: string
  report_type: ReportType
  period: string
  period_start: string | null
  period_end: string | null
  status: 'processing' | 'ready' | 'error'
  error_message: string | null
  uploaded_at: string
  parsed_at: string
  auto_total: string
  manual_total: string | null
  effective_total: string
  revenue_base: string
  cost_sales: string
  vat_multiplier: string | null // null — по налоговому профилю
  tax_base: 'profit' | 'revenue' | null
  tax_rate: string | null
  rows_count: number
  source: 'file' | 'api' // загружен файлом или получен через Ozon API (10.12)
  missing_cost_count: number
  warnings_count: number
  pnl: PnL
}

/** P&L отчёта (шаг 3.1). Налог не задан — tax, vat, net, margin = null, а не 0. */
export type PnL = {
  effective_total: string
  owed: string // себестоимость с НДС поставщика
  profit_before_tax: string
  tax: string | null
  vat: string | null
  net: string | null
  margin: string | null
  tax_title: string | null
  tax_lines: string[]
  supplier_vat: string
  pct_of_revenue: Record<'owed' | 'profit_before_tax' | 'tax' | 'vat' | 'net', string | null>
  by_type_pct: Record<string, string>
  warnings: string[]
  data_source: string
}

/** Полная цена продаж — база процентов трат, и реальная комиссия Ozon (backend engine/ozon_price). */
export type OzonPrice = { full: string; sales: number; missing: number; commission: string; returned: string }

export type ArticleSales = {
  name: string
  sku: string
  qty: number
  revenue: string
  cost: string | null
  total_cost: string | null
  has_cost: boolean
}

/** Товар отчёта на 1 проданную штуку (GET /reports/{id}/units): нет себестоимости — null. */
export type ReportUnits = {
  cost_basis: 'with_vat' | 'without_vat'
  items: Record<string, { profit: string | null; margin: string | null; roi: string | null }>
}

export type ReportSummary = {
  by_type: Record<string, string>
  ozon_price: OzonPrice | null
  by_article: Record<string, ArticleSales>
  missing_cost: { article: string; sku: string; name: string; qty: number }[]
  warnings: string[]
  sheet_name: string
  header_row: number
}

/** Подсказка по выписке банка (шаг 3.11): сколько пришло от Ozon за продажи периода — сохраняется только по кнопке. */
export type BankHint = { amount: string; count: number; date_from: string; date_to: string; lag_weeks: number; note: string }
export type ReportDetail = ReportItem & { file_size: number; summary: ReportSummary; bank_hint?: BankHint | null }

export type Conflict = {
  id: string
  filename: string
  period: string
  period_start: string | null
  period_end: string | null
  uploaded_at: string
  same_file: boolean
}

export const TYPE_LABEL: Record<ReportType, string> = {
  accrual: 'Отчёт по начислениям',
  realization: 'Отчёт о реализации',
}

/** Сумма с копейками: «1 234,50 ₽», минус — типографский «−» (DESIGN.md §8), нет данных — «—». */
export const rub = (v: string | null) =>
  v === null
    ? '—'
    : `${Number(v).toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace('-', '−')} ₽`

/** «2026-09-07» → «07.09.2026» без сдвига часового пояса. */
export const fmtDay = (iso: string | null) => (iso ? iso.split('-').reverse().join('.') : '—')

export const fmtDateTime = (iso: string) =>
  new Date(iso).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })

export function periodLabel(r: { period: string; period_start: string | null; period_end: string | null }) {
  if (r.period_start && r.period_end) {
    return r.period_start === r.period_end ? fmtDay(r.period_start) : `${fmtDay(r.period_start)} – ${fmtDay(r.period_end)}`
  }
  return r.period || 'Период не указан'
}

// плашка — общий элемент дизайн-системы (10.27a); здесь — для старых импортов
export { Badge } from '@/components/ui'

/** Процент: «12,5 %», минус — типографский «−» (DESIGN.md §8), нет данных — «—». */
/** Строка продажи в начислениях: «Сумма реализации» (с ноября 2026), в старых отчётах — «Выручка». */
export const isRevenueType = (name: string) => ['выручка', 'сумма реализации'].includes(name.trim().toLowerCase().replace(/\s+/g, ' '))

export const pctText = (v: string | null) =>
  v === null ? '—' : `${Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 2 }).replace('-', '−')} %`

/** Процент от выручки, со знаком суммы — одинаково в P&L отчёта и P&L за период; выручки нет — null («—»). */
const ofBase = (value: string | number, base: string | null) =>
  base === null || Number(base) <= 0 ? null : String((Number(value) / Number(base)) * 100)

/** Заголовок колонки процентов: полная цена (от неё комиссию считает Ozon) или, если её в данных нет, выручка. */
export function PctHead({ price }: { price: OzonPrice | null }) {
  if (!price) return <>% от выручки</>
  return (
    <>
      % от цены{' '}
      <span className="inline-block align-middle font-normal">
        <HelpTip label="От чего считаются проценты" testid="pct-help">
          Полная цена проданного: {rub(price.full)}. Это ваша цена до скидки Ozon покупателю, от неё Ozon считает комиссию. Прибыль и
          маржа: от выручки.
        </HelpTip>
      </span>
    </>
  )
}

/** Маленькая плашка у комиссии: сколько Ozon взял на деле — после баллов за скидки и «Пересчёта стоимости услуг». */
export function RealCommission({ price }: { price: OzonPrice | null }) {
  if (!price || Number(price.commission) === 0) return null
  const real = Number(price.commission) + Number(price.returned)
  return (
    <span className="inline-flex flex-wrap items-center gap-1 align-middle font-normal sm:ml-1.5" data-testid="real-commission">
      <Badge tone={real > 0 ? 'ok' : 'muted'}>
        реально: {real > 0 && '+'}
        {pctText(ofBase(real, price.full))}
      </Badge>
      <HelpTip label="Реальная комиссия Ozon">
        Комиссия за проданное {rubSigned(price.commission)}, Ozon вернул за свою скидку {rubSigned(price.returned)}. Итого{' '}
        {rubSigned(real)}{real > 0 ? ': вернул больше, чем взял' : ''}. Возвраты покупателей не входят.
      </HelpTip>
    </span>
  )
}

/** Часть продаж без полной цены (данные Ozon API): проценты трат по ним завышены — говорим об этом. */
export function PriceNote({ price }: { price: OzonPrice | null }) {
  if (!price || price.missing === 0) return null
  return (
    <p className="px-5 pt-3 text-xs text-warn" data-testid="price-note">
      Полной цены нет у продаж: {price.missing} из {price.sales}. По ним взята цена покупателя, поэтому проценты трат завышены.
    </p>
  )
}

/** «?» у статьи начислений: какую долю она занимает среди всех доходов или всех удержаний Ozon. */
function GroupShare({ name, value, pct }: { name: string; value: string; pct: Record<string, string> }) {
  if (Number(value) === 0 || pct[name] === undefined) return null
  return (
    <span className="ml-1.5 inline-block align-middle font-normal">
      <HelpTip label={`Доля статьи «${name}»`} testid="group-share">
        {pctText(pct[name])} всех {Number(value) > 0 ? 'доходов' : 'удержаний Ozon'}
      </HelpTip>
    </span>
  )
}

/** Пять главных цифр P&L: откуда они взяты — подсказки под суммами. */
export type FiguresData = {
  revenue: string | null // продано: выручка
  revenueHint: string
  received: string // пришло от Ozon: ручная сумма или по начислениям
  receivedHint: string
  /** Сумма от Ozon введена вручную (своя у периода или у отчёта) — плашка «вручную». */
  receivedManual?: boolean
  costSales: string | null // себестоимость без НДС
  missingCostCount: number
  pnl: PnL
  /** P&L периода с прочими расходами бизнеса (10.22): налог, прибыль, остаток и маржа в цифрах — с ними. */
  final?: Pick<PnL, 'tax' | 'vat' | 'net' | 'margin' | 'profit_before_tax'> & { business: string }
}

export const vatPctText = (multiplier: string) => {
  const pct = Math.round((Number(multiplier) - 1) * 1000) / 10
  return pct === 0 ? 'без НДС' : `${pct.toLocaleString('ru-RU')} %`
}

/** Фактический НДС поставщика: у артикулов со своей ставкой в справочнике она своя — берём себестоимость с НДС / без. */
const effectiveVat = (owed: string, costSales: string | null, fallback: string) =>
  costSales !== null && Number(costSales) > 0 ? String(Number(owed) / Number(costSales)) : fallback

const pctOf = (part: string | null, whole: string | null) =>
  part === null || whole === null || Number(whole) <= 0 ? null : String((Number(part) / Number(whole)) * 100)

/** Четыре главные цифры P&L (§7a: сводка — 3–4 цифры): выручка, пришло от Ozon, себестоимость с НДС, прибыль с маржой
 *  и налогом. compact — без карточек, строкой внутри другой панели (список отчётов). */
export function PnLFigures({ data, compact = false }: { data: FiguresData; compact?: boolean }) {
  const costLabel = useCostLabel()
  const pnl = data.final ? { ...data.pnl, ...data.final } : data.pnl
  const taxSet = pnl.tax !== null
  const term = data.final ? PROFIT[taxSet ? 'businessNet' : 'business'] : PROFIT[taxSet ? 'ozonNet' : 'ozon']
  const profit = taxSet ? pnl.net : pnl.profit_before_tax
  const profitN = profit === null ? null : Number(profit)
  const pbtPct = pctOf(pnl.profit_before_tax, data.revenue)
  const taxTotal = taxSet ? String(Number(pnl.tax) + Number(pnl.vat ?? 0)) : null
  const manualBadge = data.receivedManual ? (
    <Badge tone="warn" title="Сумма от Ozon введена вручную — все цифры посчитаны от неё">
      вручную
    </Badge>
  ) : null
  const costHint =
    data.missingCostCount > 0 ? (
      <Sub tone="warn">не найдена для {data.missingCostCount} арт. — занижена</Sub>
    ) : (
      <Sub>
        без НДС {rub(data.costSales)} · НДС {vatPctText(effectiveVat(pnl.owed, data.costSales, pnl.supplier_vat))}
      </Sub>
    )
  const profitSubs = (
    <>
      <Sub tone={profitN !== null && profitN < 0 ? 'bad' : undefined}>
        <span data-testid="figure-margin">
          {taxSet ? `${MARGIN.after.label.toLowerCase()} ${pctText(pnl.margin)} · до налога ${pctText(pbtPct)}` : `${MARGIN.before.label.toLowerCase()} ${pctText(pbtPct)}`}
        </span>
      </Sub>
      <Sub>
        <span data-testid="figure-tax">
          {taxSet ? (
            `${Number(pnl.vat) > 0 ? 'налог и НДС' : 'налог'} ${rub(taxTotal)}${pnl.tax_title ? ` · ${pnl.tax_title}` : ''}`
          ) : (
            <>
              налог не задан —{' '}
              <Link href="/dashboard/settings/taxes" className="text-accent hover:underline">
                указать →
              </Link>
            </>
          )}
        </span>
      </Sub>
      {data.final && (
        <Sub>
          <span data-testid="figure-net-business">расходы бизнеса {rub(data.final.business)}</span>
        </Sub>
      )}
    </>
  )
  if (compact) {
    const cell = (label: string, value: string, sub: React.ReactNode, testid: string, tone?: string, badge?: React.ReactNode) => (
      <div className="min-w-0" data-testid={testid}>
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
          {label}
          {badge}
        </div>
        <div className={`mt-0.5 text-base font-semibold tabular-nums ${tone ?? ''}`}>{value}</div>
        {sub}
      </div>
    )
    return (
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4" data-testid="report-figures">
        {cell('Выручка', rub(data.revenue), <Sub>{data.revenueHint}</Sub>, 'figure-revenue')}
        {cell('Пришло от Ozon', rub(data.received), <Sub>{data.receivedHint}</Sub>, 'figure-received', Number(data.received) < 0 ? 'text-bad' : '', manualBadge)}
        {cell(costLabel, rub(pnl.owed), costHint, 'figure-cost')}
        {cell(term.label, rub(profit), profitSubs, 'figure-net', profitN === null ? '' : profitN < 0 ? 'text-bad' : 'text-ok')}
      </div>
    )
  }
  return (
    <StatGrid testid="report-figures">
      <Stat label="Выручка" value={rub(data.revenue)} hint={data.revenueHint} testid="figure-revenue" />
      <Stat
        label="Пришло от Ozon"
        help="Все начисления Ozon за период: выручка минус комиссии, логистика, хранение, реклама и прочие удержания, плюс доплаты Ozon. От этой суммы считаются прибыль и налог."
        badge={manualBadge}
        value={rub(data.received)}
        hint={data.receivedHint}
        tone={Number(data.received) < 0 ? 'bad' : undefined}
        testid="figure-received"
      />
      <Stat label={costLabel} value={rub(pnl.owed)} testid="figure-cost">
        {costHint}
      </Stat>
      <Stat
        label={term.label}
        help={term.help}
        value={rub(profit)}
        tone={profitN === null ? undefined : profitN < 0 ? 'bad' : 'ok'}
        testid="figure-net"
      >
        <div className="mt-1.5">{profitSubs}</div>
      </Stat>
    </StatGrid>
  )
}

/** Цифры отчёта (шаг 3.1). */
export function ReportFigures({ report }: { report: ReportItem }) {
  return <PnLFigures data={reportFigures(report)} />
}

export function reportFigures(report: ReportItem): FiguresData {
  return {
    revenue: report.revenue_base,
    revenueHint: report.report_type === 'accrual' ? 'начисления «Сумма реализации»' : 'итого реализовано',
    received: report.effective_total,
    receivedHint: report.manual_total !== null ? `по отчёту ${rub(report.auto_total)}` : 'по отчёту',
    receivedManual: report.manual_total !== null,
    costSales: report.cost_sales,
    missingCostCount: report.missing_cost_count,
    pnl: report.pnl,
  }
}

const TONE = { ok: 'text-ok', bad: 'text-bad', accent: 'text-accent' } as const

/** Предупреждения P&L для списка на странице: «налог не задан» уже видно в цифрах — не повторяем. */
export const pnlWarnings = (report: ReportItem) => report.pnl.warnings.filter((w) => !w.startsWith('Налог не задан'))

/** Расчёт остатка по шагам: пришло от Ozon − себестоимость с НДС − налог − НДС; проценты трат — от полной цены, прибыль —
 *  от выручки (маржа). */
export function PnLBreakdown({ report }: { report: ReportDetail }) {
  const { pnl } = report
  const price = report.summary.ozon_price
  const base = price?.full ?? report.revenue_base
  const costLabel = useCostLabel()
  const rows: { label: string; value: string | null; pct: string | null; strong?: boolean; margin?: boolean; tone?: 'ok' | 'bad' | 'accent' }[] = [
    { label: 'Пришло от Ozon', value: pnl.effective_total, pct: null },
    { label: `− ${costLabel}`, value: pnl.owed, pct: ofBase(pnl.owed, base) },
    { label: `= ${PROFIT.ozon.label}`, value: pnl.profit_before_tax, pct: pnl.pct_of_revenue.profit_before_tax, strong: true, margin: true, tone: 'accent' },
    { label: '− Налог', value: pnl.tax, pct: pnl.tax === null ? null : ofBase(pnl.tax, base) },
    ...(Number(pnl.vat) > 0 ? [{ label: '− НДС к уплате', value: pnl.vat, pct: ofBase(pnl.vat ?? 0, base) }] : []),
    {
      label: `= ${PROFIT.ozonNet.label}`,
      value: pnl.net,
      pct: pnl.pct_of_revenue.net,
      strong: true,
      margin: true,
      tone: pnl.net === null ? undefined : Number(pnl.net) < 0 ? ('bad' as const) : ('ok' as const),
    },
  ]
  return (
    <Panel
      flush
      testid="pnl-breakdown"
      title="Прибыль и маржа"
      description={pnl.tax_title ? `налог: ${pnl.tax_title}` : 'налог не задан'}
      action={
        pnl.tax_title === null && (
          <Link href="/dashboard/settings/taxes" className="text-accent hover:underline">
            Указать систему налогообложения →
          </Link>
        )
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-soft/60 text-left text-xs font-medium text-muted">
            <tr>
              <th className="px-5 py-2 font-medium" />
              <th className="px-5 py-2 text-right font-medium">₽</th>
              <th className="px-5 py-2 text-right font-medium">
                <PctHead price={price} />
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label} className={`border-t border-line ${r.strong ? 'bg-soft/60 font-semibold' : ''}`}>
                <td className="px-5 py-2.5">{r.label}</td>
                <td className={`whitespace-nowrap px-5 py-2.5 text-right tabular-nums ${r.tone ? TONE[r.tone] : ''}`}>
                  {r.value === null ? 'не задан' : rub(r.value)}
                </td>
                <td className="whitespace-nowrap px-5 py-2.5 text-right tabular-nums text-muted">
                  {pctText(r.pct)}
                  {price && r.margin && r.pct !== null && <MarginNote />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pnl.tax_lines.length > 0 && (
        <details className="border-t border-line px-5 py-3 text-sm">
          <summary className="cursor-pointer text-muted hover:text-fg">Как посчитан налог</summary>
          <ul className="mt-2 space-y-1 text-muted" data-testid="tax-lines">
            {pnl.tax_lines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        </details>
      )}
    </Panel>
  )
}

export function MissingCostTable({ items }: { items: ReportSummary['missing_cost'] }) {
  const s = useSort(items, { article: (m) => m.article, name: (m) => m.name, qty: (m) => m.qty })
  if (items.length === 0) return null
  return (
    <Panel
      flush
      title={
        <span className="inline-flex flex-wrap items-center gap-2">
          Не найдена себестоимость <Badge tone="warn">{items.length} арт. — прибыль завышена</Badge>
        </span>
      }
      action={
        <span className="flex flex-wrap items-center gap-4">
          <CostTemplateButton rows="missing">Скачать шаблон с этими товарами</CostTemplateButton>
          <Link href="/dashboard/products/costs?missing=1" className="text-accent hover:underline">
            Указать себестоимость →
          </Link>
        </span>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-soft/60 text-left text-xs font-medium text-muted">
            <tr>
              <SortTh {...s.th('name')} kind="text" className="px-5 py-2 font-medium">
                Товар
              </SortTh>
              <SortTh {...s.th('qty')} align="right" className="px-5 py-2 font-medium">
                Продано
              </SortTh>
            </tr>
          </thead>
          <tbody>
            {s.rows.map((m) => (
              <tr key={m.article} className="border-t border-line" data-testid="missing-cost">
                <td className="px-5 py-2.5">
                  {m.name ? <CopyText value={m.name} label="название" className="max-w-md font-medium" /> : <div className="font-medium">{m.article}</div>}
                  <CopyText value={m.article} label="артикул" className="text-xs text-faint" />
                </td>
                <td className="whitespace-nowrap px-5 py-2.5 text-right tabular-nums">{m.qty} шт.</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

export function Warnings({ items }: { items: string[] }) {
  if (items.length === 0) return null
  return (
    <section className="rounded-xl border border-warn/30 bg-warn/10 px-5 py-3" data-testid="warnings">
      <ul className="space-y-1 text-sm text-fg">
        {items.map((w, i) => (
          <li key={i} className="flex gap-2">
            <span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-warn" aria-hidden />
            <span>{w}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Начисления по типам: процент — от полной цены (нет её — от выручки), доля среди доходов или удержаний (share) — в «?». */
export function ByTypeTable({ byType, revenue, price, share }: {
  byType: Record<string, string>
  revenue: string | null
  price: OzonPrice | null
  share: Record<string, string>
}) {
  const base = price?.full ?? revenue
  const commission = commissionType(byType)
  const rows = Object.entries(byType)
  const income = rows.filter(([, v]) => Number(v) >= 0).sort((a, b) => Number(b[1]) - Number(a[1]))
  const expense = rows.filter(([, v]) => Number(v) < 0).sort((a, b) => Number(a[1]) - Number(b[1]))
  // по умолчанию — доходы, потом расходы, крупные первыми; в заголовке — сортировка по любой колонке
  const s = useSort([...income, ...expense], { name: ([n]) => n, value: ([, v]) => num(v), pct: ([, v]) => num(ofBase(v, base)) })
  return (
    <Panel flush title="Начисления по типам" className="overflow-visible" testid="by-type">
      <table className="w-full text-sm">
        <thead className="bg-soft/60 text-left text-xs font-medium text-muted">
          <tr>
            <SortTh {...s.th('name')} kind="text" className="py-2 pl-5 pr-2 font-medium sm:pr-5">
              Начисление
            </SortTh>
            <SortTh {...s.th('value')} align="right" className="px-2 py-2 font-medium sm:px-5">
              ₽
            </SortTh>
            <SortTh {...s.th('pct')} align="right" sub={price ? 'от цены' : 'от выручки'} testid="sort-type-pct" className="py-2 pl-2 pr-5 font-medium sm:pl-5">
              %
            </SortTh>
          </tr>
        </thead>
        <tbody>
          {s.rows.map(([name, value]) => (
            <tr key={name} className="border-t border-line">
              <td className="py-2 pl-5 pr-2 sm:pr-5">
                {name}
                <GroupShare name={name} value={value} pct={share} />
                {name === commission && <RealCommission price={price} />}
              </td>
              <td className={`whitespace-nowrap px-2 py-2 text-right tabular-nums sm:px-5 ${Number(value) < 0 ? 'text-bad' : 'text-ok'}`}>{rubSigned(value)}</td>
              <td className="whitespace-nowrap py-2 pl-2 pr-5 text-right tabular-nums text-muted sm:pl-5">{pctText(ofBase(value, base))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  )
}

/** Шапка отчёта: тип, период, файл. */
export function ReportHeading({ report, link }: { report: ReportItem; link?: boolean }) {
  const title = `${TYPE_LABEL[report.report_type]} · ${periodLabel(report)}`
  return (
    <div>
      <h2 className="text-lg font-semibold">{link ? <Link href={`/dashboard/analytics/reports/${report.id}`} className="hover:text-accent">{title}</Link> : title}</h2>
      <p className="text-xs text-muted">
        {report.source === 'api' ? `получен через API Ozon ${fmtDateTime(report.uploaded_at)}` : `${report.filename} · загружен ${fmtDateTime(report.uploaded_at)}`}
      </p>
    </div>
  )
}

export const rubSigned = (v: string | number | null) => {
  if (v === null) return '—'
  const n = Number(v)
  return `${n < 0 ? '−' : n > 0 ? '+' : ''}${rub(String(Math.abs(n)))}`
}

const ROW = 'grid grid-cols-[1fr_3.75rem_7rem] items-center gap-2 px-3 py-1.5 text-[13px] sm:grid-cols-[1fr_6rem_9.5rem] sm:text-sm'

function Row({ label, pct, margin, value, className = '', valueClass = '', testid }: {
  label: React.ReactNode
  pct: string
  margin?: boolean // процент — от выручки, а не от полной цены
  value: string
  className?: string
  valueClass?: string
  testid?: string
}) {
  return (
    <div className={`${ROW} rounded-md ${className}`} data-testid={testid}>
      <span className="min-w-0 hyphens-auto break-words">{label}</span>
      <span className="whitespace-nowrap text-right text-xs tabular-nums text-muted sm:text-sm">
        {pct}
        {margin && <MarginNote />}
      </span>
      <span className={`whitespace-nowrap text-right tabular-nums ${valueClass}`}>{value}</span>
    </div>
  )
}

/** Подпись под процентом прибыли: он от выручки, в отличие от процентов трат рядом. */
export const MarginNote = () => <span className="block text-[11px] font-normal text-faint">от выручки</span>

/** Статья комиссии, у которой стоит плашка реальной комиссии: «Вознаграждение за продажу». */
const commissionType = (byType: Record<string, string>) =>
  Object.keys(byType).find((n) => n.toLowerCase().startsWith('вознаграждение') && Number(byType[n]) < 0)

const SectionLabel = ({ children }: { children: React.ReactNode }) => (
  <div className="px-3 pb-0.5 pt-3 text-xs font-medium text-muted">{children}</div>
)

/** Начисления по типам и P&L (как в калькуляторе): доходы и расходы Ozon, сколько пришло, ниже — P&L. Проценты — от полной
 *  цены, от которой комиссию считает Ozon (нет её — от выручки), со знаком суммы; прибыль — от выручки (маржа). */
export function PnLTable({ byType, pnl, revenue, price, manual }: {
  byType: Record<string, string>
  pnl: PnL
  revenue: string | null
  price: OzonPrice | null
  manual: boolean
}) {
  const costLabel = useCostLabel()
  const base = price?.full ?? revenue
  const commission = commissionType(byType)
  const entries = Object.entries(byType)
  const income = entries.filter(([, v]) => Number(v) > 0).sort((a, b) => Number(b[1]) - Number(a[1]))
  const expense = entries.filter(([, v]) => Number(v) <= 0).sort((a, b) => Number(a[1]) - Number(b[1]))
  const incomeSum = income.reduce((s, [, v]) => s + Number(v), 0)
  const expenseSum = expense.reduce((s, [, v]) => s + Number(v), 0)
  const received = Number(pnl.effective_total)
  const net = pnl.net === null ? null : Number(pnl.net)
  const label = (name: string, v: string) => (
    <>
      {name}
      <GroupShare name={name} value={v} pct={pnl.by_type_pct} />
      {name === commission && <RealCommission price={price} />}
    </>
  )
  return (
    <section className="pb-3" data-testid="pnl-table">
      <div className="px-1 sm:px-2">
        <div className={`${ROW} rounded-md bg-soft/60 text-xs font-medium text-muted`}>
          <span>Тип начисления</span>
          <span className="text-right">
            <PctHead price={price} />
          </span>
          <span className="text-right">Сумма</span>
        </div>
        {income.length > 0 && <SectionLabel>Доходы · итого {rub(String(incomeSum))}</SectionLabel>}
        {income.map(([name, v]) => (
          <Row
            key={name}
            label={label(name, v)}
            pct={pctText(ofBase(v, base))}
            value={rubSigned(v)}
            valueClass="text-ok"
            className={`hover:bg-soft ${isRevenueType(name) ? 'font-semibold' : ''}`}
            testid="type-row"
          />
        ))}
        {expense.length > 0 && <SectionLabel>Расходы Ozon · итого {rub(String(Math.abs(expenseSum)))}</SectionLabel>}
        {expense.map(([name, v]) => (
          <Row key={name} label={label(name, v)} pct={pctText(ofBase(v, base))} value={rubSigned(v)} valueClass="text-bad" className="hover:bg-soft" testid="type-row" />
        ))}
        <Row
          label={manual ? 'Итого к получению от Ozon (введено вручную)' : 'Итого к получению от Ozon'}
          pct={pctText(ofBase(pnl.effective_total, base))}
          value={rubSigned(pnl.effective_total)}
          className="mt-2 bg-soft/60 font-semibold"
          valueClass={received < 0 ? 'text-bad' : 'text-ok'}
          testid="received-row"
        />
        <SectionLabel>P&amp;L</SectionLabel>
        <Row label={costLabel} pct={pctText(ofBase(-Number(pnl.owed), base))} value={rubSigned(-Number(pnl.owed))} valueClass="text-bad" />
        <Row
          label={PROFIT.ozon.label}
          pct={pctText(pnl.pct_of_revenue.profit_before_tax)}
          margin={price !== null}
          value={rubSigned(pnl.profit_before_tax)}
          className="bg-accent/10 font-semibold text-accent"
          testid="profit-row"
        />
        {pnl.tax === null ? (
          <Row
            label={
              <>
                Налог — <span className="text-warn">не задан</span>{' '}
                <Link href="/dashboard/settings/taxes" className="text-accent hover:underline">
                  указать →
                </Link>
              </>
            }
            pct="—"
            value="—"
          />
        ) : (
          <Row label={pnl.tax_title ? `Налог · ${pnl.tax_title}` : 'Налог'} pct={pctText(ofBase(-Number(pnl.tax), base))} value={rubSigned(-Number(pnl.tax))} valueClass="text-warn" />
        )}
        {Number(pnl.vat) > 0 && (
          <Row label="НДС к уплате" pct={pctText(ofBase(-Number(pnl.vat), base))} value={rubSigned(-Number(pnl.vat))} valueClass="text-warn" />
        )}
        <Row
          label={net === null ? `${PROFIT.ozonNet.label} — налог не задан` : `${PROFIT.ozonNet.label} · ${MARGIN.after.label.toLowerCase()} ${pctText(pnl.margin)}`}
          pct={pctText(pnl.pct_of_revenue.net)}
          margin={price !== null && net !== null}
          value={net === null ? '—' : rub(pnl.net)}
          className={`mt-2 border font-semibold ${
            net === null ? 'border-line' : net < 0 ? 'border-bad bg-bad/10 text-bad' : 'border-ok bg-ok/10 text-ok'
          }`}
          testid="net-row"
        />
      </div>
    </section>
  )
}

/** Отчёт за этот период уже есть (409): заменить, оставить оба или отменить — при загрузке файла и получении через API. */
export function ConflictDialog({ detail, conflicts, onCancel, onKeep, onReplace }: {
  detail: string
  conflicts: Conflict[]
  onCancel: () => void
  onKeep: () => void
  onReplace: () => void
}) {
  return (
    <div className="fixed inset-0 z-10 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true">
      <div className="w-full max-w-lg rounded-xl border border-line bg-card p-6" data-testid="conflict-dialog">
        <h2 className="text-lg font-semibold">Отчёт за этот период уже есть</h2>
        <p className="mt-2 text-sm text-fg">{detail}</p>
        <ul className="mt-3 space-y-1 text-sm text-muted">
          {conflicts.map((c) => (
            <li key={c.id}>
              {c.filename} · {periodLabel(c)} · загружен {fmtDateTime(c.uploaded_at)}
              {c.same_file && ' · тот же файл'}
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-faint">Заменённый отчёт пропадёт из списка и расчётов, но не удалится — его можно будет вернуть.</p>
        <div className="mt-5 flex flex-wrap justify-end gap-3">
          <button onClick={onCancel} className="rounded-lg border border-line px-4 py-2 text-sm hover:border-muted">
            Отмена
          </button>
          <button onClick={onKeep} className="rounded-lg border border-line px-4 py-2 text-sm hover:border-accent hover:text-accent">
            Оставить оба
          </button>
          <button onClick={onReplace} className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-on-accent hover:opacity-90" data-testid="conflict-replace">
            Заменить
          </button>
        </div>
      </div>
    </div>
  )
}
