import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  ChartLineUp,
  CurrencyRub,
  CursorClick,
  Lightning,
  Percent,
  Target,
  TrendUp,
  UsersThree,
  Wallet,
  Warning,
  WarningOctagon,
} from '@phosphor-icons/react';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  KpiCard,
  LineChart,
  Select,
  SeverityBadge,
  Skeleton,
} from '../components/ui';
import { PeriodBaseFilters } from '../components/PeriodBaseFilters';
import { api } from '../api/client';
import type {
  DashboardData,
  InsightItem,
  InsightsResponse,
  KpiItem,
  WeeklySummaryData,
} from '../api/types';
import { useMeta } from '../hooks/useMeta';
import { useAuth } from '../auth/AuthContext';
import {
  defaultFilterState,
  filterQuery,
  formatMetricValueSafe,
  higherIsBetter,
  metaDateLimits,
  validateFilterDates,
  type FilterState,
} from '../utils/dashboardHelpers';
import { formatPctChange } from '../utils/format';
import { formatMoscowDateTime } from '../utils/ui';

const KPI_ICONS: Record<string, JSX.Element> = {
  cost: <Wallet size={20} weight="regular" />,
  clicks: <CursorClick size={20} weight="regular" />,
  ctr: <Percent size={20} weight="regular" />,
  cpc: <CurrencyRub size={20} weight="regular" />,
  visits: <UsersThree size={20} weight="regular" />,
  goal_visitors: <Target size={20} weight="regular" />,
  cpa: <TrendUp size={20} weight="regular" />,
  roas: <ChartLineUp size={20} weight="regular" />,
};

function shortBaseLabel(key: string): string {
  switch (key) {
    case 'previous_week':
      return 'к прошлой неделе';
    case 'previous_month_avg':
      return 'к среднему за месяц';
    case 'previous_equal':
      return 'к прошлому периоду';
    case 'custom':
      return 'к базе';
    default:
      return 'к базе';
  }
}

function attentionIcon(severity: string) {
  if (severity === 'critical') return <WarningOctagon size={20} weight="fill" />;
  if (severity === 'positive') return <TrendUp size={20} weight="bold" />;
  return <Warning size={20} weight="fill" />;
}

