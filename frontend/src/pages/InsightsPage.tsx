import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowClockwise,
  Buildings,
  Lightbulb,
  Megaphone,
  Sparkle,
} from '@phosphor-icons/react';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  SegmentedControl,
  Select,
  SeverityBadge,
  Skeleton,
} from '../components/ui';
import { useToast } from '../components/ui/Toast';
import { api } from '../api/client';
import type { InsightItem, InsightsResponse } from '../api/types';
import { useMeta } from '../hooks/useMeta';
import { useAuth } from '../auth/AuthContext';
import { formatDate, formatPctChange } from '../utils/format';
import { formatMoscowDateTime, higherIsBetter } from '../utils/ui';

type EntityFilter = 'all' | 'account' | 'campaign';
type SeverityFilter = 'all' | 'critical' | 'warning' | 'positive';
type SortMode = 'severity' | 'fresh';

function InsightCard({ item, meta }: { item: InsightItem; meta: ReturnType<typeof useMeta>['meta'] }) {
  return (
    <Card variant="surface" padding="md" className="insight-card" as="article">
      <div className="insight-card__head">
        <SeverityBadge severity={item.severity} />
        <Badge
          tone="neutral"
          size="S"
          icon={
            item.entity_type === 'account' ? (
              <Buildings size={14} weight="regular" />
            ) : (
              <Megaphone size={14} weight="regular" />
            )
          }
        >
          {item.entity_type === 'account' ? 'Аккаунт' : 'Кампания'} · {item.entity_name}
        </Badge>
        <span className="insight-card__period">
          Период: {formatDate(item.period_start)} — {formatDate(item.period_end)}
        </span>
      </div>

      <h2 className="insight-card__title">{item.title}</h2>
      <p className="insight-card__text">{item.explanation}</p>

      {item.metrics.length > 0 ? (
        <div className="insight-metrics" aria-label="Цифры-подтверждения">
          {item.metrics.slice(0, 4).map((metric) => {
            const pct = metric.change_pct;
            let tone: 'good' | 'bad' | 'neutral' = 'neutral';
            if (pct !== null && pct !== undefined && Math.abs(pct) >= 0.05) {
              const good = higherIsBetter(metric.key, meta?.metrics);
              tone = (pct > 0) === good ? 'good' : 'bad';
            }
            return (
              <div key={metric.key} className="insight-metric">
                <span className="insight-metric__label">{metric.label}</span>
                <span className="insight-metric__value">
                  {metric.formatted ?? String(metric.value ?? '—')}
                  {pct !== null && pct !== undefined ? (
                    <span className={`insight-metric__change insight-metric__change--${tone}`}>
                      {formatPctChange(pct)}
                    </span>
                  ) : null}
                </span>
                {metric.formatted_base && metric.formatted_base !== '—' ? (
                  <span className="insight-metric__label">база: {metric.formatted_base}</span>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}

      {item.recommendation ? (
        <div className="insight-reco">
          <Lightbulb size={18} weight="fill" className="insight-reco__icon" aria-hidden="true" />
          <span>
            <strong>Что делать: </strong>
            {item.recommendation}
          </span>
        </div>
      ) : null}

      <span className="insight-card__period">
        Обнаружено: {formatMoscowDateTime(item.first_detected_at)} · Актуально на:{' '}
        {formatMoscowDateTime(item.last_detected_at)}
      </span>
    </Card>
  );
}

export function InsightsPage() {
  const { meta } = useMeta();
  const { user } = useAuth();
  const { toast } = useToast();
  const [accountId, setAccountId] = useState('');
  const [severity, setSeverity] = useState<SeverityFilter>('all');
  const [entityType, setEntityType] = useState<EntityFilter>('all');
  const [campaignExt, setCampaignExt] = useState('');
  const [sort, setSort] = useState<SortMode>('severity');
  const [campaigns, setCampaigns] = useState<Array<{ external_id: string; name: string }>>([]);
  const [data, setData] = useState<InsightsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [recomputing, setRecomputing] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    if (meta && !accountId && meta.accounts[0]) setAccountId(String(meta.accounts[0].id));
  }, [meta, accountId]);

  useEffect(() => {
    if (!accountId) return;
    let active = true;
    api
      .get<{ campaigns: Array<{ external_id: string; name: string }> }>('/api/meta/campaigns', {
        account_id: accountId,
      })
      .then((res) => {
        if (active) setCampaigns(res.campaigns);
      })
      .catch(() => {
        if (active) setCampaigns([]);
      });
    return () => {
      active = false;
    };
  }, [accountId]);

  const fetchInsights = useCallback(
    async (signal?: AbortSignal) => {
      if (!accountId) return;
      setLoading(true);
      setError(null);
      try {
        const res = await api.get<InsightsResponse>(
          '/api/insights',
          {
            account_id: accountId,
            severity: severity === 'all' ? undefined : severity,
            entity_type: entityType === 'all' ? undefined : entityType,
            campaign_ext: entityType === 'campaign' && campaignExt ? campaignExt : undefined,
            sort,
          },
          signal,
        );
        setData(res);
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        setError((err as Error).message || 'Не удалось загрузить выводы');
      } finally {
        setLoading(false);
      }
    },
    [accountId, severity, entityType, campaignExt, sort],
  );

  useEffect(() => {
    if (!accountId) return;
    const controller = new AbortController();
    void fetchInsights(controller.signal);
    return () => controller.abort();
  }, [accountId, fetchInsights, reloadTick]);

  const hasActiveFilters = severity !== 'all' || entityType !== 'all' || campaignExt !== '' || sort !== 'severity';

  const resetFilters = () => {
    setSeverity('all');
    setEntityType('all');
    setCampaignExt('');
    setSort('severity');
  };

  const handleRecompute = async () => {
    setRecomputing(true);
    try {
      const res = await api.post<{ ok: boolean; count: number }>(
        `/api/insights/recompute${accountId ? `?account_id=${accountId}` : ''}`,
      );
      toast.success('Выводы пересчитаны', `Актуальных выводов: ${res.count}`);
      setReloadTick((v) => v + 1);
    } catch (err) {
      toast.error('Не удалось пересчитать выводы', (err as Error).message);
    } finally {
      setRecomputing(false);
    }
  };

  const campaignOptions = useMemo(
    () => [
      { value: '', label: 'Все кампании' },
      ...campaigns.map((c) => ({ value: c.external_id, label: c.name })),
    ],
    [campaigns],
  );

  const accounts = meta?.accounts ?? [];

  return (
    <div className="page page--narrow">
      <div className="page-head">
        <div className="page-head__text">
          <h1 className="page-head__title">Выводы</h1>
          <p className="page-head__subtitle">
            Автоматические выводы по детерминированным правилам: аномалии, отклонения, просадки и точки роста.
            Каждый вывод подкреплён цифрами и короткой рекомендацией.
          </p>
        </div>
        {user?.role === 'admin' ? (
          <div className="page-head__actions">
            <Button
              variant="secondary"
              size="S"
              iconLeft={<ArrowClockwise size={16} weight="bold" />}
              loading={recomputing}
              onClick={handleRecompute}
            >
              Пересчитать выводы
            </Button>
          </div>
        ) : null}
      </div>

      <div className="filter-panel" role="group" aria-label="Фильтры выводов">
        <div className="filter-row">
          {accounts.length > 1 ? (
            <Select
              label="Аккаунт"
              size="S"
              options={accounts.map((a) => ({ value: String(a.id), label: a.name }))}
              value={accountId}
              onChange={(next) => {
                setAccountId(next);
                setCampaignExt('');
              }}
              containerClassName="filter-field filter-field--account"
            />
          ) : null}

          <div className="filter-field--model">
            <span className="filter-label">Важность</span>
            <SegmentedControl
              ariaLabel="Фильтр по важности"
              size="S"
              value={severity}
              onChange={(next) => setSeverity(next as SeverityFilter)}
              options={[
                { value: 'all', label: 'Все' },
                { value: 'critical', label: 'Критично' },
                { value: 'warning', label: 'Предупреждение' },
                { value: 'positive', label: 'Позитив' },
              ]}
            />
          </div>

          <div className="filter-field--model">
            <span className="filter-label">Сущность</span>
            <SegmentedControl
              ariaLabel="Фильтр по сущности"
              size="S"
              value={entityType}
              onChange={(next) => {
                setEntityType(next as EntityFilter);
                if (next !== 'campaign') setCampaignExt('');
              }}
              options={[
                { value: 'all', label: 'Все' },
                { value: 'account', label: 'Аккаунт' },
                { value: 'campaign', label: 'Кампании' },
              ]}
            />
          </div>

          {entityType === 'campaign' ? (
            <div className="filter-field filter-field--campaign">
              <Select
                label="Кампания"
                size="S"
                options={campaignOptions}
                value={campaignExt}
                onChange={setCampaignExt}
              />
            </div>
          ) : null}

          <div className="filter-field">
            <Select
              label="Сортировка"
              size="S"
              options={[
                { value: 'severity', label: 'По важности' },
                { value: 'fresh', label: 'Сначала свежие' },
              ]}
              value={sort}
              onChange={(next) => setSort(next as SortMode)}
            />
          </div>
        </div>
      </div>

      {data && !error ? (
        <div className="insights-summary" aria-live="polite">
          <Badge
            tone={data.counts.critical > 0 ? 'critical' : 'neutral'}
            size="M"
            icon={<Sparkle size={14} weight="fill" />}
          >
            Критично: {data.counts.critical}
          </Badge>
          <Badge tone={data.counts.warning > 0 ? 'warning' : 'neutral'} size="M">
            Предупреждения: {data.counts.warning}
          </Badge>
          <Badge tone={data.counts.positive > 0 ? 'positive' : 'neutral'} size="M">
            Позитив: {data.counts.positive}
          </Badge>
          <span className="insight-card__period">Всего выводов: {data.counts.total}</span>
        </div>
      ) : null}

      {error ? (
        <Card variant="surface" padding="md">
          <ErrorState
            title="Не удалось загрузить выводы"
            message={error}
            onRetry={() => {
              if (accountId) void fetchInsights();
            }}
          />
        </Card>
      ) : loading && !data ? (
        <div className="insight-list" aria-busy="true">
          {Array.from({ length: 3 }).map((_, index) => (
            <Card key={index} variant="surface" padding="md" className="insight-card">
              <Skeleton width={120} height={24} radius="var(--radius-full)" />
              <Skeleton width="55%" height={26} />
              <Skeleton width="100%" height={18} />
              <Skeleton width="88%" height={18} />
              <Skeleton width="70%" height={56} radius="var(--radius-md)" />
            </Card>
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        <Card variant="surface" padding="md">
          <EmptyState
            icon={<Lightbulb size={28} weight="regular" />}
            title="Значимых отклонений нет"
            description={
              hasActiveFilters
                ? 'По выбранным фильтрам выводов нет. Сбросьте фильтры или измените важность и сущность.'
                : 'Показатели в пределах порогов значимости: резких просадок, аномалий и точек роста не обнаружено. Выводы пересчитываются после каждой синхронизации — загляните позже.'
            }
            action={
              hasActiveFilters ? (
                <Button variant="secondary" size="S" onClick={resetFilters}>
                  Сбросить фильтры
                </Button>
              ) : undefined
            }
          />
        </Card>
      ) : data ? (
        <div className="insight-list" aria-busy={loading}>
          {data.items.map((item) => (
            <InsightCard key={item.id} item={item} meta={meta} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
