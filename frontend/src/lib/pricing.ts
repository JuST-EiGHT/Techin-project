// Калькулятор цены (шаг 4.2): типы ответов /price и подписи — общие для страницы цен и панели товара.
import type { CustomerPriceFields } from '@/components/customer-price'

export type Breakdown = {
  price: string
  commission: string
  acquiring: string
  ad: string
  logistics: string
  storage: string
  other: string
  cost: string // себестоимость с НДС поставщика
  vat: string // НДС к уплате
  income_tax: string // налог с дохода
  profit: string // до налога на прибыль
  margin: string | null
  profit_tax: string
  net: string
  extra?: string // доп. расходы продавца, % от цены → ₽ (правка 06.11.2026)
  returns?: string // возвраты и невыкупы на 1 шт. (4.2a)
  writeoff?: string // списание возвращённого после покупки товара на 1 шт. (18.12.2026)
}

/** Свои расходы товара, сохранённые для всех расчётов (PUT /price/extras/{id}). */
export type SavedExtras = {
  storage: string | null
  other: string | null
  extra_pct: string | null
  ad_pct?: string | null // реклама, % — своя у товара вместо факта (4.2a)
  note: string | null
}

/** Расходы для всех товаров (правка 11.11.2026); null — не задано. */
export type AllExtras = { ad_pct: string | null; storage: string | null; other: string | null; extra_pct: string | null }

/** Откуда значение «для всех товаров» в sources расчёта. */
export const FOR_ALL = 'для всех товаров'

/** Факт по начислениям Ozon за окно продаж (4.2a): выкуп, из чего реклама, оценки магазина. */
export type CalcFacts = {
  days: number | null
  qty: number
  own: boolean // у товара свои продажи за окно
  not_bought: number
  returned: number
  buyout_pct: string | null
  ad_own_pct: string | null // реклама с артикулом товара, % его продаж
  ad_shared_pct: string | null // реклама без товара (кампании), % продаж магазина
  storage_by_report: boolean
  shop_storage: string | null
  shop_returns: string | null
  shop_ads_pct: string | null
}

export type CalcTax = { title: string; known: boolean; notes: string[]; profit_tax_pct: string }

export type CalculateResponse = {
  product: { id: string; offer_id: string; name: string | null }
  inputs: {
    cost: string | null
    supplier_vat: string
    cost_with_vat: string | null
    commission_pct: string | null
    acquiring_pct: string
    ad_pct: string
    logistics: string | null
    logistics_source: 'product' | 'shop' | 'manual' | null
    logistics_text: string
    storage: string
    other: string
    extra_pct?: string // доп. расходы, % от цены: свои у товара или общие магазина
    shop_extra_pct?: string // общие доп. расходы магазина, %
    saved?: SavedExtras | null
    returns?: string // возвраты и невыкупы на 1 шт. (4.2a)
    facts?: CalcFacts | null
    for_all?: AllExtras | null // что задано для всех товаров (правка 11.11.2026)
    target_margin_pct: string
    price: string | null
    promo_price: string | null
    sources: Record<string, string>
  }
  tax: CalcTax
  missing: string[]
  result: {
    min_price: string | null
    min_error: string | null
    target_price: string | null
    target_error: string | null
    profitable: boolean | null
    current: Breakdown | null
    promo: Breakdown | null
    what_if?: Breakdown[] // «а если поставить …» (10.15) — по ценам запроса
    explain?: Record<string, string> // строка разбора → как посчитана, с цифрами («?» у строки, 16.11.2026)
    floor_price?: string | null // цена с минимальной допустимой прибылью (настройка 10.26); не задана — null
    floor_ok?: boolean | null // текущая цена не ниже неё
    min_profit?: string | null // сама настройка, ₽ с продажи
  } | null
  promo_title: string | null
}

/** Свои значения для расчёта: пустая строка — «как в данных». */
export type Overrides = {
  ad_pct: string
  target_margin_pct: string
  logistics: string
  storage: string
  other: string
  extra_pct: string
  returns: string
  price: string
}

