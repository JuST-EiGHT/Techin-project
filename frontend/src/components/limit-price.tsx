'use client'
// «Рекомендуемые акции → Общая цена» (шаг 9.2b): в бустингах у товара одна предельная цена на все акции. Список товаров и
// товар: что сделать, пороги сверху вниз, план по дням, акции. Сервис предлагает — в Ozon уходит только то, что отправит
// владелец: предпросмотр → подтверждение.
import Link from 'next/link'
import { useCallback, useEffect, useMemo, useState } from 'react'

import { FormError } from '@/components/AuthForm'
import { BackLink } from '@/components/back-link'
import { CopyText } from '@/components/copy'
import { SearchBox } from '@/components/filters'
import { Modal } from '@/components/planning/ui'
import { PreviewFigures, PreviewNotes } from '@/components/price-change'
import { PromoTermsPanel, TermChips, TermsButton } from '@/components/promo-terms'
import { pctText, rub } from '@/components/reports'
import { SortTh, useSort } from '@/components/table'
import { Badge, Button, EmptyState, HelpTip, Panel, QuickTabs, Segmented, Skeleton, Stat, StatGrid, Sub } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import {
  LEVEL_STATUS,
  MODE,
  boostText,
  type Level,
  type LimitChoice,
  type LimitHistory,
  type LimitMode,
  type LimitOffer,
  type LimitOverview,
  type LimitPlan,
  type LimitPreview,
  type LimitRow,
  type LimitStep,
  type LimitTab,
} from '@/lib/limit-price'
import { fieldNumber } from '@/lib/pricing'
import { ACTION_STATUS, FLOOR_BY, LADDER_HREF, fmtDayMsk, fmtEndDayMsk, fmtIsoDay, fmtMsk, type ActionStatus } from '@/lib/promo-ladder'
import { useReturnState } from '@/lib/return-to'

const PROMOTIONS = '/dashboard/products/promotions'
const INPUT = 'h-8 rounded-lg border border-line bg-bg px-2 text-right text-sm tabular-nums outline-none placeholder:text-faint focus:border-accent disabled:opacity-50'
const names = (list: string[]) => list.map((t) => `«${t}»`).join(', ')
const profitTone = (v: string | null) => (v === null ? 'text-muted' : Number(v) < 0 ? 'text-bad' : '')

// ---------- список товаров ----------

const TAB_ITEMS: { value: LimitTab; label: string; tone?: 'bad' | 'warn'; title: string }[] = [
  { value: 'all', label: 'Все', title: 'Товары с акциями, где цена общая' },
  { value: 'due', label: 'Пора менять цену', tone: 'bad', title: 'По плану сегодня нужна другая цена' },
  { value: 'active', label: 'С планом', title: 'План сохранён' },
  { value: 'can_start', label: 'Можно начать', title: 'Плана нет, но есть выгодный порог' },
  { value: 'stale', label: 'План устарел', tone: 'warn', title: 'Пороги или акции изменились — план нужно проверить' },
]
const IN_TAB: Record<LimitTab, (r: LimitRow) => boolean> = {
  all: () => true,
  due: (r) => r.due,
  active: (r) => r.has_plan,
  can_start: (r) => r.can_start,
  stale: (r) => r.stale,
}
const SORT_BY = {
  name: (r: LimitRow) => (r.product.name || r.product.offer_id).toLowerCase(),
  price: (r: LimitRow) => (r.price === null ? null : Number(r.price)),
  inside: (r: LimitRow) => r.inside,
  best: (r: LimitRow) => (r.best === null ? null : Number(r.best.price)),
  next: (r: LimitRow) => (r.due ? 0 : r.next_day ? Date.parse(r.next_day) : null),
}

