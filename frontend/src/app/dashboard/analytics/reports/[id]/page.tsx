'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useEffect, useState } from 'react'

import { BackLink } from '@/components/back-link'
import { CopyText } from '@/components/copy'
import { FormError } from '@/components/AuthForm'
import { BankHintBox, ManualTotal } from '@/components/finance'
import {
  type ArticleSales,
  ByTypeTable,
  PnLBreakdown,
  pnlWarnings,
  MissingCostTable,
  ReportFigures,
  ReportHeading,
  type ReportDetail,
  type ReportUnits,
  Warnings,
  fmtDateTime,
  pctText,
  rub,
} from '@/components/reports'
import { HelpTip, Panel, Skeleton, Sub, buttonClass } from '@/components/ui'
import { api, errorMessage } from '@/lib/api'
import { marginTone } from '@/lib/products'
import { useCostLabel, useLowMargin } from '@/lib/settings'
import { SortTh, num, useSort } from '@/components/table'

/** units — прибыль на 1 шт., маржа и рентабельность (отчёт по начислениям); null — ещё считаются, undefined — их нет:
 * в отчёте о реализации нет удержаний Ozon по товарам. */
function ArticlesTable({ byArticle, units }: { byArticle: Record<string, ArticleSales>; units?: ReportUnits | null }) {
  const low = useLowMargin()
  const costLabel = useCostLabel()
  const unit = (article: string) => units?.items[article]
  const rows = Object.entries(byArticle).sort((a, b) => Number(b[1].revenue) - Number(a[1].revenue))
  const s = useSort(rows, {
    article: ([article]) => article,
    qty: ([, a]) => a.qty,
    revenue: ([, a]) => num(a.revenue),
    cost: ([, a]) => (a.has_cost ? num(a.cost) : null),
    total: ([, a]) => (a.has_cost ? num(a.total_cost) : null),
    profit: ([article]) => num(unit(article)?.profit),
    margin: ([article]) => num(unit(article)?.margin),
    roi: ([article]) => num(unit(article)?.roi),
  })
  if (rows.length === 0) return null
  const cost = units?.cost_basis === 'without_vat' ? 'себестоимость без НДС' : costLabel.replace(/^./, (c) => c.toLowerCase())
  return (
    <Panel
      flush
      testid="report-articles"
      title={
        <span className="inline-flex items-center gap-1.5">
          Продажи по товарам
          {units && (
            <HelpTip label="Как считаем прибыль, маржу и рентабельность" testid="report-articles-help">
              Прибыль за 1 шт. = (начисления Ozon по товару − {cost}) / продано, до налога. Маржа = прибыль / выручка.
              Рентабельность = прибыль / {cost}. Начисления без товара (часть рекламы, хранение) сюда не входят.
            </HelpTip>
          )}
        </span>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-soft/60 text-left text-xs font-medium text-muted">
            <tr>
              <SortTh {...s.th('article')} kind="text" className="py-2 pl-5 pr-3 font-medium">
                Товар
              </SortTh>
              <SortTh {...s.th('qty')} align="right" className="px-3 py-2 font-medium">
                Продано
              </SortTh>
              <SortTh {...s.th('revenue')} align="right" className="px-3 py-2 font-medium">
                Выручка
              </SortTh>
              <SortTh {...s.th('total')} align="right" className="px-3 py-2 font-medium" sub={units === undefined ? undefined : 'без НДС'} title="Всего за проданное; под суммой — за штуку">
                Себестоимость
              </SortTh>
              {units !== undefined && (
                <>
                  <SortTh {...s.th('profit')} align="right" className="px-3 py-2 font-medium" sub="за 1 шт." testid="sort-unit-profit">
                    Прибыль
                  </SortTh>
                  <SortTh {...s.th('margin')} align="right" className="px-3 py-2 font-medium" testid="sort-unit-margin">
                    Маржа
                  </SortTh>
                  <SortTh {...s.th('roi')} align="right" className="py-2 pl-3 pr-5 font-medium" testid="sort-unit-roi">
                    Рентабельность
                  </SortTh>
                </>
              )}
            </tr>
          </thead>
          <tbody>
            {s.rows.map(([article, a]) => (
              <tr key={article} className="border-t border-line" data-testid="article-row">
                <td className="py-2.5 pl-5 pr-3">
                  {a.name ? <CopyText value={a.name} label="название" className={`${units === undefined ? 'max-w-md' : 'max-w-[17rem]'} font-medium`} /> : <div className="font-medium">{article}</div>}
                  <CopyText value={article} label="артикул" className="text-xs text-faint" />
                </td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{a.qty} шт.</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{rub(a.revenue)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">
                  {a.has_cost ? rub(a.total_cost) : <span className="text-warn">нет</span>}
                  {a.has_cost && <Sub>{rub(a.cost)} за шт.</Sub>}
                </td>
                {units !== undefined && <UnitCells unit={unit(article)} busy={units === null} low={low} />}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

const NUM = 'whitespace-nowrap px-3 py-2.5 text-right tabular-nums'

function UnitCells({ unit, busy, low }: { unit?: ReportUnits['items'][string]; busy: boolean; low: number }) {
  if (busy)
    return [0, 1, 2].map((i) => (
      <td key={i} className={NUM}>
        <Skeleton className="ml-auto h-4 w-14" />
      </td>
    ))
  const { profit = null, margin = null, roi = null } = unit ?? {}
  const tone = (v: string | null) => (v === null ? 'text-muted' : Number(v) < 0 ? 'text-bad' : '')
  return (
    <>
      <td className={`${NUM} font-medium ${tone(profit)}`} data-testid="unit-profit">
        {rub(profit)}
      </td>
      <td className={`${NUM} ${marginTone(margin, low)}`} data-testid="unit-margin">
        {pctText(margin)}
      </td>
      <td className={`${NUM} pr-5 ${tone(roi)}`} data-testid="unit-roi">
        {pctText(roi)}
      </td>
    </>
  )
}

export default function ReportPage({ params }: { params: { id: string } }) {
  const router = useRouter()
  const [report, setReport] = useState<ReportDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<string | null>(null)
  const [units, setUnits] = useState<ReportUnits | null>(null)

  useEffect(() => {
    api
      .get<ReportDetail>(`/reports/${params.id}`)
      .then((r) => setReport(r.data))
      .catch((err) => setError(errorMessage(err)))
  }, [params.id])

  // прибыль за 1 шт. — отдельным запросом: страница не ждёт расчёта; перечитали файл — пересчитать
  const accrual = report?.report_type === 'accrual'
  const parsedAt = report?.parsed_at
  useEffect(() => {
    if (!accrual) return
    let alive = true
    setUnits(null)
    api
      .get<ReportUnits>(`/reports/${params.id}/units`)
      .then((r) => alive && setUnits(r.data))
      .catch((err) => {
        if (!alive) return
        setUnits({ cost_basis: 'with_vat', items: {} })
        setError(errorMessage(err, 'Не удалось посчитать прибыль по товарам'))
      })
    return () => {
      alive = false
    }
  }, [params.id, accrual, parsedAt])

  async function reparse() {
    setBusy(true)
    setError(null)
    try {
      setReport((await api.post<ReportDetail>(`/reports/${params.id}/reparse`)).data)
    } catch (err) {
      setError(errorMessage(err))
      api.get<ReportDetail>(`/reports/${params.id}`).then((r) => setReport(r.data)).catch(() => undefined)
    } finally {
      setBusy(false)
    }
  }

  /** «Сколько пришло от Ozon» — та же правка, что в P&L отчёта (PATCH /reports/{id}): сохраняется в отчёте. */
  async function saveManual(value: string | null) {
    setStatus('Сохраняем…')
    try {
      setReport((await api.patch<ReportDetail>(`/reports/${params.id}`, { manual_total: value })).data)
      setError(null)
      setStatus('Сохранено в отчёте')
    } catch (err) {
      setError(errorMessage(err))
      setStatus(null)
    }
  }

  async function remove() {
    if (!report || !window.confirm(`Удалить отчёт «${report.filename}»? Его можно будет вернуть.`)) return
    try {
      await api.delete(`/reports/${params.id}`)
      router.push(`/dashboard/analytics/reports?deleted=${params.id}${report.report_type === 'realization' ? '&tab=realization' : ''}`)
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <BackLink href="/dashboard/analytics/reports" label="Все отчёты" testid="report-back" className="inline-block text-sm text-muted hover:text-fg" />
      <FormError message={error} />
      {!report && !error && (
        <div className="space-y-5" aria-busy>
          <Skeleton className="h-12 w-2/3" />
          <Skeleton className="h-28 rounded-xl" />
          <Skeleton className="h-40 rounded-xl" />
        </div>
      )}
      {report && (
        <>
          <div className="flex flex-wrap items-start gap-4">
            <ReportHeading report={report} />
            <div className="ml-auto flex flex-wrap items-center gap-3">
              <Link
                href={`/dashboard/finance/pnl?report=${report.id}`}
                className={buttonClass('secondary')}
                title="P&L отчёта: НДС поставщика, налог, начисления по дням — пересчёт сразу"
              >
                Открыть в P&amp;L
              </Link>
              <button
                onClick={reparse}
                disabled={busy}
                title="Разобрать сохранённый файл заново — с текущей себестоимостью и версией разбора. Ручные правки сохранятся."
                className={buttonClass('secondary')}
              >
                {busy ? 'Перечитываем…' : 'Перечитать файл'}
              </button>
              <button onClick={remove} className={buttonClass('ghost')}>
                Удалить
              </button>
            </div>
          </div>
          {report.status === 'error' && (
            <p className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm text-bad">
              Не удалось перечитать файл: {report.error_message} Показаны итоги прошлого разбора.
            </p>
          )}
          <ReportFigures report={report} />
          <div id="manual-total">
            <ManualTotal
              auto={report.auto_total}
              manual={report.manual_total}
              onChange={saveManual}
              autoLabel="по отчёту Ozon"
              note="Сохраняется в отчёте — та же сумма в P&L отчёта."
              status={status}
            >
              <BankHintBox hint={report.bank_hint} manual={report.manual_total} onApply={saveManual} />
            </ManualTotal>
          </div>
          <p className="text-xs text-faint">
            Разобран {fmtDateTime(report.parsed_at)} · лист «{report.summary.sheet_name}», строка заголовков {report.summary.header_row}.
          </p>
          <PnLBreakdown report={report} />
          <MissingCostTable items={report.summary.missing_cost} />
          <Warnings items={[...report.summary.warnings, ...pnlWarnings(report)]} />
          <ArticlesTable byArticle={report.summary.by_article} units={accrual ? units : undefined} />
          <ByTypeTable byType={report.summary.by_type} revenue={report.revenue_base} price={report.summary.ozon_price} share={report.pnl.by_type_pct} />
        </>
      )}
    </div>
  )
}