/** Доп. расходы — зачем и что войдёт (правило 15). */
export const EXTRA_WHY =
  'Ваши расходы долей цены, которых нет в начислениях Ozon: фулфилмент, кредит, бонус менеджеру и т. п. Входят в минимальную и целевую цену и маржу во всех таблицах.'

export type PriceRow = CustomerPriceFields & {
  id: string
  offer_id: string
  name: string | null
  ozon_sku: number | null
  is_archived: boolean
  price: string | null
  min_price: string | null
  target_price: string | null
  margin: string | null
  unit_profit: string | null
  below_min: boolean
  below_target: boolean
  gap_pct: string | null
  promo: { title: string; action_price: string; margin: string | null; count: number; added_automatically: boolean } | null
  logistics: string | null
  logistics_source: 'product' | 'shop' | null
  missing: string[]
  errors: string[]
}

export type PriceFilter = 'below_min' | 'below_target' | 'promo_loss' | 'no_data'

export type PricesPage = {
  items: PriceRow[]
  total: number
  limit: number
  offset: number
  counts: { all: number } & Record<PriceFilter, number>
  settings: { ad_pct: string; target_margin_pct: string; defaults: boolean; for_all?: AllExtras | null }
  tax: CalcTax
  shop_logistics: {
    per_unit: string | null
    text: string
    returns?: string | null // 4.2a: средние магазина за окно
    storage?: string | null
    ads_pct?: string | null
    unattributed_ads_pct?: string | null
    storage_by_report?: boolean
  }
}

export type Suggestion = {
  id: string
  offer_id: string
  name: string | null
  price: string
  min_price: string
  target_price: string | null
  margin: string | null
  raise_to: string
  raise_pct: string
}

export type Suggestions = { loss: Suggestion[]; loss_count: number; underpriced: Suggestion[]; underpriced_count: number }

export const PRICE_FILTERS: { value: PriceFilter; label: string; hint: string }[] = [
  { value: 'below_min', label: 'Ниже минимальной', hint: 'Каждая продажа по текущей цене — в минус' },
  { value: 'below_target', label: 'Ниже целевой', hint: 'В плюс, но меньше вашей целевой маржи' },
  { value: 'promo_loss', label: 'В акции в минус', hint: 'Цена в акции ниже минимальной' },
  { value: 'no_data', label: 'Не посчитать', hint: 'Нет себестоимости, комиссии или данных о логистике' },
]

export const AD_WHY =
  'Реклама — по начислениям Ozon: своя реклама товара («Звёздные товары») и реклама без товара — оплата за клик и за заказ, её Ozon начисляет по кампании, а не по товару, поэтому делим её по доле в продажах (оценка). Своё значение, сохранённое для товара, заменит факт.'
/** Настройка «реклама %» магазина — когда данных нет (4.2a). */
export const AD_SETTING_WHY =
  'Только пока данных нет: магазин ещё ничего не продавал или начисления не загружены. Как только начисления появятся, реклама считается по ним — по каждому товару.'
export const MARGIN_WHY =
  'Целевая маржа — сколько процентов от цены вы хотите оставлять себе (до налога на прибыль). По ней считается целевая цена; минимальная — при марже 0.'

/** Число из поля ввода («12,5» → «12.5»); пусто — null, не число — NaN. */
export function fieldNumber(text: string): number | null {
  const t = text.replace(/\s/g, '').replace(',', '.')
  return t === '' ? null : Number(t)
}

// Изменение цены в Ozon (шаг 6.2): предпросмотр → применение по preview_id.
export type PricePreview = {
  preview_id: string
  created_at: string
  expires_at: string // после — не применить, нужен новый предпросмотр
  can_apply: boolean
  errors: string[] // блокируют
  warnings: string[]
  product: { id: string; offer_id: string; name: string | null }
  price_before: string | null // сейчас в Ozon
  price_after: string
  old_price: string | null // зачёркнутая — сервис её не меняет
  min_price_ozon: string | null
  change_pct: string | null
  change_rub: string | null
  floor: string | null // ниже нельзя: себестоимость с НДС × 1,05
  allowed_from: string | null // что можно за один раз
  allowed_to: string | null
  next_change_at: string | null
  profit_before: string | null
  profit_after: string | null
  margin_before: string | null
  margin_after: string | null
  min_price: string | null // наша минимальная (без убытка)
  target_price: string | null
  margin_note: string | null
  price_checked_at: string | null
  price_fresh: boolean
  reason: string | null
  rollback_of?: { id: string; created_at: string; price_before: string | null; price_after: string | null } | null
}

