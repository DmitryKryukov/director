import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  CaretDown,
  CaretRight,
  DownloadSimple,
  MagnifyingGlass,
  Table as TableIcon,
  X,
} from '@phosphor-icons/react';
import {
  Button,
  EmptyState,
  ErrorState,
  IconButton,
  Input,
  MultiSelect,
  Pagination,
  SegmentedControl,
  Skeleton,
  Table,
} from '../../components/ui';
import type { SortState, TableColumn } from '../../components/ui';
import { useToast } from '../../components/ui/Toast';
import { PeriodBaseFilters } from '../../components/PeriodBaseFilters';
import { api, apiDownload } from '../../api/client';
import type { GroupedReport, GroupedReportNode, ReportGroupingMeta } from '../../api/types';
import { useMeta } from '../../hooks/useMeta';
import {
  defaultFilterState,
  deltaAbsoluteText,
  filterQuery,
  formatValue,
  higherIsBetter,
  metaDateLimits,
  metricLabel,
  validateFilterDates,
  type FilterState,
} from '../../utils/ui';
import { formatPctChange, pluralRu } from '../../utils/format';

const PAGE_SIZE = 10;
const MAX_GROUPINGS = 3;

const FULL_DISPLAY_KEYS = [
  'cost',
  'impressions',
  'clicks',
  'ctr',
  'cpc',
  'visits',
  'goal_visitors',
  'goal_visits',
  'cr',
  'cpa',
  'roas',
];

const DIRECT_DISPLAY_KEYS = ['cost', 'impressions', 'clicks', 'ctr', 'cpc'];

const MODEL_SHORT: Record<string, string> = {
  last: 'Последний переход',
  cross_device_last_significant: 'Последний значимый',
  cross_device_first: 'Первый переход',
  automatic: 'Автоматическая',
};

const FALLBACK_GROUPINGS: ReportGroupingMeta[] = [
  {
    key: 'campaign',
    label: 'Кампания',
    description: 'Кампании Директа: Директ + Метрика, поведение и конверсии',
    scope: 'full',
  },
  {
    key: 'group',
    label: 'Группа объявлений',
    description: 'Группы объявлений — только метрики Директа',
    scope: 'direct',
  },
  {
    key: 'ad',
    label: 'Объявление',
    description: 'Объявления — только метрики Директа',
    scope: 'direct',
  },
];

const GROUPING_PRESETS: Array<{ id: string; label: string; keys: string[] }> = [
  { id: 'campaigns', label: 'По кампаниям', keys: ['campaign'] },
  { id: 'full', label: 'Кампания → группа → объявление', keys: ['campaign', 'group', 'ad'] },
  { id: 'group-ad', label: 'Группа → объявление', keys: ['group', 'ad'] },
];

const DIRECT_GROUPINGS = new Set(['group', 'ad']);

function sameGroupings(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((key, index) => key === b[index]);
}

interface ViewRow {
  node: GroupedReportNode;
  depth: number;
  isCollapsed: boolean;
}

function flattenTree(nodes: GroupedReportNode[], collapsed: Set<string>, depth = 0): ViewRow[] {
  const out: ViewRow[] = [];
  for (const node of nodes) {
    const isCollapsed = collapsed.has(node.key);
    out.push({ node, depth, isCollapsed });
    if (node.children.length > 0 && !isCollapsed) {
      out.push(...flattenTree(node.children, collapsed, depth + 1));
    }
  }
  return out;
}

function nodeSubtitle(node: GroupedReportNode): string {
  if (node.grouping === 'campaign') return `Кампания · ID ${node.value}`;
  return `${node.grouping_label} · ${node.value}`;
}

function deltaTone(metricKey: string, deltaPct: number | null, meta: GroupedReport['metrics_meta']): string {
  if (deltaPct === null || deltaPct === undefined) return 'neutral';
  if (Math.abs(deltaPct) < 0.05) return 'neutral';
  const good = higherIsBetter(metricKey, meta);
  const up = deltaPct > 0;
  return up === good ? 'good' : 'bad';
}

