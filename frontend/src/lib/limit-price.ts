// Общая цена товара в бустингах (шаг 9.2b): типы API /limit-price и подписи.
import type { PricePreview } from '@/lib/pricing'
import type { ProductRef } from '@/lib/promo-ladder'
import type { PromoTerm } from '@/lib/promotions'

export type LevelStatus = 'ok' | 'below_target' | 'below_floor' | 'unknown'
export type Level = {
  price: string
  inside: string[] // акции, где товар при этой цене
  boost: string | null // точно будет, %
  boost_to: string | null // может быть
  margin: string | null
  profit: string | null
  status: LevelStatus
  recommended: boolean
  skipped: boolean
}
export type LimitOffer = {
  promotion_id: string
  title: string
  threshold: string | null
  participating: boolean
  active: boolean
  start: string | null
  end: string | null
  freeze: string | null
  frozen: boolean
  boost: string | null
  boost_to: string | null
  auto_added: boolean
  price_before_auto_add: string | null
  skip: boolean
  highlights: PromoTerm[]
  terms: PromoTerm[]
}
export type LimitExtra = {
  promotion_id: string
  title: string
  participating: boolean
  start: string | null
  end: string | null
  pct: string | null
  price: string | null
  margin: string | null
}
export type LimitStep = {
  price: string
  enter: string
  exit: string | null // пусто — держится, пока идут акции
  kind: 'raise' | 'lower' | 'keep'
  inside: string[]
  joins: string[]
  leaves: string[]
  changes: string[]
  boost: string | null
  boost_to: string | null
  margin: string | null
  profit: string | null
  status: LevelStatus
  days: number | null
  parts: number
}
export type LimitTodo = { kind: 'hold' | 'raise' | 'lower' | 'restore'; goal: string; price: string; reason: string }
export type LimitMode = 'steps' | 'single'
export type LimitPlan = {
  product: ProductRef
  price: string | null
  old_price: string | null
  cost: string | null
  on_hand: number
  target: string | null
  floor: string | null
  floor_by: 'margin' | 'cost' | 'profit' | null
  offers: LimitOffer[]
  extras: LimitExtra[]
  levels: Level[]
  now: Level | null
  mode: LimitMode
  own_price: string | null
  hold_days: number
  steps: LimitStep[]
  next: LimitStep | null
  end: 'levels' | 'floor' | 'promos' | null
  raise_blocked: string[]
  todo: LimitTodo | null
  has_plan: boolean
  version_no: number | null
  saved_at: string | null
  stale: string[]
  check: { status: 'pending' | 'ok' | 'differs'; texts: string[] } | null
  problem: string | null
  own_count: number
}
/** Выбор владельца — что уходит в расчёт и сохраняется. */
export type LimitChoice = { mode: LimitMode; price: string | null; hold_days: number; days: Record<string, number>; skip: string[] }

export type LimitTab = 'all' | 'due' | 'active' | 'can_start' | 'stale'
export type LimitRow = {
  product: ProductRef
  price: string | null
  offers: number
  inside: number
  now: Level | null
  best: Level | null
  has_plan: boolean
  mode: LimitMode | null
  todo: LimitTodo | null
  next_day: string | null
  next_price: string | null
  stale: boolean
  problem: string | null
  can_start: boolean
  due: boolean
}
export type LimitOverview = { items: LimitRow[]; counts: Record<LimitTab, number>; own_count: number }
export type LimitPreview = { action_id: string; goal: string; price: PricePreview }
export type LimitHistory = {
  versions: { no: number; created_at: string; mode: LimitMode; closed_at: string | null; steps: { price: string; enter: string; exit: string | null }[] }[]
  actions: { id: string; created_at: string; current: string | null; price: string; goal: string; status: string; message: string | null }[]
}

export const MODE: Record<LimitMode, string> = { steps: 'Ступени по порогам', single: 'Одна цена' }
export const LEVEL_STATUS: Record<LevelStatus, { label: string; tone: 'ok' | 'warn' | 'bad' | 'muted' } | null> = {
  ok: null,
  below_target: { label: 'маржа ниже целевой', tone: 'warn' },
  below_floor: { label: 'ниже границы', tone: 'bad' },
  unknown: { label: 'маржу не посчитать', tone: 'muted' },
}

const num = (v: string) => Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 2 })
/** «65 %», «15–55 %»: у «Эластичного» между крайними ценами точный процент знает только Ozon. */
export function boostText(low: string | null, high: string | null): string {
  if (low === null && high === null) return '—'
  if (low !== null && high !== null && Number(high) > Number(low)) return `${num(low)}–${num(high)} %`
  return low !== null ? `${num(low)} %` : `до ${num(high!)} %`
}
