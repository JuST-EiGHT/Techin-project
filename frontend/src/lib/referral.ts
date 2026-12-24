// «Продвижение → Реферальная программа» (шаг 11.7): тем, кто оставил отзыв, — личная ссылка с кодом участника в
// utm_content; продавец отправляет её сам и отмечает «Отправлено». Покупки друзей — 11.8, промокоды — 11.9.
import { api } from '@/lib/api'
import { saveFile } from '@/lib/download'

export type SentChannel = 'ozon_chat' | 'outside' | 'review' | 'other'
export type Target = 'product' | 'store'

export type Program = { campaign_name: string; utm_source: string; utm_medium: string; store_url: string | null; defaults: boolean }

/** saved_amount — правило раньше сохранили в рублях, value — подобранный процент. */
export type RewardRule = { every: number; type: 'percent' | 'currency'; value: string; defaults: boolean; saved_amount: string | null }

/** Скидка в ₽ → целый процент: Ozon принимает промокоды только в процентах. */
export type RubPercent = { amount: string; percent: string; typical_price: string; typical_off: string; min_off: string; max_off: string }

/** Шаблон сообщения (11.10): текст с подстановками в фигурных скобках. */
export type MessageTemplate = {
  text: string
  default: string
  is_default: boolean
  placeholders: { key: string; hint: string; required: boolean; sample: string }[]
  preview: string
}
export type Messages = { invite: MessageTemplate; reward: MessageTemplate; channel: SentChannel }
export type Reminders = { report_days: number; codes_min: number; defaults: boolean }

export type ReferralSettings = {
  messages: Messages
  reminders: Reminders
  reward: RewardRule
  reports: { orders: [string, string] | null; sources: [string, string] | null }
  program: Program
  utm_prefix: string | null
  campaign: string | null
  channels: Record<SentChannel, string>
}

export type Participant = {
  id: string
  code: string
  name: string
  product: { id: string; offer_id: string; name: string | null; sku: number | null } | null
  review_date: string | null
  note: string | null
  target: Target
  link_id: string
  url: string
  status: 'new' | 'sent'
  sent: { channel: SentChannel; channel_title: string; sent_on: string; note: string | null; marked_at: string } | null
  created_at: string
  deleted: boolean
  stats: FriendStats
  rewards: Rewards
  message: string // готовое сообщение с личной ссылкой (11.10)
}

/** Покупки друзей (11.8) — по отчётам Ozon «Внешний трафик». */
export type FriendStats = {
  sessions: number | null
  orders: number
  bought: number
  returned: number
  waiting: number
  unverified: number
  bought_sum: string
  last_order: string | null
}

export type IssuedCode = {
  id: string
  code: string
  discount: string
  valid_until: string
  issued_at: string
  sent_on: string | null
  sent_channel: string | null
  message: string // готовое сообщение с промокодом (11.10)
}
export type Rewards = { earned: number; issued: number; available: number; codes: IssuedCode[] }

export type ParticipantTab = 'all' | 'new' | 'sent' | 'bought' | 'reward' | 'deleted'

export type ParticipantList = { items: Participant[]; total: number; counts: Record<ParticipantTab, number> }

export type ParticipantFilters = {
  tab: ParticipantTab
  search?: string
  date_from?: string
  date_to?: string
  channel?: string
  product_id?: string
}

export type ParticipantEvent = { kind: string; title: string; channel: string | null; sent_on: string | null; note: string | null; created_at: string }

const clean = (f: ParticipantFilters) => Object.fromEntries(Object.entries(f).filter(([, v]) => v !== undefined && v !== ''))

export const getReferralSettings = () => api.get<ReferralSettings>('/referral/settings').then((r) => r.data)

export const saveReferralSettings = (body: { campaign_name: string; utm_source: string; utm_medium: string; store_url: string | null }) =>
  api.put<ReferralSettings>('/referral/settings', body).then((r) => r.data)

export const listParticipants = (f: ParticipantFilters) =>
  api.get<ParticipantList>('/referral/participants', { params: clean(f) }).then((r) => r.data)

export const exportParticipants = (f: ParticipantFilters) =>
  saveFile(api.get('/referral/participants/export', { params: clean(f), responseType: 'blob' }), 'referral.xlsx')

