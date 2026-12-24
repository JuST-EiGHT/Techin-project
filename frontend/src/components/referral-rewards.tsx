'use client'

// «Реферальная программа»: вкладки «Покупки друзей» (шаг 11.8 — отчёты Ozon «Внешний трафик», заказ друга засчитан
// только выкупленным) и «Промокоды» (шаг 11.9 — правило награды, акция «Скидка по промокоду» в Ozon через предпросмотр →
// подтверждение → журнал, коды, выдача участнику).
import { FileUp, RefreshCw, RotateCcw, ShoppingBag, Ticket, Trash2 } from 'lucide-react'
import Link from 'next/link'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { CopyText } from '@/components/copy'
import { CopyAndMark, MessageBox } from '@/components/referral-messages'
import { selectClass } from '@/components/filters'
import { Modal, input } from '@/components/planning/ui'
import { SortTh, useSort } from '@/components/table'
import { Field, plural } from '@/components/traffic'
import { Badge, Button, EmptyState, HelpTip, Panel, QuickTabs, Segmented, Skeleton, Sub, type Tone } from '@/components/ui'
import { errorMessage } from '@/lib/api'
import { todayMsk } from '@/lib/period'
import {
  type ActionPreview,
  type ActionRow,
  type IssuedCode,
  type Participant,
  type Purchase,
  type PurchaseList,
  REWARD_WHY,
  type ReferralSettings,
  type RubPercent,
  type SentChannel,
  type TrafficReport,
  applyAction,
  hideTrafficReport,
  issueReward,
  listActions,
  listPurchases,
  listTrafficReports,
  loadCodes,
  markRewardSent,
  previewAction,
  restoreTrafficReport,
  rubToPercent,
  saveRewardRule,
  uploadTrafficReport,
} from '@/lib/referral'

const fmtDay = (iso: string) => new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString('ru-RU', { timeZone: 'Europe/Moscow' })
const rub = (v: string | number | null | undefined) =>
  v === null || v === undefined || v === '' ? '—' : `${Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 2 })} ₽`.replace('-', '−')

const STATUS_TONE: Record<string, Tone> = {
  bought: 'ok', returned: 'bad', cancelled: 'muted', waiting: 'warn', not_found: 'muted', ambiguous: 'muted', no_number: 'muted',
}
const CABINET = 'https://seller.ozon.ru/app/advertisement/vendor-traffic'

// ---------- покупки друзей ----------

function Upload({ onDone }: { onDone: (message: string) => void }) {
  const ref = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function send(files: FileList | null) {
    if (!files?.length) return
    setBusy(true)
    setError(null)
    const done: string[] = []
    for (const f of Array.from(files)) {
      try {
        done.push((await uploadTrafficReport(f)).message)
      } catch (err) {
        setError(`${f.name}: ${errorMessage(err)}`)
      }
    }
    setBusy(false)
    if (ref.current) ref.current.value = ''
    if (done.length) onDone(done.join(' · '))
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <input ref={ref} type="file" accept=".xlsx" multiple className="sr-only" id="traffic-report-file" onChange={(e) => send(e.target.files)} data-testid="referral-report-file" />
        <label htmlFor="traffic-report-file" className="inline-flex h-9 cursor-pointer items-center gap-2 rounded-lg bg-accent px-3 text-sm font-medium text-on-accent hover:opacity-90">
          <FileUp className="h-4 w-4" aria-hidden /> {busy ? 'Загружаем…' : 'Загрузить отчёт Ozon'}
        </label>
        <HelpTip label="Какой отчёт загрузить">
          В кабинете Ozon: Продвижение → Внешний трафик → Отчёты. Нужен отчёт «по заказам» — по нему видно, кто из друзей купил (номер заказа и метки). Отчёт «по
          источникам трафика» добавит переходы по ссылкам. Период — любой, до 365 дней; загружайте файл как есть, не переименовывая: период берётся из имени.
        </HelpTip>
        <a href={CABINET} target="_blank" rel="noreferrer" className="text-sm text-accent hover:underline">
          Открыть в Ozon
        </a>
      </div>
      {error && (
        <p className="text-sm text-bad" role="alert" data-testid="referral-report-error">
          {error}
        </p>
      )}
    </div>
  )
}

