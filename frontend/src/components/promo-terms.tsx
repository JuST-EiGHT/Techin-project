'use client'
// Условия акции (шаг 9.2a): 2–3 главных факта плашками и боковая панель со всем остальным — описание Ozon, «Условия
// участия», все условия, сколько товаров Ozon не пускает. Оболочка панели — как у панели товара (`product-panel.tsx`).
import Link from 'next/link'
import { useEffect, useRef, useState } from 'react'

import { FormError } from '@/components/AuthForm'
import { Row, Section } from '@/components/product-panel'
import { Badge, Button } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import { fmtDate, type Promotion, type PromoTerm } from '@/lib/promotions'

const TONE: Record<string, 'accent' | 'warn' | 'muted'> = {
  boost: 'accent',
  badge: 'accent',
  collection: 'accent',
  main_page: 'accent',
  whole_stock: 'warn',
  banned: 'warn',
  frozen: 'muted',
  freeze: 'warn',
}
const FROM_TEXT = 'из описания акции Ozon — разбор текста'

/** До трёх главных условий плашками. skip — что уже показано рядом (например, «весь остаток» на карточке). */
export function TermChips({ terms, skip = [], testid = 'promo-terms-chips' }: { terms: PromoTerm[]; skip?: string[]; testid?: string }) {
  const shown = terms.filter((t) => !skip.includes(t.key)).slice(0, 3)
  if (shown.length === 0) return null
  return (
    <span className="flex flex-wrap gap-1" data-testid={testid}>
      {shown.map((t) => (
        <Badge key={t.key} tone={TONE[t.key] ?? 'muted'} title={[t.detail, t.source === 'text' ? FROM_TEXT : null].filter(Boolean).join(' · ') || undefined}>
          {t.label}
        </Badge>
      ))}
    </span>
  )
}

/** Кнопка «Условия» — открывает боковую панель. */
export function TermsButton({ onClick, testid = 'promo-terms-open' }: { onClick: () => void; testid?: string }) {
  return (
    <Button size="sm" variant="ghost" onClick={onClick} data-testid={testid}>
      Условия →
    </Button>
  )
}

/** Боковая панель «Условия акции» (на телефоне — на весь экран). productTerms — условия с бустингом товара
 *  (из «Рекомендуемых акций»); без них — условия акции в целом. Esc и клик мимо — закрыть. */
export function PromoTermsPanel({ promotionId, productTerms, productName, onClose }: {
  promotionId: string
  productTerms?: PromoTerm[]
  productName?: string | null
  onClose: () => void
}) {
  const [p, setP] = useState<Promotion | null>(null)
  const [error, setError] = useState<string | null>(null)
  const close = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    setP(null)
    api
      .get<Promotion>(`/promotions/${promotionId}`)
      .then((r) => setP(r.data))
      .catch((err) => setError(errorMessage(err)))
  }, [promotionId])

  useEffect(() => {
    close.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const terms = productTerms ?? p?.terms ?? []
  const fromText = terms.some((t) => t.source === 'text')
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-bg/70" onClick={onClose}>
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={p?.title ?? 'Условия акции'}
        onClick={(e) => e.stopPropagation()}
        className="h-full w-full overflow-y-auto border-l border-line bg-card shadow-xl sm:max-w-lg"
        data-testid="promo-terms-panel"
      >
        <div className="sticky top-0 z-10 flex items-start gap-3 border-b border-line bg-card px-5 py-4">
          <div className="min-w-0">
            <h2 className="break-words text-lg font-semibold">{p?.title ?? 'Условия акции'}</h2>
            {p && (
              <p className="text-sm text-muted">
                {fmtDate(p.date_from)} — {fmtDate(p.date_to)}
                {productName && ` · ${productName}`}
              </p>
            )}
          </div>
          <button ref={close} type="button" onClick={onClose} className="ml-auto rounded-md px-2 py-1 text-muted hover:text-fg" aria-label="Закрыть">
            ✕
          </button>
        </div>
        <div className="space-y-6 px-5 py-4">
          <FormError message={error} />
          {!p && !error && <p className="text-sm text-muted">Загрузка…</p>}
          {p && (
            <>
              <Section title="Условия" testid="promo-terms-list">
                {terms.length === 0 ? (
                  <p className="text-sm text-muted">Ozon не прислал условий этой акции.</p>
                ) : (
                  terms.map((t) => (
                    <Row key={t.key} label={t.label}>
                      <span className="text-xs text-muted">{t.detail ?? ''}</span>
                    </Row>
                  ))
                )}
                {fromText && <p className="mt-2 text-xs text-faint">Часть пунктов — разбор текста описания: если Ozon напишет иначе, пункта не будет, а описание ниже останется.</p>}
              </Section>
              {p.banned_products_count ? (
                <Section title="Ozon не пускает товары">
                  <p className="text-sm">
                    {p.banned_products_count} ваш{p.banned_products_count === 1 ? ' товар' : 'их товаров'} Ozon не пускает в эту акцию. Какие и
                    почему — в кабинете Ozon: «Акции» → эта акция; через API Ozon даёт только число.
                  </p>
                </Section>
              ) : null}
              {p.conditions && (
                <Section title="Условия участия от Ozon">
                  <p className="whitespace-pre-line text-sm">{p.conditions}</p>
                </Section>
              )}
              <Section title="Описание акции от Ozon" testid="promo-terms-description">
                {p.description ? (
                  <p className="whitespace-pre-line text-sm text-muted">{p.description}</p>
                ) : (
                  <p className="text-sm text-muted">Ozon не прислал описание этой акции.</p>
                )}
              </Section>
              <Link href={`/dashboard/products/promotions/${p.id}`} className="inline-block text-sm text-accent hover:underline">
                Открыть акцию: товары, маржа, вход и выход →
              </Link>
            </>
          )}
        </div>
      </aside>
    </div>
  )
}
