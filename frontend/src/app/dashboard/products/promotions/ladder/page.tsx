'use client'
// «Товары → Акции → Рекомендуемые акции» — лесенка акций (шаг 9.2, docs/PROMO_LADDER.md).
// Без ?product — товары по быстрым вкладкам; с ?product=<id> — конструктор товара: пороги, акции и ступени, лента цены
// покупателя по дням, «Что сделать» с отправкой через предпросмотр. Сервис только предлагает, отправляет владелец.
import Link from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { Suspense, useCallback, useEffect, useMemo, useState } from 'react'

import { FormError } from '@/components/AuthForm'
import { BackLink } from '@/components/back-link'
import { CopyText } from '@/components/copy'
import { SearchBox } from '@/components/filters'
import { LimitOverviewList, LimitProduct } from '@/components/limit-price'
import { LadderSettingsForm, SendModal } from '@/components/promo-ladder'
import { PromoTermsPanel, TermChips, TermsButton } from '@/components/promo-terms'
import { pctText, rub } from '@/components/reports'
import { DATA_UPDATED, SyncRefresh } from '@/components/sync'
import { SortTh, useSort } from '@/components/table'
import { Badge, Button, EmptyState, HelpTip, PageHeader, Panel, QuickTabs, Skeleton, Stat, StatGrid, Sub, Tabs } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import {
  BINDING,
  FLOOR_BY,
  LADDER_HREF,
  STEP_STATUS,
  fmtDayMsk,
  fmtEndDayMsk,
  fmtIsoDay,
  fmtMsk,
  type ActionItem,
  type History,
  type Overview,
  type OverviewRow,
  type OverviewTab,
  type Plan,
  type Step,
  type Todo,
} from '@/lib/promo-ladder'
import type { PromoTerm } from '@/lib/promotions'
import type { SyncStatus } from '@/lib/sync'
import { useReturnState } from '@/lib/return-to'

type Choice = { promotion_id: string; order: number | null; price: string | null; days: number | null }
const PROMOTIONS = '/dashboard/products/promotions'

export default function LadderPage() {
  return (
    <Suspense>
      <Ladder />
    </Suspense>
  )
}

function Ladder() {
  const params = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const product = params.get('product')
  const settings = params.get('settings') === '1'
  // 9.2b: бустинги (одна цена товара на все) — вкладка по умолчанию; лесенка 9.2 — акции со своей ценой
  const own = params.get('tab') === 'own'
  const [counts, setCounts] = useState<{ common: number | null; own: number | null }>({ common: null, own: null })
  const onCounts = useCallback((common: number, mine: number) => setCounts({ common, own: mine }), [])
  const setQuery = (q: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString())
    Object.entries(q).forEach(([k, v]) => (v === null ? next.delete(k) : next.set(k, v)))
    const s = next.toString()
    router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false })
  }
  const [reload, setReload] = useState(0)
  useEffect(() => {
    const on = () => setReload((n) => n + 1)
    window.addEventListener(DATA_UPDATED, on)
    return () => window.removeEventListener(DATA_UPDATED, on)
  }, [])

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title="Рекомендуемые акции"
        description="Какую цену ставить и когда её менять, чтобы товар был в выгодных акциях. Сервис предлагает, в Ozon уходит только то, что вы отправите кнопкой."
        refresh={<SyncRefresh kinds={['promotions', 'products']} />}
        actions={
          <Button size="sm" onClick={() => setQuery({ settings: settings ? null : '1' })} aria-pressed={settings} data-testid="ladder-settings-toggle">
            Настройки лесенки
          </Button>
        }
      >
        <div data-nav-menu>
          <Tabs
            label="Акции"
            value="ladder"
            onChange={(t) => router.push(t === 'ladder' ? LADDER_HREF : t === 'all' ? PROMOTIONS : `${PROMOTIONS}?tab=${t}`)}
            items={[
              { value: 'all', label: 'Список акций' },
              { value: 'auto', label: 'Добавлены автоматически' },
              { value: 'history', label: 'История участия' },
              { value: 'ladder', label: 'Рекомендуемые акции' },
            ]}
            itemTestid={(t) => `tab-${t}`}
          />
        </div>
      </PageHeader>
      <div className="space-y-4">
        <Tabs
          label="Вид цены в акции"
          value={own ? 'own' : 'common'}
          onChange={(t) => setQuery({ tab: t === 'own' ? 'own' : null, product: null })}
          items={[
            { value: 'common', label: 'Общая цена', count: counts.common, title: '«Эластичный» и «Максимальные бустинги»: у товара одна цена на все акции' },
            { value: 'own', label: 'Своя цена', count: counts.own, title: '«Распродажа стока» и другие акции, где цена задаётся отдельно' },
          ]}
          testid="price-kind"
          itemTestid={(t) => `kind-${t}`}
        />
        {settings && (
          <Panel title="Настройки лесенки" description="Для всех товаров магазина. Изменили — сохранённые планы помечаются «устарел», их нужно пересчитать." testid="ladder-settings-panel">
            <LadderSettingsForm onSaved={() => setReload((n) => n + 1)} />
          </Panel>
        )}
        {/* список остаётся на странице, пока открыт товар: вернулись — поиск, вкладка и сортировка те же */}
        <div hidden={own || !!product}>
          <LimitOverviewList reload={reload} away={own || !!product} onCounts={onCounts} />
        </div>
        {own ? (
          product ? <ProductLadder id={product} reload={reload} /> : <OverviewList reload={reload} onCounts={onCounts} />
        ) : (
          product && <LimitProduct key={product} id={product} reload={reload} />
        )}
      </div>
    </div>
  )
}

// ---------- список товаров ----------

const TAB_ITEMS: { value: OverviewTab; label: string; tone?: 'bad' | 'warn'; title: string }[] = [
  { value: 'all', label: 'Все', title: 'Товары с акциями или лесенкой' },
  { value: 'due', label: 'Пора действовать', tone: 'bad', title: 'Есть действие, которое можно отправить сейчас' },
  { value: 'active', label: 'В лесенке', title: 'Сохранён план лесенки' },
  { value: 'can_start', label: 'Можно начать', title: 'Лесенки нет, но есть подходящие акции' },
  { value: 'stale', label: 'План устарел', tone: 'warn', title: 'Данные изменились — план нужно пересчитать' },
  { value: 'raise', label: 'Подъём цены', tone: 'warn', title: 'Без акций товар ниже границы — плавный подъём цены' },
]

