'use client'
// Лесенка акций (шаг 9.2): настройки лесенки и окно отправки — предпросмотр → подтверждение → Ozon → итог по каждому
// действию. Сервис только предлагает: в Ozon уходит лишь то, что владелец отправил кнопкой.
import { useEffect, useState } from 'react'

import { FormError } from '@/components/AuthForm'
import { Modal } from '@/components/planning/ui'
import { rub } from '@/components/reports'
import { Badge, Button } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import {
  ACTION_STATUS,
  type ActionItem,
  type ApplyResult,
  type LadderAction,
  type LadderSettings,
  type PreviewResult,
} from '@/lib/promo-ladder'

const CONFIRM_WORD = 'ПОДТВЕРЖДАЮ'

const FIELDS: { key: keyof LadderSettings; label: string; unit: string; hint: string }[] = [
  {
    key: 'anchor_pct',
    label: 'Запас якоря над целевой ценой',
    unit: '%',
    hint: 'Первая акция цикла встаёт на целевую цену плюс этот запас — чтобы у следующих ступеней было куда снижаться.',
  },
  {
    key: 'step_pct',
    label: 'Шаг между ступенями: не меньше',
    unit: '%',
    hint: 'Каждая усиливающая акция — ниже предыдущей хотя бы на столько, даже если Ozon разрешает выше. 1 % при цене 1 800 ₽ — 18 ₽.',
  },
  {
    key: 'step_max_pct',
    label: 'Шаг между ступенями: не больше',
    unit: '%',
    hint: 'Если Ozon в акции разрешает только цену ниже или своя цена опускает сильнее, у ступени будет предупреждение о перепаде.',
  },
  {
    key: 'hold_days',
    label: 'Сколько дней держится ступень',
    unit: 'дн.',
    hint: 'Покупатель видит самую низкую цену из акций, поэтому следующая, более дешёвая акция входит не раньше, чем предыдущая продержится столько дней. Короткая акция держится, сколько идёт.',
  },
  {
    key: 'raise_target_pct',
    label: 'Защитный подъём: запас над целевой',
    unit: '%',
    hint: 'Если без акций товар продаётся ниже границы, сервис предложит поднять цену без скидок до целевой плюс этот запас.',
  },
  {
    key: 'raise_step_pct',
    label: 'Защитный подъём: шаг',
    unit: '%',
    hint: 'На сколько поднимать за один раз — плавно, чтобы покупатели и Ozon не видели скачка.',
  },
  { key: 'raise_every_days', label: 'Защитный подъём: раз в', unit: 'дн.', hint: 'Сколько дней ждать между шагами подъёма.' },
]

/** Настройки лесенки магазина — на странице «Рекомендуемые акции» и в «Настройках → Цены». */
export function LadderSettingsForm({ onSaved, testid = 'ladder-settings' }: { onSaved?: (s: LadderSettings) => void; testid?: string }) {
  const [values, setValues] = useState<Record<string, string> | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    api
      .get<LadderSettings>('/promo-ladder/settings')
      .then((r) => setValues(Object.fromEntries(FIELDS.map((f) => [f.key, String(Number(r.data[f.key]))]))))
      .catch((err) => setError(errorMessage(err)))
  }, [])

  const save = async () => {
    if (!values) return
    setSaving(true)
    setError(null)
    setSaved(false)
    try {
      const body = Object.fromEntries(FIELDS.map((f) => [f.key, f.unit === 'дн.' ? Number(values[f.key]) : values[f.key].replace(',', '.')]))
      const r = await api.put<LadderSettings>('/promo-ladder/settings', body)
      setSaved(true)
      onSaved?.(r.data)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  if (!values) return error ? <FormError message={error} /> : <p className="text-sm text-muted">Загружаем…</p>
  return (
    <div className="space-y-3" data-testid={testid}>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <label key={f.key} className="block text-sm">
            <span className="font-medium">{f.label}</span>
            <span className="mt-1 flex items-center gap-2">
              <input
                inputMode="decimal"
                value={values[f.key]}
                onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}
                className="h-9 w-24 rounded-lg border border-line bg-card px-2 tabular-nums"
                data-testid={`${testid}-${f.key}`}
              />
              <span className="text-muted">{f.unit}</span>
            </span>
            <span className="mt-1 block text-xs text-muted">{f.hint}</span>
          </label>
        ))}
      </div>
      <FormError message={error} />
      <div className="flex items-center gap-3">
        <Button variant="primary" onClick={save} disabled={saving} data-testid={`${testid}-save`}>
          {saving ? 'Сохраняем…' : 'Сохранить'}
        </Button>
        {saved && <span className="text-sm text-ok">Сохранено — планы с прежними настройками помечены «устарел»</span>}
      </div>
    </div>
  )
}

