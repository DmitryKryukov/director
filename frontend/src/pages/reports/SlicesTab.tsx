import { useCallback, useEffect, useMemo, useState } from 'react';
import { DownloadSimple, FunnelSimple } from '@phosphor-icons/react';
import {
  Button,
  EmptyState,
  ErrorState,
  MultiSelect,
  SegmentedControl,
  Select,
  Skeleton,
  Table,
} from '../../components/ui';
import type { TableColumn } from '../../components/ui';
import { useToast } from '../../components/ui/Toast';
import { PeriodBaseFilters } from '../../components/PeriodBaseFilters';
import { api, apiDownload } from '../../api/client';
import type { SliceReport, SliceRow } from '../../api/types';
import { useMeta } from '../../hooks/useMeta';
import {
  defaultFilterState,
  deltaAbsoluteText,
  filterQuery,
  formatValue,
  higherIsBetter,
  metaDateLimits,
  validateFilterDates,
  type FilterState,
} from '../../utils/ui';
import { formatPctChange } from '../../utils/format';

const MODEL_SHORT: Record<string, string> = {
  last: 'Последний переход',
  cross_device_last_significant: 'Последний значимый',
  cross_device_first: 'Первый переход',
  automatic: 'Автоматическая',
};

function SliceMetricCell({
  row,
  metricKey,
  report,
}: {
  row: SliceRow;
  metricKey: string;
  report: SliceReport;
}) {
  const value = row.values[metricKey];
  if (value === null || value === undefined) {
    return <span className="cell-value__delta">—</span>;
  }
  const base = row.bases[0];
  const delta = base?.deltas?.[metricKey];
  const pct = delta?.change_pct ?? null;
  let tone = 'neutral';
  if (pct !== null && Math.abs(pct) >= 0.05) {
    const good = higherIsBetter(metricKey, report.metrics_meta);
    tone = (pct > 0) === good ? 'good' : 'bad';
  }
  return (
    <span className="cell-value">
      <span className="cell-value__main">{formatValue(metricKey, value, report.metrics_meta)}</span>
      {pct !== null ? (
        <span
          className={`cell-value__delta cell-value__delta--${tone}`}
          title={delta ? deltaAbsoluteText(metricKey, delta) ?? undefined : undefined}
        >
          {formatPctChange(pct)}
        </span>
      ) : null}
    </span>
  );
}