export function LimitOverviewList({ reload, away, onCounts }: { reload: number; away: boolean; onCounts: (common: number, own: number) => void }) {
  const [data, setData] = useState<LimitOverview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useReturnState<LimitTab>('limit.tab', 'all')
  const [search, setSearch] = useReturnState('limit.search', '')

  useEffect(() => {
    api
      .get<LimitOverview>('/limit-price')
      .then((r) => {
        setError(null)
        setData(r.data)
        onCounts(r.data.counts.all, r.data.own_count)
      })
      .catch((err) => setError(errorMessage(err)))
    // away: закрыли товар — план и цена могли измениться
  }, [reload, away, onCounts])

  const q = search.trim().toLowerCase()
  const shown = useMemo(
    () =>
      (data?.items ?? []).filter(
        (r) =>
          IN_TAB[tab](r) &&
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
        <EmptyState title="Акций с общей ценой пока нет" testid="limit-empty">
          Здесь появятся товары, которые Ozon зовёт в «Эластичный» или «Максимальный бустинг». Обновите акции справа вверху.
        </EmptyState>
      </Panel>
    )
  return (
    <Panel flush testid="limit-overview">
      <div className="flex flex-wrap items-center gap-2 px-5 pt-4">
        <SearchBox value={search} onChange={setSearch} placeholder="Артикул, название, SKU" testid="limit-search" className="w-full sm:w-64" />
        <QuickTabs
          label="Какие товары показать"
          value={tab}
          onChange={setTab}
          items={TAB_ITEMS.map((t) => ({ ...t, count: data.counts[t.value] }))}
          itemTestid={(t) => `limit-tab-${t}`}
        />
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[50rem] text-sm">
          <thead className="border-y border-line bg-soft text-left text-xs text-muted">
            <tr>
              <SortTh kind="text" {...th('name')}>Товар</SortTh>
              <SortTh align="right" sub="прибыль с продажи" {...th('price')}>Цена в Ozon</SortTh>
              <SortTh align="right" sub="бустинг" {...th('inside')}>В акциях сейчас</SortTh>
              <SortTh align="right" sub="бустинг · прибыль" {...th('best')}>Рекомендуем</SortTh>
              <SortTh kind="date" {...th('next')}>План</SortTh>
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

function OverviewLine({ r }: { r: LimitRow }) {
  return (
    <tr className="align-top hover:bg-soft/60" data-testid="limit-row">
      <td className="max-w-[18rem] px-3 py-2">
        <Link href={`${LADDER_HREF}?product=${r.product.id}`} className="font-medium hover:text-accent" data-testid="limit-row-link">
          {r.product.name || r.product.offer_id}
        </Link>
        <CopyText value={r.product.offer_id} label="артикул" className="text-xs text-muted" />
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        {rub(r.price)}
        <Sub tone={r.now?.profit && Number(r.now.profit) < 0 ? 'bad' : undefined}>{rub(r.now?.profit ?? null)}</Sub>
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        {r.inside} из {r.offers}
        <Sub>{r.now && r.inside > 0 ? boostText(r.now.boost, r.now.boost_to) : '—'}</Sub>
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        {r.best ? rub(r.best.price) : <span className="text-muted">—</span>}
        {r.best ? <Sub>{boostText(r.best.boost, r.best.boost_to)} · {rub(r.best.profit)}</Sub> : <Sub>{r.problem ? 'нет данных' : 'пороги ниже границы'}</Sub>}
      </td>
      <td className="max-w-[20rem] px-3 py-2">
        {r.due && r.todo ? (
          <span className="font-medium">Сейчас: поставить {rub(r.todo.price)}</span>
        ) : r.has_plan && r.next_day ? (
          <span>с {fmtIsoDay(r.next_day)}: {rub(r.next_price)}</span>
        ) : r.has_plan ? (
          <span>цена по плану</span>
        ) : (
          <span className="text-muted">{r.problem ?? (r.can_start ? 'не сохранён' : '—')}</span>
        )}
        {r.has_plan && (
          <div className="mt-1 flex flex-wrap gap-1">
            <Badge tone="muted">{r.mode ? MODE[r.mode].toLowerCase() : ''}</Badge>
            {r.stale && <Badge tone="warn">план устарел</Badge>}
          </div>
        )}
      </td>
    </tr>
  )
}

// ---------- товар ----------

const choiceOf = (p: LimitPlan): LimitChoice => ({
  mode: p.mode,
  price: p.own_price,
  hold_days: p.hold_days,
  days: Object.fromEntries(p.steps.filter((s) => s.days !== null).map((s) => [s.price, s.days!])),
  skip: p.offers.filter((o) => o.skip).map((o) => o.promotion_id),
})

export function LimitProduct({ id, reload }: { id: string; reload: number }) {
  const [plan, setPlan] = useState<LimitPlan | null>(null)
  const [choice, setChoice] = useState<LimitChoice | null>(null)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState<string | null>(null)

  const show = (p: LimitPlan) => {
    setPlan(p)
    setChoice(choiceOf(p))
    setDirty(false)
  }
  const load = useCallback(async () => {
    setError(null)
    try {
      show((await api.get<LimitPlan>(`/limit-price/products/${id}`)).data)
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [id])
  useEffect(() => {
    load()
  }, [load, reload])

  const run = async (what: 'calculate' | 'save' | 'close', body: LimitChoice | object): Promise<LimitPlan | null> => {
    setBusy(true)
    setError(null)
    try {
      return (await api.post<LimitPlan>(`/limit-price/products/${id}/${what}`, body)).data
    } catch (err) {
      setError(errorMessage(err))
      return null
    } finally {
      setBusy(false)
    }
  }
  const change = async (patch: Partial<LimitChoice>) => {
    if (!choice) return
    const next = { ...choice, ...patch }
    setChoice(next)
    setDirty(true)
    const p = await run('calculate', next)
    if (p) setPlan({ ...p, has_plan: plan?.has_plan ?? false, version_no: plan?.version_no ?? null, saved_at: plan?.saved_at ?? null })
  }
  const save = async () => {
    const p = choice && (await run('save', choice))
    if (p) show(p)
  }
  const close = async () => {
    if (!window.confirm('Закрыть план товара? Цена в Ozon не изменится, история останется.')) return
    const p = await run('close', {})
    if (p) show(p)
  }

  if (error && !plan) return <FormError message={error} />
  if (!plan || !choice) return <Skeleton className="h-96" />
  const canSave = !plan.problem && plan.offers.length > 0
  return (
    <div className="space-y-4" data-testid="limit-product">
      <BackLink href={LADDER_HREF} label="Общая цена" testid="limit-back" />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold" data-testid="limit-product-name">{plan.product.name || plan.product.offer_id}</h2>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
            <CopyText value={plan.product.offer_id} label="артикул" inline />
            <Link href={`/dashboard/products/${plan.product.id}`} className="hover:text-accent">Статистика товара →</Link>
            {plan.own_count > 0 && (
              <Link href={`${LADDER_HREF}?tab=own&product=${plan.product.id}`} className="hover:text-accent" data-testid="limit-to-own">
                Акции со своей ценой: {plan.own_count} →
              </Link>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {plan.has_plan && !dirty ? (
            <Badge tone="accent">План сохранён · версия {plan.version_no} · {fmtMsk(plan.saved_at)}</Badge>
          ) : (
            <Badge tone="muted">{dirty ? 'Есть несохранённые правки' : 'Рекомендация сервиса, не сохранена'}</Badge>
          )}
          {(dirty || !plan.has_plan || plan.stale.length > 0) && (
            <Button variant="primary" size="sm" onClick={save} disabled={busy || !canSave} data-testid="limit-save">
              {plan.has_plan && !dirty ? 'Проверил, сохранить заново' : 'Сохранить план'}
            </Button>
          )}
          {dirty && <Button size="sm" onClick={load} disabled={busy}>Отменить правки</Button>}
          {plan.has_plan && !dirty && (
            <Button size="sm" variant="ghost" onClick={close} disabled={busy} data-testid="limit-close">Закрыть план</Button>
          )}
        </div>
      </div>
      <FormError message={error} />
      <Notices plan={plan} dirty={dirty} sent={sent} />

      <StatGrid testid="limit-stats">
        <Stat label="Цена в Ozon" value={rub(plan.price)} hint={plan.old_price ? `зачёркнутая ${rub(plan.old_price)}` : 'зачёркнутой нет'} />
        <Stat
          label="В акциях сейчас"
          value={`${plan.offers.filter((o) => o.participating).length} из ${plan.offers.filter((o) => o.active).length}`}
          hint={
            plan.check?.status === 'pending' ? 'обновится через несколько минут'
              : plan.now && plan.offers.some((o) => o.participating) ? `бустинг ${boostText(plan.now.boost, plan.now.boost_to)}` : 'бустинга нет'
          }
          help="Наибольший бустинг из акций, где товар при этой цене. Складываются ли бустинги разных акций, Ozon не сообщает."
        />
        <Stat label="Прибыль с продажи" value={rub(plan.now?.profit ?? null)} hint={`маржа: ${pctText(plan.now?.margin ?? null)}`} tone={plan.now?.profit && Number(plan.now.profit) < 0 ? 'bad' : undefined} />
        <Stat
          label="Нижняя граница"
          value={rub(plan.floor)}
          hint={plan.floor_by ? FLOOR_BY[plan.floor_by] : 'нет данных'}
          help={`Пороги ниже этой цены сервис не предлагает. Целевая цена: ${rub(plan.target)}.`}
        />
      </StatGrid>

      {plan.problem ? (
        <Panel>
          <EmptyState title="План не построить" testid="limit-problem">{plan.problem}</EmptyState>
        </Panel>
      ) : (
        <>
          <TodoPanel plan={plan} dirty={dirty} onSend={() => setSending(true)} />
          <LevelsPanel plan={plan} busy={busy} productId={id} onKeep={(price) => change({ mode: 'single', price })} />
          <PlanPanel plan={plan} choice={choice} busy={busy} onChange={change} />
        </>
      )}
      <OffersPanel plan={plan} choice={choice} busy={busy} onChange={change} />
      <HistoryPanel id={id} version={plan.version_no} />

      {sending && (
        <SendPrice
          id={id}
          onClose={() => setSending(false)}
          onDone={(message) => {
            setSending(false)
            setSent(message)
            load()
          }}
        />
      )}
    </div>
  )
}

function Notices({ plan, dirty, sent }: { plan: LimitPlan; dirty: boolean; sent: string | null }) {
  const auto = plan.offers.find((o) => o.auto_added && o.price_before_auto_add && Number(o.price_before_auto_add) > Number(plan.price))
  return (
    <>
      {sent && (
        <p className="rounded-xl bg-ok/10 px-4 py-3 text-sm" role="status" data-testid="limit-sent">
          {sent} Затем сервис загрузит акции и проверит, вошёл ли товар куда нужно.
        </p>
      )}
      {plan.stale.length > 0 && !dirty && (
        <div className="rounded-xl border border-warn/40 bg-warn/5 p-4 text-sm" data-testid="limit-stale">
          <div className="font-medium text-warn">План устарел: проверьте его и сохраните заново, иначе цену не отправить</div>
          <ul className="mt-1 list-disc pl-5 text-muted">{plan.stale.map((s) => <li key={s}>{s}</li>)}</ul>
        </div>
      )}
      {plan.check?.status === 'pending' && !sent && (
        <p className="rounded-xl bg-soft px-4 py-3 text-sm text-muted" data-testid="limit-check">
          Цена отправлена. Через несколько минут акции загрузятся, и сервис проверит, вошёл ли товар куда нужно.
        </p>
      )}
      {plan.check?.status === 'differs' && (
        <div className="rounded-xl border border-warn/40 bg-warn/5 p-4 text-sm" data-testid="limit-check">
          <div className="font-medium text-warn">После отправки в Ozon не так, как ждали</div>
          <ul className="mt-1 list-disc pl-5 text-muted">{plan.check.texts.map((s) => <li key={s}>{s}</li>)}</ul>
        </div>
      )}
      {auto && (
        <p className="rounded-xl border border-warn/40 bg-warn/5 px-4 py-3 text-sm" data-testid="limit-auto">
          Ozon сам добавил товар в «{auto.title}» и снизил цену: была {rub(auto.price_before_auto_add)}, стала {rub(plan.price)}.
        </p>
      )}
    </>
  )
}

/** Подпись серым, дата жирным — как в лесенке. */
function When({ children, testid }: { children: React.ReactNode; testid?: string }) {
  return <span className="whitespace-nowrap rounded-md bg-soft px-1.5 py-0.5 font-semibold sm:px-2 tabular-nums" data-testid={testid}>{children}</span>
}
const period = (s: { enter: string; exit: string | null }) =>
  s.exit === null ? `с ${fmtIsoDay(s.enter)}` : s.exit === s.enter ? fmtIsoDay(s.enter) : `с ${fmtIsoDay(s.enter)} по ${fmtIsoDay(s.exit)}`

function TodoPanel({ plan, dirty, onSend }: { plan: LimitPlan; dirty: boolean; onSend: () => void }) {
  const t = plan.todo
  const now = t && t.kind !== 'hold' ? t : null
  const today = t && plan.steps[0]?.price === t.goal ? plan.steps[0] : null
  const canSend = plan.has_plan && !dirty && plan.stale.length === 0
  const then = plan.steps.filter((s) => s !== today)[0] ?? plan.next
  return (
    <Panel title="Что сделать сейчас" testid="limit-todo">
      {now ? (
        <div className="flex flex-wrap items-start justify-between gap-3" data-testid="limit-todo-now">
          <div className="min-w-0 flex-1 basis-56">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-base font-medium">Поставить {rub(now.price)}</span>
              {today?.exit && <When>держать по {fmtIsoDay(today.exit)}</When>}
            </div>
            <div className="mt-0.5 text-sm text-muted">
              {now.price !== now.goal && `Цель ${rub(now.goal)}, но за раз цену меняем не больше чем на 20 %: остальное следующим шагом, не раньше чем через час. `}
              {now.reason}
            </div>
            {!canSend && <div className="mt-1 text-sm text-warn">{plan.stale.length > 0 && !dirty ? 'Сначала проверьте план и сохраните его заново.' : 'Сначала сохраните план: цена отправляется по сохранённому.'}</div>}
          </div>
          <Button variant="primary" disabled={!canSend} onClick={onSend} data-testid="limit-send">Проверить и отправить</Button>
        </div>
      ) : (
        <p className="text-sm" data-testid="limit-todo-hold">
          {t ? `Ничего: ${rub(t.goal)} уже стоит${today?.exit ? `, держать по ${fmtIsoDay(today.exit)}` : ''}.` : 'Менять цену не нужно.'}
        </p>
      )}
      {then && (
        <p className="mt-3 border-t border-line pt-3 text-sm text-muted" data-testid="limit-todo-later">
          Следующее: с {fmtIsoDay(then.enter)} поставить {rub(then.price)}.
        </p>
      )}
      {plan.raise_blocked.length > 0 && (
        <p className="mt-2 text-sm text-warn">Поднять цену пока нельзя, участие заморожено: {names(plan.raise_blocked)}.</p>
      )}
    </Panel>
  )
}

function No({ n, on }: { n: number; on?: boolean }) {
  return (
    <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-sm font-semibold tabular-nums ${on ? 'bg-accent text-on-accent' : 'bg-soft text-muted'}`}>
      {n}
    </span>
  )
}

/** Куда товар войдёт и откуда выйдет с этой ценой. */
function Moves({ s }: { s: LimitStep }) {
  if (s.joins.length + s.leaves.length + s.changes.length === 0) return null
  return (
    <div className="mt-0.5 text-sm text-muted">
      {s.joins.length > 0 && <div>войдёт: {names(s.joins)}</div>}
      {s.leaves.length > 0 && <div>выйдет: {names(s.leaves)}</div>}
      {s.changes.map((c) => <div key={c}>{c}</div>)}
    </div>
  )
}

// ---------- пороги ----------

function LevelsPanel({ plan, productId, busy, onKeep }: { plan: LimitPlan; productId: string; busy: boolean; onKeep: (price: string) => void }) {
  const [text, setText] = useState('')
  const [what, setWhat] = useState<Level | null>(null)
  const [error, setError] = useState<string | null>(null)
  const n = fieldNumber(text)
  const value = n !== null && Number.isFinite(n) && n > 0 ? n.toFixed(2) : null

  useEffect(() => {
    setError(null)
    if (!value) return setWhat(null)
    let live = true
    const t = setTimeout(() => {
      api
        .get<Level>(`/limit-price/products/${productId}/level`, { params: { price: value } })
        .then((r) => live && setWhat(r.data))
        .catch((err) => live && setError(errorMessage(err)))
    }, 350)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [value, productId])

  const price = plan.price === null ? null : Number(plan.price)
  const exact = plan.levels.some((x) => Number(x.price) === price)
  // цена сейчас — своей строкой между порогами, если не равна одному из них
  const rows: { level: Level; now: boolean; own?: boolean }[] = plan.levels.map((level) => ({ level, now: Number(level.price) === price }))
  if (plan.now && !exact) rows.push({ level: plan.now, now: true, own: true })
  rows.sort((a, b) => Number(b.level.price) - Number(a.level.price))
  return (
    <Panel
      flush
      title="Пороги: при какой цене товар в каких акциях"
      action={
        <HelpTip label="Как выбираем цену">
          Цена не выше порога акции — товар в ней участвует, выше — выходит; подходит под несколько — участвует во всех.
          Рекомендуем самую высокую цену, при которой товар остаётся в акции с наибольшим бустингом: ниже акций с таким
          бустингом не прибавится, а прибыль с продажи упадёт. Бустинг — из данных Ozon и описания акции.
        </HelpTip>
      }
      testid="limit-levels"
    >
      <div className="mt-3 overflow-x-auto">
        <table className="w-full text-sm sm:min-w-[44rem]">
          <thead className="border-y border-line bg-soft text-left text-xs text-muted">
            <tr>
              <th className="w-px px-5 py-2">Цена</th>
              <th className="w-px px-3 py-2 text-right">Бустинг</th>
              <th className="w-px whitespace-nowrap px-3 py-2 text-right">Прибыль · маржа</th>
              <th className="hidden px-5 py-2 sm:table-cell">В каких акциях</th>
              <th className="hidden w-px px-5 py-2 sm:table-cell" />
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map(({ level, now, own }) => (
              <LevelRow key={`${level.price}${own ? '-now' : ''}`} x={level} now={now}>
                {!own && level.status !== 'below_floor' && level.status !== 'unknown' && (
                  <Button size="sm" variant="ghost" disabled={busy} onClick={() => onKeep(level.price)} title="Одна цена вместо ступеней" data-testid="limit-keep">
                    Держать эту
                  </Button>
                )}
              </LevelRow>
            ))}
            {rows.length === 0 && (
              <tr><td colSpan={5} className="px-5 py-4 text-muted">Сегодня акций с общей ценой нет.</td></tr>
            )}
            {what && value && (
              <LevelRow x={what} what>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => onKeep(value)} data-testid="limit-keep-own">Держать эту</Button>
              </LevelRow>
            )}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-2 border-t border-line px-5 py-3 text-sm">
        <label htmlFor="limit-what-if" className="text-muted">А если поставить</label>
        <input id="limit-what-if" inputMode="decimal" value={text} onChange={(e) => setText(e.target.value)} placeholder={plan.price ? String(Number(plan.price)) : ''} className={`${INPUT} w-28`} data-testid="limit-what-if" />
        <span className="text-muted">₽</span>
        {text.trim() !== '' && !value && <span className="text-bad">Цена — число больше 0</span>}
        {error && <span className="text-bad">{error}</span>}
      </div>
    </Panel>
  )
}

function LevelRow({ x, now, what, children }: { x: Level; now?: boolean; what?: boolean; children?: React.ReactNode }) {
  const st = LEVEL_STATUS[x.status]
  const tint = now ? 'bg-accent/5' : ''
  const where = (
    <>
      <div className="max-w-[34rem]">{x.inside.length > 0 ? names(x.inside) : <span className="text-muted">ни в одной</span>}</div>
      <div className="mt-1 flex flex-wrap gap-1 empty:hidden">
        {st && <Badge tone={st.tone}>{st.label}</Badge>}
        {x.skipped && <Badge tone="muted">не держим</Badge>}
      </div>
    </>
  )
  return (
    <>
      <tr className={`align-top ${tint}`} data-testid={what ? 'limit-what-row' : 'limit-level'} data-now={now || undefined}>
        <td className="whitespace-nowrap px-5 py-2.5 font-medium tabular-nums">
          {rub(x.price)}
          {x.recommended && <div className="mt-1"><Badge tone="ok">рекомендуем</Badge></div>}
          {now && <Sub>сейчас</Sub>}
          {what && <Sub>если поставить</Sub>}
        </td>
        <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{boostText(x.boost, x.boost_to)}</td>
        <td className={`whitespace-nowrap px-3 py-2.5 text-right tabular-nums ${profitTone(x.profit)}`}>
          {rub(x.profit)}
          <Sub>{pctText(x.margin)}</Sub>
        </td>
        <td className="hidden px-5 py-2.5 sm:table-cell">{where}</td>
        <td className="hidden whitespace-nowrap px-5 py-2 text-right sm:table-cell">{children}</td>
      </tr>
      {/* телефон: акции и кнопка — под цифрами, а не за краем экрана */}
      <tr className={`sm:hidden ${tint}`} style={{ borderTopWidth: 0 }}>
        <td colSpan={3} className="px-5 pb-2.5 text-sm text-muted">{where}<div className="-ml-2.5 mt-1 empty:hidden">{children}</div></td>
      </tr>
    </>
  )
}

// ---------- план ----------

const END: Record<NonNullable<LimitPlan['end']>, string> = {
  levels: 'Ниже порогов нет: дальше снижать незачем, цена поднимется к первой ступени.',
  floor: 'Следующий порог ниже вашей границы, туда не идём.',
  promos: 'Дальше акций с общей ценой пока нет.',
}

function PlanPanel({ plan, choice, busy, onChange }: { plan: LimitPlan; choice: LimitChoice; busy: boolean; onChange: (p: Partial<LimitChoice>) => void }) {
  const single = choice.mode === 'single'
  return (
    <Panel
      flush
      title="План по дням"
      action={
        <Segmented<LimitMode>
          size="sm"
          label="Вид плана"
          value={choice.mode}
          onChange={(mode) => onChange({ mode, price: null })}
          options={[{ value: 'steps', label: 'Ступенями' }, { value: 'single', label: 'Одна цена' }]}
          optionTestid={(m) => `limit-mode-${m}`}
        />
      }
      testid="limit-plan"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-5 pb-3 pt-1 text-sm text-muted">
        {single ? (
          choice.price ? (
            <>
              <span>Своя цена {rub(choice.price)}: держится, пока не поменяете.</span>
              <button type="button" className="text-accent hover:underline" disabled={busy} onClick={() => onChange({ price: null })}>Вернуть рекомендуемую</button>
            </>
          ) : (
            <span>Рекомендуемая цена, пока идут акции. Меняется, только когда акция начнётся или закончится.</span>
          )
        ) : (
          <p>
            С самого высокого порога вниз, каждая цена стоит{' '}
            <DaysInput value={choice.hold_days} busy={busy} label="Дней на ступень" testid="limit-hold" onChange={(d) => onChange({ hold_days: d ?? 3 })} />{' '}
            дн. Опоздали с ценой — следующие дни сдвинутся сами.
          </p>
        )}
      </div>
      {plan.steps.length === 0 ? (
        <p className="border-t border-line px-5 py-4 text-sm text-muted">
          {single && choice.price ? 'При этой цене товар не участвует ни в одном бустинге.' : 'Подходящих порогов нет: все ниже вашей границы, или акции ещё не начались.'}
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm sm:min-w-[46rem]">
            <thead className="border-y border-line bg-soft text-left text-xs text-muted">
              <tr>
                <th className="px-5 py-2">Когда</th>
                <th className="px-1 py-2 text-right sm:px-3">Цена</th>
                {!single && <th className="py-2 pl-1 pr-5 text-right sm:px-3">Дней</th>}
                <th className="hidden px-3 py-2 text-right sm:table-cell">Бустинг</th>
                <th className="hidden px-3 py-2 text-right sm:table-cell">Прибыль · маржа</th>
                <th className="hidden px-5 py-2 sm:table-cell">Что изменится</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {plan.steps.map((s, i) => <StepRow key={s.enter} s={s} no={i + 1} single={single} choice={choice} busy={busy} onChange={onChange} />)}
              {plan.next && <StepRow s={plan.next} no={plan.steps.length + 1} next single={single} choice={choice} busy={busy} onChange={onChange} />}
            </tbody>
          </table>
        </div>
      )}
      {plan.end && <p className="border-t border-line px-5 py-3 text-sm text-muted">{END[plan.end]}</p>}
    </Panel>
  )
}

function StepRow({ s, no, next, single, choice, busy, onChange }: {
  s: LimitStep
  no: number
  next?: boolean
  single: boolean
  choice: LimitChoice
  busy: boolean
  onChange: (p: Partial<LimitChoice>) => void
}) {
  const setDays = (d: number | null) => {
    const days = { ...choice.days }
    if (d === null) delete days[s.price]
    else days[s.price] = d
    onChange({ days })
  }
  const what = s.joins.length + s.leaves.length + s.changes.length > 0 ? <Moves s={s} /> : <span className="text-muted">участие то же</span>
  const tint = next ? 'text-muted' : ''
  return (
    <>
      <tr className={`align-top ${tint}`} data-testid={next ? 'limit-step-next' : 'limit-step'}>
        <td className="whitespace-nowrap py-2.5 pl-5 pr-1 sm:pr-3">
          <div className="flex items-start gap-2 sm:gap-3">
            <No n={no} on={no === 1} />
            <div>
              <When>{next ? `с ${fmtIsoDay(s.enter)}` : period(s)}</When>
              {next && <Sub>новый цикл</Sub>}
              {!next && s.exit === null && <Sub>пока идёт акция</Sub>}
            </div>
          </div>
        </td>
        <td className="whitespace-nowrap px-1 py-2.5 text-right font-medium tabular-nums sm:px-3">
          {rub(s.price)}
          {s.parts > 1 && <Sub tone="warn">за {s.parts} раза: не больше 20 %</Sub>}
        </td>
        {!single && (
          <td className="py-2 pl-1 pr-5 text-right sm:px-3">
            {!next && s.exit !== null && <DaysInput value={s.days} placeholder={choice.hold_days} busy={busy} label={`Дней на ${rub(s.price)}`} testid="limit-step-days" onChange={setDays} />}
          </td>
        )}
        <td className="hidden whitespace-nowrap px-3 py-2.5 text-right tabular-nums sm:table-cell">{boostText(s.boost, s.boost_to)}</td>
        <td className="hidden whitespace-nowrap px-3 py-2.5 text-right tabular-nums sm:table-cell">
          {rub(s.profit)}
          <Sub>{pctText(s.margin)}</Sub>
        </td>
        <td className="hidden px-5 py-2.5 sm:table-cell"><div className="max-w-[24rem]">{what}</div></td>
      </tr>
      <tr className={`sm:hidden ${tint}`} style={{ borderTopWidth: 0 }}>
        <td colSpan={single ? 2 : 3} className="px-5 pb-2.5 text-sm">
          {what}
          <div className="mt-0.5 text-muted">бустинг: {boostText(s.boost, s.boost_to)} · прибыль: {rub(s.profit)}</div>
        </td>
      </tr>
    </>
  )
}

function DaysInput({ value, placeholder, busy, label, testid, onChange }: {
  value: number | null
  placeholder?: number
  busy: boolean
  label: string
  testid: string
  onChange: (d: number | null) => void
}) {
  const [text, setText] = useState(value === null ? '' : String(value))
  useEffect(() => setText(value === null ? '' : String(value)), [value])
  const commit = () => {
    const n = Number(text)
    if (text.trim() === '') return value !== null && onChange(null)
    if (!Number.isInteger(n) || n < 1 || n > 60) return setText(value === null ? '' : String(value))
    if (n !== value) onChange(n)
  }
  return (
    <input
      inputMode="numeric"
      aria-label={label}
      title="От 1 до 60 дней"
      value={text}
      placeholder={placeholder === undefined ? undefined : String(placeholder)}
      disabled={busy}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
      className={`${INPUT} w-11 sm:w-14`}
      data-testid={testid}
    />
  )
}

// ---------- акции ----------

/** Даты акции; у бессрочных («Эластичный») конец через год с лишним — с годом, чтобы не читалось как «скоро». */
const offerDates = (o: LimitOffer) =>
  o.end && Date.parse(o.end) - Date.now() > 300 * 86400000
    ? `идёт до ${fmtEndDayMsk(o.end)}.${new Date(o.end).getFullYear()}`
    : `${fmtDayMsk(o.start)}–${fmtEndDayMsk(o.end)}`

function OffersPanel({ plan, choice, busy, onChange }: { plan: LimitPlan; choice: LimitChoice; busy: boolean; onChange: (p: Partial<LimitChoice>) => void }) {
  const [terms, setTerms] = useState<LimitOffer | null>(null)
  const toggle = (o: LimitOffer) =>
    onChange({ skip: choice.skip.includes(o.promotion_id) ? choice.skip.filter((k) => k !== o.promotion_id) : [...choice.skip, o.promotion_id] })
  return (
    <Panel
      title="Акции"
      description="Снимите галочку, если ради этой акции снижать цену не хотите. Товар всё равно в ней окажется, если цена подойдёт."
      testid="limit-offers"
    >
      {plan.offers.length === 0 && <p className="text-sm text-muted">Акций с общей ценой у товара сейчас нет.</p>}
      <ul className="divide-y divide-line">
        {plan.offers.map((o) => (
          <li key={o.promotion_id} className="flex items-start gap-3 py-3 first:pt-0" data-testid="limit-offer">
            <input type="checkbox" className="mt-1" checked={!choice.skip.includes(o.promotion_id)} disabled={busy || !!plan.problem} onChange={() => toggle(o)} aria-label={`Учитывать порог: ${o.title}`} />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <Link href={`${PROMOTIONS}/${o.promotion_id}`} className="font-medium hover:text-accent">{o.title}</Link>
                {o.participating && <Badge tone="ok">участвует</Badge>}
                {o.auto_added && <Badge tone="warn">добавил Ozon</Badge>}
                {o.frozen && <Badge tone="muted">заморожена</Badge>}
              </div>
              <div className="mt-0.5 text-sm text-muted">
                порог: <span className="font-medium tabular-nums text-fg">{rub(o.threshold)}</span> · {offerDates(o)}
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-1">
                <TermChips terms={o.highlights} />
                <TermsButton onClick={() => setTerms(o)} />
              </div>
            </div>
          </li>
        ))}
      </ul>
      {plan.extras.length > 0 && (
        <div className="mt-3 border-t border-line pt-3" data-testid="limit-extras">
          <div className="text-sm font-medium">
            Скидка от этой цены{' '}
            <HelpTip label="Почему без своей цены">У «Дополнительной скидки» и промокодов своей цены нет: Ozon отнимает процент от цены товара. Решаете только, входить ли, на странице акции.</HelpTip>
          </div>
          <ul className="mt-1 space-y-1 text-sm">
            {plan.extras.map((e) => (
              <li key={e.promotion_id} className="flex flex-wrap items-baseline gap-x-2">
                <Link href={`${PROMOTIONS}/${e.promotion_id}`} className="hover:text-accent">{e.title}</Link>
                <span className="text-muted">
                  {e.participating ? 'участвует' : 'не участвует'}
                  {e.price && ` · со скидкой ${Number(e.pct)} %: ${rub(e.price)}, маржа: ${pctText(e.margin)}`}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {terms && <PromoTermsPanel promotionId={terms.promotion_id} productTerms={terms.terms} productName={plan.product.name} onClose={() => setTerms(null)} />}
    </Panel>
  )
}

// ---------- отправка и история ----------

function SendPrice({ id, onClose, onDone }: { id: string; onClose: () => void; onDone: (message: string) => void }) {
  const [pv, setPv] = useState<LimitPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [used, setUsed] = useState(false)

  useEffect(() => {
    let live = true
    api
      .post<LimitPreview>(`/limit-price/products/${id}/preview`)
      .then((r) => live && setPv(r.data))
      .catch((err) => live && setError(errorMessage(err)))
    return () => {
      live = false
    }
  }, [id])

  const send = async () => {
    if (!pv) return
    setBusy(true)
    setError(null)
    try {
      onDone((await api.post<{ message: string }>(`/limit-price/actions/${pv.action_id}/apply`)).data.message)
    } catch (err) {
      setError(errorMessage(err))
      setUsed(true) // предпросмотр израсходован — нужен новый
      setBusy(false)
    }
  }
  const p = pv?.price
  return (
    <Modal title="Цена по плану: проверка перед отправкой" onClose={onClose}>
      <div className="space-y-3 text-sm" data-testid="limit-send-modal">
        {!pv && !error && <p className="text-muted">Проверяем цену и пороги в Ozon…</p>}
        {p && (
          <>
            <PreviewFigures p={p} />
            <PreviewNotes p={p} />
          </>
        )}
        <FormError message={error} />
        <div className="flex flex-wrap justify-end gap-2">
          <Button onClick={onClose}>{used ? 'Закрыть' : 'Отмена'}</Button>
          {p && !used && (
            <Button variant="primary" disabled={!p.can_apply || busy} onClick={send} data-testid="limit-apply">
              {busy ? 'Отправляем в Ozon…' : `Отправить ${rub(p.price_after)}`}
            </Button>
          )}
        </div>
      </div>
    </Modal>
  )
}

function HistoryPanel({ id, version }: { id: string; version: number | null }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<LimitHistory | null>(null)
  useEffect(() => {
    if (!open) return
    api.get<LimitHistory>(`/limit-price/products/${id}/history`).then((r) => setData(r.data)).catch(() => setData({ versions: [], actions: [] }))
  }, [open, id, version])
  return (
    <Panel
      title="История"
      action={<Button size="sm" variant="ghost" onClick={() => setOpen(!open)} data-testid="limit-history-toggle">{open ? 'Свернуть' : 'Показать'}</Button>}
    >
      {!open ? (
        <p className="text-sm text-muted">Версии плана и отправленные цены.</p>
      ) : !data ? (
        <Skeleton className="h-16" />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2" data-testid="limit-history">
          <div>
            <div className="mb-1 text-sm font-medium">Версии плана</div>
            {data.versions.length === 0 && <p className="text-sm text-muted">Плана ещё не сохраняли.</p>}
            <ul className="space-y-1 text-sm">
              {data.versions.map((v) => (
                <li key={v.created_at}>
                  Версия {v.no} · {fmtMsk(v.created_at)} · {MODE[v.mode].toLowerCase()}: {v.steps.map((s) => rub(s.price)).join(' → ') || '—'}
                  {v.closed_at && <span className="text-muted"> · закрыт {fmtMsk(v.closed_at)}</span>}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">Отправлено в Ozon</div>
            {data.actions.length === 0 && <p className="text-sm text-muted">Пока ничего.</p>}
            <ul className="space-y-1 text-sm">
              {data.actions.map((a) => {
                const st = ACTION_STATUS[a.status as ActionStatus]
                return (
                  <li key={a.id}>
                    {fmtMsk(a.created_at)} · {rub(a.current)} → {rub(a.price)}{' '}
                    <Badge tone={st?.tone ?? 'muted'}>{st?.label ?? a.status}</Badge>
                    {a.status !== 'applied' && a.message && <span className="text-muted"> {a.message}</span>}
                  </li>
                )
              })}
            </ul>
          </div>
        </div>
      )}
    </Panel>
  )
}
