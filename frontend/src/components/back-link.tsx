'use client'

// Ссылка «назад» страницы-подробности (товар, акция, отчёт): пришли смежным переходом — ведёт туда, откуда пришли,
// с теми же фильтрами и прокруткой («← Аналитика продаж»); пришли по меню, по закладке, в новой вкладке — на свою
// страницу списка («← Все товары»). Решение владельца 28.11.2026, логика — lib/return-to.ts.
import Link from 'next/link'
import { useRouter } from 'next/navigation'

import { NAV_BACK_ATTR, goBack, useReturnEntry } from '@/lib/return-to'

export function BackLink({ href, label, testid, className = 'inline-block text-sm text-muted hover:text-accent' }: {
  /** куда вести, если пришли не смежным переходом */
  href: string
  label: string
  testid?: string
  className?: string
}) {
  const entry = useReturnEntry()
  const router = useRouter()
  return (
    <Link
      href={entry ? entry.from : href}
      onClick={(e) => {
        if (!entry || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
        e.preventDefault()
        goBack(entry, router)
      }}
      className={className}
      title={entry ? `Вернуться: ${entry.label}` : undefined}
      data-testid={testid}
      data-return={entry ? 'from' : undefined}
      {...{ [NAV_BACK_ATTR]: '' }}
    >
      ← {entry ? entry.label : label}
    </Link>
  )
}
