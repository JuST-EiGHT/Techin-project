'use client'

// «Реферальная программа», шаг 11.10: готовые сообщения участнику и напоминания. Ссылку и промокод продавец отправляет
// сам (чаты и отзывы через API Ozon — только с подписками): сервис собирает текст по шаблону, «Скопировать и отметить»
// кладёт его в буфер и сразу отмечает отправленным. Не скопировалось (браузер запретил) — окно с текстом для ручного
// копирования, отметка — после.
import { Check, Copy, MessageSquareText, RotateCcw } from 'lucide-react'
import { useRef, useState } from 'react'

import { CopyButton, writeText } from '@/components/copy'
import { selectClass } from '@/components/filters'
import { Modal, input } from '@/components/planning/ui'
import { Field } from '@/components/traffic'
import { Badge, Button, Panel, buttonClass } from '@/components/ui'
import { errorMessage } from '@/lib/api'
import {
  MESSAGES_WHY,
  type MessageTemplate,
  type ReferralSettings,
  type SentChannel,
  renderMessage,
  saveMessages,
  saveReminders,
} from '@/lib/referral'

/** Готовый текст: как увидит человек, с кнопкой «скопировать». */
export function MessageBox({ text, testid }: { text: string; testid?: string }) {
  return (
    <div className="rounded-lg border border-line bg-soft/60 p-3" data-testid={testid}>
      <div className="mb-1 flex items-center justify-between gap-2 text-xs text-muted">
        <span className="inline-flex items-center gap-1.5">
          <MessageSquareText className="h-3.5 w-3.5" aria-hidden /> Сообщение
        </span>
        <CopyButton text={text} label="сообщение" testid={testid ? `${testid}-copy` : undefined} />
      </div>
      <p className="whitespace-pre-wrap break-words text-sm">{text}</p>
    </div>
  )
}

/**
 * «Скопировать и отметить»: текст — в буфер, сразу отметка «отправлено» (onMark). Буфер недоступен — окно с текстом:
 * выделить, скопировать, «Отметить отправленным».
 */