export function DashboardPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const { meta, loading: metaLoading, error: metaError, reload: reloadMeta } = useMeta();
  const [filters, setFilters] = useState<FilterState>(() => defaultFilterState());
  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [chartKey, setChartKey] = useState('cost');
  const [insights, setInsights] = useState<InsightsResponse | null>(null);
  const [insightsLoading, setInsightsLoading] = useState(true);
  const [insightsError, setInsightsError] = useState<string | null>(null);
  const [weekly, setWeekly] = useState<WeeklySummaryData | null>(null);
  const [weeklyLoading, setWeeklyLoading] = useState(true);
  const [weeklyError, setWeeklyError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const abortRef = useRef<AbortController | null>(null);

  // Default account once meta is loaded.
  useEffect(() => {
    if (meta && !filters.accountId && meta.accounts[0]) {
      setFilters((prev) => ({ ...prev, accountId: String(meta.accounts[0].id) }));
    }
  }, [meta, filters.accountId]);

  const dateError = useMemo(() => validateFilterDates(filters, metaDateLimits(meta)), [filters, meta]);

  const fetchDashboard = useCallback(
    async (signal?: AbortSignal) => {
      if (!filters.accountId && meta && meta.accounts.length === 0) {
        setError('Нет подключённых аккаунтов. Подключите аккаунт в настройках.');
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const data = await api.get<DashboardData>(
          '/api/dashboard',
          filterQuery(filters),
          signal,
        );
        setDashboard(data);
        setChartKey((prev) => (data.charts.some((c) => c.key === prev) ? prev : data.charts[0]?.key ?? 'cost'));
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        setError((err as Error).message || 'Не удалось загрузить дашборд');
      } finally {
        setLoading(false);
      }
    },
    [filters, meta],
  );

  useEffect(() => {
    if (metaLoading) return;
    if (meta && meta.accounts.length === 0) {
      setLoading(false);
      return;
    }
    if (!filters.accountId) return;
    if (dateError) {
      setLoading(false);
      return;
    }
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    void fetchDashboard(controller.signal);
    return () => controller.abort();
  }, [filters, meta, metaLoading, dateError, fetchDashboard, reloadTick]);

  // Insights preview & weekly summary depend on account only.
  const fetchSideBlocks = useCallback(
    async (signal?: AbortSignal) => {
      if (!filters.accountId) return;
      setInsightsLoading(true);
      setWeeklyLoading(true);
      setInsightsError(null);
      setWeeklyError(null);
      const accountQuery = { account_id: filters.accountId };
      const [insRes, weekRes] = await Promise.allSettled([
        api.get<InsightsResponse>('/api/insights', { ...accountQuery, sort: 'severity' }, signal),
        api.get<WeeklySummaryData>('/api/weekly-summary', accountQuery, signal),
      ]);
      if (insRes.status === 'fulfilled') setInsights(insRes.value);
      else if ((insRes.reason as Error).name !== 'AbortError') {
        setInsightsError((insRes.reason as Error).message || 'Не удалось загрузить выводы');
      }
      setInsightsLoading(false);
      if (weekRes.status === 'fulfilled') setWeekly(weekRes.value);
      else if ((weekRes.reason as Error).name !== 'AbortError') {
        setWeeklyError((weekRes.reason as Error).message || 'Не удалось загрузить недельную динамику');
      }
      setWeeklyLoading(false);
    },
    [filters.accountId],
  );

  useEffect(() => {
    if (!filters.accountId) return;
    const controller = new AbortController();
    void fetchSideBlocks(controller.signal);
    return () => controller.abort();
  }, [filters.accountId, fetchSideBlocks, reloadTick]);

  const retryAll = () => {
    setReloadTick((v) => v + 1);
  };

  const activeChart = dashboard?.charts.find((c) => c.key === chartKey) ?? dashboard?.charts[0];

  const heroAnchorKpi: KpiItem | undefined = dashboard?.kpis.find((k) => k.key === 'cost');

  const chartOptions = (dashboard?.charts ?? []).map((c) => ({ value: c.key, label: c.label }));

  return (
    <div className="page">
      {/* Hero under the header */}
      <section className="hero" aria-labelledby="dashboard-hero-title">
        <div className="hero__content">
          <p className="hero__eyebrow">Дашборд{dashboard ? ` · ${dashboard.account.name}` : ''}</p>
          <h1 id="dashboard-hero-title" className="hero__title">
            Сводка по рекламе за неделю
          </h1>
          <p className="hero__lead">
            {dashboard
              ? `Период ${dashboard.period.label} без учёта сегодняшнего дня. Сравниваем с прошлой неделей и средним за предыдущий месяц.`
              : 'Ключевые показатели Директа и Метрики, динамика к двум базам сравнения, выводы и недельный комментарий.'}
          </p>
          <div className="hero__actions">
            {user?.role === 'admin' ? (
              <Link className="hero__cta" to="/settings">
                Перейти к синхронизации
                <ArrowRight size={18} weight="bold" aria-hidden="true" />
              </Link>
            ) : (
              <Link className="hero__cta" to="/reports">
                Открыть отчёты
                <ArrowRight size={18} weight="bold" aria-hidden="true" />
              </Link>
            )}
          </div>
        </div>
        <div className="hero__aside">
          {heroAnchorKpi ? (
            <>
              <p className="hero__anchor-label">Расход за период {dashboard?.period.label}</p>
              <p className="hero__anchor">{formatMetricValueSafe('cost', heroAnchorKpi.current)}</p>
            </>
          ) : (
            <Skeleton width={180} height={44} radius="var(--radius-sm)" />
          )}
        </div>
      </section>

      {metaError ? (
        <Card variant="surface" padding="md">
          <ErrorState message={metaError} onRetry={reloadMeta} />
        </Card>
      ) : null}

      <PeriodBaseFilters
        meta={meta}
        value={filters}
        onChange={setFilters}
        showBase
        dateError={dateError}
        disabled={loading && !dashboard}
      />

      {dashboard && !dateError ? (
        <p className="filter-summary">
          Период: <strong>{dashboard.period.label}</strong> · База:{' '}
          <strong>{dashboard.bases.map((b) => b.label).join(' · ')}</strong>
        </p>
      ) : null}

      {error ? (
        <Card variant="surface" padding="md">
          <ErrorState
            title="Не удалось загрузить дашборд"
            message={error}
            onRetry={retryAll}
          />
        </Card>
      ) : null}

      {/* KPI cards */}
      {!error && (loading && !dashboard ? (
        <div className="kpi-grid" aria-busy="true" aria-label="Загрузка показателей">
          {Array.from({ length: 8 }).map((_, index) => (
            <KpiCard key={index} label="" value="" loading />
          ))}
        </div>
      ) : dashboard ? (
        <section aria-label="Ключевые показатели" className="kpi-grid" aria-busy={loading}>
          {dashboard.kpis.map((kpi) => (
            <KpiCard
              key={kpi.key}
              label={kpi.label}
              value={formatMetricValueSafe(kpi.key, kpi.current)}
              icon={KPI_ICONS[kpi.key] ?? <Target size={20} weight="regular" />}
              deltas={kpi.bases.map((base) => ({
                label: shortBaseLabel(base.key),
                value: base.change_pct,
                higherIsBetter: higherIsBetter(kpi.key, dashboard.metrics_meta),
              }))}
              hint={kpi.description}
              loading={loading}
            />
          ))}
        </section>
      ) : null)}

      {/* Chart + insights preview */}
      {!error && (loading && !dashboard ? (
        <div className="dashboard-grid">
          <Card variant="surface" padding="md" className="dashboard-col-8">
            <Skeleton width="40%" height={24} />
            <div style={{ marginTop: 16 }}>
              <Skeleton width="100%" height={260} radius="var(--radius-md)" />
            </div>
          </Card>
          <Card variant="surface" padding="md" className="dashboard-col-4">
            <Skeleton width="50%" height={24} />
            <div style={{ marginTop: 16 }} className="stack stack--sm">
              <Skeleton width="100%" height={64} radius="var(--radius-md)" />
              <Skeleton width="100%" height={64} radius="var(--radius-md)" />
              <Skeleton width="100%" height={64} radius="var(--radius-md)" />
            </div>
          </Card>
        </div>
      ) : dashboard && activeChart ? (
        <div className="dashboard-grid">
          <Card variant="surface" padding="md" className="dashboard-col-8 module">
            <div className="section-head">
              <div>
                <h2 className="section-head__title">Динамика показателей</h2>
                <p className="section-head__sub">
                  По дням периода в сравнении с базой: {activeChart.base_label}
                </p>
              </div>
              <div className="section-head__actions">
                <div style={{ width: 190 }}>
                  <Select
                    aria-label="Показатель на графике"
                    size="S"
                    options={chartOptions}
                    value={activeChart.key}
                    onChange={setChartKey}
                  />
                </div>
              </div>
            </div>
            <div className="chart-wrap">
              <LineChart
                key={activeChart.key}
                labels={activeChart.series.map((p) => p.label)}
                series={[
                  {
                    key: 'current',
                    label: `Текущий период (${dashboard.period.label})`,
                    data: activeChart.series.map((p) => p.value),
                    color: 'accent',
                    area: true,
                  },
                  {
                    key: 'base',
                    label: `База: ${activeChart.base_label}`,
                    data: activeChart.base_series.map((p) => p.value),
                    kind: 'base',
                  },
                ]}
                height={280}
                formatValue={(value) => formatMetricValueSafe(activeChart.key, value)}
                formatAxis={(value) => formatMetricValueSafe(activeChart.key, value, true)}
                ariaLabel={`График показателя ${activeChart.label}`}
              />
            </div>
            <p className="chart-legend-note">
              Значения по дням, Europe/Moscow. Сегодняшний день не учитывается.
            </p>
          </Card>

          <Card variant="surface" padding="md" className="dashboard-col-4 module">
            <div className="section-head">
              <div>
                <h2 className="section-head__title">Выводы</h2>
                <p className="section-head__sub">Автоматические выводы по правилам</p>
              </div>
              <div className="section-head__actions">
                <Button
                  size="S"
                  variant="ghost"
                  iconRight={<ArrowRight size={16} weight="bold" />}
                  onClick={() => navigate('/insights')}
                >
                  Все выводы
                </Button>
              </div>
            </div>
            {insightsLoading ? (
              <div className="stack stack--sm">
                <Skeleton width="100%" height={64} radius="var(--radius-md)" />
                <Skeleton width="100%" height={64} radius="var(--radius-md)" />
                <Skeleton width="100%" height={64} radius="var(--radius-md)" />
              </div>
            ) : insightsError ? (
              <ErrorState size="S" message={insightsError} onRetry={retryAll} />
            ) : insights && insights.items.length > 0 ? (
              <>
                <ul className="insight-preview-list">
                  {insights.items.slice(0, 3).map((item: InsightItem) => (
                    <li key={item.id}>
                      <Link to="/insights" className="insight-preview-item">
                        <span className="insight-preview-item__head">
                          <SeverityBadge severity={item.severity} size="S" />
                        </span>
                        <span className="insight-preview-item__title">{item.title}</span>
                        <span className="insight-preview-item__entity">
                          {item.entity_type === 'account' ? 'Аккаунт' : 'Кампания'} · {item.entity_name}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
                <div className="insights-summary" style={{ marginTop: 12 }}>
                  {insights.counts.critical > 0 ? (
                    <Badge tone="critical" size="S">
                      Критично: {insights.counts.critical}
                    </Badge>
                  ) : null}
                  {insights.counts.warning > 0 ? (
                    <Badge tone="warning" size="S">
                      Предупреждения: {insights.counts.warning}
                    </Badge>
                  ) : null}
                  {insights.counts.positive > 0 ? (
                    <Badge tone="positive" size="S">
                      Позитив: {insights.counts.positive}
                    </Badge>
                  ) : null}
                </div>
              </>
            ) : (
              <EmptyState
                size="S"
                icon={<Lightning size={24} weight="regular" />}
                title="Значимых отклонений нет"
                description="Все показатели в пределах порогов значимости. Загляните позже — выводы обновляются после каждой синхронизации."
              />
            )}
          </Card>
        </div>
      ) : null)}

      {/* Weekly dynamics */}
      {!error ? (
        <Card variant="surface" padding="md" className="dashboard-col-12">
          <div className="section-head">
            <div>
              <h2 className="section-head__title">Динамика за неделю</h2>
              <p className="section-head__sub">
                {weekly
                  ? `Период ${weekly.period.label}${weekly.period.is_last_completed_week ? ' — последняя завершённая неделя' : ''}. Сравнение с прошлой неделей и средним за предыдущий месяц.`
                  : 'Текстовый комментарий по динамике за календарную неделю'}
              </p>
            </div>
            {weekly ? (
              <div className="section-head__actions">
                <Badge tone="neutral" size="S">
                  {weekly.model_label || 'Последний переход'}
                </Badge>
                {weekly.generated_at ? (
                  <span className="insight-card__period">Обновлено {formatMoscowDateTime(weekly.generated_at)}</span>
                ) : null}
              </div>
            ) : null}
          </div>

          {weeklyLoading && !weekly ? (
            <div className="stack stack--sm" aria-busy="true">
              <Skeleton width="100%" height={28} radius="var(--radius-sm)" />
              <Skeleton width="100%" height={120} radius="var(--radius-md)" />
              <Skeleton width="92%" height={20} />
              <Skeleton width="88%" height={20} />
              <Skeleton width="80%" height={20} />
            </div>
          ) : weeklyError ? (
            <ErrorState size="S" title="Не удалось загрузить недельную динамику" message={weeklyError} onRetry={retryAll} />
          ) : weekly ? (
            <div className="weekly">
              {weekly.attention.length > 0 ? (
                <section className="attention-panel" aria-label="Требует внимания">
                  <div className="attention-panel__head">
                    <h3 className="attention-panel__title">Требует внимания</h3>
                    <Badge tone="warning" size="S">
                      {weekly.attention_total ?? weekly.attention.length} отклонений
                    </Badge>
                  </div>
                  <ul className="attention-list">
                    {weekly.attention.map((item) => (
                      <li key={item.id} className={`attention-item attention-item--${item.severity}`}>
                        <span
                          className={`attention-item__icon attention-item__icon--${item.severity}`}
                          aria-hidden="true"
                        >
                          {attentionIcon(item.severity)}
                        </span>
                        <span>
                          <span className="attention-item__entity">{item.entity}.</span>{' '}
                          <span className="attention-item__text">
                            {item.label}: {item.value_text}{' '}
                            <span className={`attention-item__change--${item.severity}`}>
                              {formatPctChange(item.change_pct)} {shortBaseLabel(item.base_key)}
                            </span>{' '}
                            (было {item.base_text}).
                          </span>
                        </span>
                      </li>
                    ))}
                  </ul>
                  {weekly.attention_total && weekly.attention_total > weekly.attention.length ? (
                    <p className="attention-note">
                      Показаны {weekly.attention.length} из {weekly.attention_total} отклонений. Полный список —
                      в API <code className="inline-code">/v1/weekly-summary</code>.
                    </p>
                  ) : null}
                </section>
              ) : (
                <div className="soft-panel">
                  <p className="soft-panel__title">Требует внимания</p>
                  <p className="soft-panel__text">
                    Значимых отклонений за период не обнаружено — показатели в пределах порогов значимости.
                  </p>
                </div>
              )}

              <div className="weekly-paragraphs">
                {weekly.paragraphs.map((paragraph, index) => (
                  <p key={index}>
                    {paragraph.segments.map((segment, sIndex) => (
                      <span
                        key={sIndex}
                        className={segment.emphasis ? `w-seg--${segment.emphasis}` : undefined}
                      >
                        {segment.text}
                      </span>
                    ))}
                  </p>
                ))}
              </div>

              {weekly.campaigns.length > 0 ? (
                <div className="weekly__campaigns">
                  <span className="weekly__campaigns-label">Кампании с значимыми отклонениями:</span>
                  {weekly.campaigns.map((campaign) => (
                    <Badge key={campaign.campaign_ext} tone="neutral" size="S">
                      {campaign.campaign_name}
                    </Badge>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
        </Card>
      ) : null}
    </div>
  );
}