function Reports({ version, onChange }: { version: number; onChange: (message: string) => void }) {
  const [list, setList] = useState<TrafficReport[] | null>(null)
  const [all, setAll] = useState(false)
  useEffect(() => {
    listTrafficReports(all).then(setList, () => setList([]))
  }, [version, all])
  if (!list) return <Skeleton className="h-10" />
  if (!list.length && !all) return <p className="text-sm text-muted">Отчётов пока нет.</p>
  return (
    <div className="space-y-1.5" data-testid="referral-reports">
      {list.map((r) => (
        <div key={r.id} className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-sm ${r.deleted ? 'text-faint' : ''}`}>
          <Badge tone={r.kind === 'orders' ? 'accent' : 'muted'}>{r.kind_title}</Badge>
          <span className="tabular-nums">
            {r.period_start && r.period_end ? `${fmtDay(r.period_start)} – ${fmtDay(r.period_end)}` : '—'}
          </span>
          <span className="text-muted">
            строк {r.rows_count}
            {r.kind === 'orders' && !r.has_detail && ' · без номеров заказов'}
          </span>
          <span className="min-w-0 truncate text-xs text-faint" title={r.filename}>
            {r.filename}
          </span>
          {r.warnings.length > 0 && (
            <HelpTip label="Что не прочиталось">
              {r.warnings.slice(0, 5).join(' ')}
            </HelpTip>
          )}
          <button
            type="button"
            className="ml-auto text-xs text-muted hover:text-fg"
            onClick={() => (r.deleted ? restoreTrafficReport(r.id) : hideTrafficReport(r.id)).then(() => onChange(r.deleted ? 'Отчёт возвращён' : 'Отчёт скрыт — в расчётах снова предыдущий за эти дни'))}
          >
            {r.deleted ? (
              <>
                <RotateCcw className="mr-1 inline h-3 w-3" aria-hidden />
                Вернуть
              </>
            ) : (
              <>
                <Trash2 className="mr-1 inline h-3 w-3" aria-hidden />
                Скрыть
              </>
            )}
          </button>
        </div>
      ))}
      <button type="button" onClick={() => setAll((v) => !v)} className="text-xs text-accent hover:underline">
        {all ? 'Без скрытых' : 'Показать скрытые'}
      </button>
    </div>
  )
}

type PTab = 'all' | 'bought' | 'waiting' | 'returned' | 'cancelled' | 'unverified'
const UNVERIFIED = new Set(['not_found', 'ambiguous', 'no_number'])

export function PurchasesTab({ settings, onReports }: { settings: ReferralSettings; onReports: () => void }) {
  const [data, setData] = useState<PurchaseList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<PTab>('all')
  const [note, setNote] = useState<string | null>(null)
  const [version, setVersion] = useState(0)
  const load = useCallback(() => {
    listPurchases().then((d) => (setData(d), setError(null)), (err) => setError(errorMessage(err)))
  }, [])
  useEffect(load, [load, version])
  const changed = (m: string) => {
    setNote(m)
    setVersion((v) => v + 1)
    onReports()
  }
  const rows = useMemo(
    () =>
      (data?.items ?? []).filter((p) =>
        tab === 'all' ? true : tab === 'unverified' ? UNVERIFIED.has(p.status) : p.status === tab,
      ),
    [data, tab],
  )
  const by = useMemo(
    () => ({
      day: (p: Purchase) => p.day,
      who: (p: Purchase) => p.participant_name,
      product: (p: Purchase) => p.product_name,
      amount: (p: Purchase) => (p.amount === null ? null : Number(p.amount)),
      status: (p: Purchase) => p.status_title,
    }),
    [],
  )
  const t = useSort(rows, by)
  const c = data?.counts ?? {}
  const cover = settings.reports.orders
  return (
    <div className="space-y-5" data-testid="referral-purchases">
      <Panel
        title="Отчёты Ozon «Внешний трафик»"
        description={
          cover
            ? `Заказы — с ${fmtDay(cover[0])} по ${fmtDay(cover[1])}${settings.reports.sources ? `, переходы — с ${fmtDay(settings.reports.sources[0])} по ${fmtDay(settings.reports.sources[1])}` : ''}. Более новый отчёт за те же дни заменяет старый в расчётах.`
            : 'Загрузите отчёт «по заказам» — сервис найдёт покупки друзей по коду участника в ссылке.'
        }
      >
        <div className="space-y-4">
          <Upload onDone={changed} />
          {note && (
            <p className="text-sm text-muted" role="status" data-testid="referral-report-note">
              {note}
            </p>
          )}
          <Reports version={version} onChange={changed} />
        </div>
      </Panel>
      <QuickTabs
        value={tab}
        onChange={setTab}
        label="Покупки друзей"
        testid="referral-purchase-tabs"
        itemTestid={(v) => `referral-purchase-tab-${v}`}
        items={[
          { value: 'all', label: 'Все', count: c.all ?? 0 },
          { value: 'bought', label: 'Выкуплены', count: c.bought ?? 0 },
          { value: 'waiting', label: 'Ждём выкупа', count: c.waiting ?? 0 },
          { value: 'returned', label: 'Возвраты', count: c.returned ?? 0 },
          { value: 'cancelled', label: 'Отменены', count: c.cancelled ?? 0 },
          { value: 'unverified', label: 'Не проверить', count: (c.not_found ?? 0) + (c.ambiguous ?? 0) + (c.no_number ?? 0) },
        ]}
      />
      <Panel flush title="Заказы друзей" description="Награда — только за выкупленные: покупатель получил товар и не вернул" testid="referral-purchases-panel">
        {error && <p className="px-5 pb-4 text-sm text-bad">{error}</p>}
        {!data && !error && <Skeleton className="mx-5 mb-5 h-32" />}
        {data && rows.length === 0 && (
          <EmptyState icon={ShoppingBag} title={data.total ? 'В этой вкладке пусто' : 'Покупок друзей пока нет'}>
            {data.total
              ? 'Выберите другую вкладку.'
              : cover
                ? 'В загруженных отчётах нет заказов с кодами участников. Возможно, друзья ещё не покупали — загрузите отчёт за свежий период.'
                : 'Загрузите отчёт Ozon «по заказам».'}
          </EmptyState>
        )}
        {rows.length > 0 && (
          <div className="relative overflow-x-auto">
            <table className="w-full min-w-[760px] text-sm" data-testid="referral-purchases-table">
              <thead className="bg-soft/60 text-xs text-muted">
                <tr>
                  <SortTh {...t.th('day')} kind="date" className="py-2 pl-5 pr-3 font-medium">
                    Заказ
                  </SortTh>
                  <SortTh {...t.th('who')} kind="text" className="px-3 py-2 font-medium">
                    Участник
                  </SortTh>
                  <SortTh {...t.th('product')} kind="text" className="px-3 py-2 font-medium">
                    Товар
                  </SortTh>
                  <SortTh {...t.th('amount')} align="right" className="px-3 py-2 font-medium" title="По предельной цене — как в отчёте Ozon">
                    Сумма
                  </SortTh>
                  <SortTh {...t.th('status')} kind="text" className="py-2 pl-3 pr-5 font-medium">
                    Выкуп
                  </SortTh>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {t.rows.map((p, i) => (
                  <tr key={`${p.order_number}-${p.day}-${i}`} className="align-top" data-testid="referral-purchase-row">
                    <td className="whitespace-nowrap py-3 pl-5 pr-3 tabular-nums">
                      {fmtDay(p.day)}
                      <Sub>
                        {p.found_order ?? p.order_number ?? 'без номера'} · {p.kind === 'session' ? 'в сессии' : 'в окне 30 дней'}
                      </Sub>
                    </td>
                    <td className="max-w-[10rem] px-3 py-3">
                      <span className="block truncate font-medium">{p.participant_name}</span>
                      <Sub>код {p.code}</Sub>
                    </td>
                    <td className="max-w-[16rem] px-3 py-3">
                      {p.product_id ? (
                        <Link href={`/dashboard/products/${p.product_id}`} className="block truncate hover:text-accent">
                          {p.product_name}
                        </Link>
                      ) : (
                        <span className="block truncate">{p.product_name}</span>
                      )}
                      <Sub>
                        {p.sku ? `SKU ${p.sku}` : '—'} · {p.qty} шт.
                      </Sub>
                    </td>
                    <td className="whitespace-nowrap px-3 py-3 text-right tabular-nums">
                      {rub(p.amount)}
                      {p.amount_no_promo && p.amount_no_promo !== p.amount && <Sub>без акций {rub(p.amount_no_promo)}</Sub>}
                    </td>
                    <td className="max-w-[16rem] py-3 pl-3 pr-5">
                      <Badge tone={STATUS_TONE[p.status] ?? 'muted'} dot>
                        {p.status_title}
                      </Badge>
                      {p.hint && <Sub>{p.hint}</Sub>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  )
}

// ---------- промокоды ----------

type DiscountType = 'percent' | 'currency'

/** Скидка в % или желаемая в ₽: под полем — какой процент подобран и сколько рублей он даёт. */
function DiscountField({ id, label, type, value, onType, onValue, required }: {
  id: string
  label: string
  type: DiscountType
  value: string
  onType: (t: DiscountType) => void
  onValue: (v: string) => void
  required?: boolean
}) {
  const [calc, setCalc] = useState<RubPercent | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setCalc(null)
    setError(null)
    const amount = value.trim().replace(',', '.')
    if (type !== 'currency' || !(Number(amount) > 0)) return
    let live = true
    const t = setTimeout(() => {
      rubToPercent(amount).then(
        (r) => live && setCalc(r),
        (err) => live && setError(errorMessage(err)),
      )
    }, 300)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [type, value])
  return (
    <Field label={label} htmlFor={id} required={required} help={REWARD_WHY.discount}>
      <div className="flex items-center gap-2">
        <input id={id} inputMode="decimal" value={value} onChange={(e) => onValue(e.target.value)} className={`${input} w-24`} data-testid={id} />
        <Segmented
          size="sm"
          value={type}
          onChange={onType}
          label="Скидка в"
          options={[
            { value: 'percent', label: '%' },
            { value: 'currency', label: '₽' },
          ]}
        />
      </div>
      {calc && (
        <p className="text-xs text-muted" data-testid={`${id}-percent`}>
          <span className="font-medium text-fg">Промокод на {Number(calc.percent)} %</span>: у товара за {rub(calc.typical_price)} это {rub(calc.typical_off)}
          {calc.min_off !== calc.max_off && <>, у остальных от {rub(calc.min_off)} до {rub(calc.max_off)}</>}
        </p>
      )}
      {error && (
        <p className="text-xs text-bad" role="alert">
          {error}
        </p>
      )}
    </Field>
  )
}

function RulePanel({ settings, onSaved }: { settings: ReferralSettings; onSaved: () => void }) {
  const r = settings.reward
  const [every, setEvery] = useState(String(r.every))
  const [type, setType] = useState<DiscountType>(r.type)
  const [value, setValue] = useState(String(Number(r.value)))
  const [msg, setMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  async function save(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    try {
      const saved = await saveRewardRule({ every: Number(every), type, value: value.replace(',', '.') })
      setType('percent')
      setValue(String(Number(saved.value)))
      setMsg(type === 'currency' ? `Сохранено: ${Number(saved.value)} %` : 'Сохранено')
      onSaved()
    } catch (err) {
      setError(errorMessage(err))
    }
  }
  return (
    <Panel title="Правило награды" description={REWARD_WHY.rule} testid="referral-rule">
      <form onSubmit={save} className="flex flex-wrap items-start gap-3">
        <Field label="Выкупов друзей на промокод" htmlFor="rule-every">
          <input id="rule-every" type="number" min={1} max={100} value={every} onChange={(e) => setEvery(e.target.value)} className={`${input} w-24`} data-testid="rule-every" />
        </Field>
        <DiscountField id="rule-value" label="Скидка по промокоду" type={type} value={value} onType={setType} onValue={setValue} />
        <div className="flex flex-wrap items-center gap-3 sm:pt-6">
          <Button type="submit" variant="primary" data-testid="rule-save">
            Сохранить
          </Button>
          {msg && <span className="text-sm text-ok">{msg}</span>}
          {error && <span className="text-sm text-bad">{error}</span>}
        </div>
      </form>
      {r.saved_amount && (
        <p className="mt-3 text-sm text-muted" data-testid="rule-legacy">
          Раньше вы сохранили скидку {rub(r.saved_amount)}. Ozon больше не принимает рубли, поэтому сейчас действует {Number(r.value)} %. Нажмите «Сохранить», чтобы закрепить процент.
        </p>
      )}
    </Panel>
  )
}

function ProductsTable({ items, blocked }: { items: ActionPreview['products']; blocked?: boolean }) {
  return (
    <div className="relative overflow-x-auto rounded-lg border border-line">
      <table className="w-full min-w-[560px] text-sm">
        <thead className="bg-soft/60 text-xs text-muted">
          <tr>
            <th className="px-3 py-2 text-left font-medium">Товар</th>
            <th className="px-3 py-2 text-right font-medium">Цена</th>
            <th className="px-3 py-2 text-right font-medium">С промокодом</th>
            <th className="px-3 py-2 text-right font-medium">Прибыль с продажи</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {items.map((x) => (
            <tr key={x.product_id} className="align-top">
              <td className="max-w-[16rem] px-3 py-2">
                <CopyText value={x.offer_id} label="Скопировать артикул">
                  <span className="font-medium">{x.offer_id}</span>
                </CopyText>
                <Sub tone={blocked ? 'bad' : undefined}>{blocked ? x.reason : x.name ?? ''}</Sub>
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{rub(x.price)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">
                {rub(x.discounted)}
                {x.price && x.discounted && <Sub>скидка {rub(Number(x.price) - Number(x.discounted))}</Sub>}
              </td>
              <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${x.unit_profit && Number(x.unit_profit) < 0 ? 'text-bad' : ''}`}>
                {rub(x.unit_profit)}
                {x.max_percent !== null && <Sub>можно до {x.max_percent} %</Sub>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ActionForm({ settings, onCreated, auto, onAutoDone }: { settings: ReferralSettings; onCreated: (a: ActionRow) => void; auto?: boolean; onAutoDone?: () => void }) {
  const r = settings.reward
  const today = todayMsk()
  const [type, setType] = useState<DiscountType>(r.type)
  const [value, setValue] = useState(String(Number(r.value)))
  const [start, setStart] = useState(today)
  const [end, setEnd] = useState('')
  const [codes, setCodes] = useState('20')
  const [budget, setBudget] = useState('')
  const [title, setTitle] = useState('')
  const [pv, setPv] = useState<ActionPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [agree, setAgree] = useState(false)
  const [showBlocked, setShowBlocked] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  // из уведомления «Промокоды заканчиваются» (11.10): расчёт — сразу, создать — только по подтверждению
  useEffect(() => {
    if (!auto) return
    box.current?.scrollIntoView({ block: 'start' })
    void run().finally(() => onAutoDone?.())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auto])

  async function calc(e: React.FormEvent) {
    e.preventDefault()
    await run()
  }
  async function run() {
    setError(null)
    setBusy(true)
    setAgree(false)
    try {
      setPv(
        await previewAction({
          discount_type: type, discount_value: value.replace(',', '.'), date_start: start || null, date_end: end || null,
          count_codes: Number(codes), budget: budget ? Number(budget) : null, title: title || null,
        }),
      )
    } catch (err) {
      setPv(null)
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  async function create() {
    if (!pv) return
    setBusy(true)
    setError(null)
    try {
      const a = await applyAction(pv.id)
      setPv(null)
      onCreated(a)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div ref={box} className="scroll-mt-24">
    <Panel title="Новая акция с промокодами" description={REWARD_WHY.action} testid="referral-action-form">
      <form onSubmit={calc} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <DiscountField id="act-value" label="Скидка" type={type} value={value} onType={setType} onValue={setValue} required />
          <Field label="Промокодов" htmlFor="act-codes" required hint="Одноразовые, до 1000">
            <input id="act-codes" type="number" min={1} max={1000} value={codes} onChange={(e) => setCodes(e.target.value)} className={input} data-testid="act-codes" />
          </Field>
          <Field label="Начало" htmlFor="act-start">
            <input id="act-start" type="date" min={today} value={start} onChange={(e) => setStart(e.target.value)} className={input} />
          </Field>
          <Field label="Окончание" htmlFor="act-end" hint="Пусто — через 90 дней">
            <input id="act-end" type="date" min={start || today} value={end} onChange={(e) => setEnd(e.target.value)} className={input} />
          </Field>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Бюджет, ₽" htmlFor="act-budget" help={REWARD_WHY.budget} hint="Пусто — посчитаем сами">
            <input id="act-budget" type="number" min={1} value={budget} onChange={(e) => setBudget(e.target.value)} className={input} />
          </Field>
          <Field label="Название в кабинете Ozon" htmlFor="act-title" hint="Пусто — «Промокоды за друзей» и дата">
            <input id="act-title" value={title} onChange={(e) => setTitle(e.target.value)} className={input} maxLength={256} />
          </Field>
        </div>
        <Button type="submit" variant={pv ? 'secondary' : 'primary'} disabled={busy} data-testid="act-preview">
          Рассчитать
        </Button>
      </form>
      {error && (
        <p className="mt-3 text-sm text-bad" role="alert" data-testid="act-error">
          {error}
        </p>
      )}
      {pv && (
        <div className="mt-5 space-y-4 border-t border-line pt-4" data-testid="act-preview-result">
          <p className="text-sm">
            Скидка <span className="font-medium" data-testid="act-percent">{Number(pv.discount_value)} %</span>. В акцию войдут <span className="font-medium">{pv.products.length}</span> {plural(pv.products.length, 'товар', 'товара', 'товаров')}
            {pv.blocked.length > 0 && (
              <>
                , не войдут <span className="font-medium text-bad">{pv.blocked.length}</span> — с этой скидкой они в минус или прибыль не посчитать
              </>
            )}
            . {pv.count_codes} {plural(pv.count_codes, 'промокод', 'промокода', 'промокодов')}, {fmtDay(pv.date_start)} – {fmtDay(pv.date_end)}, бюджет {rub(pv.budget)}.
          </p>
          <ProductsTable items={pv.products} />
          {pv.blocked.length > 0 && (
            <div className="space-y-2">
              <button type="button" onClick={() => setShowBlocked((v) => !v)} className="text-sm text-accent hover:underline" data-testid="act-blocked-toggle">
                {showBlocked ? 'Скрыть' : 'Показать'} товары, которые не войдут ({pv.blocked.length})
              </button>
              {showBlocked && <ProductsTable items={pv.blocked} blocked />}
            </div>
          )}
          <details className="text-xs text-muted">
            <summary className="cursor-pointer">Что уйдёт в Ozon</summary>
            <pre className="mt-2 overflow-x-auto rounded-lg bg-soft p-3 font-mono">{JSON.stringify(pv.ozon_request, null, 2)}</pre>
          </details>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} className="mt-0.5 h-4 w-4 accent-accent" data-testid="act-agree" />
            Понимаю: акция создаётся в кабинете Ozon, скидку по промокодам оплачиваю я. Расчёт действует 15 минут.
          </label>
          <Button variant="primary" disabled={!agree || busy} onClick={create} data-testid="act-apply">
            <Ticket className="h-4 w-4" aria-hidden /> Создать акцию в Ozon
          </Button>
        </div>
      )}
    </Panel>
    </div>
  )
}

function Actions({ version, onChange }: { version: number; onChange: () => void }) {
  const [list, setList] = useState<ActionRow[] | null>(null)
  const [msg, setMsg] = useState<Record<string, string>>({})
  useEffect(() => {
    listActions().then(setList, () => setList([]))
  }, [version])
  if (!list) return <Skeleton className="h-24" />
  if (!list.length) return null
  const fetch = (a: ActionRow) =>
    loadCodes(a.id).then(
      (r) => (setMsg((m) => ({ ...m, [a.id]: `Промокодов: ${r.codes}` })), onChange()),
      (err) => setMsg((m) => ({ ...m, [a.id]: errorMessage(err) })),
    )
  return (
    <Panel flush title="Акции с промокодами" testid="referral-actions">
      <ul className="divide-y divide-line">
        {list.map((a) => (
          <li key={a.id} className="flex flex-wrap items-start gap-x-4 gap-y-2 px-5 py-3" data-testid="referral-action-row">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{a.title}</span>
                <Badge tone={a.status === 'applied' ? (a.active ? 'ok' : 'muted') : a.status === 'unknown' ? 'warn' : 'bad'} dot>
                  {a.status === 'applied' && !a.active ? 'Закончилась' : a.status_title}
                </Badge>
              </div>
              <Sub>
                {a.discount_type === 'percent' ? `${Number(a.discount_value)} %` : rub(a.discount_value)} · {fmtDay(a.date_start)} – {fmtDay(a.date_end)} · товаров {a.products}
                {a.ozon_action_id ? ` · акция Ozon № ${a.ozon_action_id}` : ''}
              </Sub>
              {a.error && <p className="mt-1 text-xs text-bad">{a.error}</p>}
              {msg[a.id] && <p className="mt-1 text-xs text-muted">{msg[a.id]}</p>}
            </div>
            {a.status === 'applied' && (
              <div className="flex items-center gap-3 text-sm">
                <span className="tabular-nums" data-testid="referral-action-codes">
                  кодов {a.codes} · выдано {a.issued} · свободно <span className="font-medium">{a.free}</span>
                </span>
                <Button size="sm" variant="ghost" onClick={() => fetch(a)} data-testid="referral-load-codes">
                  <RefreshCw className="h-4 w-4" aria-hidden /> Загрузить коды
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </Panel>
  )
}

export function CodesTab({ settings, onChange, autoNew, onAutoDone }: { settings: ReferralSettings; onChange: () => void; autoNew?: boolean; onAutoDone?: () => void }) {
  const [version, setVersion] = useState(0)
  const [note, setNote] = useState<string | null>(null)
  return (
    <div className="space-y-5" data-testid="referral-codes">
      <RulePanel settings={settings} onSaved={onChange} />
      {note && (
        <p className="text-sm text-ok" role="status" data-testid="referral-codes-note">
          {note}
        </p>
      )}
      <Actions version={version} onChange={() => setVersion((v) => v + 1)} />
      <ActionForm
        settings={settings}
        auto={autoNew}
        onAutoDone={onAutoDone}
        onCreated={(a) => {
          setNote(
            a.status === 'applied'
              ? `Акция создана в Ozon (№ ${a.ozon_action_id}). ${a.codes ? `Промокодов загружено: ${a.codes}.` : 'Промокоды Ozon готовит не сразу — нажмите «Загрузить коды» через несколько минут.'}`
              : `Акция не создана: ${a.error ?? a.status_title}`,
          )
          setVersion((v) => v + 1)
        }}
      />
    </div>
  )
}

// ---------- выдача участнику ----------

export function RewardModal({ row, settings, onClose, onDone }: { row: Participant; settings: ReferralSettings; onClose: () => void; onDone: (m: string) => void }) {
  // выданный, но не отправленный код — сначала он: второй выдавать не нужно (11.10)
  const pending = row.rewards.codes.find((c) => !c.sent_on) ?? null
  const [code, setCode] = useState<IssuedCode | null>(pending)
  const [error, setError] = useState<string | null>(null)
  const [channel, setChannel] = useState<SentChannel>(settings.messages.channel)
  const [busy, setBusy] = useState(false)
  async function issue() {
    setBusy(true)
    setError(null)
    try {
      setCode(await issueReward(row.id))
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  async function sent(copied: boolean) {
    if (!code) return
    try {
      await markRewardSent(code.id, { channel, sent_on: null, note: null })
      onDone(
        copied
          ? `Сообщение с промокодом ${code.code} скопировано — вставьте его в чат. Отмечено отправленным (${settings.channels[channel]})`
          : `Промокод ${code.code} для ${row.name} отмечен отправленным`,
      )
    } catch (err) {
      setError(errorMessage(err))
    }
  }
  return (
    <Modal title={`Промокод для ${row.name}`} onClose={() => (code && code !== pending ? onDone(`${row.name}: выдан промокод ${code.code}`) : onClose())}>
      <div className="space-y-4" data-testid="reward-modal">
        <p className="text-sm text-muted">
          Друзья выкупили {row.stats.bought} {plural(row.stats.bought, 'раз', 'раза', 'раз')} · положено промокодов {row.rewards.earned}, выдано {row.rewards.issued}.
        </p>
        {!code ? (
          <Button variant="primary" onClick={issue} disabled={busy || row.rewards.available < 1} data-testid="reward-issue">
            <Ticket className="h-4 w-4" aria-hidden /> Выдать промокод
          </Button>
        ) : (
          <>
            {code === pending && <p className="text-sm">Этот промокод уже выдан, но ещё не отмечен отправленным.</p>}
            <div className="rounded-lg border border-line p-3">
              <CopyText value={code.code} label="Скопировать промокод" testid="reward-code">
                <span className="font-mono text-lg font-semibold">{code.code}</span>
              </CopyText>
              <p className="mt-1 text-xs text-muted">
                Скидка {code.discount} · действует до {fmtDay(code.valid_until)}
              </p>
            </div>
            <MessageBox text={code.message} testid="reward-message" />
            <Field label="Где отправили" htmlFor="reward-channel">
              <select id="reward-channel" value={channel} onChange={(e) => setChannel(e.target.value as SentChannel)} className={selectClass}>
                {Object.entries(settings.channels).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
            <div className="flex flex-wrap gap-2">
              <CopyAndMark text={code.message} size="md" variant="primary" onMark={() => sent(true)} testid="reward-copy-mark" />
              <Button onClick={() => sent(false)} data-testid="reward-sent">
                Только отметить отправленным
              </Button>
            </div>
          </>
        )}
        {error && (
          <p className="text-sm text-bad" role="alert" data-testid="reward-error">
            {error}
          </p>
        )}
      </div>
    </Modal>
  )
}
