'use client'
// Страница акции (шаг 4.3): товары по марже — выгодные (от 10 %), невыгодные (0–10 %), убыточные, без маржи — и
// кандидаты; вход и выход — через окно подтверждения (предпросмотр → Ozon → журнал).
// 10.16: минимальная и целевая цена для участия у каждого товара (калькулятор цены), «ниже минимальной» — заметно,
// «весь остаток» — сколько выйдет, если уйдёт весь; результаты акции — во время против такого же периода до.
import Link from 'next/link'
import { useParams, usePathname, useRouter, useSearchParams } from 'next/navigation'
import { Suspense, useCallback, useEffect, useState } from 'react'

import { BackLink } from '@/components/back-link'
import { CopyText } from '@/components/copy'
import { FormError } from '@/components/AuthForm'
import { PromoActionModal } from '@/components/promo-action'
import { PromotionResultsBlock } from '@/components/promo-results'
import { CUSTOMER_PRICE_LABEL, CustomerPrice, CustomerPriceHelp, HELP_LABEL } from '@/components/customer-price'
import { SearchBox } from '@/components/filters'
import { SyncRefresh } from '@/components/sync'
import { pctText, rub } from '@/components/reports'
import { Badge, HelpTip, PageHeader, Stat, StatGrid, Tabs, buttonClass } from '@/components/ui'
import { PromoTermsPanel, TermChips, TermsButton } from '@/components/promo-terms'
import { api, errorMessage } from '@/lib/api'
import { saveFile } from '@/lib/download'
import {
  MARGIN_TEXT,
  type OtherPromotion,
  PROMO_TAB_VALUES,
  fmtDate,
  promoTabs,
  tabOf,
  type PromoProductRow,
  type PromoTab,
  type PromoView,
  type ProductsResponse,
} from '@/lib/promotions'
import { useLowMargin } from '@/lib/settings'
import { type SortDir, type SortState, type SortValue, SortTh, num, sortRows } from '@/components/table'
import { useReturnState } from '@/lib/return-to'

type PromoSort = 'offer' | 'price' | 'customer' | 'other' | 'breakeven' | 'min' | 'stock' | 'margin'
// значение колонки для сортировки; у кандидата цена — цена входа (как в таблице и Excel)
const PROMO_SORT: Record<PromoSort, (r: PromoProductRow) => SortValue> = {
  offer: (r) => r.product.offer_id,
  price: (r) => num(r.is_active ? r.action_price : num(r.max_action_price) ? r.max_action_price : r.action_price),
  customer: (r) => num(r.customer_price),
  other: (r) => {
    const prices = (r.other_promotions ?? []).map((o) => num(o.action_price)).filter((v): v is number => v !== null)
    return prices.length ? Math.min(...prices) : null
  },
  breakeven: (r) => num(r.breakeven_price),
  min: (r) => num(r.min_price),
  stock: (r) => r.stock_on_hand,
  margin: (r) => num(r.margin_in_promo),
}

export default function PromotionRoute() {
  return (
    <Suspense>
      <PromotionPage />
    </Suspense>
  )
}

