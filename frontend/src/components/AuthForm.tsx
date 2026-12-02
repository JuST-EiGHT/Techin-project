'use client'

// Общие элементы страниц входа и регистрации
import { Eye, EyeOff } from 'lucide-react'
import Link from 'next/link'
import { useState } from 'react'

export function AuthCard({ title, children, footer }: { title: string; children: React.ReactNode; footer: React.ReactNode }) {
  return (
    <main className="min-h-screen flex items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <Link href="/" className="block text-center text-sm text-muted mb-6">
          Ozon Analytics
        </Link>
        <div className="bg-card border border-line rounded-xl p-6">
          <h1 className="text-xl font-semibold mb-5">{title}</h1>
          {children}
        </div>
        <p className="text-center text-sm text-muted mt-4">{footer}</p>
      </div>
    </main>
  )
}

type FieldProps = React.InputHTMLAttributes<HTMLInputElement> & { label: string }

export function Field({ label, id, ...props }: FieldProps) {
  return (
    <label htmlFor={id} className="block mb-4">
      <span className="block text-sm text-muted mb-1">{label}</span>
      <input
        id={id}
        className="w-full rounded-lg bg-bg border border-line px-3 py-2 outline-none focus:border-accent disabled:opacity-60"
        {...props}
      />
    </label>
  )
}

/** Поле e-mail для входа и регистрации: телефон не ставит заглавную букву и не исправляет адрес. */
export function EmailField(props: FieldProps) {
  return <Field type="email" inputMode="email" autoCapitalize="none" autoCorrect="off" spellCheck={false} {...props} />
}

/** Поле пароля с кнопкой «Показать пароль» — видно, что подставил браузер или телефон (жалоба владельца 02.12.2026:
 * телефон подставлял старый сохранённый пароль, а сервис отвечал «неверный пароль»). */
export function PasswordField({ label, id, type: _type, ...props }: FieldProps) {
  const [shown, setShown] = useState(false)
  return (
    <label htmlFor={id} className="block mb-4">
      <span className="block text-sm text-muted mb-1">{label}</span>
      <span className="relative block">
        <input
          id={id}
          type={shown ? 'text' : 'password'}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="w-full rounded-lg bg-bg border border-line py-2 pl-3 pr-11 outline-none focus:border-accent disabled:opacity-60"
          {...props}
        />
        <button
          type="button"
          onClick={() => setShown((v) => !v)}
          aria-label={shown ? 'Скрыть пароль' : 'Показать пароль'}
          title={shown ? 'Скрыть пароль' : 'Показать пароль'}
          aria-pressed={shown}
          aria-controls={id}
          className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-r-lg text-muted hover:text-fg focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
          data-testid={`${id}-toggle`}
        >
          {shown ? <EyeOff size={18} aria-hidden /> : <Eye size={18} aria-hidden />}
        </button>
      </span>
    </label>
  )
}

export function FormError({ message }: { message: string | null }) {
  if (!message) return null
  return (
    <p role="alert" className="mb-4 rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm text-bad">
      {message}
    </p>
  )
}

export function SubmitButton({ busy, children }: { busy: boolean; children: React.ReactNode }) {
  return (
    <button
      type="submit"
      disabled={busy}
      className="w-full rounded-lg bg-accent py-2 font-medium text-on-accent hover:opacity-90 disabled:opacity-60"
    >
      {busy ? 'Подождите…' : children}
    </button>
  )
}
