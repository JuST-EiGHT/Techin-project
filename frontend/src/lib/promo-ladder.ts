// Лесенка акций (шаг 9.2, docs/PROMO_LADDER.md): типы ответов API `/promo-ladder` и подписи.
import type { PromoTerm } from '@/lib/promotions'

export const LADDER_HREF = '/dashboard/products/promotions/ladder'

export type LadderSettings = {
  anchor_pct: string
  step_pct: string
  raise_target_pct: string
  raise_step_pct: string
  raise_every_days: number
  step_max_pct: string // шаг больше — предупреждение
  hold_days: number // сколько дней держится ступень, прежде чем входить в следующую
}

/** Дни, когда цена акции — цена покупателя (по ленте). */
export type Span = { start: string; end: string }

export type ProductRef = { id: string; offer_id: string; name: string | null; ozon_sku: number | null }

export type Thresholds = {
  breakeven: string
  floor: string
  floor_by: 'margin' | 'cost' | 'profit'
  target: string | null
  anchor: string | null
  raise_target: string | null
}

export type LadderPromo = {
  promotion_id: string
  title: string
  start: string | null
  end: string | null
  freeze: string | null
  max_price: string | null
  participating: boolean
  current_price: string | null
  current_margin: string | null
  whole_stock: boolean
  boosting: boolean
  frozen: boolean
  in_plan: boolean
  unknown_type: boolean // 9.2b: тип акции не определён — без рекомендации
  highlights: PromoTerm[] // 2–3 главных условия (9.2a)
  terms: PromoTerm[] // все условия — в боковой панели
}

export type StepStatus = 'ok' | 'below_target' | 'forbidden' | 'frozen' | 'ended' | 'no_fit'
export type Step = {
  promotion_id: string
  title: string
  start: string | null
  end: string | null
  freeze: string | null
  max_price: string | null
  participating: boolean
  current_price: string | null
  whole_stock: boolean
  group: number
  role: 'anchor' | 'booster'
  position: number
  order: number | null
  goal: string | null
  upper: string | null
  auto_price: string | null
  owner_price: string | null
  price: string | null
  binding: 'anchor_goal' | 'step' | 'ozon' | 'base' | 'owner' | 'done' | 'plan' | null
  status: StepStatus
  margin: string | null
  profit: string | null
  discount_pct: string | null
  whole_stock_profit: string | null
  warnings: string[]
  highlights: PromoTerm[] // 2–3 главных условия акции (9.2a)
  // очередь по времени (правка 09.12): с какого дня ступень — цена покупателя, с какого дня отправлять вход, до какого
  // момента войти; когда её цена — цена покупателя
  enter_day: string | null
  send_from: string | null
  enter_to: string | null
  exit_day: string | null // правка 10.12: последний день ступени (следующая входит на следующий день)
  days: number | null // свой срок ступени владельца, дней
  in_ozon_from: string | null // правка 17.12: ступень уже в Ozon — с какого дня; её очередь — enter_day
  visible: Span[]
}

export type TodoKind = 'join' | 'update' | 'leave' | 'cabinet' | 'wait' | 'raise'
export type Todo = {
  kind: TodoKind
  promotion_id: string | null
  title: string
  reason: string
  price: string | null
  current: string | null
  old_price: string | null
  deadline: string | null
  best_before: string | null
  due_at: string | null
  enter_day: string | null // вход: с какого дня ступень — цена покупателя
  enter_from: string | null // вход: по лесенке не раньше (раньше — можно, с предупреждением)
  exit_day: string | null // выйти: последний день ступени
  visible: Span[] // когда цена этой акции — цена покупателя
  urgent: boolean
  deep: boolean
  step_no: number | null
  steps_total: number | null
  sendable: boolean
  locked: boolean // акция с общей предельной ценой: лесенка её цену не отправляет (9.2b)
  ready: boolean
  hold?: boolean // правка 17.12: поднять до цены идущей ступени — вошла в Ozon раньше очереди
}

export type Segment = {
  start: string
  end: string
  price: string
  promotions: string[]
  lowest: string | null
  below_floor: boolean
  anchor_broken: boolean
  gap: boolean
}

export type Plan = {
  product: ProductRef
  price: string | null
  old_price: string | null
  cost: string | null
  on_hand: number
  now_price: string | null
  thresholds: Thresholds | null
  settings: LadderSettings
  has_ladder: boolean
  version_no: number | null
  saved_at: string | null
  recommended: boolean
  stale: string[]
  problem: string | null
  promos: LadderPromo[]
  steps: Step[]
  todo: Todo[]
  timeline: Segment[]
  common_count: number // бустинги этого товара — во вкладке «Общая цена» (9.2b)
}