export function SlicesTab() {
  const { meta } = useMeta();
  const { toast } = useToast();
  const [filters, setFilters] = useState<FilterState>(() => defaultFilterState());
  const [model, setModel] = useState('last');
  const [slices, setSlices] = useState<string[]>(['social']);
  const [campaignExt, setCampaignExt] = useState('');
  const [campaigns, setCampaigns] = useState<Array<{ external_id: string; name: string }>>([]);
  const [data, setData] = useState<SliceReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    if (meta && !filters.accountId && meta.accounts[0]) {
      setFilters((prev) => ({ ...prev, accountId: String(meta.accounts[0].id) }));
    }
  }, [meta, filters.accountId]);

  useEffect(() => {
    if (!filters.accountId) return;
    let active = true;
    api
      .get<{ campaigns: Array<{ external_id: string; name: string }> }>('/api/meta/campaigns', {
        account_id: filters.accountId,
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
  }, [filters.accountId]);

  const dateError = useMemo(() => validateFilterDates(filters, metaDateLimits(meta)), [filters, meta]);
  const baseQuery = useMemo(() => filterQuery(filters), [filters]);

  const fetchSlices = useCallback(
    async (signal?: AbortSignal) => {
      if (!filters.accountId || dateError || slices.length === 0) return;
      setLoading(true);
      setError(null);
      try {
        const response = await api.get<SliceReport>(
          '/api/reports/slices',
          {
            ...baseQuery,
            model,
            slices: slices.join(','),
            campaign_ext: campaignExt || undefined,
          },
          signal,
        );
        setData(response);
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        setError((err as Error).message || 'Не удалось загрузить отчёт по срезам');
      } finally {
        setLoading(false);
      }
    },
    [filters.accountId, dateError, baseQuery, model, slices, campaignExt],
  );

  useEffect(() => {
    if (!filters.accountId) return;
    if (dateError) {
      setLoading(false);
      return;
    }
    if (slices.length === 0) {
      setData(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    void fetchSlices(controller.signal);
    return () => controller.abort();
  }, [filters.accountId, dateError, fetchSlices, slices.length]);

  const columns = useMemo<Array<TableColumn<SliceRow>>>(() => {
    if (!data) return [];
    const cols: Array<TableColumn<SliceRow>> = data.dimensions.map((dim) => ({
      key: `dim:${dim.key}`,
      header: dim.label,
      render: (row) => <span className="campaign-cell__name">{row.dimensions[dim.key] ?? '—'}</span>,
      width: dim.key === 'geo_city' || dim.key === 'geo_region' ? 170 : 140,
    }));
    data.metric_keys.forEach((key) => {
      cols.push({
        key,
        header: data.metrics_meta[key]?.label ?? key,
        align: 'right',
        width: 124,
        render: (row) => <SliceMetricCell row={row} metricKey={key} report={data} />,
      });
    });
    return cols;
  }, [data]);

  const hasIncome = slices.includes('income');

  const handleExport = async () => {
    if (slices.length === 0) return;
    setExporting(true);
    try {
      await apiDownload(
        '/api/reports/slices/export.csv',
        {
          ...baseQuery,
          model,
          slices: slices.join(','),
          campaign_ext: campaignExt || undefined,
        },
        'slices.csv',
      );
      toast.success('CSV выгружен', 'Файл соответствует таблице срезов на экране.');
    } catch (err) {
      toast.error('Не удалось выгрузить CSV', (err as Error).message);
    } finally {
      setExporting(false);
    }
  };

  const sliceOptions = (meta?.slice_groups ?? [
    { key: 'social', label: 'Соцдем', description: 'Пол и возраст' },
    { key: 'device', label: 'Устройства', description: 'Тип устройства, ОС и браузер' },
    { key: 'income', label: 'Платёжеспособность', description: 'Только данные Директа' },
    { key: 'geo', label: 'Гео', description: 'Страна → регион → город' },
  ]).map((g) => ({
    value: g.key,
    label: g.label,
    description: g.description,
  }));

  const modelOptions = (meta?.attribution_models ?? [
    { key: 'last', label: 'Последний переход' },
    { key: 'cross_device_last_significant', label: 'Последний значимый' },
    { key: 'cross_device_first', label: 'Первый переход' },
    { key: 'automatic', label: 'Автоматическая' },
  ]).map((m) => ({ value: m.key, label: MODEL_SHORT[m.key] ?? m.label }));

  const campaignOptions = [
    { value: '', label: 'Все кампании' },
    ...campaigns.map((c) => ({ value: c.external_id, label: c.name })),
  ];

  return (
    <div className="reports-block">
      <PeriodBaseFilters
        meta={meta}
        value={filters}
        onChange={setFilters}
        showBase
        dateError={dateError}
        disabled={loading && !data}
        ariaLabel="Фильтры отчёта по срезам"
        extra={
          <>
            <div className="filter-field filter-field--campaign">
              <Select
                label="Кампания"
                size="S"
                options={campaignOptions}
                value={campaignExt}
                onChange={setCampaignExt}
                disabled={campaigns.length === 0}
              />
            </div>
            <div className="filter-field--model">
              <span className="filter-label">Модель атрибуции</span>
              <SegmentedControl
                ariaLabel="Модель атрибуции в срезах"
                size="S"
                options={modelOptions}
                value={model}
                onChange={setModel}
              />
            </div>
          </>
        }
      />

      <div className="table-card">
        <div className="reports-toolbar">
          <div className="reports-toolbar__left" style={{ alignItems: 'flex-end' }}>
            <div className="filter-field--slices">
              <MultiSelect
                label="Срезы (до 3 одновременно)"
                size="S"
                options={sliceOptions}
                value={slices}
                onChange={setSlices}
                max={3}
                placeholder="Выберите срезы"
              />
            </div>
          </div>
          <Button
            variant="secondary"
            size="S"
            iconLeft={<DownloadSimple size={16} weight="bold" />}
            loading={exporting}
            onClick={handleExport}
            disabled={!data || loading || slices.length === 0}
          >
            Экспорт CSV
          </Button>
        </div>

        {data && !dateError ? (
          <p className="filter-summary">
            Период: <strong>{data.period.label}</strong> · База:{' '}
            <strong>{data.bases.map((b) => b.label).join(' · ')}</strong> · Метрики:{' '}
            <strong>{data.metric_scope === 'direct' ? 'только данные Директа' : 'Директ + Метрика'}</strong>
          </p>
        ) : null}

        {hasIncome && !dateError ? (
          <p className="reports-note" role="note">
            {data?.note ??
              'Платёжеспособность есть только в данных Директа, поэтому для этого среза доступны только директовские метрики: показы, клики, CTR, CPC, расход и конверсии по данным Директа. Метрики Метрики (визиты, поведение, целевые посетители, выручка) недоступны.'}
          </p>
        ) : null}

        {data?.warnings && data.warnings.length > 0 ? (
          <div className="reports-warnings" role="status">
            {data.warnings.map((warning, index) => (
              <p key={index} className="reports-warning">
                {warning}
              </p>
            ))}
          </div>
        ) : null}

        {error ? (
          <ErrorState
            title="Не удалось загрузить отчёт по срезам"
            message={error}
            onRetry={() => {
              if (filters.accountId && !dateError && slices.length > 0) void fetchSlices();
            }}
          />
        ) : slices.length === 0 ? (
          <EmptyState
            icon={<FunnelSimple size={28} weight="regular" />}
            title="Выберите хотя бы один срез"
            description="Можно комбинировать до трёх срезов: соцдем, устройства, платёжеспособность и гео."
          />
        ) : loading && !data ? (
          <div className="stack stack--sm" aria-busy="true">
            <Skeleton width="100%" height={44} radius="var(--radius-md)" />
            <Skeleton width="100%" height={44} radius="var(--radius-md)" />
            <Skeleton width="100%" height={44} radius="var(--radius-md)" />
          </div>
        ) : data ? (
          <Table<SliceRow>
            columns={columns}
            data={data.rows}
            rowKey={(row) => row.key}
            loading={loading}
            ariaLabel="Отчёт по срезам"
            dense
            empty={
              <EmptyState
                icon={<FunnelSimple size={28} weight="regular" />}
                title="Нет данных по выбранным срезам"
                description="За выбранный период и фильтры строки не найдены. Попробуйте изменить период, кампанию или набор срезов."
              />
            }
          />
        ) : null}

        {data && data.rows.length > 0 ? (
          <div className="table-card__footer">
            <p className="table-card__count">
              Строк: {data.rows.length}
              {data.truncated ? ' (таблица усечена)' : ''}
            </p>
            <span className="chart-legend-note" style={{ margin: 0 }}>
              Под значением показано изменение к первой базе сравнения
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
}
