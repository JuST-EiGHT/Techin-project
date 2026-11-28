'use client'

// «Назад — туда, откуда пришли» (решение владельца 28.11.2026). Из «Аналитики продаж» нажали на товар — кнопка «назад»
// на странице товара ведёт в «Аналитику продаж», а не в «Все товары»; там — те же фильтры и то же место по высоте.
// Только для смежных переходов — по ссылкам и строкам внутри страницы. Пункт меню (шапка, вкладки раздела) — новый
// путь: ничего не запоминаем, а запомненное раньше забываем.
//
// Как устроено (страницам почти ничего не нужно делать):
// - `ReturnTracker` (один раз в `app/dashboard/layout.tsx`) слушает нажатия. Нажатие внутри страницы — снимок: адрес
//   (фильтры в адресе), прокрутка, строка, на которую нажали, и фильтры страницы из `useReturnState`. Если за ним
//   последовал переход на другую страницу — снимок становится записью «откуда → куда» в стеке (sessionStorage: вкладка
//   браузера, переживает обновление страницы). Нажатие в меню (`data-nav-menu`) с переходом — стек очищается.
// - `BackLink` (components/back-link.tsx) — «← Аналитика продаж», если на эту страницу пришли смежным переходом, иначе —
//   обычная ссылка страницы («← Все товары»).
// - Возврат — `BackLink` или кнопкой «назад» браузера: фильтры из адреса возвращает сам адрес, фильтры страницы —
//   `useReturnState` (вместо `useState`), прокрутку — `ReturnTracker`: когда данные догрузятся, строка, на которую
//   нажали, встаёт на прежнее место экрана.
import { usePathname } from 'next/navigation'
import { useEffect, useRef, useState } from 'react'

import { ACCOUNT_MENU, NAV, type NavItem } from '@/lib/nav'

const STORE_KEY = 'nav:return'
const CHANGE_EVENT = 'nav:return-change'
/** Нажатие и переход — одно действие, если между ними не больше: адрес в Next меняется, когда страница уже загружена, —
 *  на медленном сервере это секунды. Любое новое нажатие, «назад» браузера и обновление страницы забывают нажатие. */
const PENDING_MS = 30000
/** Фильтры страницы возвращаются только сразу после возврата (компоненты, что появятся после загрузки, — тоже). */
const RESTORE_MS = 15000
/** Прокрутка: ждём, пока догрузятся данные, но не дольше; затем — как есть. */
const SCROLL_MS = 10000
const SCROLL_SETTLE_MS = 700
const MAX_ENTRIES = 20

/** Атрибут меню: нажатие на ссылку внутри — переход по меню, а не смежный. */
export const NAV_MENU_ATTR = 'data-nav-menu'
/** Атрибут ссылки «назад» — сама не запоминается как переход. */
export const NAV_BACK_ATTR = 'data-nav-back'

type Anchor = { href: string; top: number; y: number }

export type ReturnEntry = {
  /** адрес страницы, откуда ушли: путь и параметры — фильтры в адресе */
  from: string
  fromPath: string
  /** путь страницы, куда пришли */
  to: string
  /** как назвать возврат: «Аналитика продаж» */
  label: string
  scrollY: number
  /** ссылка в строке, на которую нажали, и где она была на экране — точнее, чем прокрутка, если выше что-то сдвинулось */
  anchor: Anchor | null
  /** фильтры страницы, которых нет в адресе (`useReturnState`) */
  state: Record<string, unknown>
  /** длина истории браузера сразу после перехода: не изменилась — вернуться можно history.back() */
  len: number
}

type Snapshot = Omit<ReturnEntry, 'to' | 'len'>
type Pending = { at: number; fromPath: string; menu: boolean; snap: Snapshot | null }

let pending: Pending | null = null
let restoring: { path: string; entry: ReturnEntry; at: number; used: Set<string> } | null = null
let stopScroll: (() => void) | null = null
const registry = new Map<string, Set<() => unknown>>()

// ---------------------------------------------------------------------------------------------------------------
// стек «откуда → куда»

