'use client'
// Вкладка «По товарам» на странице P&L (шаг 3.4): прибыль и маржа каждого товара за период или по отчёту. Она же —
// таблица «Аналитики прибыльности» (10.9): быстрые фильтры (убыток, низкая маржа, нет себестоимости), товары фильтра
// «Аналитики», в карточке товара — исходные строки начислений (ProductLines) и переход к правке себестоимости.
import Link from 'next/link'
import { useEffect, useRef, useState } from 'react'

import { CopyText } from '@/components/copy'
import { FormError } from '@/components/AuthForm'
import { ChipOptions, FilterBar, FilterButton, FilterField, SearchBox } from '@/components/filters'
import { type Coverage, type DataSource, SourceNote } from '@/components/finance'
import { Warnings, fmtDay, pctText, rub } from '@/components/reports'
import { SearchMiss } from '@/components/search-miss'
import { SortTh as TableSortTh, num, useSort } from '@/components/table'
import { api, errorMessage } from '@/lib/api'
import { saveFile } from '@/lib/download'
import { marginTone } from '@/lib/products'
import { useCostLabel, useLowMargin } from '@/lib/settings'
import { useReturnState } from '@/lib/return-to'

export type ProductRow = {
  offer_id: string
  name: string
  sku: string
  qty: number
  returned_qty: number
  not_bought?: number // невыкуплено (4.2a)
  buyout_pct?: string | null // выкуп, %
  revenue: string
  sales?: string // «Продажи» Ozon: выручка + баллы + партнёры
  avg_price: string | null
  commission: string
  logistics: string
  returns?: string // возвраты и невыкупы (4.2a)
  ads?: string // реклама с артикулом (4.2a)
  storage?: string // хранение, в т. ч. доля по отчёту о размещении (4.2a)
  storage_by_report?: string
  other: string
  total: string
  by_posting: string
  cost: string | null
  unit_cost: string | null
  cost_missing: boolean
  profit: string | null
  margin: string | null
  by_type: Record<string, string>
  per_unit: PerUnit | null // штук не продано — null
}

/** Юнит-экономика (шаг 3.7a): на 1 проданную штуку; *_pct — доля от цены, %. */
export type PerUnit = {
  price: string
  commission: string
  commission_pct: string | null
  logistics: string
  logistics_pct: string | null
  returns?: string
  returns_pct?: string | null
  ads?: string
  ads_pct?: string | null
  storage?: string
  storage_pct?: string | null
  other: string
  other_pct: string | null
  total: string
  total_pct: string | null
  cost: string | null
  cost_pct: string | null
  profit: string | null
  profit_pct: string | null
}

type Totals = {
  products: number
  qty: number
  revenue: string
  commission: string
  logistics: string
  returns?: string
  ads?: string
  storage?: string
  other: string
  total: string
  cost: string
  profit: string
  margin: string | null
  missing_cost: number
}

type ProductsPage = {
  data_source: DataSource
  coverage: Coverage
  cost_basis: 'with_vat' | 'without_vat'
  supplier_vat: string
  items: ProductRow[]
  total: number
  limit: number
  offset: number
  totals: Totals // по всем товарам периода
  found?: Totals | null // по найденным: поиск, быстрый фильтр, товары или категория (правка 16.11)
  unallocated: { total: string; lines: number; multi_product: string; by_type: Record<string, string>; by_group?: Record<string, string> }
  storage?: { by_report: string; unallocated: string; has_report: boolean } | null // хранение по отчёту о размещении (4.2a)
  period_total: string
  period_by_type: Record<string, string> // все начисления периода по статьям, удержания — первыми
  warnings: string[]
  filter_counts: Record<Quick, number> // all, loss, low_margin, no_cost — числа у быстрых фильтров (10.9)
  low_margin: string | null
}

// сортировка — по любой колонке (сервер: product_pnl.SORTS; «на 1 шт.» — unit_*)
type Sort =
  | 'offer_id' | 'qty' | 'revenue' | 'avg_price' | 'commission' | 'logistics' | 'returns' | 'ads' | 'storage' | 'other' | 'cost'
  | 'profit' | 'margin' | 'unit_price' | 'unit_commission' | 'unit_logistics' | 'unit_returns' | 'unit_ads' | 'unit_storage'
  | 'unit_other' | 'unit_total' | 'unit_cost' | 'unit_profit'
type Quick = 'all' | 'loss' | 'low_margin' | 'no_cost'
const QUICK: { value: Quick; label: string; title: string }[] = [
  { value: 'all', label: 'Все', title: 'Все товары с начислениями за период' },
  { value: 'loss', label: 'Убыток', title: 'Прибыль до налога меньше нуля' },
  { value: 'low_margin', label: 'Низкая маржа', title: 'Маржа ниже порога «низкой маржи» из «Настроек → Аномалии», и в минус тоже' },
  { value: 'no_cost', label: 'Нет себестоимости', title: 'Продажи есть, себестоимость не указана — прибыль не посчитать' },
]
const PAGE = 50
export const signTone = (v: string) => (Number(v) < 0 ? 'text-bad' : Number(v) > 0 ? 'text-ok' : 'text-muted')
const TO_UNIT: Partial<Record<Sort, Sort>> = {
  revenue: 'unit_price', avg_price: 'unit_price', commission: 'unit_commission', logistics: 'unit_logistics',
  returns: 'unit_returns', ads: 'unit_ads', storage: 'unit_storage', other: 'unit_other', cost: 'unit_cost', profit: 'unit_profit',
}
const FROM_UNIT: Partial<Record<Sort, Sort>> = { unit_price: 'avg_price', unit_total: 'revenue' }