function inTab(r: OverviewRow, tab: OverviewTab): boolean {
  if (tab === 'due') return r.ready > 0 && (r.has_ladder || r.raising)
  if (tab === 'active') return r.has_ladder
  if (tab === 'can_start') return r.can_start
  if (tab === 'stale') return r.stale
  if (tab === 'raise') return r.raising
  return true
}

const SORT_BY = {
  name: (r: OverviewRow) => (r.product.name || r.product.offer_id).toLowerCase(),
  price: (r: OverviewRow) => (r.price === null ? null : Number(r.price)),
  anchor: (r: OverviewRow) => (r.anchor === null ? null : Number(r.anchor)),
  ready: (r: OverviewRow) => r.ready,
  next: (r: OverviewRow) => {
    const t = r.next
    const at = t && (t.due_at || t.best_before || t.deadline)
    return at ? new Date(at).getTime() : null
  },
}

function OverviewList({ reload, onCounts }: { reload: number; onCounts: (common: number, own: number) => void }) {
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useReturnState<OverviewTab>('ladder.tab', 'all')
  const [search, setSearch] = useReturnState('ladder.search', '')

  useEffect(() => {
    api
      .get<Overview>('/promo-ladder', { params: { tab: 'all' } })
      .then((r) => {
        setData(r.data)
        onCounts(r.data.common_count, r.data.own_count)
      })
      .catch((err) => setError(errorMessage(err)))
  }, [reload, onCounts])

  const q = search.trim().toLowerCase()
  const shown = useMemo(
    () =>
      (data?.items ?? []).filter(
        (r) =>
          inTab(r, tab) &&
          (!q || r.product.offer_id.toLowerCase().includes(q) || (r.product.name ?? '').toLowerCase().includes(q) || String(r.product.ozon_sku ?? '') === q),
      ),
    [data, tab, q],
  )
  const { rows, th } = useSort(shown, SORT_BY)

  if (error) return <FormError message={error} />
  if (!data) return <Skeleton className="h-64" />
  if (data.items.length === 0)
    return (
      <Panel>
        <EmptyState title="Пока не с чем строить лесенку" testid="ladder-empty">
          Здесь — акции, где цена задаётся отдельно от цены товара, например «Распродажа стока». Таких сейчас нет; бустинги — во
          вкладке «Общая цена».
        </EmptyState>
      </Panel>
    )
  return (
    <Panel flush testid="ladder-overview">
      <div className="flex flex-wrap items-center gap-2 px-5 pt-4">
        <SearchBox value={search} onChange={setSearch} placeholder="Артикул, название, SKU" testid="ladder-search" className="w-full sm:w-64" />
        <QuickTabs
          label="Какие товары показать"
          value={tab}
          onChange={setTab}
          items={TAB_ITEMS.map((t) => ({ ...t, count: data.counts[t.value] }))}
          itemTestid={(t) => `ladder-tab-${t}`}
        />
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[46rem] text-sm">
          <thead className="border-y border-line bg-soft text-left text-xs text-muted">
            <tr>
              <SortTh kind="text" {...th('name')}>Товар</SortTh>
              <SortTh align="right" sub="без скидок" {...th('price')}>Цена</SortTh>
              <SortTh align="right" sub="целевая + запас" {...th('anchor')}>Цель якоря</SortTh>
              <th className="px-3 py-2">Лесенка</th>
              <SortTh align="right" {...th('ready')}>Можно отправить</SortTh>
              <SortTh kind="date" {...th('next')}>Ближайшее действие</SortTh>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((r) => (
              <OverviewLine key={r.product.id} r={r} />
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <p className="px-5 py-6 text-sm text-muted">В этой вкладке товаров нет.</p>}
      </div>
    </Panel>
  )
}

function OverviewLine({ r }: { r: OverviewRow }) {
  const href = `${LADDER_HREF}?tab=own&product=${r.product.id}`
  const t = r.next
  return (
    <tr className="align-top hover:bg-soft/60" data-testid="ladder-row">
      <td className="max-w-[18rem] px-3 py-2">
        <Link href={href} className="font-medium hover:text-accent" data-testid="ladder-row-link">
          {r.product.name || r.product.offer_id}
        </Link>
        <CopyText value={r.product.offer_id} label="артикул" className="text-xs text-muted" />
      </td>
      <td className="px-3 py-2 text-right tabular-nums">{rub(r.price)}</td>
      <td className="px-3 py-2 text-right tabular-nums">{rub(r.anchor)}</td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap gap-1">
          {r.has_ladder ? <Badge tone="accent">версия {r.version_no}, ступеней {r.steps}</Badge> : r.can_start ? <Badge tone="muted">можно начать</Badge> : null}
          {r.stale && <Badge tone="warn">план устарел</Badge>}
          {r.raising && <Badge tone="warn">подъём цены</Badge>}
          {r.problem && <span className="text-xs text-muted">{r.problem}</span>}
        </div>
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        {r.ready > 0 ? <Badge tone={r.urgent > 0 ? 'bad' : 'accent'}>{r.ready}</Badge> : <span className="text-muted">—</span>}
      </td>
      <td className="max-w-[20rem] px-3 py-2">
        {t ? (
          <>
            <div>{t.title}</div>
            <div className="text-xs text-muted">{whenText(t)}</div>
          </>
        ) : (
          <span className="text-muted">—</span>
        )}
      </td>
    </tr>
  )
}

/** Вход или снижение цены ступени, день которой ещё не наступил: отправить можно, но раньше очереди. */
const isEarly = (t: Todo) => (t.kind === 'join' || t.kind === 'update') && !t.ready && !!t.enter_from

/** Откуда цена покупателя: цены в акциях не ниже цены без скидок — акции её не снижают (правка 17.12). */
function nowHint(plan: Plan): string {
  const live = plan.promos.filter((p) => p.participating && p.current_price !== null).map((p) => Number(p.current_price))
  if (plan.price !== null && live.length > 0 && Math.min(...live) >= Number(plan.price))
    return `цена без скидок: в акциях ${rub(String(Math.min(...live)))} — не ниже неё, акции цену не снижают`
  return 'самая низкая из идущих акций'
}

function whenText(t: Todo): string {
  if (t.kind === 'raise') return t.ready ? `шаг ${t.step_no} из ${t.steps_total} — можно сейчас` : `шаг ${t.step_no} из ${t.steps_total} — не раньше ${fmtMsk(t.due_at)}`
  const parts = []
  if (t.kind === 'join') {
    // очередь лесенки (правка 09.12): с какого дня входить — и до какого момента ещё можно
    parts.push(`войти: ${t.enter_day ? fmtIsoDay(t.enter_day) : 'можно сейчас'}${t.exit_day ? ` · выйти: ${fmtIsoDay(t.exit_day)}` : ''}`)
    if (t.best_before) parts.push(`начнётся сама ${fmtDayMsk(t.best_before)}`)
    return parts.join(' · ')
  }
  // правка 17.12: снизить цену ступени — в её день; поднять до очереди — сейчас
  if (t.kind === 'update' && t.enter_day) return `изменить: ${fmtIsoDay(t.enter_day)}${t.exit_day ? ` · выйти: ${fmtIsoDay(t.exit_day)}` : ''}`
  if (t.hold) return 'сейчас — дешевле идущей ступени'
  if (t.best_before) parts.push(`лучше до ${fmtMsk(t.best_before)}`)
  if (t.deadline) parts.push(`${t.kind === 'wait' ? 'до' : 'крайний срок'} ${fmtMsk(t.deadline)}`)
  return parts.join(' · ') || 'без срока'
}

// ---------- конструктор товара ----------

function choicesOf(plan: Plan): Choice[] {
  return plan.steps.map((s) => ({ promotion_id: s.promotion_id, order: s.order, price: s.owner_price, days: s.days }))
}

function ProductLadder({ id, reload }: { id: string; reload: number }) {
  const [plan, setPlan] = useState<Plan | null>(null)
  const [choices, setChoices] = useState<Choice[] | null>(null)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [send, setSend] = useState<ActionItem[] | null>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())

  const load = useCallback(async () => {
    setError(null)
    try {
      const r = await api.get<Plan>(`/promo-ladder/products/${id}`)
      setPlan(r.data)
      setChoices(choicesOf(r.data))
      setDirty(false)
      setPicked(new Set())
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [id])
  useEffect(() => {
    load()
  }, [load, reload])

  const recalc = async (next: Choice[]) => {
    setChoices(next)
    setDirty(true)
    setBusy(true)
    setError(null)
    try {
      setPlan((await api.post<Plan>(`/promo-ladder/products/${id}/calculate`, { steps: next })).data)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  const save = async () => {
    if (!choices) return
    setBusy(true)
    setError(null)
    try {
      const r = await api.post<Plan>(`/promo-ladder/products/${id}/save`, { steps: choices })
      setPlan(r.data)
      setChoices(choicesOf(r.data))
      setDirty(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  const close = async () => {
    if (!window.confirm('Закрыть лесенку товара? В Ozon ничего не изменится; история планов останется.')) return
    setBusy(true)
    try {
      await api.post(`/promo-ladder/products/${id}/close`, {})
      await load()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  if (error && !plan) return <FormError message={error} />
  if (!plan || !choices) return <Skeleton className="h-96" />
  const th = plan.thresholds
  const titles = Object.fromEntries(plan.promos.map((p) => [p.promotion_id, p.title]))
  const key = (t: Todo) => `${t.kind}:${t.promotion_id ?? ''}`
  const planKeys = new Set(plan.steps.map((s) => s.promotion_id))
  const needsSave = dirty || !plan.has_ladder
  // вход раньше дня ступени — можно (решение владельца 09.12): в предпросмотре — предупреждение, что лесенка сократится
  const canPick = (t: Todo) =>
    t.sendable && (t.ready || isEarly(t)) && !(t.promotion_id && planKeys.has(t.promotion_id) && (needsSave || plan.stale.length > 0))

  return (
    <div className="space-y-4" data-testid="ladder-product">
      <BackLink href={`${LADDER_HREF}?tab=own`} label="Своя цена" testid="ladder-back" />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold" data-testid="ladder-product-name">
            {plan.product.name || plan.product.offer_id}
          </h2>
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
            <CopyText value={plan.product.offer_id} label="артикул" inline />
            <Link href={`/dashboard/products/${plan.product.id}`} className="hover:text-accent">
              Статистика товара →
            </Link>
            {plan.common_count > 0 && (
              <Link href={`${LADDER_HREF}?product=${plan.product.id}`} className="hover:text-accent" data-testid="ladder-to-common">
                Бустинги с общей ценой: {plan.common_count} →
              </Link>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {plan.has_ladder && !dirty ? (
            <Badge tone="accent">План сохранён · версия {plan.version_no} · {fmtMsk(plan.saved_at)}</Badge>
          ) : (
            <Badge tone="muted">{dirty ? 'Есть несохранённые правки' : 'Рекомендация сервиса — не сохранена'}</Badge>
          )}
          <Button variant="primary" size="sm" onClick={save} disabled={busy || choices.length === 0} data-testid="ladder-save">
            {plan.has_ladder ? (plan.stale.length && !dirty ? 'Пересчитать и сохранить' : 'Сохранить план') : 'Начать лесенку'}
          </Button>
          {dirty && (
            <Button size="sm" onClick={load} disabled={busy}>
              Отменить правки
            </Button>
          )}
          {plan.has_ladder && (
            <Button size="sm" variant="ghost" onClick={close} disabled={busy} data-testid="ladder-close">
              Закрыть лесенку
            </Button>
          )}
        </div>
      </div>
      <FormError message={error} />

      {plan.stale.length > 0 && !dirty && (
        <div className="rounded-xl border border-warn/40 bg-warn/5 p-4 text-sm" data-testid="ladder-stale">
          <div className="font-medium text-warn">План устарел — пересчитайте и сохраните, иначе ступени плана не отправить</div>
          <ul className="mt-1 list-disc pl-5 text-muted">
            {plan.stale.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </div>
      )}

      {th && (
        <StatGrid testid="ladder-thresholds">
          <Stat label="Цена без скидок" value={rub(plan.price)} hint={plan.old_price ? `зачёркнутая ${rub(plan.old_price)}` : 'зачёркнутой нет'} />
          <Stat label="Покупатель видит сейчас" value={rub(plan.now_price)} hint={nowHint(plan)} />
          <Stat
            label="Цель якоря"
            value={rub(th.anchor)}
            hint={`целевая ${rub(th.target)} + ${Number(plan.settings.anchor_pct)} %`}
            help="Первая акция цикла встаёт на эту цену, если Ozon разрешает; если нет — на максимальную, которую разрешает."
          />
          <Stat
            label="Нижняя граница"
            value={rub(th.floor)}
            hint={FLOOR_BY[th.floor_by]}
            help={`Ниже ступень нельзя. Без убытка — ${rub(th.breakeven)}.`}
          />
        </StatGrid>
      )}
      {plan.problem && (
        <Panel>
          <EmptyState title="Лесенку не построить" testid="ladder-problem">
            {plan.problem}
          </EmptyState>
        </Panel>
      )}

      {th && <TodoPanel plan={plan} picked={picked} setPicked={setPicked} canPick={canPick} keyOf={key} needsSave={needsSave} onSend={setSend} />}
      {th && <StepsPanel plan={plan} choices={choices} busy={busy} onChange={recalc} />}
      {plan.timeline.length > 0 && <TimelinePanel plan={plan} titles={titles} />}
      <HistoryPanel id={id} reload={reload} />

      {send && (
        <SendModal
          items={send}
          onClose={() => setSend(null)}
          onDone={() => {
            setSend(null)
            load()
          }}
        />
      )}
    </div>
  )
}

// ---------- «Что сделать» ----------

const KIND_BADGE: Record<Todo['kind'], string> = {
  join: 'войти',
  update: 'цена в акции',
  leave: 'выйти',
  cabinet: 'в кабинете Ozon',
  wait: 'ждать',
  raise: 'подъём цены',
}

type Mark = { state: 'checking' | 'done' | 'no'; text: string }
type DoneResult = { done: boolean; message: string; sync: string[]; sync_note: string | null }

/** «Уже сделал в Ozon»: ждём, пока загрузятся акции (или цены), и перечитываем страницу — сделанное уходит из списка
 *  (правка владельца 10.12.2026). Не дождались за 3 минуты — остаётся подпись «засчитано», данные подтянет «Обновить». */
function waitSync(kinds: string[], since: number) {
  let tries = 0
  const tick = async () => {
    tries += 1
    try {
      const s = (await api.get<SyncStatus>('/sync/status')).data
      const mine = s.kinds.filter((k) => kinds.includes(k.kind))
      const ready = mine.length > 0 && mine.every((k) => !k.running && k.last_success_at && Date.parse(k.last_success_at) >= since)
      if (ready) {
        window.dispatchEvent(new Event(DATA_UPDATED))
        return
      }
    } catch {
      // нет связи — попробуем ещё раз
    }
    if (tries < 60) window.setTimeout(tick, 3000)
  }
  window.setTimeout(tick, 2000)
}

function TodoPanel({ plan, picked, setPicked, canPick, keyOf, needsSave, onSend }: {
  plan: Plan
  picked: Set<string>
  setPicked: (s: Set<string>) => void
  canPick: (t: Todo) => boolean
  keyOf: (t: Todo) => string
  needsSave: boolean
  onSend: (items: ActionItem[]) => void
}) {
  const ready = plan.todo.filter(canPick)
  const toggle = (k: string) => {
    const next = new Set(picked)
    if (next.has(k)) next.delete(k)
    else next.add(k)
    setPicked(next)
  }
  const send = (list: Todo[]) =>
    onSend(list.map((t) => ({ product_id: plan.product.id, kind: t.kind, promotion_id: t.promotion_id })))
  const [marks, setMarks] = useState<Record<string, Mark>>({})
  const markDone = async (t: Todo) => {
    const k = keyOf(t)
    setMarks((m) => ({ ...m, [k]: { state: 'checking', text: 'Проверяем в Ozon…' } }))
    const since = Date.now()
    try {
      const r = await api.post<DoneResult>('/promo-ladder/actions/done', {
        product_id: plan.product.id,
        kind: t.kind,
        promotion_id: t.promotion_id,
      })
      const d = r.data
      if (!d.done) {
        setMarks((m) => ({ ...m, [k]: { state: 'no', text: d.message } }))
        return
      }
      const tail = d.sync_note
        ? ` Загрузить данные не вышло: ${d.sync_note} Нажмите «Обновить» вверху страницы позже.`
        : ' Загружаем данные из Ozon — действие пропадёт из списка само.'
      setMarks((m) => ({ ...m, [k]: { state: 'done', text: `Засчитано. ${d.message}${tail}` } }))
      if (!d.sync_note) waitSync(d.sync, since)
    } catch (err) {
      setMarks((m) => ({ ...m, [k]: { state: 'no', text: errorMessage(err) } }))
    }
  }
  return (
    <Panel
      title="Что сделать"
      description={`Делайте по порядку номеров. Покупатель видит самую низкую цену из акций, поэтому следующая акция входит, когда предыдущая продержалась ${plan.settings.hold_days} дн. Отправка — через проверку со свежими данными Ozon и подтверждение; каждое действие уходит один раз.`}
      action={
        ready.length > 0 && (
          <Button
            variant="primary"
            size="sm"
            disabled={picked.size === 0}
            onClick={() => send(plan.todo.filter((t) => picked.has(keyOf(t))))}
            data-testid="ladder-send-picked"
          >
            Отправить выбранные{picked.size > 0 ? ` (${picked.size})` : ''}
          </Button>
        )
      }
      testid="ladder-todo"
    >
      {needsSave && plan.todo.some((t) => t.promotion_id && plan.steps.some((s) => s.promotion_id === t.promotion_id)) && (
        <p className="mb-3 text-sm text-warn">Ступени плана отправляются по сохранённому плану — сначала сохраните его.</p>
      )}
      {plan.todo.length === 0 ? (
        <p className="text-sm text-muted">Сейчас делать ничего не нужно.</p>
      ) : (
        <ul className="divide-y divide-line">
          {plan.todo.map((t, i) => {
            const k = keyOf(t)
            const ok = canPick(t)
            return (
              <li
                key={k}
                className="grid grid-cols-[auto_auto_minmax(0,1fr)] items-start gap-x-3 gap-y-2 py-3 sm:grid-cols-[auto_auto_minmax(0,1fr)_auto]"
                data-testid="ladder-todo-item"
                data-kind={t.kind}
              >
                <input
                  type="checkbox"
                  className="mt-1.5"
                  checked={picked.has(k)}
                  disabled={!ok}
                  onChange={() => toggle(k)}
                  aria-label={`Выбрать: ${t.title}`}
                />
                <span
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-sm font-semibold tabular-nums ${t.ready ? 'bg-accent text-on-accent' : 'bg-soft text-muted'}`}
                  title={t.ready ? 'Можно отправить сейчас' : 'Позже — по очереди лесенки'}
                  data-testid="ladder-todo-no"
                >
                  {i + 1}
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{t.title}</span>
                    <Badge tone={t.kind === 'wait' || t.kind === 'cabinet' ? 'muted' : 'accent'}>{KIND_BADGE[t.kind]}</Badge>
                    {t.urgent && <Badge tone="bad">срочно</Badge>}
                  </div>
                  <div className="mt-0.5 text-sm text-muted">{t.reason}</div>
                  <TodoWhen t={t} />
                  {marks[k] && (
                    <p
                      className={`mt-2 text-sm ${marks[k].state === 'done' ? 'text-ok' : marks[k].state === 'no' ? 'text-warn' : 'text-muted'}`}
                      role="status"
                      data-testid="ladder-todo-mark"
                    >
                      {marks[k].text}
                    </p>
                  )}
                </div>
                {(ok || t.sendable) && (
                  <div className="col-start-3 flex flex-wrap items-center gap-2 sm:col-start-auto sm:flex-col sm:items-end">
                    {ok && (
                      <Button size="sm" variant={isEarly(t) ? 'ghost' : undefined} onClick={() => send([t])} data-testid="ladder-todo-send">
                        {isEarly(t) ? 'Отправить раньше' : 'Отправить'}
                      </Button>
                    )}
                    {t.sendable && marks[k]?.state !== 'done' && (
                      <button
                        type="button"
                        className="text-sm text-accent hover:underline disabled:opacity-50"
                        disabled={marks[k]?.state === 'checking'}
                        onClick={() => markDone(t)}
                        title="Сделали это сами в кабинете Ozon? Сервис проверит в Ozon и засчитает шаг — лесенка дальше пойдёт по плану."
                        data-testid="ladder-todo-done"
                      >
                        Уже сделал в Ozon
                      </button>
                    )}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </Panel>
  )
}

/** Подпись серым, даты — жирным на плашке: чтобы начало и конец было видно сразу (правка владельца 10.12.2026). */
function DateChip({ label, value, testid }: { label: string; value: string; testid?: string }) {
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-1 rounded-md bg-soft px-2 py-0.5" data-testid={testid}>
      <span className="text-muted">{label}:</span>
      <span className="whitespace-nowrap font-semibold tabular-nums text-fg">{value}</span>
    </span>
  )
}

/** Сроки действия: войти с … по …, когда покупатель увидит цену; у остальных — до какого момента. */
function TodoWhen({ t }: { t: Todo }) {
  const chips: { label: string; value: string; testid?: string }[] = []
  let note = ''
  if (t.kind === 'join') {
    // правка 10.12: только «войти» и «выйти» — окна ступеней идут друг за другом, не налезая
    chips.push({ label: 'Войти', value: t.enter_day ? fmtIsoDay(t.enter_day) : fmtDayMsk(t.enter_from ?? new Date().toISOString()), testid: 'ladder-todo-enter' })
    if (t.exit_day) chips.push({ label: 'Выйти', value: fmtIsoDay(t.exit_day), testid: 'ladder-todo-exit' })
    if (t.best_before) note = `акция начнётся ${fmtDayMsk(t.best_before)} — войти заранее можно, цена до начала не действует`
  } else if (t.kind === 'update' && t.enter_day) {
    // правка 17.12: снизить до цены ступени — в её день, раньше цена перебьёт идущую ступень
    chips.push({ label: 'Изменить', value: fmtIsoDay(t.enter_day), testid: 'ladder-todo-enter' })
    if (t.exit_day) chips.push({ label: 'Выйти', value: fmtIsoDay(t.exit_day), testid: 'ladder-todo-exit' })
  } else if (t.hold) {
    chips.push({ label: 'Когда', value: 'сейчас — дешевле идущей ступени' })
  } else if (t.kind === 'raise') {
    chips.push({ label: `Шаг ${t.step_no} из ${t.steps_total}`, value: t.ready ? 'сейчас' : `не раньше ${fmtMsk(t.due_at)}` })
  } else {
    if (t.best_before) chips.push({ label: 'Лучше до', value: fmtMsk(t.best_before) })
    if (t.deadline) chips.push({ label: t.kind === 'wait' ? 'До' : 'Крайний срок', value: fmtMsk(t.deadline) })
  }
  if (chips.length === 0) return null
  return (
    <div className="mt-1.5 space-y-1" data-testid="ladder-todo-when">
      <div className="flex flex-wrap gap-1.5 text-sm">
        {chips.map((c) => (
          <DateChip key={c.label} {...c} />
        ))}
      </div>
      {note && <div className="text-xs text-muted">{note}</div>}
    </div>
  )
}

// ---------- акции и ступени ----------

function StepsPanel({ plan, choices, busy, onChange }: { plan: Plan; choices: Choice[]; busy: boolean; onChange: (c: Choice[]) => void }) {
  const steps = new Map(plan.steps.map((s) => [s.promotion_id, s]))
  // условия акции (9.2a): плашки — у строки, всё остальное — в панели справа, с бустингом этого товара
  const [termsOf, setTermsOf] = useState<string | null>(null)
  const terms = Object.fromEntries(plan.promos.map((p) => [p.promotion_id, p]))
  const floor = plan.thresholds ? Number(plan.thresholds.floor) : null
  const others = plan.promos.filter((p) => !steps.has(p.promotion_id))
  const toggle = (id: string) =>
    onChange(choices.some((c) => c.promotion_id === id) ? choices.filter((c) => c.promotion_id !== id) : [...choices, { promotion_id: id, order: null, price: null, days: null }])
  const setPrice = (id: string, price: string | null) =>
    onChange(choices.map((c) => (c.promotion_id === id ? { ...c, price } : c)))
  const setDays = (id: string, days: number | null) =>
    onChange(choices.map((c) => (c.promotion_id === id ? { ...c, days } : c)))
  // правка 17.12: порядок — во всей цепочке ступеней (якорь — первая), а не только среди усиливающих
  const move = (s: Step, dir: -1 | 1) => {
    const chain = [...plan.steps]
    const i = chain.findIndex((x) => x.promotion_id === s.promotion_id)
    const j = i + dir
    if (j < 0 || j >= chain.length) return
    ;[chain[i], chain[j]] = [chain[j], chain[i]]
    const order = new Map(chain.map((x, n) => [x.promotion_id, n + 1]))
    onChange(choices.map((c) => (order.has(c.promotion_id) ? { ...c, order: order.get(c.promotion_id)! } : c)))
  }
  return (
    <Panel
      flush
      title="Акции и ступени"
      description="Отметьте, в какие акции входить. Сервис ставит цену каждой ступени ближе всего к цели в пределах, которые разрешает Ozon; можно вписать свою."
      action={
        <HelpTip label="Как считаем цену ступени">
          Якорь (первая ступень цикла) — акция с самой высокой ценой входа из идущих сейчас, цена — целевая + запас, если Ozon
          разрешает; дальше каждая ступень — самая дорогая из акций, доступных в день её очереди (стрелками порядок можно
          поменять, и якорь тоже), цена — ниже предыдущей ступени на {Number(plan.settings.step_pct)}–{Number(plan.settings.step_max_pct)} %. Цена в акции не выше
          цены входа Ozon и всегда ниже цены без скидок; ниже нижней границы — нельзя. Покупатель видит самую низкую цену из
          акций, поэтому ступени входят по очереди: следующая — когда предыдущая продержалась {plan.settings.hold_days} дн.
          (короткая акция — сколько идёт; у ступени можно задать свои дни — в пределах дат акции). «Выйти» — последний день
          ступени: на следующий день входит следующая. Не успеть войти до заморозки или конца акции — «не помещается». Цикл
          кончается, когда следующей ступени пришлось бы уйти ниже нижней границы (с неё — новый цикл, цена снова от цели
          якоря), или когда прошли все акции.
        </HelpTip>
      }
      testid="ladder-steps"
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[60rem] text-sm">
          <thead className="border-y border-line bg-soft text-left text-xs text-muted">
            <tr>
              <th className="w-8 px-3 py-2" />
              <th className="px-3 py-2">Акция</th>
              <th className="px-3 py-2">Роль</th>
              <th className="px-3 py-2 text-right">Цена входа Ozon</th>
              <th className="px-3 py-2 text-right">Цена ступени</th>
              <th className="px-3 py-2 text-right">Маржа · прибыль</th>
              <th className="px-3 py-2">Почему такая цена</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {plan.steps.map((s) => (
              <StepLine
                key={s.promotion_id}
                s={s}
                plan={plan}
                busy={busy}
                onToggle={toggle}
                onPrice={setPrice}
                onDays={setDays}
                onMove={move}
                onTerms={() => setTermsOf(s.promotion_id)}
              />
            ))}
            {others.map((p) => (
              <tr key={p.promotion_id} className="align-top text-muted" data-testid="ladder-promo-out">
                <td className="px-3 py-2">
                  <input type="checkbox" checked={false} disabled={busy} onChange={() => toggle(p.promotion_id)} aria-label={`Добавить «${p.title}» в план`} />
                </td>
                <td className="px-3 py-2">
                  <PromoTitle title={p.title} id={p.promotion_id} start={p.start} end={p.end} freeze={p.freeze} />
                  <PromoTerms highlights={p.highlights} onOpen={() => setTermsOf(p.promotion_id)} />
                </td>
                <td className="px-3 py-2">
                  {p.participating ? <Badge tone="muted">участвует, не по плану</Badge> : 'не в плане'}
                  {p.unknown_type && <Sub>тип не определён: рекомендации нет</Sub>}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{rub(p.max_price)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{p.participating ? rub(p.current_price) : '—'}</td>
                <td className="px-3 py-2 text-right tabular-nums">{p.current_margin !== null ? pctText(p.current_margin) : '—'}</td>
                <td className="px-3 py-2 text-xs">
                  {[
                    p.whole_stock && 'весь остаток',
                    p.frozen ? 'заморожена' : p.boosting ? 'бустинг — выход только в кабинете Ozon' : null,
                    // почему не в плане: Ozon разрешает цену ниже нижней границы — такую ступень лесенка не ставит
                    !p.participating && floor !== null && p.max_price !== null && Number(p.max_price) < floor
                      ? `ниже границы ${rub(plan.thresholds!.floor)} — нельзя`
                      : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {termsOf && (
        <PromoTermsPanel
          promotionId={termsOf}
          productTerms={terms[termsOf]?.terms}
          productName={plan.product.name || plan.product.offer_id}
          onClose={() => setTermsOf(null)}
        />
      )}
    </Panel>
  )
}

/** 2–3 главных условия акции и «Условия →» (9.2a). */
function PromoTerms({ highlights, onOpen }: { highlights: PromoTerm[]; onOpen: () => void }) {
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1">
      <TermChips terms={highlights} />
      <TermsButton onClick={onOpen} />
    </div>
  )
}

function PromoTitle({ title, id, start, end, freeze }: { title: string; id: string; start: string | null; end: string | null; freeze: string | null }) {
  return (
    <>
      <Link href={`${PROMOTIONS}/${id}`} className="font-medium text-fg hover:text-accent">
        {title}
      </Link>
      <div className="text-xs text-muted">
        {fmtDayMsk(start) === fmtEndDayMsk(end) ? fmtDayMsk(start) : `${fmtDayMsk(start)} – ${fmtEndDayMsk(end)}`}
        {freeze && ` · заморозка ${fmtMsk(freeze)}`}
      </div>
    </>
  )
}

/** Когда ступень: войти с … по … и когда её цена — цена покупателя (правка 09.12). */
function StepWhen({ s }: { s: Step }) {
  // правка 17.12: у ступени, которая уже в Ozon, день входа — факт («в Ozon с»), а её очередь и «выйти» — по дням и
  // порядку ступеней; в Ozon раньше очереди — показываем, когда её цена станет ценой покупателя
  const inOzon = s.participating && s.in_ozon_from
  const turnLater = inOzon && s.enter_day && s.enter_day !== s.in_ozon_from
  if (s.status === 'no_fit')
    return (
      <div className="mt-1 space-y-0.5 text-xs" data-testid="ladder-step-when">
        {inOzon && (
          <div className="text-muted">
            в Ozon с <span className="font-semibold tabular-nums text-fg">{fmtIsoDay(s.in_ozon_from!)}</span>
          </div>
        )}
        <div className="text-warn">не помещается: очередь до неё дойдёт, когда акция уже закончится — уменьшите дни у ступеней перед ней</div>
      </div>
    )
  if (!s.enter_day)
    return s.status === 'forbidden' || s.status === 'frozen' || s.status === 'ended' ? (
      <div className="mt-1 text-xs text-muted" data-testid="ladder-step-when">
        не входить — причина справа
      </div>
    ) : null
  const item = (label: string, value: string, testid?: string) => (
    <span className="whitespace-nowrap">
      {label}{' '}
      <span className="font-semibold tabular-nums text-fg" data-testid={testid}>
        {value}
      </span>
    </span>
  )
  return (
    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted" data-testid="ladder-step-when">
      {inOzon ? item('в Ozon с', fmtIsoDay(s.in_ozon_from!), 'ladder-step-in-ozon') : item('войти:', fmtIsoDay(s.enter_day), 'ladder-step-enter')}
      {turnLater && item('её очередь:', fmtIsoDay(s.enter_day), 'ladder-step-enter')}
      {s.exit_day && item('выйти:', fmtIsoDay(s.exit_day), 'ladder-step-exit')}
    </div>
  )
}

function DaysInput({ s, busy, hold, onDays }: { s: Step; busy: boolean; hold: number; onDays: (id: string, days: number | null) => void }) {
  const [v, setV] = useState(s.days ? String(s.days) : '')
  useEffect(() => setV(s.days ? String(s.days) : ''), [s.days])
  const commit = () => {
    const n = v.trim() ? Math.round(Number(v)) : null
    const days = n !== null && Number.isFinite(n) && n >= 1 ? Math.min(n, 365) : null
    if (days !== s.days) onDays(s.promotion_id, days)
    else setV(s.days ? String(s.days) : '')
  }
  return (
    <label className="mt-1 flex items-center gap-1 text-xs text-muted">
      <input
        value={v}
        onChange={(e) => setV(e.target.value.replace(/[^0-9]/g, ''))}
        onBlur={commit}
        onKeyDown={(e) => e.key === 'Enter' && commit()}
        placeholder={String(hold)}
        inputMode="numeric"
        disabled={busy}
        className="h-7 w-12 rounded-lg border border-line bg-card px-2 text-right tabular-nums text-fg"
        aria-label={`Сколько дней держится «${s.title}»`}
        data-testid="ladder-step-days"
      />
      дн.
      <HelpTip label="Сколько дней держится ступень">
        Сколько дней цена этой акции — цена покупателя, прежде чем войти в следующую, более дешёвую. Пусто — как в «Настройках
        лесенки» ({hold} дн.); последняя ступень цикла без своих дней держится до конца акции. Больше конца акции Ozon не
        получится: ступень закончится вместе с акцией.
      </HelpTip>
    </label>
  )
}

function StepLine({ s, plan, busy, onToggle, onPrice, onDays, onMove, onTerms }: {
  s: Step
  plan: Plan
  busy: boolean
  onToggle: (id: string) => void
  onPrice: (id: string, price: string | null) => void
  onDays: (id: string, days: number | null) => void
  onMove: (s: Step, dir: -1 | 1) => void
  onTerms: () => void
}) {
  const [own, setOwn] = useState(s.owner_price ?? '')
  useEffect(() => setOwn(s.owner_price ?? ''), [s.owner_price])
  const status = STEP_STATUS[s.status]
  const commit = () => {
    const v = own.trim().replace(',', '.')
    if ((v || null) !== (s.owner_price ? String(Number(s.owner_price)) : null)) onPrice(s.promotion_id, v ? v : null)
  }
  const at = plan.steps.findIndex((x) => x.promotion_id === s.promotion_id)
  return (
    <tr className="align-top" data-testid="ladder-step" data-status={s.status}>
      <td className="px-3 py-2">
        <input type="checkbox" checked disabled={busy} onChange={() => onToggle(s.promotion_id)} aria-label={`Убрать «${s.title}» из плана`} />
      </td>
      <td className="px-3 py-2">
        <PromoTitle title={s.title} id={s.promotion_id} start={s.start} end={s.end} freeze={s.freeze} />
        {s.participating && <div className="text-xs text-muted">участвует по {rub(s.current_price)}</div>}
        <PromoTerms highlights={s.highlights} onOpen={onTerms} />
      </td>
      <td className="px-3 py-2">
        <div className="whitespace-nowrap">
          {s.role === 'anchor' ? `Якорь цикла ${s.group}` : `Усиливающая · ступень ${s.position}`}
        </div>
        <StepWhen s={s} />
        {(s.enter_day || s.status === 'no_fit') && <DaysInput s={s} busy={busy} hold={plan.settings.hold_days} onDays={onDays} />}
        {plan.steps.length > 1 && (
          <div className="mt-1 flex gap-1">
            <Button size="sm" variant="ghost" disabled={busy || at === 0} onClick={() => onMove(s, -1)} aria-label="Раньше">
              ↑
            </Button>
            <Button size="sm" variant="ghost" disabled={busy || at === plan.steps.length - 1} onClick={() => onMove(s, 1)} aria-label="Позже">
              ↓
            </Button>
          </div>
        )}
      </td>
      <td className="px-3 py-2 text-right tabular-nums">{rub(s.max_price)}</td>
      <td className="px-3 py-2 text-right">
        <div className="font-semibold tabular-nums" data-testid="ladder-step-price">
          {rub(s.price)}
        </div>
        <input
          value={own}
          onChange={(e) => setOwn(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => e.key === 'Enter' && commit()}
          placeholder="своя цена"
          inputMode="decimal"
          disabled={busy}
          className="mt-1 h-8 w-28 rounded-lg border border-line bg-card px-2 text-right text-xs tabular-nums"
          aria-label={`Своя цена в «${s.title}»`}
        />
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        <div>{pctText(s.margin)}</div>
        <div className="text-xs text-muted">{rub(s.profit)} с 1 шт.</div>
        {s.whole_stock_profit !== null && <div className="text-xs text-muted">весь остаток: {rub(s.whole_stock_profit)}</div>}
      </td>
      <td className="max-w-[18rem] px-3 py-2 text-xs">
        <Badge tone={status.tone}>{status.label}</Badge>
        {s.binding && <div className="mt-1 text-muted">{BINDING[s.binding]}</div>}
        <div className="text-muted">
          цель {rub(s.goal)} · потолок {rub(s.upper)}
        </div>
        {s.warnings.map((w) => (
          <div key={w} className={s.status === 'forbidden' ? 'text-bad' : 'text-warn'}>
            {w}
          </div>
        ))}
      </td>
    </tr>
  )
}

// ---------- лента ----------

function TimelinePanel({ plan, titles }: { plan: Plan; titles: Record<string, string> }) {
  const top = Math.max(...plan.timeline.map((g) => Number(g.price)), Number(plan.price ?? 0)) || 1
  const floor = Number(plan.thresholds?.floor ?? 0)
  return (
    <Panel
      title="Цена покупателя по дням"
      description="Если план выполнить: в каждый день — самая низкая цена из акций, где участвует товар, без акций — цена без скидок."
      testid="ladder-timeline"
    >
      <ul className="space-y-2">
        {plan.timeline.map((g) => (
          <li key={g.start} className="grid grid-cols-1 gap-1 text-sm sm:grid-cols-[8rem_minmax(0,1fr)]" data-testid="ladder-segment">
            <div className="tabular-nums text-muted">{g.start === g.end ? fmtIsoDay(g.start) : `${fmtIsoDay(g.start)} – ${fmtIsoDay(g.end)}`}</div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`font-semibold tabular-nums ${g.below_floor ? 'text-bad' : ''}`}>{rub(g.price)}</span>
                <span className="text-xs text-muted">{g.promotions.length ? g.promotions.map((p) => titles[p] ?? 'акция').join(', ') : 'без акций'}</span>
                {g.anchor_broken && <Badge tone="warn">якорь не работает: ниже — акция не по плану</Badge>}
                {g.below_floor && <Badge tone="bad">ниже границы</Badge>}
                {g.gap && <Badge tone="muted">разрыв</Badge>}
              </div>
              <div className="mt-1 h-1.5 w-full rounded-full bg-soft" aria-hidden>
                <div
                  className={`h-1.5 rounded-full ${Number(g.price) < floor ? 'bg-bad' : 'bg-accent'}`}
                  style={{ width: `${Math.max(4, Math.min(100, (Number(g.price) / top) * 100))}%` }}
                />
              </div>
            </div>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

// ---------- история ----------

const REASON: Record<string, string> = { created: 'создан', edited: 'изменён', recalculated: 'пересчитан' }

function HistoryPanel({ id, reload }: { id: string; reload: number }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<History | null>(null)
  useEffect(() => {
    if (!open) return
    api.get<History>(`/promo-ladder/products/${id}/history`).then((r) => setData(r.data)).catch(() => setData({ versions: [], actions: [] }))
  }, [open, id, reload])
  return (
    <Panel
      title="История лесенки"
      action={
        <Button size="sm" variant="ghost" onClick={() => setOpen(!open)} data-testid="ladder-history-toggle">
          {open ? 'Свернуть' : 'Показать'}
        </Button>
      }
    >
      {!open ? (
        <p className="text-sm text-muted">Версии плана и отправленные в Ozon действия.</p>
      ) : !data ? (
        <Skeleton className="h-16" />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2" data-testid="ladder-history">
          <div>
            <div className="mb-1 text-sm font-medium">Версии плана</div>
            {data.versions.length === 0 ? (
              <p className="text-sm text-muted">Плана ещё не сохраняли.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.versions.map((v) => (
                  <li key={v.id}>
                    Версия {v.no} — {REASON[v.reason] ?? v.reason} {fmtMsk(v.created_at)}
                    {v.closed_at && <span className="text-muted"> · лесенка закрыта {fmtMsk(v.closed_at)}</span>}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">Отправлено в Ozon</div>
            {data.actions.length === 0 ? (
              <p className="text-sm text-muted">Пока ничего.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.actions.map((a) => (
                  <li key={a.id}>
                    {fmtMsk(a.created_at)} — {a.title}: <span className={a.status === 'applied' ? 'text-ok' : 'text-warn'}>{a.message ?? a.status}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Panel>
  )
}