export type PriceApplyResult = {
  change_id: string
  status: string
  applied: boolean
  price_before: string | null
  price_after: string
  warnings: string[]
  message: string
}

// Массовое изменение цен (шаг 6.3).
export type BulkWay = 'target_margin' | 'percent' | 'min_plus' | 'file'
export type BulkGroup = 'ok' | 'warn' | 'blocked'

export type BulkPreviewItem = CustomerPriceFields & {
  preview_id: string
  product: { id: string; offer_id: string; name: string | null }
  group: BulkGroup
  price_before: string | null
  price_after: string | null // null — цену не посчитать
  change_pct: string | null
  note: string | null // «по стратегии — …, за один раз можно до …»
  line: number | null // строка файла
  errors: string[]
  warnings: string[]
  profit_before: string | null
  profit_after: string | null
  margin_before: string | null
  margin_after: string | null
}

export type BulkPreview = {
  batch_id: string | null // null — менять нечего
  created_at: string
  expires_at: string
  description: string | null
  strategy: string | null
  price_fresh: boolean
  warnings: string[]
  counts: { ok: number; warn: number; blocked: number; unchanged: number; total: number }
  items: BulkPreviewItem[]
  file: { rows: number; unchanged: number; errors: { line: number; offer_id: string; message: string }[] } | null
}

export type BulkItemStatus = 'applied' | 'rejected' | 'failed' | 'unknown' | 'blocked' | 'queued' | 'sending' | 'not_applied'

export type BulkStatus = {
  batch_id: string
  started: boolean
  finished: boolean
  total: number
  counts: Record<BulkItemStatus, number>
  batches: { no: number; size: number; state: 'waiting' | 'sending' | 'done'; applied: number; rejected: number; failed: number; unknown: number }[]
  items: {
    preview_id: string
    product: { id: string; offer_id: string; name: string | null }
    status: BulkItemStatus
    price_before: string | null
    price_after: string | null
    batch_no: number | null
    error: string | null
  }[]
  message: string | null
}

export const BULK_LIMIT = 500
export const BULK_CONFIRM_ABOVE = 10
export const BULK_WORD_ABOVE = 50
export const BULK_WORD = 'ПОДТВЕРЖДАЮ'
export const OZON_BATCH = 100

// История изменений цен и откат (шаг 6.4).
export type PriceChangeStatus = 'applied' | 'blocked' | 'rejected' | 'failed' | 'unknown' | 'queued'
export type PriceChangeKind = 'single' | 'bulk' | 'rollback' | 'auto'

export type PriceHistoryItem = {
  id: string
  created_at: string
  product: { id: string; offer_id: string; name: string | null }
  kind: PriceChangeKind
  kind_title: string
  reason: string | null
  price_before: string | null
  price_after: string | null
  change_pct: string | null
  status: PriceChangeStatus
  status_title: string
  error: string | null
  warnings: string[]
  batch_id: string | null
  rollback_of: { id: string; created_at: string } | null
  rolled_back_by: { id: string; created_at: string; status: string | null } | null
  can_rollback: boolean
  rollback_block: string | null
}

export type PriceHistoryPage = {
  date_from: string
  date_to: string
  total: number
  limit: number
  offset: number
  counts: Record<PriceChangeStatus | 'not_applied' | 'all', number>
  items: PriceHistoryItem[]
}

export const CHANGE_STATUS_TONE: Record<PriceChangeStatus, 'ok' | 'warn' | 'muted' | 'bad'> = {
  applied: 'ok',
  unknown: 'warn',
  queued: 'warn',
  blocked: 'muted',
  rejected: 'bad',
  failed: 'bad',
}