export const createParticipant = (body: { name: string; product_id: string | null; review_date: string | null; note: string | null; target: Target }) =>
  api.post<Participant>('/referral/participants', body).then((r) => r.data)

export const updateParticipant = (id: string, body: Partial<{ name: string; review_date: string | null; note: string }>) =>
  api.patch<Participant>(`/referral/participants/${id}`, body).then((r) => r.data)

export const markSent = (id: string, body: { channel: SentChannel; sent_on: string | null; note: string | null }) =>
  api.post<Participant>(`/referral/participants/${id}/sent`, body).then((r) => r.data)

export const unmarkSent = (id: string) => api.post<Participant>(`/referral/participants/${id}/unsent`).then((r) => r.data)

export const removeParticipant = (id: string) => api.delete(`/referral/participants/${id}`)

export const restoreParticipant = (id: string) => api.post<Participant>(`/referral/participants/${id}/restore`).then((r) => r.data)

export const participantEvents = (id: string) =>
  api.get<ParticipantEvent[]>(`/referral/participants/${id}/events`).then((r) => r.data)

/** Зачем каждая настройка (правило 15). */
export const PROGRAM_WHY = {
  campaign: 'Идёт в метку utm_campaign после префикса магазина: по ней покупки друзей видны в отчётах Ozon отдельно от остальной рекламы.',
  labels: 'utm_source и utm_medium — общие у всех ссылок программы; по ним программа отделяется от другой рекламы в отчётах.',
  store: 'Нужна, если хотите вести ссылку не на товар из отзыва, а на весь магазин. Скопируйте адрес страницы магазина в Ozon.',
}

// ---------- 11.8: отчёты и покупки друзей ----------

export type TrafficReport = {
  id: string
  kind: 'sources' | 'orders'
  kind_title: string
  filename: string
  period_start: string | null
  period_end: string | null
  period_from_name: boolean
  has_detail: boolean
  rows_count: number
  warnings: string[]
  uploaded_at: string
  deleted: boolean
}

export type PurchaseStatus = 'bought' | 'returned' | 'cancelled' | 'waiting' | 'not_found' | 'ambiguous' | 'no_number'

export type Purchase = {
  participant_id: string
  participant_name: string
  code: string
  day: string
  sku: number | null
  product_name: string
  product_id: string | null
  kind: 'session' | 'window'
  qty: number
  amount: string | null
  amount_no_promo: string | null
  order_number: string | null
  found_order: string | null
  status: PurchaseStatus
  status_title: string
  hint: string | null
}

export type PurchaseList = { items: Purchase[]; total: number; counts: Record<string, number> }

export const uploadTrafficReport = (file: File) => {
  const form = new FormData()
  form.append('file', file)
  return api.post<{ report: TrafficReport; duplicate: boolean; message: string }>('/traffic/reports', form).then((r) => r.data)
}
export const listTrafficReports = (includeDeleted = false) =>
  api.get<TrafficReport[]>('/traffic/reports', { params: { include_deleted: includeDeleted || undefined } }).then((r) => r.data)
export const hideTrafficReport = (id: string) => api.delete(`/traffic/reports/${id}`)
export const restoreTrafficReport = (id: string) => api.post<TrafficReport>(`/traffic/reports/${id}/restore`).then((r) => r.data)
export const listPurchases = (participantId?: string) =>
  api.get<PurchaseList>('/referral/purchases', { params: { participant_id: participantId } }).then((r) => r.data)

// ---------- 11.9: промокоды ----------

export type ActionProduct = {
  product_id: string
  offer_id: string
  name: string | null
  price: string | null
  discounted: string | null
  unit_profit: string | null
  max_percent: string | null
  reason: string | null
}

export type ActionPreview = {
  id: string
  title: string
  discount_type: 'percent' | 'currency'
  discount_value: string
  date_start: string
  date_end: string
  count_codes: number
  budget: number
  products: ActionProduct[]
  blocked: ActionProduct[]
  ozon_request: Record<string, unknown>
  expires_at: string
}

export type ActionRow = {
  id: string
  status: 'applied' | 'failed' | 'unknown'
  status_title: string
  ozon_action_id: number | null
  title: string
  discount_type: 'percent' | 'currency'
  discount_value: string
  date_start: string
  date_end: string
  active: boolean
  count_codes: number
  budget: number
  products: number
  blocked: number
  error: string | null
  created_at: string
  codes_loaded_at: string | null
  codes: number
  issued: number
  free: number
}

