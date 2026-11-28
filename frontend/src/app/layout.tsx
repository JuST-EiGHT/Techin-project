// шрифт Inter с кириллицей — из npm, без запросов к Google (дизайн-система 10.27a)
import '@fontsource-variable/inter'
import './globals.css'

import ReturnInit from '@/components/return-init'
import SentryInit from '@/components/SentryInit'
import { AuthProvider } from '@/contexts/AuthContext'
import { ThemeProvider } from '@/contexts/ThemeContext'
import { THEME_INIT_SCRIPT } from '@/lib/theme'

export const metadata = { title: 'Ozon Analytics' }

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // data-theme ставит скрипт до отрисовки — поэтому атрибут на сервере и в браузере расходится
    <html lang="ru" data-theme="light" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>
        <SentryInit />
        <ReturnInit />
        <AuthProvider>
          <ThemeProvider>{children}</ThemeProvider>
        </AuthProvider>
      </body>
    </html>
  )
}