/** Прибыль по товарам: таблица с сортировкой, поиском, страницами, экспортом CSV и карточкой товара. quick — быстрые
 * фильтры «Аналитики прибыльности»; moneyWent={false} — без «На что ушли деньги» (у страницы своя структура расходов). */
export function ProductsView({
  query,
  showSource,
  pnlHref,
  quick: withQuick = false,
  moneyWent = true,
}: {
  query: Record<string, string>
  showSource: boolean
  pnlHref: string
  quick?: boolean
  moneyWent?: boolean
}) {
  const costLabel = useCostLabel()
  const low = useLowMargin()
  const [quick, setQuick] = useReturnState<Quick>('pnlProducts.quick', 'all')
  const [unit, setUnit] = useReturnState('pnlProducts.unit', false) // «На 1 шт.» — юнит-экономика
  const [sort, setSort] = useReturnState<Sort>('pnlProducts.sort', 'revenue')
  const [order, setOrder] = useReturnState<'asc' | 'desc'>('pnlProducts.order', 'desc')
  const [searchText, setSearchText] = useReturnState('pnlProducts.searchText', '')
  const [search, setSearch] = useReturnState('pnlProducts.search', '')
  const [offset, setOffset] = useReturnState('pnlProducts.offset', 0)
  const [data, setData] = useState<ProductsPage | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<ProductRow | 'unallocated' | null>(null)
  const seq = useRef(0)
  const key = JSON.stringify(query)

  useEffect(() => {
    const next = searchText.trim()
    if (next === search) return // уже применён — в том числе вернулись на страницу с тем же поиском и страницей списка
    const t = setTimeout(() => {
      setSearch(next)
      setOffset(0)
    }, 350)
    return () => clearTimeout(t)
  }, [searchText, search])

  useEffect(() => {
    const id = ++seq.current
    setBusy(true)
    api
      .get<ProductsPage>('/pnl/by-product', {
        params: { ...query, sort, order, limit: PAGE, offset, ...(search ? { search } : {}), ...(quick !== 'all' ? { filter: quick } : {}) },
      })
      .then((r) => {
        if (id !== seq.current) return
        setData(r.data)
        setError(null)
      })
      .catch((err) => id === seq.current && setError(errorMessage(err)))
      .finally(() => id === seq.current && setBusy(false))
    // query сравниваем по содержимому (key), а не по ссылке
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, sort, order, offset, search, quick])

  // «Всего» ↔ «На 1 шт.»: сортировка остаётся на той же колонке (комиссия → комиссия на 1 шт. и обратно)
  function switchView(next: boolean) {
    setUnit(next)
    if (next && TO_UNIT[sort]) setSort(TO_UNIT[sort] as Sort)
    if (!next && sort.startsWith('unit_')) setSort((FROM_UNIT[sort] ?? sort.slice(5)) as Sort)
  }

  // направление — из меню заголовка (components/table.tsx); «Без сортировки» — по выручке, как по умолчанию
  function sortBy(s: Sort, dir: 'asc' | 'desc' | null) {
    setSort(dir ? s : 'revenue')
    setOrder(dir ?? 'desc')
    setOffset(0)
  }

  async function exportCsv() {
    try {
      await saveFile(
        api.get('/pnl/by-product/export', {
          params: { ...query, sort, order, ...(search ? { search } : {}), ...(quick !== 'all' ? { filter: quick } : {}) },
          responseType: 'blob',
        }),
        'products-pnl.csv',
      )
    } catch (err) {
      setError(errorMessage(err, 'Не удалось скачать файл'))
    }
  }

  if (error && !data) return <FormError message={error} />
  if (!data) return <p className="text-sm text-muted">Загрузка…</p>

  const costTitle = data.cost_basis === 'without_vat' ? 'Себестоимость без НДС' : costLabel
  // правка 16.11: найдено меньше, чем всё (поиск, быстрый фильтр, товар или категория) — карточки и «Итого» по найденным,
  // итог периода — подписью; «Не распределено» и «прибыль периода» относятся ко всему магазину — при поиске их нет
  const all = data.totals
  const narrowed = !!data.found
  const t = data.found ?? data.totals
  const periodProfit = (Number(all.profit) + Number(data.unallocated.total)).toFixed(2)
  const empty = all.products === 0 && Number(data.unallocated.total) === 0
  const resetSearch = () => {
    setSearchText('')
    setSearch('')
    setQuick('all')
    setOffset(0)
  }
  const th = 'px-3 py-2 font-normal whitespace-nowrap'
  const SortTh = ({ s, children, title }: { s: Sort; children: React.ReactNode; title?: string }) => (
    <TableSortTh
      active={sort === s ? order : null}
      onSort={(dir) => sortBy(s, dir)}
      resettable={s !== 'revenue'}
      kind={s === 'offer_id' ? 'text' : 'number'}
      align={s === 'offer_id' ? 'left' : 'right'}
      className={th}
      title={title}
      testid={`sort-${s}`}
    >
      {children}
    </TableSortTh>
  )

  return (
    <div className={`space-y-4 transition-opacity ${busy ? 'opacity-60' : ''}`} aria-busy={busy}>
      {showSource && <SourceNote source={data.data_source} coverage={data.coverage} />}
      <FormError message={error} />
      {empty ? (
        <section className="rounded-xl border border-line bg-card p-6 text-sm text-muted" data-testid="products-empty">
          За этот период начислений нет — товаров не показать. Выберите другой период или загрузите отчёт по начислениям.
        </section>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-4" data-testid="products-summary">
            <Stat
              label={narrowed ? 'Найдено товаров' : 'Товаров'}
              value={String(t.products)}
              hint={narrowed ? `из ${all.products} · продано ${t.qty} шт.` : `продано ${t.qty} шт.`}
            />
            <Stat label="Выручка" value={rub(t.revenue)} hint={narrowed ? 'по найденным' : 'строки «Сумма реализации»'} />
            <Stat
              label="Прибыль по товарам"
              value={narrowed && t.products === 0 ? '—' : rub(t.profit)}
              hint={`${narrowed ? 'по найденным, ' : ''}до налога${t.margin === null ? '' : `, маржа ${pctText(t.margin)}`}`}
              tone={narrowed && t.products === 0 ? 'text-muted' : signTone(t.profit)}
            />
            {narrowed ? (
              <button type="button" onClick={resetSearch} className="bg-card px-4 py-3 text-left hover:bg-line/40" data-testid="all-products-stat">
                <div className="text-[11px] uppercase tracking-wider text-muted">Все товары периода</div>
                <div className={`mt-1 text-lg font-bold tabular-nums ${signTone(all.profit)}`}>{rub(all.profit)}</div>
                <div className="mt-0.5 text-xs text-faint">
                  {all.products} тов., выручка {rub(all.revenue)} — сбросить поиск
                </div>
              </button>
            ) : (
            <button type="button" onClick={() => setSelected('unallocated')} className="bg-card px-4 py-3 text-left hover:bg-line/40" data-testid="unallocated-stat">
              <div className="text-[11px] uppercase tracking-wider text-muted">Не распределено</div>
              <div className={`mt-1 text-lg font-bold tabular-nums ${signTone(data.unallocated.total)}`}>{rub(data.unallocated.total)}</div>
              <div className="mt-0.5 text-xs text-faint">
                реклама по кампаниям, подписки{data.storage?.has_report && Number(data.storage.unallocated) === 0 ? '' : ', хранение'} и др. — подробнее
              </div>
            </button>
            )}
          </div>

          {/* правка 11.11: поиск снаружи; отборы и «на 1 шт.» — в «Фильтрах» */}
          <FilterBar
            end={
              <>
                <FilterButton
                  count={(withQuick && quick !== 'all' ? 1 : 0) + (unit ? 1 : 0)}
                  onReset={() => {
                    setQuick('all')
                    setOffset(0)
                    switchView(false)
                  }}
                  testid="profit-filters"
                >
                  {withQuick && (
                    <FilterField label="Показать">
                      <div data-testid="profit-quick">
                        <ChipOptions
                          options={QUICK.map((f) => ({
                            value: f.value,
                            label: f.value === 'low_margin' ? `Маржа < ${String(data.low_margin === null ? low : Number(data.low_margin)).replace('.', ',')} %` : f.label,
                            hint: f.title,
                            count: data.filter_counts?.[f.value],
                          }))}
                          value={quick}
                          onChange={(v) => {
                            setQuick(v)
                            setOffset(0)
                          }}
                          testid="profit-quick"
                        />
                      </div>
                    </FilterField>
                  )}
                  <FilterField label="Суммы" hint="«На 1 шт.» — юнит-экономика: сколько с одной проданной штуки забирает Ozon и сколько остаётся вам">
                    <ChipOptions
                      options={[
                        { value: 'total', label: 'Всего' },
                        { value: 'unit', label: 'На 1 шт.' },
                      ]}
                      value={unit ? 'unit' : 'total'}
                      onChange={(v) => switchView(v === 'unit')}
                      testid="view"
                    />
                  </FilterField>
                </FilterButton>
                <button type="button" onClick={exportCsv} className="h-9 rounded-lg border border-line px-3 text-sm hover:border-accent hover:text-accent" data-testid="products-export">
                  Скачать CSV
                </button>
              </>
            }
          >
            <SearchBox value={searchText} onChange={setSearchText} testid="products-search" className="w-full sm:w-72" />
            <span className="text-xs text-muted">
              {search || quick !== 'all' ? `найдено ${data.total}` : `${data.total} товаров`}
              {unit && ' · на 1 шт.'}
              {t.missing_cost > 0 && (
                <>
                  {' · '}
                  <span className="text-warn">без себестоимости: {t.missing_cost}</span>
                </>
              )}
            </span>
          </FilterBar>

          <section className="overflow-hidden rounded-xl border border-line bg-card">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[72rem] text-[13px]" data-testid="products-table" data-view={unit ? 'unit' : 'total'}>
                <thead className="border-b border-line text-left text-xs text-muted">
                  {unit ? (
                    <tr>
                      <SortTh s="offer_id">Товар</SortTh>
                      <SortTh s="qty">Шт.</SortTh>
                      <SortTh s="unit_price">Цена</SortTh>
                      <SortTh s="unit_commission">Комиссия</SortTh>
                      <SortTh s="unit_logistics">Логистика</SortTh>
                      <SortTh s="unit_returns" title="Обратная логистика, обработка возвратов, отмен и невыкупов">
                        Возвраты
                      </SortTh>
                      <SortTh s="unit_ads" title="Реклама и продвижение с артикулом: «Звёздные товары» и др. Оплата за клик и за заказ — по кампании, в «Не распределено»">
                        Реклама
                      </SortTh>
                      <SortTh s="unit_storage" title="Хранение: доля товара по отчёту Ozon о размещении">
                        Хранение
                      </SortTh>
                      <SortTh s="unit_other" title="Баллы за скидки, эквайринг, возврат выручки и др.">
                        Прочее
                      </SortTh>
                      <SortTh s="unit_total" title="Сколько Ozon начислил за штуку после удержаний">
                        От Ozon
                      </SortTh>
                      <SortTh s="unit_cost">{costTitle}</SortTh>
                      <SortTh s="unit_profit">Прибыль</SortTh>
                      <SortTh s="margin">Маржа</SortTh>
                    </tr>
                  ) : (
                    <tr>
                      <SortTh s="offer_id">Товар</SortTh>
                      <SortTh s="qty">Шт.</SortTh>
                      <SortTh s="revenue">Выручка</SortTh>
                      <SortTh s="avg_price">Ср. цена</SortTh>
                      <SortTh s="commission">Комиссия</SortTh>
                      <SortTh s="logistics">Логистика</SortTh>
                      <SortTh s="returns" title="Обратная логистика, обработка возвратов, отмен и невыкупов">
                        Возвраты
                      </SortTh>
                      <SortTh s="ads" title="Реклама и продвижение с артикулом: «Звёздные товары» и др. Оплата за клик и за заказ — по кампании, в «Не распределено»">
                        Реклама
                      </SortTh>
                      <SortTh s="storage" title="Хранение: доля товара по отчёту Ozon о размещении">
                        Хранение
                      </SortTh>
                      <SortTh s="other" title="Баллы за скидки, эквайринг, возврат выручки и др.">
                        Прочее
                      </SortTh>
                      <SortTh s="cost">{costTitle}</SortTh>
                      <SortTh s="profit">Прибыль</SortTh>
                      <SortTh s="margin">Маржа</SortTh>
                    </tr>
                  )}
                </thead>
                <tbody>
                  {data.items.map((r) => {
                    const u = r.per_unit
                    return (
                      <tr
                        key={r.offer_id}
                        onClick={() => setSelected(r)}
                        className="cursor-pointer border-b border-line last:border-b-0 hover:bg-line/40"
                        data-testid="product-row"
                      >
                        <td className="max-w-[13rem] px-3 py-2">
                          <CopyText value={r.offer_id} label="артикул" className="font-medium" />
                          {r.name && <CopyText value={r.name} label="название" className="text-xs text-muted" />}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {r.qty}
                          {r.returned_qty > 0 && <span className="text-xs text-warn"> −{r.returned_qty}</span>}
                        </td>
                        {unit ? (
                          <>
                            <Num v={u?.price ?? null} />
                            <Num v={u?.commission ?? null} share={u?.commission_pct} />
                            <Num v={u?.logistics ?? null} share={u?.logistics_pct} />
                            <Num v={u?.returns ?? null} share={u?.returns_pct} />
                            <Num v={u?.ads ?? null} share={u?.ads_pct} />
                            <Num v={u?.storage ?? null} share={u?.storage_pct} />
                            <Num v={u?.other ?? null} share={u?.other_pct} />
                            <Num v={u?.total ?? null} share={u?.total_pct} />
                            <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${r.cost_missing ? 'text-warn' : ''}`}>
                              {r.cost_missing ? 'нет' : rub(u?.cost ?? null)}
                              {u?.cost_pct && <Share v={u.cost_pct} />}
                            </td>
                            <td
                              className={`whitespace-nowrap px-3 py-2 text-right font-medium tabular-nums ${u?.profit == null ? 'text-muted' : signTone(u.profit)}`}
                              data-testid="unit-profit"
                            >
                              {rub(u?.profit ?? null)}
                            </td>
                          </>
                        ) : (
                          <>
                            <Num v={r.revenue} />
                            <Num v={r.avg_price} muted />
                            <Num v={r.commission} />
                            <Num v={r.logistics} />
                            <Num v={r.returns ?? '0'} />
                            <Num v={r.ads ?? '0'} />
                            <Num v={r.storage ?? '0'} />
                            <Num v={r.other} />
                            <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${r.cost_missing ? 'text-warn' : ''}`}>
                              {r.cost_missing ? 'нет' : rub(r.cost)}
                            </td>
                            <td className={`whitespace-nowrap px-3 py-2 text-right font-medium tabular-nums ${r.profit === null ? 'text-muted' : signTone(r.profit)}`}>
                              {rub(r.profit)}
                            </td>
                          </>
                        )}
                        <td className={`whitespace-nowrap px-3 py-2 text-right font-medium tabular-nums ${marginTone(r.margin, low)}`} data-testid="margin">
                          {pctText(r.margin)}
                        </td>
                      </tr>
                    )
                  })}
                  {data.items.length === 0 && (
                    <tr>
                      <td colSpan={13} className="px-3 py-4 text-center text-sm text-muted" data-testid="products-none">
                        {search && quick === 'all' && !data.found?.products ? <SearchMiss search={search} what="начислений Ozon" /> : 'Нет товаров по этому фильтру'}
                      </td>
                    </tr>
                  )}
                </tbody>
                <tfoot className={`border-t border-line text-sm ${narrowed && t.products === 0 ? 'hidden' : ''}`}>
                  {unit ? (
                    <>
                      <tr className="bg-line/40 font-semibold" data-testid="unit-totals-row">
                        <td className="px-3 py-2">В среднем на 1 шт.{narrowed && <span className="block text-xs font-normal text-muted">по найденным</span>}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{t.qty}</td>
                        <Num v={perQty(t.revenue, t.qty)} />
                        <Num v={perQty(t.commission, t.qty)} />
                        <Num v={perQty(t.logistics, t.qty)} />
                        <Num v={perQty(t.returns ?? '0', t.qty)} />
                        <Num v={perQty(t.ads ?? '0', t.qty)} />
                        <Num v={perQty(t.storage ?? '0', t.qty)} />
                        <Num v={perQty(t.other, t.qty)} />
                        <Num v={perQty(t.total, t.qty)} />
                        {/* не у всех товаров есть себестоимость — среднее было бы занижено */}
                        <Num v={t.missing_cost === 0 ? perQty(t.cost, t.qty) : null} />
                        <Num v={t.missing_cost === 0 ? perQty(t.profit, t.qty) : null} />
                        <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${marginTone(t.margin, low)}`}>{pctText(t.margin)}</td>
                      </tr>
                      <tr className="text-xs text-muted">
                        <td className="px-3 py-2" colSpan={13}>
                          На 1 шт. — суммы товара за период, делённые на проданные штуки; под суммой — доля от цены. «Не распределено»
                          (реклама по кампаниям, подписки, хранение без отчёта о размещении) на штуки не делится — оно в режиме «Всего».
                        </td>
                      </tr>
                    </>
                  ) : (
                    <>
                      <tr className="bg-line/40 font-semibold" data-testid="totals-row">
                        <td className="px-3 py-2" data-testid="totals-label">
                          {narrowed ? `Итого по найденным: ${t.products} тов.` : 'Итого по товарам'}
                          {narrowed && (
                            <span className="block whitespace-nowrap text-xs font-normal text-muted">
                              всего за период: {all.products} тов., {rub(all.revenue)}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums">{t.qty}</td>
                        <Num v={t.revenue} />
                        <td />
                        <Num v={t.commission} />
                        <Num v={t.logistics} />
                        <Num v={t.returns ?? '0'} />
                        <Num v={t.ads ?? '0'} />
                        <Num v={t.storage ?? '0'} />
                        <Num v={t.other} />
                        <Num v={t.cost} />
                        <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${signTone(t.profit)}`}>{rub(t.profit)}</td>
                        <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${marginTone(t.margin, low)}`}>{pctText(t.margin)}</td>
                      </tr>
                      {!narrowed && (
                      <tr onClick={() => setSelected('unallocated')} className="cursor-pointer text-muted hover:bg-line/40" data-testid="unallocated-row">
                        <td className="px-3 py-2" colSpan={11}>
                          − Не распределено: начисления без товара — реклама по кампаниям, подписки, страхование и др. ({data.unallocated.lines} строк) →
                        </td>
                        <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${signTone(data.unallocated.total)}`}>
                          {rub(data.unallocated.total)}
                        </td>
                        <td />
                      </tr>
                      )}
                      {!narrowed && all.missing_cost === 0 && (
                        <tr className="font-semibold" data-testid="period-profit-row">
                          <td className="px-3 py-2" colSpan={11}>
                            = Прибыль периода до налога (как на вкладке P&amp;L)
                          </td>
                          <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${signTone(periodProfit)}`}>{rub(periodProfit)}</td>
                          <td />
                        </tr>
                      )}
                    </>
                  )}
                </tfoot>
              </table>
            </div>
            {data.total > PAGE && (
              <div className="flex flex-wrap items-center gap-3 border-t border-line px-4 py-2 text-sm">
                <span className="text-muted">
                  {data.offset + 1}–{Math.min(data.offset + PAGE, data.total)} из {data.total}
                </span>
                <button type="button" disabled={data.offset === 0} onClick={() => setOffset(Math.max(0, data.offset - PAGE))} className="ml-auto rounded-md border border-line px-3 py-1 disabled:opacity-40" data-testid="page-prev">
                  ← Назад
                </button>
                <button type="button" disabled={data.offset + PAGE >= data.total} onClick={() => setOffset(data.offset + PAGE)} className="rounded-md border border-line px-3 py-1 disabled:opacity-40" data-testid="page-next">
                  Дальше →
                </button>
              </div>
            )}
          </section>
          <p className="text-xs text-faint">
            Прибыль по товару — до налога: всё, что Ozon начислил по товару, минус {costTitle.charAt(0).toLowerCase() + costTitle.slice(1)} проданного. Налог и НДС
            считаются на весь период — вкладка «P&amp;L». Маржа: красным — в минус, жёлтым — ниже {String(low).replace('.', ',')} % (порог — в «Настройках»), зелёным — выше.
          </p>
          {moneyWent && <MoneyWent data={data} costTitle={costTitle} pnlHref={pnlHref} />}
          <Warnings items={data.warnings} />
        </>
      )}
      {selected && (
        <ProductCard
          data={data}
          row={selected}
          costTitle={costTitle}
          period={query.date_from && query.date_to ? { from: query.date_from, to: query.date_to } : null}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  )
}

function Stat({ label, value, hint, tone = '' }: { label: string; value: string; hint: string; tone?: string }) {
  return (
    <div className="bg-card px-4 py-3">
      <div className="text-[11px] uppercase tracking-wider text-muted">{label}</div>
      <div className={`mt-1 text-lg font-bold tabular-nums ${tone}`}>{value}</div>
      <div className="mt-0.5 text-xs text-faint">{hint}</div>
    </div>
  )
}

function Num({ v, muted, share }: { v: string | null; muted?: boolean; share?: string | null }) {
  return (
    <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${muted ? 'text-muted' : ''}`}>
      {rub(v)}
      {share && <Share v={share} />}
    </td>
  )
}