export const saveRewardRule = (body: { every: number; type: 'percent' | 'currency'; value: string }) =>
  api.put<RewardRule>('/referral/reward-rule', body).then((r) => r.data)
export const rubToPercent = (amount: string) =>
  api.get<RubPercent>('/referral/reward-percent', { params: { amount } }).then((r) => r.data)
export const previewAction = (body: {
  discount_type: 'percent' | 'currency'
  discount_value: string
  date_start: string | null
  date_end: string | null
  count_codes: number
  budget: number | null
  title: string | null
}) => api.post<ActionPreview>('/referral/actions/preview', body).then((r) => r.data)
export const applyAction = (id: string) => api.post<ActionRow>(`/referral/actions/${id}/apply`, { confirmed: true }).then((r) => r.data)
export const listActions = () => api.get<ActionRow[]>('/referral/actions').then((r) => r.data)
export const loadCodes = (id: string) => api.post<ActionRow>(`/referral/actions/${id}/codes`).then((r) => r.data)
export const issueReward = (participantId: string) =>
  api.post<IssuedCode>(`/referral/participants/${participantId}/reward`).then((r) => r.data)
export const markRewardSent = (rewardId: string, body: { channel: SentChannel; sent_on: string | null; note: string | null }) =>
  api.post(`/referral/rewards/${rewardId}/sent`, body)

/** Зачем (правило 15). */
export const REWARD_WHY = {
  rule: 'Сколько выкупленных покупок друзей нужно для одного промокода. Засчитываются только выкупленные и не возвращённые заказы.',
  discount: 'Ozon принимает скидку по промокоду только в процентах. Введите рубли — сервис подберёт целый процент, который даёт примерно столько же у товара с обычной для вашего магазина ценой. На дешёвых товарах скидка выйдет меньше, на дорогих — больше.',
  action: 'Промокоды выдаёт Ozon в акции «Скидка по промокоду». Скидку оплачиваете вы — поэтому в акцию попадают только товары, у которых со скидкой прибыль не ниже минимальной (Настройки → Прибыльность).',
  budget: 'Ozon остановит акцию, когда скидки по промокодам наберут эту сумму. По умолчанию — каждый код по самой дорогой цене из акции.',
}

// ---------- 11.10: тексты сообщений и напоминания ----------

export const saveMessages = (body: { invite: string | null; reward: string | null; channel: SentChannel }) =>
  api.put<ReferralSettings>('/referral/messages', body).then((r) => r.data)
export const saveReminders = (body: { report_days: number; codes_min: number }) =>
  api.put<ReferralSettings>('/referral/reminders', body).then((r) => r.data)

const SLOT = /\{([^{}\s]{1,32})\}/g

/** Как сервер (engine/referral_messages.render): нет значения — подстановка и лишние пробелы убираются; между числом и
 *  «%» / «₽» — неразрывный пробел. */
export function renderMessage(text: string, values: Record<string, string | null | undefined>): string {
  const out = text.replace(SLOT, (m, k: string) => (k in values ? values[k] ?? '' : m))
  return out
    .split('\n')
    .map((l) => l.split(/\s+/).filter(Boolean).join(' ').replaceAll(' ,', ',').replaceAll(' .', '.').replace(/(\d) ([%₽])/g, '$1\u00a0$2'))
    .join('\n')
    .trim()
}

/** Зачем (правило 15). */
export const MESSAGES_WHY = {
  invite: 'Сервис подставит имя и личную ссылку участника — останется скопировать сообщение одной кнопкой и вставить в чат Ozon.',
  reward: 'Уходит вместе с выданным промокодом: код, скидка и до какого дня действует подставятся сами.',
  channel: 'Куда обычно отправляете сообщения: «Скопировать и отметить» запишет этот канал. Другой канал или дату можно отметить вручную.',
  report: 'Покупки друзей видны только по отчёту Ozon «по заказам» — загружать его приходится вручную. Сервис напомнит, когда последний отчёт устарел.',
  codes: 'Когда свободных промокодов меньше — напомним создать новую акцию: расчёт будет готов, останется проверить и подтвердить. 0 — не напоминать.',
}