function MetricCell({
  metricKey,
  value,
  delta,
  meta,
}: {
  metricKey: string;
  value: number | null | undefined;
  delta?: { change_pct: number | null; change_abs: number | null } | null;
  meta: GroupedReport['metrics_meta'];
}) {
  if (value === null || value === undefined) {
    return <span className="cell-value__delta">—</span>;
  }
  const tone = delta ? deltaTone(metricKey, delta.change_pct, meta) : 'neutral';
  return (
    <span className="cell-value">
      <span className="cell-value__main">{formatValue(metricKey, value, meta)}</span>
      {delta && delta.change_pct !== null && delta.change_pct !== undefined ? (
        <span
          className={`cell-value__delta cell-value__delta--${tone}`}
          title={deltaAbsoluteText(metricKey, delta) ?? undefined}
        >
          {formatPctChange(delta.change_pct)}
        </span>
      ) : null}
    </span>
  );
}

export function CampaignsTab() {
  const { meta, loading: metaLoading } = useMeta();
  const { toast } = useToast();
  const [filters, setFilters] = useState<FilterState>(() => defaultFilterState());
  const [model, setModel] = useState('last');
  const [groupings, setGroupings] = useState<string[]>(['campaign']);
  const [groupingError, setGroupingError] = useState<string | null>(null);
  const [sort, setSort] = useState('cost');
  const [order, setOrder] = useState<'asc' | 'desc'>('desc');
  const [page, setPage] = useState(1);
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [data, setData] = useState<GroupedReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    if (meta && !filters.accountId && meta.accounts[0]) {
      setFilters((prev) => ({ ...prev, accountId: String(meta.accounts[0].id) }));
    }
  }, [meta, filters.accountId]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const next = searchInput.trim();
      setSearch(next);
      setPage(1);
      setCollapsed(new Set());
    }, 350);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const dateError = useMemo(() => validateFilterDates(filters, metaDateLimits(meta)), [filters, meta]);
  const baseQuery = useMemo(() => filterQuery(filters), [filters]);

  const groupingCatalog = useMemo<ReportGroupingMeta[]>(
    () => (meta?.report_groupings && meta.report_groupings.length > 0 ? meta.report_groupings : FALLBACK_GROUPINGS),
    [meta],
  );

  const groupingLabel = useCallback(
    (key: string) => groupingCatalog.find((g) => g.key === key)?.label ?? FALLBACK_GROUPINGS.find((g) => g.key === key)?.label ?? key,
    [groupingCatalog],
  );

  const isDirectScope = groupings.some((key) => DIRECT_GROUPINGS.has(key));

  const fetchReport = useCallback(
    async (signal?: AbortSignal) => {
      if (!filters.accountId || dateError || groupings.length === 0) return;
      setLoading(true);
      setError(null);
      try {
        const response = await api.get<GroupedReport>(
          '/api/reports/grouped',
          {
            ...baseQuery,
            model,
            group_by: groupings.join(','),
            page,
            page_size: PAGE_SIZE,
            sort,
            order,
            search: search || undefined,
          },
          signal,
        );
        setData(response);
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        setError((err as Error).message || 'Не удалось загрузить отчёт по группировкам');
      } finally {
        setLoading(false);
      }
    },
    [filters.accountId, dateError, baseQuery, model, groupings, page, sort, order, search],
  );

  useEffect(() => {
    if (metaLoading) return;
    if (!filters.accountId || dateError) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    void fetchReport(controller.signal);
    return () => controller.abort();
  }, [metaLoading, filters.accountId, dateError, fetchReport]);

  const changeGroupings = useCallback((next: string[]) => {
    if (next.length === 0) {
      setGroupingError('Нужна хотя бы одна группировка: сначала добавьте другую, затем убирайте текущую.');
      return;
    }
    if (next.length > MAX_GROUPINGS) {
      setGroupingError(`Можно выбрать не более ${MAX_GROUPINGS} группировок одновременно.`);
      return;
    }
    setGroupingError(null);
    setGroupings(next);
    setPage(1);
    setCollapsed(new Set());
  }, []);

  const moveGrouping = useCallback(
    (index: number, delta: -1 | 1) => {
      const target = index + delta;
      if (target < 0 || target >= groupings.length) return;
      const next = [...groupings];
      const current = next[index];
      next[index] = next[target];
      next[target] = current;
      setGroupingError(null);
      setGroupings(next);
      setPage(1);
      setCollapsed(new Set());
    },
    [groupings],
  );

  const removeGrouping = useCallback(
    (key: string) => {
      changeGroupings(groupings.filter((item) => item !== key));
    },
    [changeGroupings, groupings],
  );

  const handleFiltersChange = (next: FilterState) => {
    setFilters(next);
    setPage(1);
    setCollapsed(new Set());
  };

  const handleModelChange = (next: string) => {
    setModel(next);
    setPage(1);
  };

  const handleSortChange = (next: SortState) => {
    setSort(next.key);
    setOrder(next.direction);
    setPage(1);
  };

  const toggleCollapse = useCallback((key: string) => {
    setCollapsed((prev) => {
      const copy = new Set(prev);
      if (copy.has(key)) copy.delete(key);
      else copy.add(key);
      return copy;
    });
  }, []);

  const metricsMeta = useMemo(() => data?.metrics_meta ?? {}, [data]);
  const activeKeys = isDirectScope ? DIRECT_DISPLAY_KEYS : FULL_DISPLAY_KEYS;

  const columns = useMemo<Array<TableColumn<ViewRow>>>(() => {
    const cols: Array<TableColumn<ViewRow>> = [
      {
        key: 'label',
        header: 'Группировка',
        sortable: true,
        sortValue: (row) => row.node.label,
        render: (row) => {
          const { node, depth, isCollapsed } = row;
          const expandable = node.has_children;
          return (
            <span className="tree-cell" style={{ paddingLeft: `${depth * 22}px` }}>
              {expandable ? (
                <IconButton
                  aria-label={
                    isCollapsed
                      ? `Развернуть «${node.label}»`
                      : `Свернуть «${node.label}»`
                  }
                  aria-expanded={!isCollapsed}
                  icon={
                    isCollapsed ? (
                      <CaretRight size={14} weight="bold" />
                    ) : (
                      <CaretDown size={14} weight="bold" />
                    )
                  }
                  size="XS"
                  variant="ghost"
                  className="tree-cell__toggle"
                  onClick={(event) => {
                    event.stopPropagation();
                    toggleCollapse(node.key);
                  }}
                />
              ) : (
                <span className="tree-cell__spacer" aria-hidden="true" />
              )}
              <span className="tree-cell__text">
                <span className="tree-cell__name">{node.label}</span>
                <span className="tree-cell__meta">{nodeSubtitle(node)}</span>
              </span>
            </span>
          );
        },
      },
    ];

    activeKeys.forEach((key) => {
      cols.push({
        key,
        header: metricLabel(key, metricsMeta),
        sortable: true,
        align: 'right',
        sortValue: (row) => row.node.values[key] ?? null,
        render: (row) => {
          const base = row.node.bases[0];
          return (
            <MetricCell
              metricKey={key}
              value={row.node.values[key]}
              delta={base?.deltas?.[key] ?? null}
              meta={metricsMeta}
            />
          );
        },
      });
    });
    return cols;
  }, [activeKeys, metricsMeta, toggleCollapse]);

  const flatRows = useMemo(() => (data ? flattenTree(data.rows, collapsed) : []), [data, collapsed]);

  const handleExport = async () => {
    setExporting(true);
    try {
      await apiDownload(
        '/api/reports/grouped/export.csv',
        {
          ...baseQuery,
          model,
          group_by: groupings.join(','),
          sort,
          order,
          search: search || undefined,
        },
        'grouped.csv',
      );
      toast.success(
        'CSV выгружен',
        'Файл содержит все строки дерева группировок за выбранный период, включая свёрнутые уровни.',
      );
    } catch (err) {
      toast.error('Не удалось выгрузить CSV', (err as Error).message);
    } finally {
      setExporting(false);
    }
  };

  const modelOptions = (meta?.attribution_models ?? [
    { key: 'last', label: 'Последний переход' },
    { key: 'cross_device_last_significant', label: 'Последний значимый' },
    { key: 'cross_device_first', label: 'Первый переход' },
    { key: 'automatic', label: 'Автоматическая' },
  ]).map((m) => ({ value: m.key, label: MODEL_SHORT[m.key] ?? m.label }));

  const groupingOptions = groupingCatalog.map((g) => ({
    value: g.key,
    label: g.label,
    description: g.description,
  }));

  const tableSort: SortState = { key: sort, direction: order };
  const effectivePage = data?.pagination.page ?? page;

  return (
    <div className="reports-block">
      <PeriodBaseFilters
        meta={meta}
        value={filters}
        onChange={handleFiltersChange}
        showBase
        dateError={dateError}
        disabled={loading && !data}
        ariaLabel="Фильтры отчёта по группировкам"
        extra={
          !isDirectScope ? (
            <div className="filter-field--model">
              <span className="filter-label">Модель атрибуции</span>
              <SegmentedControl
                ariaLabel="Модель атрибуции"
                size="S"
                options={modelOptions}
                value={model}
                onChange={handleModelChange}
              />
            </div>
          ) : undefined
        }
      />

      <div className="grouping-builder" role="group" aria-label="Группировки и уровни вложенности">
        <div className="grouping-builder__head">
          <div>
            <h2 className="grouping-builder__title">Группировки и вложенность</h2>
            <p className="grouping-builder__hint">
              Выберите до трёх группировок. Порядок задаёт уровни вложенности: первый — верхний, последний — самый
              глубокий. Группа объявлений и объявление доступны только по данным Директа.
            </p>
          </div>
          <div className="grouping-builder__presets" role="group" aria-label="Быстрые схемы группировок">
            <span className="grouping-builder__presets-label">Схемы:</span>
            {GROUPING_PRESETS.map((preset) => {
              const active = sameGroupings(groupings, preset.keys);
              return (
                <Button
                  key={preset.id}
                  size="XS"
                  variant={active ? 'soft' : 'ghost'}
                  aria-pressed={active}
                  onClick={() => changeGroupings(preset.keys)}
                >
                  {preset.label}
                </Button>
              );
            })}
          </div>
        </div>

        <div className="grouping-builder__row">
          <MultiSelect
            label="Группировки"
            size="S"
            options={groupingOptions}
            value={groupings}
            onChange={changeGroupings}
            max={MAX_GROUPINGS}
            placeholder="Выберите группировки"
            error={groupingError ?? undefined}
            containerClassName="grouping-builder__select"
          />

          <div className="grouping-levels" role="list" aria-label="Уровни вложенности (сверху вниз)">
            {groupings.map((key, index) => {
              const label = groupingLabel(key);
              const isFirst = index === 0;
              const isLast = index === groupings.length - 1;
              return (
                <div className="grouping-level" role="listitem" key={key}>
                  <span className="grouping-level__num" aria-hidden="true">
                    {index + 1}
                  </span>
                  <span className="grouping-level__label">{label}</span>
                  <IconButton
                    aria-label={`Поднять «${label}» на уровень выше`}
                    icon={<ArrowUp size={14} weight="bold" />}
                    size="XS"
                    variant="ghost"
                    disabled={isFirst}
                    onClick={() => moveGrouping(index, -1)}
                  />
                  <IconButton
                    aria-label={`Опустить «${label}» на уровень ниже`}
                    icon={<ArrowDown size={14} weight="bold" />}
                    size="XS"
                    variant="ghost"
                    disabled={isLast}
                    onClick={() => moveGrouping(index, 1)}
                  />
                  <IconButton
                    aria-label={`Убрать группировку «${label}»`}
                    icon={<X size={14} weight="bold" />}
                    size="XS"
                    variant="ghost"
                    onClick={() => removeGrouping(key)}
                  />
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {data && !dateError ? (
        <p className="filter-summary">
          Период: <strong>{data.period.label}</strong> · База:{' '}
          <strong>{data.bases.map((b) => b.label).join(' · ')}</strong> · Вложенность:{' '}
          <strong>{data.groupings.map((g) => g.label).join(' → ')}</strong>
          {data.metric_scope === 'direct' ? (
            <> · Метрики: <strong>только данные Директа</strong></>
          ) : (
            <>
              {' '}
              · Модель: <strong>{data.model_label ?? MODEL_SHORT[data.model] ?? data.model}</strong>. Модель меняет
              только конверсионные метрики — показы, клики, расход и поведение на сайте остаются прежними.
            </>
          )}
        </p>
      ) : null}

      {error ? (
        <div className="table-card">
          <ErrorState
            title="Не удалось загрузить отчёт по группировкам"
            message={error}
            onRetry={() => {
              if (filters.accountId && !dateError) void fetchReport();
            }}
          />
        </div>
      ) : (
        <div className="table-card">
          <div className="reports-toolbar">
            <div className="reports-toolbar__left">
              <Input
                aria-label="Поиск по строкам отчёта"
                placeholder="Поиск по названию или ID"
                size="S"
                iconLeft={<MagnifyingGlass size={16} weight="bold" />}
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                containerClassName="search-field"
              />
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

          {data?.note && data.metric_scope === 'direct' ? (
            <p className="reports-note" role="note">
              {data.note}
            </p>
          ) : null}

          {loading && !data ? (
            <div className="stack stack--sm" aria-busy="true">
              <Skeleton width="100%" height={44} radius="var(--radius-md)" />
              <Skeleton width="100%" height={44} radius="var(--radius-md)" />
              <Skeleton width="100%" height={44} radius="var(--radius-md)" />
              <Skeleton width="100%" height={44} radius="var(--radius-md)" />
            </div>
          ) : (
            <Table<ViewRow>
              columns={columns}
              data={flatRows}
              rowKey={(row) => row.node.key}
              loading={loading}
              sort={tableSort}
              onSortChange={handleSortChange}
              manualSort
              className="grouped-table"
              ariaLabel="Отчёт по группировкам"
              rowClickable={(row) => row.node.has_children}
              onRowClick={(row) => {
                if (row.node.has_children) toggleCollapse(row.node.key);
              }}
              empty={
                <EmptyState
                  icon={<TableIcon size={28} weight="regular" />}
                  title={search ? 'Ничего не найдено' : 'Строк пока нет'}
                  description={
                    search
                      ? `По запросу «${search}» ничего нет на выбранных уровнях. Измените поиск, добавьте нужную группировку или период.`
                      : 'За выбранный период данные не найдены. Проверьте период, фильтры или выбранные группировки.'
                  }
                  action={
                    search ? (
                      <Button variant="secondary" size="S" onClick={() => setSearchInput('')}>
                        Сбросить поиск
                      </Button>
                    ) : undefined
                  }
                />
              }
            />
          )}

          {data && data.pagination.total > 0 ? (
            <p className="chart-legend-note">
              Строки с вложенными уровнями можно сворачивать и разворачивать — нажмите на стрелку или на строку.
              {search
                ? ' Поиск фильтрует строки на всех выбранных уровнях, итоги верхних уровней пересчитаны по найденным строкам.'
                : ''}
            </p>
          ) : null}

          {data ? (
            <div className="table-card__footer">
              <p className="table-card__count">
                {data.pagination.total === 0
                  ? 'Нет строк'
                  : `Показано ${(data.pagination.page - 1) * data.pagination.page_size + 1}–${Math.min(
                      data.pagination.page * data.pagination.page_size,
                      data.pagination.total,
                    )} из ${data.pagination.total} ${pluralRu(data.pagination.total, [
                      'строка',
                      'строки',
                      'строк',
                    ])} верхнего уровня`}
              </p>
              <Pagination
                page={effectivePage}
                pageCount={data.pagination.total_pages}
                total={data.pagination.total}
                onPageChange={(next) => setPage(next)}
                itemForms={['строка', 'строки', 'строк']}
              />
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