/** Доля от цены под суммой на 1 шт. */
const Share = ({ v }: { v: string }) => <div className="text-[11px] text-faint">{pctText(v)} цены</div>

/** Сумма периода на 1 проданную штуку; штук нет — null («—»). */
const perQty = (v: string, qty: number) => (qty > 0 ? (Number(v) / qty).toFixed(2) : null)

/** «На что ушли деньги»: удержания Ozon за период по статьям (все начисления периода, не только по товарам). */
function MoneyWent({ data, costTitle, pnlHref }: { data: ProductsPage; costTitle: string; pnlHref: string }) {
  const expenses = Object.entries(data.period_by_type).filter(([, v]) => Number(v) < 0)
  if (expenses.length === 0) return null
  // база долей — всё начисленное в плюс: «Выручка» у Ozon — цена после его скидки, разницу он доплачивает баллами,
  // поэтому доля от одной «Выручки» бывает больше 100 %
  const plus = Object.values(data.period_by_type).reduce((sum, v) => sum + Math.max(Number(v), 0), 0)
  const total = expenses.reduce((sum, [, v]) => sum + Number(v), 0)
  const max = Math.max(...expenses.map(([, v]) => Math.abs(Number(v))))
  const share = (v: number) => (plus > 0 ? `${((Math.abs(v) / plus) * 100).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} %` : '')
  const row = ([name, v]: [string, string]) => (
    <li key={name} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 py-1.5 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_auto_3.5rem]">
      <span className="truncate" title={name}>
        {name}
      </span>
      <span className="col-span-2 row-start-2 h-1.5 rounded-full bg-line sm:col-span-1 sm:row-start-auto">
        <span className="block h-1.5 rounded-full bg-bad/70" style={{ width: `${(Math.abs(Number(v)) / max) * 100}%` }} />
      </span>
      <span className="whitespace-nowrap text-right tabular-nums text-bad">{rub(v)}</span>
      <span className="hidden text-right text-xs tabular-nums text-faint sm:block">{share(Number(v))}</span>
    </li>
  )
  const top = expenses.slice(0, 8)
  const rest = expenses.slice(8)
  return (
    <section className="rounded-xl border border-line bg-card p-4" data-testid="money-went">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="text-sm font-semibold">На что ушли деньги</h2>
        <span className="text-xs text-muted">
          удержания Ozon за период: <span className="tabular-nums text-bad">{rub(total.toFixed(2))}</span>
          {plus > 0 && (
            <span title="Начислено в плюс — выручка, баллы за скидки и другие компенсации Ozon" data-testid="money-went-share">
              {' '}
              ({share(total)} от начисленного в плюс: {rub(plus.toFixed(2))})
            </span>
          )}
          {data.found && (
            <span className="text-faint" data-testid="money-went-all">
              {' '}
              · весь магазин, поиск и фильтры на этот блок не влияют
            </span>
          )}
        </span>
        <Link href={pnlHref} className="ml-auto text-xs text-accent hover:underline" data-testid="money-went-pnl">
          Все начисления — P&amp;L →
        </Link>
      </div>
      <ul className="mt-2 divide-y divide-line text-sm">{top.map(row)}</ul>
      {rest.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer py-1.5 text-xs text-muted hover:text-fg">Ещё {rest.length} статей</summary>
          <ul className="divide-y divide-line">{rest.map(row)}</ul>
        </details>
      )}
      {Number(data.totals.cost) > 0 && (
        <p className="mt-2 border-t border-line pt-2 text-sm">
          И {costTitle.charAt(0).toLowerCase() + costTitle.slice(1)} проданных товаров:{' '}
          <span className="tabular-nums">{rub(data.totals.cost)}</span>
          {data.totals.missing_cost > 0 && <span className="text-warn"> — без товаров, у которых она не указана</span>}
        </p>
      )}
    </section>
  )
}

