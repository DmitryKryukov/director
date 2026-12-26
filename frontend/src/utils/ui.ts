import { formatMetricValue, getMetricMeta } from './format';
import type { DeltaInfo, Direction, MetricMeta } from '../api/types';

export type PeriodPreset = 'week' | 'last_week' | 'custom';
export type BasePreset = 'default' | 'previous_equal' | 'previous_week' | 'previous_month_avg' | 'custom';

export interface FilterState {
  accountId: string;
  periodPreset: PeriodPreset;
  dateFrom: string;
  dateTo: string;
  basePreset: BasePreset;
  baseFrom: string;
  baseTo: string;
}

export function defaultFilterState(): FilterState {
  return {
    accountId: '',
    periodPreset: 'week',
    dateFrom: '',
    dateTo: '',
    basePreset: 'default',
    baseFrom: '',
    baseTo: '',
  };
}

export const PERIOD_OPTIONS = [
  { value: 'week', label: 'Текущая неделя' },
  { value: 'last_week', label: 'Прошлая неделя' },
  { value: 'custom', label: 'Произвольный период' },
];

export function baseOptions(periodPreset: PeriodPreset) {
  return [
    {
      value: 'default',
      label: 'По умолчанию',
      description:
        periodPreset === 'week'
          ? 'Прошлая неделя и среднее за предыдущий месяц'
          : 'Предыдущий равный период',
    },
    { value: 'previous_equal', label: 'Предыдущий равный период' },
    { value: 'previous_week', label: 'Предыдущая неделя (сопоставимые дни)' },
    { value: 'previous_month_avg', label: 'Среднее за предыдущий месяц' },
    { value: 'custom', label: 'Произвольный период' },
  ];
}

export function filterQuery(filters: FilterState, options: { withBase?: boolean; withAccount?: boolean } = {}) {
  const { withBase = true, withAccount = true } = options;
  const query: Record<string, string | undefined> = {};
  if (withAccount && filters.accountId) query.account_id = filters.accountId;
  query.period = filters.periodPreset;
  if (filters.periodPreset === 'custom') {
    query.date_from = filters.dateFrom || undefined;
    query.date_to = filters.dateTo || undefined;
  }
  if (withBase) {
    query.base = filters.basePreset;
    if (filters.basePreset === 'custom') {
      query.base_from = filters.baseFrom || undefined;
      query.base_to = filters.baseTo || undefined;
    }
  }
  return query;
}

export function metaDateLimits(meta?: { min_date: string; max_date: string } | null): { min_date: string; max_date: string } | undefined {
  if (!meta) return undefined;
  return { min_date: meta.min_date, max_date: meta.max_date };
}

export function validateFilterDates(filters: FilterState, limits?: { min_date: string; max_date: string }): string | null {
  if (filters.periodPreset === 'custom') {
    if (!filters.dateFrom || !filters.dateTo) return 'Выберите обе даты анализируемого периода.';
    if (filters.dateFrom > filters.dateTo) return 'Дата начала периода позже даты окончания.';
    if (limits && filters.dateFrom < limits.min_date) return `Доступны данные с ${limits.min_date.split('-').reverse().join('.')}.`;
    if (limits && filters.dateTo > limits.max_date) return 'Сегодняшний день не учитывается: выберите дату окончания не позже вчерашней.';
  }
  if (filters.basePreset === 'custom') {
    if (!filters.baseFrom || !filters.baseTo) return 'Выберите обе даты базы сравнения.';
    if (filters.baseFrom > filters.baseTo) return 'Дата начала базы позже даты окончания.';
    if (limits && filters.baseFrom < limits.min_date) return 'База сравнения выходит за пределы двухлетней истории.';
    if (limits && filters.baseTo > limits.max_date) return 'База сравнения не может включать сегодняшний день.';
  }
  return null;
}

export function metricLabel(key: string, meta?: Record<string, MetricMeta>): string {
  return meta?.[key]?.label ?? getMetricMeta(key)?.label ?? key;
}

export function metricUnit(key: string, meta?: Record<string, MetricMeta>): string {
  return meta?.[key]?.unit ?? getMetricMeta(key)?.unit ?? '';
}

export function formatValue(key: string, value: number | null | undefined, _meta?: Record<string, MetricMeta>): string {
  return formatMetricValue(key, value);
}

export function higherIsBetter(key: string, meta?: Record<string, MetricMeta>): boolean {
  const flag = meta?.[key]?.higher_is_better;
  if (typeof flag === 'boolean') return flag;
  return !['bounce_rate', 'cpc', 'cpa', 'cpo'].includes(key);
}

export function deltaAbsoluteText(key: string, delta: Pick<DeltaInfo, 'change_abs'>): string | null {
  if (delta.change_abs === null || delta.change_abs === undefined) return null;
  const sign = delta.change_abs > 0 ? '+' : delta.change_abs < 0 ? '−' : '';
  const abs = Math.abs(delta.change_abs);
  const text = formatMetricValue(key, abs);
  return `${sign}${text}`;
}

export function directionLabel(direction: Direction): string {
  if (direction === 'up') return 'вырос';
  if (direction === 'down') return 'снизился';
  return 'без изменений';
}

export function severityLabel(severity: string): string {
  if (severity === 'critical') return 'Критично';
  if (severity === 'warning') return 'Предупреждение';
  if (severity === 'positive') return 'Позитив';
  return 'Информация';
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(date.getDate())}.${pad(date.getMonth() + 1)}.${date.getFullYear()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatMoscowDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  try {
    return new Intl.DateTimeFormat('ru-RU', {
      timeZone: 'Europe/Moscow',
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }).format(date);
  } catch {
    return formatDateTime(value);
  }
}

export function formatShortPeriod(start: string, end: string): string {
  const d1 = new Date(start);
  const d2 = new Date(end);
  const fmt = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' });
  if (start === end) return fmt.format(d1);
  return `${fmt.format(d1)} — ${fmt.format(d2)}`;
}

export const JOB_LABELS: Record<string, string> = {
  initial: 'Первичная загрузка',
  daily: 'Ежедневное обновление',
  manual: 'Ручное обновление',
  full_reload: 'Полная перезагрузка истории',
};

export const STATUS_LABELS: Record<string, string> = {
  queued: 'В очереди',
  running: 'Выполняется',
  success: 'Успешно',
  failed: 'Ошибка',
};