/** Окно отправки: предпросмотр со свежими данными из Ozon → подтверждение → Ozon → итог по каждому действию. */
export function SendModal({ items, onClose, onDone }: { items: ActionItem[]; onClose: () => void; onDone: () => void }) {
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [result, setResult] = useState<ApplyResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [word, setWord] = useState('')

  useEffect(() => {
    api
      .post<PreviewResult>('/promo-ladder/actions/preview', { items })
      .then((r) => setPreview(r.data))
      .catch((err) => setError(errorMessage(err)))
  }, [items])

  const send = async () => {
    if (!preview) return
    setBusy(true)
    setError(null)
    try {
      const r = await api.post<ApplyResult>('/promo-ladder/actions/apply', {
        batch_id: preview.batch_id,
        confirmed,
        confirm_word: word || null,
      })
      setResult(r.data)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const close = () => (result ? onDone() : onClose())
  const list = result?.items ?? preview?.items ?? []
  const need = preview?.confirmation
  const ready = !!preview && preview.applicable > 0 && (need !== 'confirm' || confirmed) && (need !== 'word' || word.trim().toUpperCase() === CONFIRM_WORD)

  return (
    <Modal title={result ? 'Отправлено в Ozon' : 'Проверка перед отправкой в Ozon'} onClose={close}>
      <div className="space-y-4" data-testid="ladder-send">
        {!preview && !error && <p className="text-sm text-muted">Проверяем свежие данные в Ozon…</p>}
        {list.length > 0 && (
          <ul className="divide-y divide-line rounded-lg border border-line">
            {list.map((a) => (
              <ActionRow key={a.id} a={a} />
            ))}
          </ul>
        )}
        <FormError message={error} />
        {preview && !result && (
          <>
            {preview.applicable === 0 ? (
              <p className="text-sm text-muted">Отправить нечего — причины у каждого действия выше.</p>
            ) : (
              <p className="text-sm text-muted">
                Уйдёт в Ozon: {preview.applicable}. Перед отправкой сервис ещё раз сверит данные с Ozon; если что-то изменилось,
                это действие не отправится. Предпросмотр действует 15 минут.
              </p>
            )}
            {need === 'confirm' && (
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} data-testid="ladder-confirm" />
                Проверил список — отправить {preview.applicable} действий
              </label>
            )}
            {need === 'word' && (
              <label className="block text-sm">
                Действий больше 50 — введите слово «{CONFIRM_WORD}»
                <input
                  value={word}
                  onChange={(e) => setWord(e.target.value)}
                  className="mt-1 h-9 w-full rounded-lg border border-line bg-card px-2"
                  data-testid="ladder-confirm-word"
                />
              </label>
            )}
            <div className="flex flex-wrap justify-end gap-2">
              <Button onClick={onClose}>Отмена</Button>
              <Button variant="primary" onClick={send} disabled={!ready || busy} data-testid="ladder-send-apply">
                {busy ? 'Отправляем…' : 'Отправить в Ozon'}
              </Button>
            </div>
          </>
        )}
        {result && (
          <div className="flex justify-end">
            <Button variant="primary" onClick={onDone} data-testid="ladder-send-done">
              Готово
            </Button>
          </div>
        )}
      </div>
    </Modal>
  )
}

function ActionRow({ a }: { a: LadderAction }) {
  const s = ACTION_STATUS[a.status]
  return (
    <li className="space-y-1 p-3 text-sm" data-testid="ladder-send-item" data-status={a.status}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <span className="min-w-0 font-medium">{a.title}</span>
        <Badge tone={s.tone}>{s.label}</Badge>
      </div>
      {a.price !== null && (
        <div className="text-xs text-muted tabular-nums">
          {a.current !== null ? `${rub(a.current)} → ` : ''}
          {rub(a.price)}
          {a.old_price !== null && ` · зачёркнутая → ${rub(a.old_price)}`}
        </div>
      )}
      {a.message && <div className={a.status === 'applied' ? 'text-ok' : 'text-warn'}>{a.message}</div>}
      {a.errors.map((e) => (
        <div key={e} className="text-bad">
          {e}
        </div>
      ))}
      {a.warnings.map((w) => (
        <div key={w} className="text-warn">
          {w}
        </div>
      ))}
    </li>
  )
}
