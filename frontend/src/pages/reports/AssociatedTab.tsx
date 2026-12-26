import { useCallback, useEffect, useMemo, useState } from 'react';
import { DownloadSimple, LinkBreak } from '@phosphor-icons/react';
import {
  Button,
  Card,
  EmptyState,
  ErrorState,
  Skeleton,
  Table,
} from '../../components/ui';
import type { TableColumn } from '../../components/ui';
import { useToast } from '../../components/ui/Toast';
import { PeriodBaseFilters } from '../../components/PeriodBaseFilters';
import { api, apiDownload } from '../../api/client';
import type { AssociatedReport, AssociatedRow } from '../../api/types';
import { useMeta } from '../../hooks/useMeta';
import { defaultFilterState, filterQuery, metaDateLimits, validateFilterDates, type FilterState } from '../../utils/ui';
import { formatNumber, formatPercent } from '../../utils/format';

export function AssociatedTab() {
  const { meta } = useMeta();
  const { toast } = useToast();
  const [filters, setFilters] = useState<FilterState>(() => defaultFilterState());
  const [data, setData] = useState<AssociatedReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    if (meta && !filters.accountId && meta.accounts[0]) {
      setFilters((prev) => ({ ...prev, accountId: String(meta.accounts[0].id) }));
    }
  }, [meta, filters.accountId]);

  const dateError = useMemo(() => validateFilterDates(filters, metaDateLimits(meta)), [filters, meta]);
  const query = useMemo(() => filterQuery(filters, { withBase: false }), [filters]);

  const fetchReport = useCallback(
    async (signal?: AbortSignal) => {
      if (!filters.accountId || dateError) return;
      setLoading(true);
      setError(null);
      try {
        const response = await api.get<AssociatedReport>('/api/reports/associated', query, signal);
        setData(response);
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        setError((err as Error).message || 'Не удалось загрузить отчёт по ассоциированным конверсиям');
      } finally {
        setLoading(false);
      }
    },
    [filters.accountId, dateError, query],
  );

  useEffect(() => {
    if (!filters.accountId) return;
    if (dateError) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    void fetchReport(controller.signal);
    return () => controller.abort();
  }, [filters.accountId, dateError, fetchReport]);

  const columns = useMemo<Array<TableColumn<AssociatedRow>>>(() => [
    {
      key: 'campaign_name',
      header: 'Кампания Директа',
      sortable: true,
      sortValue: (row) => row.campaign_name,
      render: (row) => (
        <span className="campaign-cell">
          <span>
            <span className="campaign-cell__name">{row.campaign_name}</span>
            <span className="campaign-cell__id">ID {row.campaign_ext}</span>
          </span>
        </span>
      ),
    },
    {
      key: 'associated_conversions',
      header: 'Ассоциированные конверсии',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.associated_conversions,
      render: (row) => (
        <span className="cell-value">
          <span className="cell-value__main">{formatNumber(row.associated_conversions, { maximumFractionDigits: 1 })}</span>
        </span>
      ),
    },
    {
      key: 'associated_visitors',
      header: 'Целевые посетители',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.associated_visitors,
      render: (row) => (
        <span className="cell-value">
          <span className="cell-value__main">{formatNumber(row.associated_visitors, { maximumFractionDigits: 1 })}</span>
        </span>
      ),
    },
    {
      key: 'share_pct',
      header: 'Доля от всех конверсий',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.share_pct,
      render: (row) => (
        <span className="share-cell">
          <span className="share-cell__value">{formatPercent(row.share_pct, { digits: 1 })}</span>
          <span
            className="share-meter"
            role="img"
            aria-label={`Доля ${formatPercent(row.share_pct, { digits: 1 })}`}
          >
            <span
              className="share-meter__fill"
              style={{ width: `${Math.min(100, Math.max(0, row.share_pct))}%` }}
            />
          </span>
          <span className="cell-value__delta">
            {formatNumber(row.associated_conversions, { maximumFractionDigits: 1 })} из{' '}
            {formatNumber(row.total_conversions, { maximumFractionDigits: 1 })}
          </span>
        </span>
      ),
    },
    {
      key: 'sources',
      header: 'Источник прямой конверсии',
      sortable: true,
      sortValue: (row) => row.primary_source,
      render: (row) => (
        <span className="source-cell">
          <span className="source-cell__primary">{row.primary_source || '—'}</span>
          {row.sources.length > 0 ? (
            <span className="source-cell__list">
              {row.sources.map((source) => (
                <span key={source.source} className="ui-badge ui-badge--neutral ui-badge--s">
                  <span className="ui-badge__label">
                    {source.source}: {formatNumber(source.conversions, { maximumFractionDigits: 1 })}
                  </span>
                </span>
              ))}
            </span>
          ) : (
            <span className="cell-value__delta">Ассоциированных конверсий нет</span>
          )}
        </span>
      ),
    },
  ], []);

  const handleExport = async () => {
    setExporting(true);
    try {
      await apiDownload('/api/reports/associated/export.csv', query, 'associated.csv');
      toast.success('CSV выгружен', 'Файл соответствует таблице ассоциированных конверсий.');
    } catch (err) {
      toast.error('Не удалось выгрузить CSV', (err as Error).message);
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="reports-block">
      <PeriodBaseFilters
        meta={meta}
        value={filters}
        onChange={setFilters}
        showBase={false}
        dateError={dateError}
        disabled={loading && !data}
        ariaLabel="Фильтры отчёта по ассоциированным конверсиям"
      />

      {error ? (
        <div className="table-card">
          <ErrorState
            title="Не удалось загрузить ассоциированные конверсии"
            message={error}
            onRetry={() => {
              if (filters.accountId && !dateError) void fetchReport();
            }}
          />
        </div>
      ) : (
        <>
          <div className="summary-grid" aria-busy={loading && !data}>
            {loading && !data ? (
              <>
                <Card variant="surface" padding="md" className="summary-card">
                  <Skeleton width="70%" height={16} />
                  <Skeleton width="45%" height={32} />
                </Card>
                <Card variant="surface" padding="md" className="summary-card">
                  <Skeleton width="70%" height={16} />
                  <Skeleton width="45%" height={32} />
                </Card>
                <Card variant="surface" padding="md" className="summary-card">
                  <Skeleton width="70%" height={16} />
                  <Skeleton width="45%" height={32} />
                </Card>
              </>
            ) : data ? (
              <>
                <Card variant="surface" padding="md" className="summary-card">
                  <span className="summary-card__label">Ассоциированные конверсии</span>
                  <span className="summary-card__value">
                    {formatNumber(data.totals.associated_conversions, { maximumFractionDigits: 1 })}
                  </span>
                  <span className="summary-card__hint">
                    В цепочке был визит из Директа, но последний источник — другой
                  </span>
                </Card>
                <Card variant="surface" padding="md" className="summary-card">
                  <span className="summary-card__label">Целевые посетители</span>
                  <span className="summary-card__value">
                    {formatNumber(data.totals.associated_visitors, { maximumFractionDigits: 1 })}
                  </span>
                  <span className="summary-card__hint">
                    Период: {data.period.label}
                  </span>
                </Card>
                <Card variant="surface" padding="md" className="summary-card">
                  <span className="summary-card__label">Доля от всех конверсий</span>
                  <span className="summary-card__value">
                    {formatPercent(data.totals.share_pct, { digits: 1 })}
                  </span>
                  <span className="summary-card__hint">
                    {formatNumber(data.totals.associated_conversions, { maximumFractionDigits: 1 })} ассоциированных +{' '}
                    {formatNumber(data.totals.direct_conversions, { maximumFractionDigits: 1 })} прямых конверсий
                    (модель «{data.model_label ?? 'Последний переход'}»)
                  </span>
                </Card>
              </>
            ) : null}
          </div>

          <div className="table-card">
            <div className="reports-toolbar">
              <div className="reports-toolbar__left">
                <p className="filter-summary" style={{ margin: 0 }}>
                  {data ? (
                    <>
                      Период: <strong>{data.period.label}</strong> ·{ ' '}
                      <strong>{data.rows.length}</strong> кампаний
                    </>
                  ) : (
                    'Загрузка отчёта…'
                  )}
                </p>
              </div>
              <Button
                variant="secondary"
                size="S"
                iconLeft={<DownloadSimple size={16} weight="bold" />}
                loading={exporting}
                onClick={handleExport}
                disabled={!data || loading}
              >
                Экспорт CSV
              </Button>
            </div>

            {data?.methodology ? (
              <p className="reports-note" role="note">
                {data.methodology}
              </p>
            ) : null}

            {loading && !data ? (
              <div className="stack stack--sm" aria-busy="true">
                <Skeleton width="100%" height={44} radius="var(--radius-md)" />
                <Skeleton width="100%" height={44} radius="var(--radius-md)" />
                <Skeleton width="100%" height={44} radius="var(--radius-md)" />
              </div>
            ) : data ? (
              <Table<AssociatedRow>
                columns={columns}
                data={data.rows}
                rowKey={(row) => row.campaign_ext}
                loading={loading}
                defaultSort={{ key: 'associated_conversions', direction: 'desc' }}
                ariaLabel="Ассоциированные конверсии по кампаниям"
                empty={
                  <EmptyState
                    icon={<LinkBreak size={28} weight="regular" />}
                    title="Ассоциированных конверсий нет"
                    description="За выбранный период не найдено цепочек, где Директ участвовал в пути к конверсии, а последний источник был другим. Попробуйте увеличить период."
                  />
                }
              />
            ) : null}
          </div>
        </>
      )}
    </div>
  );
}