/** Карточка товара (или «Не распределено»): начисления по типам, себестоимость, прибыль. */
function ProductCard({
  data,
  row,
  costTitle,
  period,
  onClose,
}: {
  data: ProductsPage
  row: ProductRow | 'unallocated'
  costTitle: string
  /** Период (не отчёт) — в карточке исходные строки начислений товара. */
  period: { from: string; to: string } | null
  onClose: () => void
}) {
  const low = useLowMargin()
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    close.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  const un = row === 'unallocated'
  const byType = un ? data.unallocated.by_type : row.by_type
  const types = useSort(Object.entries(byType), { name: ([n]) => n, value: ([, v]) => num(v) })
  const title = un ? 'Не распределено' : row.offer_id
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-bg/70 p-0 sm:items-center sm:p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
        className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-t-xl border border-line bg-card p-5 shadow-xl sm:rounded-xl"
        data-testid="product-card"
      >
        <div className="flex items-start gap-3">
          <div className="min-w-0">
            <h2 className="break-words text-lg font-semibold">{title}</h2>
            {!un && (row.name || row.sku) && (
              <p className="text-sm text-muted">
                {row.name}
                {row.sku && <span className="text-faint"> · SKU {row.sku}</span>}
              </p>
            )}
          </div>
          <button ref={close} type="button" onClick={onClose} className="ml-auto rounded-md px-2 py-1 text-muted hover:text-fg" aria-label="Закрыть">
            ✕
          </button>
        </div>

        {un ? (
          <p className="mt-3 text-sm text-muted">
            Начисления, у которых нет товара: реклама по кампаниям (оплата за клик и за заказ), подписки, страхование
            {data.storage?.has_report ? ', хранение за дни без отчёта о размещении' : ', хранение'}
            {Number(data.unallocated.multi_product) !== 0 && ', отправления с несколькими товарами'}. Они относятся ко всему магазину — мы
            не делим их между товарами, чтобы не исказить прибыль каждого. В P&amp;L периода они учтены.
            {data.storage?.has_report &&
              ` Хранение за дни, где есть отчёт Ozon «Стоимость размещения по товарам», поделено между товарами: ${rub(data.storage.by_report)}.`}
          </p>
        ) : (
          <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted">Продано</dt>
            <dd className="text-right tabular-nums">
              {row.qty} шт.{row.avg_price && <span className="text-muted"> по {rub(row.avg_price)}</span>}
            </dd>
            {row.returned_qty > 0 && (
              <>
                <dt className="text-muted">Возвращено</dt>
                <dd className="text-right tabular-nums text-warn">{row.returned_qty} шт.</dd>
              </>
            )}
            {(row.not_bought ?? 0) > 0 && (
              <>
                <dt className="text-muted">Не выкупили</dt>
                <dd className="text-right tabular-nums text-warn">{row.not_bought} шт.</dd>
              </>
            )}
            {row.buyout_pct != null && (
              <>
                <dt className="text-muted" title="Из доехавших до покупателя — сколько купили: продано / (продано + не выкупили)">
                  Выкуп
                </dt>
                <dd className={`text-right tabular-nums ${Number(row.buyout_pct) < 80 ? 'text-warn' : ''}`} data-testid="card-buyout">
                  {pctText(row.buyout_pct)}
                </dd>
              </>
            )}
            <dt className="text-muted">Начислено Ozon</dt>
            <dd className={`text-right tabular-nums ${signTone(row.total)}`}>{rub(row.total)}</dd>
            <dt className="text-muted">{costTitle}</dt>
            <dd className={`text-right tabular-nums ${row.cost_missing ? 'text-warn' : ''}`}>
              {row.cost_missing ? 'не указана' : `${rub(row.cost)}${row.unit_cost ? ` (${rub(row.unit_cost)} × ${row.qty})` : ''}`}
            </dd>
            <dt className="font-semibold">Прибыль до налога</dt>
            <dd className={`text-right font-semibold tabular-nums ${row.profit === null ? 'text-muted' : signTone(row.profit)}`}>
              {rub(row.profit)}
              {row.margin !== null && <span className={`ml-1 text-xs ${marginTone(row.margin, low)}`}>{pctText(row.margin)}</span>}
            </dd>
          </dl>
        )}

        {!un && row.cost_missing && (
          <p className="mt-3 rounded-lg bg-warn/10 px-3 py-2 text-sm">
            Себестоимость не указана — прибыль не считаем, чтобы не показать завышенную.{' '}
            <Link href={`/dashboard/products/costs?missing=1&search=${encodeURIComponent(row.offer_id)}`} className="text-accent hover:underline">
              Указать себестоимость →
            </Link>
          </p>
        )}
        {!un && !row.cost_missing && (
          <p className="mt-3 text-sm">
            <Link href={`/dashboard/products/costs?search=${encodeURIComponent(row.offer_id)}`} className="text-accent hover:underline" data-testid="card-cost-edit">
              Изменить себестоимость →
            </Link>
          </p>
        )}
        {!un && row.returned_qty > 0 && row.unit_cost && (
          <p className="mt-3 text-xs text-faint">
            Себестоимость возвращённых товаров не вычитается — как в P&amp;L: возврат мог относиться к продаже прошлого периода. Если
            товар вернулся на склад, прибыль выше примерно на {rub(String(Number(row.unit_cost) * row.returned_qty))}.
          </p>
        )}

        {!un && row.per_unit && <UnitEconomics u={row.per_unit} costTitle={costTitle} />}

        <h3 className="mt-5 text-xs uppercase tracking-wider text-muted">Начисления по типам</h3>
        <table className="mt-1 w-full text-sm" data-testid="card-by-type">
          <thead className="text-left text-xs text-faint">
            <tr>
              <TableSortTh {...types.th('name')} kind="text" className="py-1 pr-3 font-normal">
                Начисление
              </TableSortTh>
              <TableSortTh {...types.th('value')} align="right" className="py-1 font-normal">
                ₽
              </TableSortTh>
            </tr>
          </thead>
          <tbody>
            {types.rows.map(([name, v]) => (
              <tr key={name} className="border-b border-line last:border-b-0">
                <td className="py-1.5 pr-3">{name}</td>
                <td className={`whitespace-nowrap py-1.5 text-right tabular-nums ${signTone(v)}`}>{rub(v)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!un && Number(row.by_posting) !== 0 && (
          <p className="mt-2 text-xs text-faint">
            Из них {rub(row.by_posting)} — строки без артикула, отнесены к товару по номеру отправления (в нём только этот товар).
          </p>
        )}
        {!un && period && (
          <>
            <h3 className="mt-5 text-xs uppercase tracking-wider text-muted">Исходные начисления</h3>
            <ProductLines offerId={row.offer_id} from={period.from} to={period.to} />
          </>
        )}
      </div>
    </div>
  )
}

/** Юнит-экономика товара: из чего складывается цена одной проданной штуки. */
export function UnitEconomics({ u, costTitle }: { u: PerUnit; costTitle: string }) {
  const line = (label: string, v: string | null, pct: string | null, opts: { strong?: boolean; tone?: string; testid?: string } = {}) => (
    <tr className={`border-b border-line last:border-b-0 ${opts.strong ? 'font-semibold' : ''}`} data-testid={opts.testid}>
      <td className="py-1.5 pr-3">{label}</td>
      <td className={`whitespace-nowrap py-1.5 text-right tabular-nums ${opts.tone ?? ''}`}>{v === null ? 'не указана' : rub(v)}</td>
      <td className="w-16 whitespace-nowrap py-1.5 text-right text-xs tabular-nums text-faint">{pct === null ? '' : pctText(pct)}</td>
    </tr>
  )
  return (
    <>
      <h3 className="mt-5 text-xs uppercase tracking-wider text-muted">Юнит-экономика — на 1 шт.</h3>
      <table className="mt-1 w-full text-sm" data-testid="card-unit">
        <tbody>
          {line('Цена (средняя)', u.price, '100')}
          {line('Комиссия Ozon', u.commission, u.commission_pct, { tone: signTone(u.commission) })}
          {line('Логистика', u.logistics, u.logistics_pct, { tone: signTone(u.logistics) })}
          {u.returns !== undefined && Number(u.returns) !== 0 &&
            line('Возвраты и невыкупы', u.returns, u.returns_pct ?? null, { tone: signTone(u.returns), testid: 'card-unit-returns' })}
          {u.ads !== undefined && Number(u.ads) !== 0 && line('Реклама и продвижение', u.ads, u.ads_pct ?? null, { tone: signTone(u.ads) })}
          {u.storage !== undefined && Number(u.storage) !== 0 && line('Хранение', u.storage, u.storage_pct ?? null, { tone: signTone(u.storage) })}
          {line('Прочее: баллы, эквайринг, возврат выручки', u.other, u.other_pct, { tone: signTone(u.other) })}
          {line('= Начислено Ozon', u.total, u.total_pct, { strong: true })}
          {line(`− ${costTitle}`, u.cost, u.cost_pct)}
          {line('= Прибыль до налога', u.profit, u.profit_pct, {
            strong: true,
            tone: u.profit === null ? 'text-muted' : signTone(u.profit),
            testid: 'card-unit-profit',
          })}
        </tbody>
      </table>
      <p className="mt-1 text-xs text-faint">
        Суммы за период, делённые на проданные штуки; справа — доля от цены. Реклама по кампаниям (оплата за клик и за заказ) Ozon
        начисляет без товара — она в «Не распределено»; в расчёте цены её доля учтена.
      </p>
    </>
  )
}

type AccrualLine = {
  day: string
  type_name: string
  group: string
  amount: string
  quantity: number | null
  posting_number: string | null
  via_posting: boolean
  by_report?: boolean // доля хранения магазина по отчёту о размещении (4.2a)
  source: 'api' | 'xlsx' | null
  report: { id: string; filename: string; period: string } | null
}
type AccrualLines = { offer_id: string; total: string; count: number; lines: AccrualLine[] }

const LINES_SHOWN = 30

/** Исходные строки начислений товара за период (10.9): дата, статья, сумма, ID начисления, источник — Ozon API или
 * отчёт со ссылкой на него. group — только строки этой группы расходов («Аналитика прибыльности»), с переключением на
 * все строки товара. Итог всех строк = «Начислено Ozon» товара. */
export function ProductLines({ offerId, from, to, group, groupTitle }: { offerId: string; from: string; to: string; group?: string; groupTitle?: string }) {
  const [data, setData] = useState<AccrualLines | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [onlyGroup, setOnlyGroup] = useState(Boolean(group))
  const [all, setAll] = useState(false)
  useEffect(() => {
    let alive = true
    api
      .get<AccrualLines>('/analytics/profit/lines', { params: { date_from: from, date_to: to, offer_id: offerId } })
      .then((r) => alive && setData(r.data))
      .catch((err) => alive && setError(errorMessage(err)))
    return () => {
      alive = false
    }
  }, [offerId, from, to])
  if (error) return <FormError message={error} />
  if (!data) return <p className="py-2 text-xs text-muted">Загрузка строк…</p>
  const lines = onlyGroup && group ? data.lines.filter((l) => l.group === group) : data.lines
  const shown = all ? lines : lines.slice(0, LINES_SHOWN)
  return (
    <div className="text-sm" data-testid="accrual-lines">
      {data.count === 0 ? (
        <p className="py-2 text-xs text-muted">За период начислений по товару нет.</p>
      ) : (
        <ul className="divide-y divide-line">
          {shown.map((l, i) => (
            <li key={`${l.day}-${l.posting_number}-${l.type_name}-${i}`} className="py-1.5" data-testid="accrual-line">
              <div className="flex items-baseline gap-3">
                <span className="w-11 shrink-0 tabular-nums text-muted">{fmtDay(l.day).slice(0, 5)}</span>
                <span className="min-w-0 flex-1 truncate" title={l.type_name}>
                  {l.type_name}
                  {l.quantity ? <span className="text-faint"> · {l.quantity} шт.</span> : null}
                </span>
                <span className={`whitespace-nowrap tabular-nums ${signTone(l.amount)}`}>{rub(l.amount)}</span>
              </div>
              <div className="ml-14 flex flex-wrap gap-x-3 text-xs text-faint">
                {l.posting_number && (
                  <span title={l.via_posting ? 'Артикула в строке нет — товар определён по номеру отправления' : 'ID начисления / номер отправления Ozon'}>
                    № {l.posting_number}
                    {l.via_posting && ' · по отправлению'}
                  </span>
                )}
                {l.by_report && (
                  <span title="Ozon начисляет хранение одной строкой на весь магазин — здесь доля товара по отчёту «Стоимость размещения по товарам»">
                    доля по отчёту о размещении
                  </span>
                )}
                {l.report ? (
                  <Link href={`/dashboard/analytics/reports/${l.report.id}`} className="text-accent hover:underline" data-testid="accrual-line-report">
                    отчёт {l.report.period || l.report.filename} →
                  </Link>
                ) : (
                  <span>{l.source === 'api' ? 'Ozon API' : 'отчёт'}</span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        {lines.length > LINES_SHOWN && (
          <button type="button" onClick={() => setAll(!all)} className="text-accent hover:underline" data-testid="accrual-lines-all">
            {all ? 'Свернуть' : `Показать все ${lines.length}`}
          </button>
        )}
        {group && (
          <button type="button" onClick={() => setOnlyGroup(!onlyGroup)} className="text-accent hover:underline" data-testid="accrual-lines-scope">
            {onlyGroup ? `Все строки товара (${data.count})` : `Только «${groupTitle ?? 'группа'}»`}
          </button>
        )}
        {!onlyGroup && data.count > 0 && (
          <span className="ml-auto">
            Итого начислено Ozon: <span className={`tabular-nums ${signTone(data.total)}`}>{rub(data.total)}</span>
          </span>
        )}
        {data.count > data.lines.length && <span>показаны первые {data.lines.length} из {data.count}</span>}
      </div>
    </div>
  )
}
