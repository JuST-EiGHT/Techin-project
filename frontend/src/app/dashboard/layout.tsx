'use client'

import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { useEffect, useState } from 'react'

import { AppHeader } from '@/components/AppHeader'
import { ReturnTracker, ScrollTopButton, StickyScrollbar } from '@/components/page-tools'
import { StoreBar } from '@/components/StoreSwitcher'
import { DATA_UPDATED } from '@/components/sync'
import { Button } from '@/components/ui'
import { useAuth } from '@/contexts/AuthContext'
import { StoreProvider } from '@/contexts/StoreContext'

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const { user, loading, unavailable, retry, logout } = useAuth()
  const router = useRouter()
  const pathname = usePathname()
  const [leaving, setLeaving] = useState(false)
  // «Обновить» раздела (SyncRefresh): свежие данные загрузились — открыть страницу заново, фильтры остаются в адресе
  const [rev, setRev] = useState(0)
  useEffect(() => {
    const on = () => setRev((r) => r + 1)
    window.addEventListener(DATA_UPDATED, on)
    return () => window.removeEventListener(DATA_UPDATED, on)
  }, [])

  // Сеанс закончился (токен отозван / истёк) — на вход. Сервер не ответил — не выход: ждём и пробуем снова (TEH-219)
  useEffect(() => {
    if (!loading && !user && !unavailable && !leaving) router.replace(`/login?next=${encodeURIComponent(pathname)}`)
  }, [loading, user, unavailable, leaving, router, pathname])

  async function onLogout() {
    setLeaving(true)
    await logout()
    router.replace('/login')
  }

  if (!user && unavailable) {
    return (
      <main className="flex min-h-screen items-center justify-center px-4" data-testid="server-unavailable">
        <div className="max-w-sm rounded-xl border border-line bg-card p-6 text-center">
          <h1 className="mb-2 text-lg font-semibold">Нет связи с сервером</h1>
          <p className="mb-5 text-sm text-muted">
            Сервис обновляется или пропал интернет. Вход сохранён — пробуем связаться снова, страница откроется сама.
          </p>
          <Button variant="primary" onClick={retry} data-testid="server-retry">
            Попробовать сейчас
          </Button>
        </div>
      </main>
    )
  }

  if (loading || !user) {
    return <main className="flex min-h-screen items-center justify-center text-muted">Загрузка…</main>
  }

  return (
    <StoreProvider>
      <div className="min-h-screen">
        {/* меню: переход отсюда — не смежный, «назад» и фильтры прошлой страницы не запоминаются (lib/return-to.ts) */}
        <div data-nav-menu>
          <AppHeader onLogout={onLogout} leaving={leaving} />
          <StoreBar />
        </div>
        {user.deletion_due_at && (
          // удаление аккаунта запрошено (шаг 10.26) — до срока напоминаем на каждой странице, отменить — в профиле
          <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-sm md:px-6" data-testid="deletion-banner">
            <span className="text-bad">Аккаунт будет удалён {new Date(user.deletion_due_at).toLocaleDateString('ru-RU', { timeZone: 'Europe/Moscow' })}</span>{' '}
            вместе с данными всех магазинов.{' '}
            <Link href="/dashboard/settings/account#delete" className="text-accent hover:underline">
              Отменить →
            </Link>
          </div>
        )}
        <div className="p-4 md:p-6" data-page-root key={rev}>
          {children}
        </div>
        {/* общие для всех страниц (правка владельца 16.11.2026): «Вернуться наверх» и ползунок таблиц внизу экрана;
            возврат туда, откуда пришли, с фильтрами и прокруткой (28.11.2026) */}
        <ScrollTopButton />
        <StickyScrollbar />
        <ReturnTracker />
      </div>
    </StoreProvider>
  )
}
