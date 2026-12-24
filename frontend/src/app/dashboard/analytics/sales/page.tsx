'use client'
// «Аналитика → Аналитика продаж» (шаг 10.8, docs/SITEMAP.md п. 2.3; с 10.8a — по заказам, как в кабинете Ozon): заказано,
// отменено, возвращено, выкуплено к прошлому периоду; график по дню заказа с событиями (цена, акция, нет остатка, снова в
// наличии); события периода; заказы по товарам — поиск, быстрые вкладки, сортировка, Excel. Фильтр — общий (10.7).
import { Suspense } from 'react'

import { AnalyticsFilters, AnalyticsTabs, MetricsState, useAnalyticsFilter, useMetrics } from '@/components/analytics'
import { FormError } from '@/components/AuthForm'
import { EventsList, OrdersNote, SalesChart, SalesFigures, SalesTable, useSalesData } from '@/components/sales-analytics'
import { PageHeader } from '@/components/ui'

export default function SalesAnalyticsPage() {
  return (
    <Suspense>
      <Sales />
    </Suspense>
  )
}

function Sales() {
  const [filter, update] = useAnalyticsFilter(undefined, { remember: true })
  const { data, error, loading } = useMetrics(filter, { outcomes: true })
  const { table, events, error: salesError } = useSalesData(filter)

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <PageHeader title="Аналитика" description={<>Заказы за период и чем они закончились — по дню заказа, как в кабинете Ozon.</>}>
        <AnalyticsTabs />
      </PageHeader>
      <AnalyticsFilters value={filter} onChange={update} kinds={['finance', 'postings', 'products', 'stocks', 'promotions']} />
      <MetricsState error={error} loading={loading} empty={!data} />
      {data && (
        <>
          <SalesFigures data={data} />
          <OrdersNote data={data} />
          {data.totals.ordered_units !== null && <SalesChart data={data} events={events} />}
        </>
      )}
      <FormError message={salesError} />
      {table && <EventsList events={events} />}
      {table && <SalesTable table={table} filter={filter} onPick={(product) => update({ product })} />}
    </div>
  )
}