export function readStack(): ReturnEntry[] {
  try {
    const raw = window.sessionStorage.getItem(STORE_KEY)
    const list = raw ? JSON.parse(raw) : []
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

function writeStack(list: ReturnEntry[]) {
  try {
    if (list.length) window.sessionStorage.setItem(STORE_KEY, JSON.stringify(list.slice(-MAX_ENTRIES)))
    else window.sessionStorage.removeItem(STORE_KEY)
  } catch {
    // приватный режим, переполнение — возврат просто будет обычным
  }
  window.dispatchEvent(new Event(CHANGE_EVENT))
}

function findLast<T>(list: T[], ok: (x: T) => boolean): T | null {
  for (let i = list.length - 1; i >= 0; i--) if (ok(list[i])) return list[i]
  return null
}

/** Запись, по которой пришли на эту страницу: куда вести «назад». */
export function entryFor(pathname: string): ReturnEntry | null {
  return findLast(readStack(), (e) => e.to === pathname)
}

function commit(snap: Snapshot, to: string) {
  const list = readStack()
  // ушли со страницы, на которую сами пришли смежным переходом, — цепочка продолжается; иначе — новая цепочка
  let i = -1
  for (let k = list.length - 1; k >= 0; k--) {
    if (list[k].to === snap.fromPath) {
      i = k
      break
    }
  }
  writeStack([...(i >= 0 ? list.slice(0, i + 1) : []), { ...snap, to, len: window.history.length }])
}

// ---------------------------------------------------------------------------------------------------------------
// снимок страницы

type Labeled = { href: string; label: string }

function navItems(): Labeled[] {
  const out: Labeled[] = []
  const add = (i: NavItem) => {
    out.push({ href: i.href, label: i.label })
    i.children?.forEach(add)
  }
  NAV.forEach((s) => {
    if (s.href) out.push({ href: s.href, label: s.label })
    s.items?.forEach(add)
  })
  ACCOUNT_MENU.forEach(add)
  return out
}

/**
 * Как назвать страницу в кнопке «назад»: пункт меню с тем же адресом («Прибыль по товарам» — с `?tab=products`), иначе
 * заголовок страницы (название акции, отчёта, товара), иначе ближайший раздел меню.
 */
export function labelFor(pathname: string, search: string, heading?: string | null): string {
  const params = new URLSearchParams(search)
  let best: { label: string; score: number } | null = null
  for (const item of navItems()) {
    const [path, query] = item.href.split('?')
    if (path !== pathname) continue
    const want = new URLSearchParams(query ?? '')
    let ok = true
    want.forEach((v, k) => {
      if (params.get(k) !== v) ok = false
    })
    if (!ok) continue
    const score = Array.from(want.keys()).length
    if (!best || score > best.score) best = { label: item.label, score }
  }
  if (best) return best.label
  const h = heading?.replace(/\s+/g, ' ').trim()
  if (h) return h.length > 48 ? `${h.slice(0, 46).trimEnd()}…` : h
  let prefix: Labeled | null = null
  for (const item of navItems()) {
    const path = item.href.split('?')[0]
    if (path !== '/dashboard' && pathname.startsWith(`${path}/`) && (!prefix || path.length > prefix.href.length)) prefix = { href: path, label: item.label }
  }
  return prefix?.label ?? 'Назад'
}

/** Ссылка строки, на которую нажали: сама ссылка или первая ссылка в строке таблицы / пункте списка. */
function anchorOf(target: Element): Anchor | null {
  const root = document.querySelector('[data-page-root]')
  const a =
    (target.closest('a[href]') as HTMLAnchorElement | null) ??
    (target.closest('tr, li, [data-row]')?.querySelector('a[href]') as HTMLAnchorElement | null)
  if (!a || !root?.contains(a)) return null
  const href = a.getAttribute('href')
  if (!href || href.startsWith('#')) return null
  const top = a.getBoundingClientRect().top
  return { href, top, y: top + window.scrollY }
}

// Set (раскрытые группы дерева) в JSON не переживёт — храним списком с пометкой
type PackedSet = { __set: unknown[] }
const pack = (v: unknown): unknown => (v instanceof Set ? ({ __set: Array.from(v) } satisfies PackedSet) : v)
const unpack = (v: unknown): unknown =>
  v && typeof v === 'object' && Array.isArray((v as PackedSet).__set) ? new Set((v as PackedSet).__set) : v

function snapshot(target: Element): Snapshot {
  const { pathname, search } = window.location
  const state: Record<string, unknown> = {}
  registry.forEach((getters, key) => {
    // два компонента с одним ключом на странице — не знаем, чей вернуть: не запоминаем
    if (getters.size === 1) state[key] = pack(Array.from(getters)[0]())
  })
  const heading = document.querySelector('[data-page-root] h1')?.textContent
  return {
    from: pathname + search,
    fromPath: pathname,
    label: labelFor(pathname, search, heading),
    scrollY: Math.round(window.scrollY),
    anchor: anchorOf(target),
    state,
  }
}

function onClick(e: MouseEvent) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return // новая вкладка — не наш переход
  const t = e.target instanceof Element ? e.target : null
  if (!t) return
  if (t.closest(`[${NAV_BACK_ATTR}]`)) {
    pending = null
    return
  }
  const a = t.closest('a[href]') as HTMLAnchorElement | null
  if (a && ((a.target && a.target !== '_self') || a.hasAttribute('download'))) return
  if (a) {
    const url = new URL(a.href, window.location.href)
    if (url.origin !== window.location.origin) return
  }
  const menu = Boolean(t.closest(`[${NAV_MENU_ATTR}]`))
  pending = { at: Date.now(), fromPath: window.location.pathname, menu, snap: menu ? null : snapshot(t) }
}

// ---------------------------------------------------------------------------------------------------------------
// возврат

function startRestore(entry: ReturnEntry) {
  restoring = { path: entry.fromPath, entry, at: Date.now(), used: new Set() }
}

function freshRestore(pathname: string) {
  const r = restoring
  return r && r.path === pathname && Date.now() - r.at < RESTORE_MS ? r : null
}

/** «Назад» по записи: history.back(), если после перехода в истории ничего не добавилось, иначе — переход на адрес. */
export function goBack(entry: ReturnEntry, router: { back: () => void; push: (href: string, o?: { scroll?: boolean }) => void }) {
  startRestore(entry)
  if (window.history.length > 1 && window.history.length === entry.len) router.back()
  else router.push(entry.from, { scroll: false })
}

// сам прокрутил, нажал, ввёл — больше не двигаем
const USER_EVENTS = ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const
/** Строки, на которую нажали, так и нет (список другой) — после стольких мс без изменений остаёмся на прежней высоте. */
const NO_ANCHOR_MS = 3000

/** Прокрутить к прежнему месту: строка, на которую нажали, — туда же на экране; ждём, пока догрузятся данные. */
function restoreScroll(entry: ReturnEntry) {
  stopScroll?.()
  const started = performance.now()
  let height = -1
  let heightSince = started
  let el: HTMLElement | null = null
  let done = false
  const stop = () => {
    if (done) return
    done = true
    stopScroll = null
    USER_EVENTS.forEach((n) => window.removeEventListener(n, stop, true))
  }
  stopScroll = stop
  USER_EVENTS.forEach((n) => window.addEventListener(n, stop, { capture: true, passive: true }))

  // та же ссылка может быть на странице не раз — берём ближайшую к прежнему месту
  const find = (a: Anchor): HTMLElement | null => {
    if (el?.isConnected) return el
    const links = Array.from(document.querySelectorAll<HTMLElement>('[data-page-root] a[href]'))
    let dist = Infinity
    el = null
    for (const x of links) {
      if (x.getAttribute('href') !== a.href) continue
      const d = Math.abs(x.getBoundingClientRect().top + window.scrollY - a.y)
      if (d < dist) {
        dist = d
        el = x
      }
    }
    return el
  }

  const tick = (now: number) => {
    if (done) return
    const h = document.documentElement.scrollHeight
    if (h !== height) {
      height = h
      heightSince = now
    }
    const max = Math.max(0, h - window.innerHeight)
    const a = entry.anchor
    const target = a ? find(a) : null
    const want = Math.max(0, target && a ? window.scrollY + target.getBoundingClientRect().top - a.top : entry.scrollY)
    const to = Math.min(want, max)
    if (Math.abs(window.scrollY - to) > 1) window.scrollTo({ top: to, behavior: 'instant' as ScrollBehavior })
    const fits = max >= want - 1
    const stable = now - heightSince
    if (fits && (target || !a) && stable > SCROLL_SETTLE_MS) return stop()
    if (fits && a && !target && stable > NO_ANCHOR_MS) return stop()
    if (now - started > SCROLL_MS) return stop()
    window.requestAnimationFrame(tick)
  }
  window.requestAnimationFrame(tick)
}

let poppedPath: string | null = null
let historyListening = false

/** Кнопка «назад» / «вперёд» браузера: адрес вернулся сам; если уходили отсюда смежным переходом — вернём остальное. */
function onPop() {
  const { pathname: path, search } = window.location
  poppedPath = path
  pending = null
  if (freshRestore(path) && Date.now() - restoring!.at < 1000) return // уже запустила BackLink (history.back)
  const list = readStack()
  const entry = findLast(list, (e) => e.from === path + search) ?? findLast(list, (e) => e.fromPath === path)
  if (entry) startRestore(entry)
  else restoring = null
}

/**
 * Слушать «назад» браузера раньше Next: он перерисовывает страницу прямо в своём обработчике popstate (React делает
 * переход при popstate синхронным), и фильтры страницы (`useReturnState`) должны к этому времени знать, что это возврат.
 * Поэтому — при загрузке модуля (`ReturnInit` в корневом макете), до того как Next подпишется в своём эффекте.
 */
export function installHistoryListener() {
  if (historyListening || typeof window === 'undefined') return
  historyListening = true
  window.addEventListener('popstate', onPop, true)
  document.addEventListener('click', onClick, true)
}

/** Один раз в макете кабинета: запоминает смежные переходы, очищает при переходе по меню, возвращает прокрутку. */
export function useReturnTracker() {
  const pathname = usePathname()
  const prev = useRef<string | null>(null)

  useEffect(() => installHistoryListener(), [])

  useEffect(() => {
    const before = prev.current
    prev.current = pathname
    if (before === null || before === pathname) {
      if (before === null) pending = null // первая загрузка: нажатия до неё не наши
      return
    }
    stopScroll?.()
    const p = pending
    pending = null
    const viaHistory = poppedPath === pathname
    poppedPath = null
    if (!viaHistory && p && Date.now() - p.at < PENDING_MS && p.fromPath === before) {
      if (p.menu) writeStack([])
      else if (p.snap) commit(p.snap, pathname)
    }
    const r = freshRestore(pathname)
    if (r) restoreScroll(r.entry)
    else restoring = null
  }, [pathname])
}

/** Запись, по которой пришли на текущую страницу (для кнопки «назад»); обновляется после перехода. */
export function useReturnEntry(): ReturnEntry | null {
  const pathname = usePathname()
  const [entry, setEntry] = useState<ReturnEntry | null>(null)
  useEffect(() => {
    const read = () => setEntry(entryFor(pathname))
    read()
    window.addEventListener(CHANGE_EVENT, read)
    return () => window.removeEventListener(CHANGE_EVENT, read)
  }, [pathname])
  return entry
}

/**
 * `useState` для фильтра страницы, которого нет в адресе (поиск, быстрая вкладка, сортировка, страница списка): ушли
 * со страницы смежным переходом и вернулись — значение то же, что было. Пришли по меню — начальное. `key` — уникален
 * на странице. Значение — то, что переживёт JSON (строки, числа, массивы, объекты), и Set.
 */
export function useReturnState<T>(key: string, initial: T | (() => T)) {
  const pathname = usePathname()
  const restored = useRef(false)
  const [value, setValue] = useState<T>(() => {
    const r = freshRestore(pathname)
    if (r && !r.used.has(key) && Object.prototype.hasOwnProperty.call(r.entry.state, key)) {
      restored.current = true
      return unpack(r.entry.state[key]) as T
    }
    return typeof initial === 'function' ? (initial as () => T)() : initial
  })
  const current = useRef(value)
  current.current = value

  useEffect(() => {
    // значение взято — тот же компонент, появившийся снова (смена фильтра), начнёт с начального
    if (restored.current) restoring?.used.add(key)
    const getter = () => current.current
    let set = registry.get(key)
    if (!set) registry.set(key, (set = new Set()))
    set.add(getter)
    return () => {
      set!.delete(getter)
      if (!set!.size) registry.delete(key)
    }
  }, [key])

  return [value, setValue] as const
}
