'use client'

// Подписка на «назад» браузера для возврата с фильтрами и прокруткой (lib/return-to.ts) — в корневом макете, чтобы
// успеть раньше Next: он подписывается в эффекте после первой отрисовки, а этот модуль выполняется до неё.
import { installHistoryListener } from '@/lib/return-to'

export default function ReturnInit() {
  installHistoryListener()
  return null
}