export function CopyAndMark({ text, onMark, label = 'Скопировать и отметить', size = 'sm', variant = 'secondary', testid, title }: {
  text: string
  onMark: () => Promise<unknown> | void
  label?: string
  size?: 'sm' | 'md'
  variant?: 'primary' | 'secondary'
  testid?: string
  title?: string
}) {
  const [manual, setManual] = useState(false)
  const [busy, setBusy] = useState(false)
  const area = useRef<HTMLTextAreaElement>(null)
  async function go() {
    setBusy(true)
    try {
      if (await writeText(text)) await onMark()
      else setManual(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <button type="button" onClick={go} disabled={busy} className={buttonClass(variant, size)} data-testid={testid} title={title ?? 'Сообщение — в буфер обмена, и сразу отметить отправленным'}>
        <Copy className="h-3.5 w-3.5" aria-hidden /> {label}
      </button>
      {manual && (
        <Modal title="Скопируйте сообщение" onClose={() => setManual(false)}>
          <div className="space-y-3" data-testid="copy-manual">
            <p className="text-sm text-muted">Браузер не дал скопировать автоматически. Выделите текст, скопируйте его и отметьте отправленным.</p>
            <textarea
              ref={area}
              readOnly
              value={text}
              rows={6}
              onFocus={(e) => e.currentTarget.select()}
              autoFocus
              className={`${input} text-sm`}
              data-testid="copy-manual-text"
            />
            <div className="flex flex-wrap gap-2">
              <Button
                variant="primary"
                onClick={async () => {
                  setManual(false)
                  await onMark()
                }}
                data-testid="copy-manual-mark"
              >
                <Check className="h-4 w-4" aria-hidden /> Отметить отправленным
              </Button>
              <Button onClick={() => setManual(false)}>Отмена</Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  )
}

// ---------- настройки ----------

function TemplateEditor({ id, label, help, tpl, value, onChange }: {
  id: string
  label: string
  help: string
  tpl: MessageTemplate
  value: string
  onChange: (v: string) => void
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const samples = Object.fromEntries(tpl.placeholders.map((p) => [p.key, p.sample]))
  const insert = (key: string) => {
    const el = ref.current
    const slot = `{${key}}`
    if (!el) return onChange(value + slot)
    const [a, b] = [el.selectionStart ?? value.length, el.selectionEnd ?? value.length]
    onChange(value.slice(0, a) + slot + value.slice(b))
    requestAnimationFrame(() => {
      el.focus()
      el.setSelectionRange(a + slot.length, a + slot.length)
    })
  }
  const isDefault = value.trim() === tpl.default || !value.trim()
  return (
    <div className="space-y-2">
      <Field label={label} htmlFor={id} help={help}>
        <textarea id={id} ref={ref} value={value} onChange={(e) => onChange(e.target.value)} rows={5} maxLength={1000} className={`${input} text-sm`} data-testid={id} />
      </Field>
      <div className="flex flex-wrap items-center gap-1.5" aria-label="Подставить">
        <span className="text-xs text-muted">Подставить:</span>
        {tpl.placeholders.map((p) => (
          <button
            key={p.key}
            type="button"
            onClick={() => insert(p.key)}
            title={p.hint}
            className="rounded-md border border-line px-1.5 py-0.5 font-mono text-xs text-muted hover:border-accent hover:text-accent"
            data-testid={`${id}-slot-${p.key}`}
          >
            {`{${p.key}}`}
            {p.required && <span className="text-bad"> *</span>}
          </button>
        ))}
        {!isDefault && (
          <button type="button" onClick={() => onChange(tpl.default)} className="ml-auto inline-flex items-center gap-1 text-xs text-accent hover:underline" data-testid={`${id}-reset`}>
            <RotateCcw className="h-3 w-3" aria-hidden /> Вернуть текст по умолчанию
          </button>
        )}
      </div>
      <div className="rounded-lg bg-soft/60 p-3 text-sm" data-testid={`${id}-preview`}>
        <p className="mb-1 text-xs text-muted">Как увидит человек (пример)</p>
        <p className="whitespace-pre-wrap break-words">{renderMessage(value.trim() || tpl.default, samples)}</p>
      </div>
    </div>
  )
}

export function MessagesPanel({ settings, onSaved }: { settings: ReferralSettings; onSaved: (s: ReferralSettings) => void }) {
  const m = settings.messages
  const r = settings.reminders
  const [open, setOpen] = useState(false)
  const [invite, setInvite] = useState(m.invite.text)
  const [reward, setReward] = useState(m.reward.text)
  const [channel, setChannel] = useState<SentChannel>(m.channel)
  const [days, setDays] = useState(String(r.report_days))
  const [codes, setCodes] = useState(String(r.codes_min))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  function toggle() {
    if (!open) {
      setInvite(m.invite.text)
      setReward(m.reward.text)
      setChannel(m.channel)
      setDays(String(r.report_days))
      setCodes(String(r.codes_min))
      setError(null)
    }
    setOpen((v) => !v)
  }

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      const clean = (v: string, tpl: MessageTemplate) => (v.trim() === tpl.default || !v.trim() ? null : v)
      await saveMessages({ invite: clean(invite, m.invite), reward: clean(reward, m.reward), channel })
      onSaved(await saveReminders({ report_days: Number(days), codes_min: Number(codes) }))
      setOpen(false)
    } catch (err) {
      setError(errorMessage(err, 'Не сохранилось — попробуйте ещё раз'))
    } finally {
      setBusy(false)
    }
  }

  const own = !m.invite.is_default || !m.reward.is_default
  return (
    <Panel
      testid="referral-messages"
      title="Сообщения и напоминания"
      description={
        <>
          {own ? 'Свои тексты' : 'Тексты по умолчанию'} · отправляете: {settings.channels[m.channel]} · напомним загрузить отчёт через {r.report_days} дн.
          {r.codes_min > 0 ? `, когда свободных промокодов меньше ${r.codes_min}` : ', о промокодах — только когда их нет'}
        </>
      }
      action={
        <Button size="sm" variant="ghost" onClick={toggle} data-testid="referral-messages-edit">
          {open ? 'Скрыть' : 'Изменить'}
        </Button>
      }
    >
      {open ? (
        <form onSubmit={save} className="space-y-5" data-testid="referral-messages-form">
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <TemplateEditor id="msg-invite" label="Приглашение с личной ссылкой" help={MESSAGES_WHY.invite} tpl={m.invite} value={invite} onChange={setInvite} />
            <TemplateEditor id="msg-reward" label="Награда с промокодом" help={MESSAGES_WHY.reward} tpl={m.reward} value={reward} onChange={setReward} />
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Field label="Куда отправляете" htmlFor="msg-channel" help={MESSAGES_WHY.channel}>
              <select id="msg-channel" value={channel} onChange={(e) => setChannel(e.target.value as SentChannel)} className={selectClass} data-testid="msg-channel">
                {Object.entries(settings.channels).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Напомнить загрузить отчёт, дней" htmlFor="msg-days" help={MESSAGES_WHY.report} hint="Последний отчёт «по заказам» старше — напомним">
              <input id="msg-days" type="number" min={1} max={60} value={days} onChange={(e) => setDays(e.target.value)} className={input} data-testid="msg-days" />
            </Field>
            <Field label="Свободных промокодов меньше" htmlFor="msg-codes" help={MESSAGES_WHY.codes} hint="0 — напоминать, только когда кодов нет">
              <input id="msg-codes" type="number" min={0} max={100} value={codes} onChange={(e) => setCodes(e.target.value)} className={input} data-testid="msg-codes" />
            </Field>
          </div>
          <p className="text-xs text-muted">
            Напоминания приходят в «Уведомления» и в Telegram (раздел «Реферальная программа» в настройках уведомлений). Уже отправленные сообщения не меняются.
          </p>
          {error && (
            <p className="text-sm text-bad" role="alert" data-testid="referral-messages-error">
              {error}
            </p>
          )}
          <Button type="submit" variant="primary" disabled={busy} data-testid="referral-messages-save">
            Сохранить
          </Button>
        </form>
      ) : (
        <p className="text-sm text-muted">
          «Скопировать и отметить» у участника кладёт готовое сообщение в буфер — вставьте его в чат Ozon.{' '}
          {own && <Badge tone="accent">свои тексты</Badge>}
        </p>
      )}
    </Panel>
  )
}