export type OverviewTab = 'due' | 'active' | 'can_start' | 'stale' | 'raise' | 'all'
export type OverviewRow = {
  product: ProductRef
  price: string | null
  has_ladder: boolean
  version_no: number | null
  saved_at: string | null
  steps: number
  promos: number
  ready: number
  urgent: number
  next: Todo | null
  stale: boolean
  raising: boolean
  can_start: boolean
  target: string | null
  anchor: string | null
  floor: string | null
  problem: string | null
}
export type Overview = {
  tab: OverviewTab
  counts: Record<OverviewTab, number>
  items: OverviewRow[]
  settings: LadderSettings
  common_count: number // товаров во вкладке «Общая цена» (9.2b)
  own_count: number
}

export type ActionStatus = 'preview' | 'blocked' | 'stale' | 'sending' | 'applied' | 'rejected' | 'failed' | 'unknown' | 'skipped' | 'outside'
export type LadderAction = {
  id: string
  product_id: string
  kind: string
  promotion_id: string | null
  title: string
  price: string | null
  old_price: string | null
  current: string | null
  status: ActionStatus
  errors: string[]
  warnings: string[]
  message: string | null
  created_at: string
  finished_at: string | null
}
export type PreviewResult = {
  batch_id: string
  created_at: string
  expires_at: string
  items: LadderAction[]
  applicable: number
  confirmation: 'confirm' | 'word' | null
}
export type ApplyResult = { batch_id: string; items: LadderAction[]; counts: Record<string, number> }
export type History = {
  versions: { id: string; no: number; created_at: string; reason: string; note: string | null; closed_at: string | null }[]
  actions: LadderAction[]
}

/** Действие для отправки: товар, что сделать, акция (у подъёма цены без скидок — нет). */
export type ActionItem = { product_id: string; kind: TodoKind; promotion_id: string | null }

export const STEP_STATUS: Record<StepStatus, { label: string; tone: 'ok' | 'warn' | 'bad' | 'muted' }> = {
  ok: { label: 'выше целевой', tone: 'ok' },
  below_target: { label: 'ниже целевой', tone: 'warn' },
  forbidden: { label: 'нельзя', tone: 'bad' },
  frozen: { label: 'заморожена', tone: 'muted' },
  ended: { label: 'закончилась', tone: 'muted' },
  no_fit: { label: 'не помещается', tone: 'warn' },
}

/** Какой порог задал цену ступени (docs/PROMO_LADDER.md, п. 4). */
export const BINDING: Record<NonNullable<Step['binding']>, string> = {
  anchor_goal: 'цель якоря: целевая + запас',
  step: 'шаг ниже предыдущей ступени',
  ozon: 'потолок Ozon — цена входа',
  base: 'ниже цены без скидок',
  owner: 'ваша цена',
  done: 'уже в акции — цена как в Ozon',
  plan: 'цена из сохранённого плана',
}

export const FLOOR_BY: Record<Thresholds['floor_by'], string> = {
  margin: 'маржа «низкой маржи» из настроек',
  cost: 'себестоимость с НДС × 2',
  profit: 'минимальная допустимая прибыль',
}

export const ACTION_STATUS: Record<ActionStatus, { label: string; tone: 'ok' | 'warn' | 'bad' | 'muted' | 'accent' }> = {
  preview: { label: 'можно отправить', tone: 'accent' },
  blocked: { label: 'нельзя', tone: 'bad' },
  stale: { label: 'данные изменились', tone: 'warn' },
  sending: { label: 'отправляется', tone: 'muted' },
  applied: { label: 'сделано', tone: 'ok' },
  rejected: { label: 'отказ', tone: 'bad' },
  failed: { label: 'ошибка', tone: 'bad' },
  unknown: { label: 'могло примениться', tone: 'warn' },
  skipped: { label: 'не отправлено', tone: 'muted' },
  outside: { label: 'сделано в кабинете Ozon', tone: 'ok' },
}

/** «05.12 14:00» по Москве. */
export const fmtMsk = (iso: string | null) =>
  iso
    ? new Date(iso).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow' })
    : '—'

/** «05.12» по Москве. */
export const fmtDayMsk = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', timeZone: 'Europe/Moscow' }) : '—'

/** Последний день акции: конец ровно в 00:00 по Москве — акция кончилась накануне (у Ozon «12.12 — только один день!»
 *  идёт до 13.12 00:00, её день — 12.12; правка 10.12.2026). */
export const fmtEndDayMsk = (iso: string | null) => {
  if (!iso) return '—'
  const d = new Date(iso)
  const hm = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Europe/Moscow' })
  return fmtDayMsk(hm === '00:00:00' ? new Date(d.getTime() - 1).toISOString() : iso)
}

/** Отрезки дней: «13.12–15.12, 25.12–12.01». */
export const spansText = (spans: Span[]) =>
  spans.map((g) => (g.start === g.end ? fmtIsoDay(g.start) : `${fmtIsoDay(g.start)}–${fmtIsoDay(g.end)}`)).join(', ')

/** «2026-12-05» → «05.12». */
export const fmtIsoDay = (d: string) => d.split('-').reverse().slice(0, 2).join('.')