function PromotionPage() {
  const { id } = useParams<{ id: string }>()
  const params = useSearchParams()
  const low = useLowMargin()
  const router = useRouter()
  const pathname = usePathname()
  const [data, setData] = useState<ProductsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [action, setAction] = useState<{ row: PromoProductRow; mode: 'join' | 'leave' } | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const [termsOpen, setTermsOpen] = useState(false) // боковая панель «Условия акции» (9.2a)
  const [exporting, setExporting] = useState(false)
  const [search, setSearch] = useReturnState('promo.search', '')
  const [sort, setSort] = useReturnState<SortState<PromoSort>>('promo.sort', null)
  const th = (key: PromoSort) => ({ active: sort?.key === key ? sort.dir : null, onSort: (dir: SortDir | null) => setSort(dir ? { key, dir } : null) })

  async function exportXlsx() {
    setExporting(true)
    try {
      await saveFile(api.get(`/promotions/${id}/products/export`, { responseType: 'blob' }), 'promotion.xlsx')
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setExporting(false)
    }
  }

  const load = useCallback(() => {
    api
      .get<ProductsResponse>(`/promotions/${id}/products`)
      .then((r) => {
        setData(r.data)
        setError(null)
      })
      .catch((err) => setError(errorMessage(err)))
  }, [id])

  useEffect(() => {
    load()
  }, [load])

  const counts = Object.fromEntries(PROMO_TAB_VALUES.map((t) => [t, 0])) as Record<PromoTab, number>
  data?.items.forEach((r) => (counts[tabOf(r)] += 1))
  const first = PROMO_TAB_VALUES.find((t) => counts[t] > 0) ?? 'ok'
  // TEH-257: «Все» — все товары акции и кандидаты сразу; по умолчанию — как раньше, первая непустая группа
  const asked = params.get('tab')
  const tab: PromoView = asked === 'all' ? 'all' : asked && PROMO_TAB_VALUES.includes(asked as PromoTab) ? (asked as PromoTab) : first
  const lowPct = `${String(low).replace('.', ',')} %`
  const setTab = (t: PromoView) => router.replace(`${pathname}?tab=${t}`, { scroll: false })

  if (error && !data) return <FormError message={error} />
  if (!data) return <p className="text-sm text-muted">Загрузка…</p>

  const p = data.promotion
  const q = search.trim().toLowerCase()
  const picked = data.items.filter((r) => (tab === 'all' || tabOf(r) === tab) && (!q || `${r.product.offer_id} ${r.product.name ?? ''} ${r.product.ozon_sku ?? ''}`.toLowerCase().includes(q)))
  const rows = sort ? sortRows(picked, sort.dir, PROMO_SORT[sort.key]) : picked
  const frozenText = p.is_frozen ? `С ${fmtDate(p.freeze_date)} акция заморожена: Ozon не даёт менять список товаров и повышать цены.` : null
  const discount = p.discount_value && Number(p.discount_value) > 0 ? ` · скидка ${Number(p.discount_value).toLocaleString('ru-RU')}${p.discount_type === 'PERCENT' ? ' %' : ' ₽'}` : ''
  const avg = p.avg_margin === null ? undefined : Number(p.avg_margin) < 0 ? 'bad' : Number(p.avg_margin) < 10 ? undefined : 'ok'
  return (
    <div className="mx-auto max-w-7xl">
      <BackLink href="/dashboard/products/promotions" label="Акции" testid="promo-back" />
      {/* 10.27c — как страница акции в Ozon: заголовок с датами, сводка, вкладки со счётчиками, поиск, таблица */}
      <div className="mt-2">
        <PageHeader
          title={p.title}
          titleTestid="promo-title"
          refresh={<SyncRefresh kinds={['promotions']} />}
          description={
            <span data-testid="promo-title-sub">
              {fmtDate(p.date_from)} — {fmtDate(p.date_to)}
              {discount}
              {p.freeze_date && !p.is_frozen && ` · заморозка ${fmtDate(p.freeze_date)}`}
            </span>
          }
          actions={
            <>
              <span className="flex flex-wrap gap-1">
                {p.urgent && <Badge tone="bad">СРОЧНО — заморозка {fmtDate(p.freeze_date)}</Badge>}
                {p.is_participating ? <Badge tone="ok">Участвую</Badge> : <Badge tone="muted">Не участвую</Badge>}
                {p.whole_stock && <Badge tone="warn">весь остаток</Badge>}
                {p.is_frozen && <Badge tone="muted">заморожена</Badge>}
              </span>
              {/* условия акции (9.2a): 2–3 главных — плашками, остальное — в панели справа */}
              <TermChips terms={p.highlights ?? []} skip={['whole_stock', 'frozen', 'freeze']} />
              <TermsButton onClick={() => setTermsOpen(true)} />
              <button
                type="button"
                onClick={exportXlsx}
                disabled={exporting}
                className={buttonClass('secondary', 'sm')}
                title="Все товары акции и кандидаты с ценами, минимальной ценой для участия, маржой и прибылью"
                data-testid="promo-export"
              >
                {exporting ? 'Готовим…' : 'Скачать Excel'}
              </button>
            </>
          }
        />
      </div>

      <div className="space-y-4">
        <StatGrid testid="promo-summary">
          <Stat label="Участвует" value={String(p.products_active)} hint={p.auto_added ? `из них авто: ${p.auto_added}` : 'ваших товаров'} />
          <Stat label="Средняя маржа" value={pctText(p.avg_margin)} tone={avg} hint={p.no_margin ? `без маржи: ${p.no_margin}` : 'по калькулятору цены'} />
          <Stat label="Ниже минимальной" value={String(p.loss)} tone={p.loss ? 'bad' : undefined} hint="каждая продажа в минус" />
          <Stat label="Можно добавить" value={String(p.candidates)} hint="Ozon предлагает" />
        </StatGrid>

        {p.loss > 0 && (
          <p className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-bad/10 px-3 py-2 text-sm text-bad" data-testid="promo-below-min">
            <span>
              <b>
                {p.loss} {p.loss === 1 ? 'товар' : 'товара'} ниже минимальной цены
              </b>{' '}
              — каждая продажа в минус: уберите из акции или поднимите свою цену.
            </span>
            {tab !== 'negative' && (
              <button type="button" onClick={() => setTab('negative')} className="font-medium underline">
                Показать
              </button>
            )}
          </p>
        )}
        {p.whole_stock_warning && <p className="rounded-lg bg-warn/10 px-3 py-2 text-sm text-warn">{p.whole_stock_warning}</p>}
        {frozenText && <p className="rounded-lg bg-soft px-3 py-2 text-sm text-muted">{frozenText}</p>}
        {done && (
          <p className="rounded-lg bg-ok/10 px-3 py-2 text-sm text-ok" data-testid="promo-done">
            {done}
          </p>
        )}
        <FormError message={error} />

        <section className="rounded-xl border border-line bg-card shadow-card">
          <div className="px-4 pt-2">
            <Tabs
              label="Товары акции"
              value={tab}
              onChange={setTab}
              items={[
                { value: 'all' as PromoView, label: 'Все', count: data.items.length, title: 'все ваши товары в акции и те, что можно добавить' },
                ...promoTabs(low)
                  .filter((t) => t.value !== 'none' || counts.none > 0)
                  .map((t) => ({ value: t.value, label: t.label, count: counts[t.value], title: t.hint, tone: t.value === 'negative' ? ('bad' as const) : undefined })),
              ]}
              itemTestid={(t) => `promo-tab-${t}`}
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 px-4 py-3">
            <SearchBox value={search} onChange={setSearch} placeholder="Название, артикул, SKU" testid="promo-product-search" className="w-full sm:w-72" />
            <span className="ml-auto flex items-center gap-1.5 text-xs text-muted">
              Какие цены в таблице
              <HelpTip label="Какие цены в таблице и как считается прибыль" testid="promo-prices-help">
                <PricesHelp lowPct={lowPct} />
              </HelpTip>
            </span>
          </div>
          {rows.length === 0 ? (
            <p className="border-t border-line px-4 py-6 text-center text-sm text-muted">
              {q
                ? 'Ничего не нашлось — проверьте артикул или название.'
                : tab === 'candidates'
                  ? 'Ozon сейчас не предлагает добавить в эту акцию другие ваши товары.'
                  : tab === 'all'
                    ? 'В этой акции пока нет ваших товаров, и Ozon не предлагает их добавить.'
                    : 'Таких товаров в акции нет.'}
            </p>
          ) : (
            <div className="overflow-x-auto border-t border-line">
              <table className="w-full min-w-[72rem] text-[13px]" data-testid="promo-table">
                <thead className="bg-soft/60 text-left text-xs text-muted">
                  <tr>
                    <SortTh {...th('offer')} kind="text" className="px-3 py-2.5 font-medium">
                      Товар
                    </SortTh>
                    <SortTh
                      {...th('price')}
                      align="right"
                      className="px-3 py-2.5 font-medium"
                      title={
                        tab === 'candidates'
                          ? 'Максимальная цена, по которой Ozon примет товар в акцию; под ней — ваша цена без акции'
                          : `Цена товара в акции; под ней — ваша цена без акции и скидка${tab === 'all' ? '. У товаров, которые можно добавить, — цена входа: «до …»' : ''}`
                      }
                      sub={<span className="text-[11px]">ваша цена · скидка</span>}
                    >
                      {tab === 'candidates' ? 'Цена входа' : 'Цена в акции'}
                    </SortTh>
                    <SortTh
                      {...th('customer')}
                      align="right"
                      className="px-3 py-2.5 font-medium"
                      help={<CustomerPriceHelp />}
                      helpLabel={HELP_LABEL}
                      sub={<span className="text-[11px]">на сайте · СПП</span>}
                    >
                      {CUSTOMER_PRICE_LABEL}
                    </SortTh>
                    <SortTh
                      {...th('other')}
                      className="px-3 py-2.5 font-medium"
                      title="В каких ещё идущих акциях товар уже участвует: цена там, до какого дня акция; дешевле, чем здесь, — жёлтым. Сортировка — по самой низкой цене там"
                      sub={<span className="text-[11px]">цена · до какого дня</span>}
                    >
                      Есть в других акциях
                    </SortTh>
                    <SortTh
                      {...th('breakeven')}
                      align="right"
                      className="px-3 py-2.5 font-medium"
                      title="Калькулятор цены: ниже — каждая продажа в минус; под ней — цена с вашей целевой маржой"
                      sub={<span className="text-[11px]">целевая</span>}
                    >
                      Мин. для участия
                    </SortTh>
                    <SortTh {...th('min')} align="right" className="px-3 py-2.5 font-medium" title="Минимальная цена, которую вы задали в Ozon: ниже неё Ozon цену в акциях не опустит">
                      Мин. в Ozon
                    </SortTh>
                    <SortTh {...th('stock')} align="right" className="px-3 py-2.5 font-medium" sub={<span className="text-[11px]">в акции</span>}>
                      Остаток
                    </SortTh>
                    <SortTh
                      {...th('margin')}
                      align="right"
                      className="px-3 py-2.5 font-medium"
                      title="Калькулятор цены при цене в акции: с комиссией, логистикой, рекламой, доп. расходами и налогами"
                      sub={<span className="text-[11px]">прибыль с 1 шт.</span>}
                    >
                      Маржа в акции
                    </SortTh>
                    <th className="px-3 py-2.5" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <Row key={r.product.id} r={r} wholeStock={p.whole_stock} frozen={p.is_frozen} onAction={(mode) => setAction({ row: r, mode })} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {data.margin_note && <p className="border-t border-line px-4 py-2 text-xs text-faint">{data.margin_note}</p>}
        </section>
        <PromotionResultsBlock promotionId={p.id} />
      </div>

      {action && (
        <PromoActionModal
          promotionId={p.id}
          promotionTitle={p.title}
          product={action.row.product}
          mode={action.mode}
          onClose={() => setAction(null)}
          onDone={(message) => {
            setAction(null)
            setDone(message)
            load()
          }}
        />
      )}
      {termsOpen && <PromoTermsPanel promotionId={p.id} onClose={() => setTermsOpen(false)} />}
    </div>
  )
}

/** «Уже участвует»: все другие идущие акции товара — цена там (дешевле, чем здесь, — жёлтым: покупатель увидит ту
 * цену), до какого дня акция и заморожена ли. По ним видно, где товар в цикле акций и когда освободится. */
function OtherPromos({ items }: { items: OtherPromotion[] }) {
  if (items.length === 0) return <span className="text-faint">нет</span>
  return (
    <ul className="space-y-1" data-testid="promo-other">
      {items.map((o) => (
        <li key={o.id} className="max-w-[15rem]" data-testid={o.cheaper ? 'promo-other-cheaper' : undefined}>
          <div className="flex items-baseline gap-1.5">
            <Link href={`/dashboard/products/promotions/${o.id}`} className={`truncate hover:underline ${o.cheaper ? 'text-warn' : 'hover:text-accent'}`} title={o.title}>
              {o.title}
            </Link>
            <span className={`shrink-0 tabular-nums ${o.cheaper ? 'font-medium text-warn' : ''}`}>{o.action_price ? rub(o.action_price) : '—'}</span>
          </div>
          <div className="text-[11px] text-faint">
            {o.cheaper && <span className="text-warn">дешевле, чем здесь · </span>}
            {o.date_to ? `до ${fmtDate(o.date_to)}` : 'без даты окончания'}
            {o.is_frozen && ' · заморожена'}
          </div>
        </li>
      ))}
    </ul>
  )
}

/** Какие цены в таблице — словами (правка владельца 06.11: «непонятно, какие цены показаны»); 10.27c — в подсказке «?». */
function PricesHelp({ lowPct }: { lowPct: string }) {
  return (
    <span className="block space-y-1.5">
      <span className="block"><b className="text-fg">Ваша цена</b> — цена товара в Ozon без акции.</span>
      <span className="block"><b className="text-fg">Цена в акции</b> — по ней купят во время акции; от неё считаются комиссия, логистика, маржа и прибыль.</span>
      <span className="block"><b className="text-fg">Цена входа</b> (у кандидатов) — самая высокая цена, по которой Ozon примет товар в акцию.</span>
      <span className="block"><b className="text-fg">Мин. для участия</b> — без прибыли и без убытка (себестоимость, комиссия, логистика, реклама, налоги); под ней — целевая с вашей маржой.</span>
      <span className="block"><b className="text-fg">Мин. в Ozon</b> — ваша минимальная цена в Ozon: ниже неё Ozon цену в акциях не опустит.</span>
      <span className="block"><b className="text-fg">Есть в других акциях</b> — цена там и до какого дня; жёлтым — дешевле, чем здесь.</span>
      <span className="block">Выгодные — маржа от {lowPct}, невыгодные — от 0 до {lowPct}, убыточные — ниже нуля. Добавить и убрать товар — только после подтверждения, всё пишется в журнал.</span>
    </span>
  )
}

function Row({ r, wholeStock, frozen, onAction }: { r: PromoProductRow; wholeStock: boolean; frozen: boolean; onAction: (mode: 'join' | 'leave') => void }) {
  const td = 'whitespace-nowrap px-3 py-2 text-right tabular-nums'
  const price = r.is_active ? r.action_price : r.max_action_price ?? r.action_price
  return (
    <tr
      className={r.below_breakeven ? 'bg-bad/5' : undefined}
      data-testid="promo-product"
      data-below={r.below_breakeven ? 'true' : undefined}
    >
      <td className="max-w-[16rem] px-3 py-2">
        <Link href={`/dashboard/products/${r.product.id}`} className="block min-w-0 font-medium hover:text-accent">
          <CopyText value={r.product.offer_id} label="артикул" />
        </Link>
        <div className="flex items-center gap-1.5 text-xs text-faint">
          {r.product.name && <CopyText value={r.product.name} label="название" className="min-w-0" />}
          {r.added_automatically && <Badge tone="warn">авто</Badge>}
        </div>
      </td>
      <td className={td} data-testid="promo-price">
        <span className="font-medium">{r.is_active ? rub(price) : `до ${rub(price)}`}</span>
        <div className="text-xs text-faint">
          ваша {rub(r.price)}
          {r.discount_pct !== null && r.is_active && ` · −${r.discount_pct} %`}
        </div>
      </td>
      <td className={td} data-testid="promo-customer-price">
        <CustomerPrice r={r} />
      </td>
      <td className="px-3 py-2 align-top text-xs" data-testid="promo-other-cell">
        <OtherPromos items={r.other_promotions ?? []} />
      </td>
      <td className={`${td} ${r.below_breakeven ? 'font-semibold text-bad' : ''}`} data-testid="promo-breakeven">
        {r.breakeven_price === null ? <span className="text-muted">нет данных</span> : rub(r.breakeven_price)}
        {r.below_breakeven && price && r.breakeven_price ? (
          <div className="text-xs font-normal">ниже на {rub(String(Number(r.breakeven_price) - Number(price)))}</div>
        ) : (
          r.target_price && <div className="text-xs text-faint">целевая {rub(r.target_price)}</div>
        )}
      </td>
      <td className={`${td} ${r.below_min_price ? 'text-bad' : 'text-muted'}`} title={r.below_min_price ? 'Цена в акции ниже минимальной в Ozon' : undefined}>
        {rub(r.min_price)}
      </td>
      <td className={td}>
        {r.stock_on_hand}
        {wholeStock && r.is_active && r.stock_on_hand > 0 && (
          <div className={`text-xs ${r.whole_stock_profit !== null && Number(r.whole_stock_profit) < 0 ? 'text-bad' : 'text-warn'}`} data-testid="promo-whole-stock">
            может уйти весь
            {r.whole_stock_profit !== null && `: ${Number(r.whole_stock_profit) < 0 ? 'убыток' : 'прибыль'} ${rub(String(Math.abs(Number(r.whole_stock_profit))))}`}
          </div>
        )}
        {!wholeStock && r.is_active && r.stock !== null && <div className="text-xs text-faint">в акции {r.stock}</div>}
      </td>
      <td className={`${td} font-medium ${r.margin_level ? MARGIN_TEXT[r.margin_level] : 'text-muted'}`} data-testid="promo-margin">
        {pctText(r.margin_in_promo)}
        {r.unit_profit !== null && <div className="text-xs font-normal">{rub(r.unit_profit)} с шт.</div>}
      </td>
      <td className="px-3 py-2 text-right">
        {r.is_active ? (
          <button
            type="button"
            onClick={() => onAction('leave')}
            disabled={frozen}
            title={frozen ? 'Акция заморожена — список товаров не поменять' : undefined}
            className={`${buttonClass('secondary', 'sm')} hover:border-bad hover:text-bad`}
            data-testid="promo-leave"
          >
            Убрать
          </button>
        ) : (
          <button
            type="button"
            onClick={() => onAction('join')}
            disabled={frozen}
            title={frozen ? 'Акция заморожена — список товаров не поменять' : undefined}
            className={buttonClass('primary', 'sm')}
            data-testid="promo-join"
          >
            Добавить
          </button>
        )}
      </td>
    </tr>
  )
}
