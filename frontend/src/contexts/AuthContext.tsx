'use client'

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'

import { api, isSessionEnded, session } from '@/lib/api'

export type User = {
  id: string
  email: string
  full_name: string | null
  first_name?: string | null
  last_name?: string | null
  phone?: string | null
  is_active: boolean
  is_verified: boolean
  created_at: string
  deletion_due_at?: string | null // удаление запрошено — когда удалится (шаг 10.26)
}

export type RegisterData = { email: string; password: string; full_name?: string; invite_code?: string }

type AuthContextValue = {
  user: User | null
  /** true, пока при старте загружается /auth/me */
  loading: boolean
  /** Сервер не ответил при открытии сайта (выкладка, нет сети): вход, скорее всего, жив — пробуем снова, на вход не
   * уводим (TEH-219). */
  unavailable: boolean
  /** Попробовать связаться с сервером сейчас, не дожидаясь следующей попытки. */
  retry: () => void
  login: (email: string, password: string) => Promise<User>
  register: (data: RegisterData) => Promise<User>
  logout: () => Promise<void>
  /** Обновить данные пользователя после правки профиля. */
  setUser: (user: User) => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

async function fetchMe(): Promise<User> {
  // Без редиректа: на публичных страницах отсутствие сессии — нормальное состояние
  const { data } = await api.get<User>('/auth/me', { skipAuthRedirect: true })
  return data
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [unavailable, setUnavailable] = useState(false)
  const [attempt, setAttempt] = useState(0)

  // Кто вошёл. Нет сеанса (401 / 403) — не вошёл; сервер не ответил — повторяем через 1, 2, 4 … 30 с
  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    fetchMe()
      .then((me) => {
        if (cancelled) return
        setUser(me)
        setUnavailable(false)
      })
      .catch((err) => {
        if (cancelled) return
        if (isSessionEnded(err)) {
          setUser(null)
          setUnavailable(false)
          return
        }
        setUnavailable(true)
        timer = setTimeout(() => setAttempt((a) => a + 1), Math.min(30_000, 1000 * 2 ** attempt))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [attempt])

  const retry = useCallback(() => setAttempt((a) => a + 1), [])

  const login = useCallback(async (email: string, password: string) => {
    await session.post('/login', { email, password })
    const me = await fetchMe()
    setUser(me)
    setUnavailable(false)
    return me
  }, [])

  const register = useCallback(
    async (data: RegisterData) => {
      await api.post('/auth/register', data, { skipAuthRedirect: true })
      return login(data.email, data.password)
    },
    [login],
  )

  const logout = useCallback(async () => {
    try {
      await session.post('/logout')
    } finally {
      setUser(null)
    }
  }, [])

  const value = useMemo(
    () => ({ user, loading, unavailable, retry, login, register, logout, setUser }),
    [user, loading, unavailable, retry, login, register, logout],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth должен использоваться внутри AuthProvider')
  return ctx
}
