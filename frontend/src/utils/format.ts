/* ==========================================================================
   Director — форматирование чисел, дат и метрик (русская локаль)
   ========================================================================== */

export const NBSP = '\u00A0';
export const MINUS = '\u2212';
export const EMPTY_VALUE = '—';

const SPACE_RE = /[\u00A0\u202F\u2009\u2007 ]/g;

function normalize(raw: string): string {
  return raw.replace(SPACE_RE, NBSP).replace(/^-/, MINUS);
}

function toFinite(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

export interface NumberFormatOptions {
  maximumFractionDigits?: number;
  minimumFractionDigits?: number;
  compact?: boolean;
}

/** Число с разделением разрядов неразрывными пробелами: 1 234 567,5 */
export function formatNumber(value: number | null | undefined, options: NumberFormatOptions = {}): string {
  const n = toFinite(value);
  if (n === null) return EMPTY_VALUE;

  const { maximumFractionDigits = 2, minimumFractionDigits = 0, compact = false } = options;

  const maxDigits = compact
    ? options.maximumFractionDigits === undefined
      ? 1
      : Math.min(options.maximumFractionDigits, 1)
    : maximumFractionDigits;

  const formatter = new Intl.NumberFormat('ru-RU', {
    notation: compact ? 'compact' : 'standard',
    maximumFractionDigits: maxDigits,
    minimumFractionDigits: compact ? 0 : minimumFractionDigits,
  });

  return normalize(formatter.format(n));
}

export interface MoneyFormatOptions {
  /** Знак валюты, по умолчанию ₽ */
  currency?: string;
  compact?: boolean;
  maximumFractionDigits?: number;
  minimumFractionDigits?: number;
}

/**
 * Денежная сумма: 1 299 000 ₽. У целых чисел нет дробной части,
 * у дробных — два знака после запятой. Знак валюты отделён неразрывным пробелом.
 */
export function formatMoney(value: number | null | undefined, options: MoneyFormatOptions = {}): string {
  const n = toFinite(value);
  if (n === null) return EMPTY_VALUE;

  const { currency = '₽', compact = false } = options;
  const isWhole = Number.isInteger(n);

  let maximumFractionDigits = options.maximumFractionDigits ?? (isWhole ? 0 : 2);
  let minimumFractionDigits = options.minimumFractionDigits ?? (isWhole ? 0 : 2);
  if (compact && options.maximumFractionDigits === undefined) {
    maximumFractionDigits = 1;
    minimumFractionDigits = 0;
  }

  const formatted = formatNumber(n, {
    compact,
    maximumFractionDigits,
    minimumFractionDigits,
  });

  return `${formatted}${NBSP}${currency}`;
}

export interface PercentFormatOptions {
  /** Максимум знаков после запятой (по умолчанию 2) */
  digits?: number;
  /** Добавлять знак + для положительных значений */
  signed?: boolean;
}

/** Значение в процентах (12.4 → «12,4 %») */
export function formatPercent(value: number | null | undefined, options: PercentFormatOptions = {}): string {
  const n = toFinite(value);
  if (n === null) return EMPTY_VALUE;

  const { digits = 2, signed = false } = options;
  const rounded = Number(n.toFixed(digits));

  const formatter = new Intl.NumberFormat('ru-RU', {
    maximumFractionDigits: digits,
    minimumFractionDigits: 0,
  });

  let text = normalize(formatter.format(Math.abs(rounded)));
  if (text === '0') {
    return `0${NBSP}%`;
  }
  if (rounded < 0) {
    text = `${MINUS}${text}`;
  } else if (signed && rounded > 0) {
    text = `+${text}`;
  }
  return `${text}${NBSP}%`;
}

/** Изменение показателя в процентах со знаком: «+12,4 %», «−3,2 %», «0 %», «—» */
export function formatPctChange(value: number | null | undefined, options: { digits?: number } = {}): string {
  const n = toFinite(value);
  if (n === null) return EMPTY_VALUE;
  const { digits = 1 } = options;
  return formatPercent(n, { digits, signed: true });
}

/** Длительность в секундах: «42 с», «1 мин 42 с», «2 ч 5 мин» */
export function formatSeconds(value: number | null | undefined): string {
  const n = toFinite(value);
  if (n === null || n < 0) return EMPTY_VALUE;

  const total = Math.round(n);
  if (total < 60) return `${total}${NBSP}с`;

  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;

  if (hours > 0) {
    return minutes > 0 ? `${hours}${NBSP}ч${NBSP}${minutes}${NBSP}мин` : `${hours}${NBSP}ч`;
  }
  return seconds > 0 ? `${minutes}${NBSP}мин${NBSP}${seconds}${NBSP}с` : `${minutes}${NBSP}мин`;
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

interface Ymd {
  year: number;
  month: number; // 1..12
  day: number; // 1..31
}

function isValidYmd(year: number, month: number, day: number): boolean {
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const d = new Date(year, month - 1, day);
  return d.getFullYear() === year && d.getMonth() === month - 1 && d.getDate() === day;
}

function parseDateValue(value: string | number | Date | null | undefined): Ymd | null {
  if (value === null || value === undefined) return null;

  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) return null;
    return { year: value.getFullYear(), month: value.getMonth() + 1, day: value.getDate() };
  }

  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return null;
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return null;
    return { year: d.getFullYear(), month: d.getMonth() + 1, day: d.getDate() };
  }

  const str = String(value).trim();
  if (!str) return null;

  // ISO: YYYY-MM-DD или YYYY-MM-DDTHH:mm...
  const iso = /^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$/.exec(str);
  if (iso) {
    const year = Number(iso[1]);
    const month = Number(iso[2]);
    const day = Number(iso[3]);
    return isValidYmd(year, month, day) ? { year, month, day } : null;
  }

  // Русский формат: DD.MM.YYYY
  const ru = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(str);
  if (ru) {
    const day = Number(ru[1]);
    const month = Number(ru[2]);
    const year = Number(ru[3]);
    return isValidYmd(year, month, day) ? { year, month, day } : null;
  }

  // Прочие форматы, которые понимает Date (например, «2026-12»)
  const parsed = new Date(str);
  if (Number.isNaN(parsed.getTime())) return null;
  return { year: parsed.getFullYear(), month: parsed.getMonth() + 1, day: parsed.getDate() };
}

/** Дата в формате ДД.ММ.ГГГГ */
export function formatDate(value: string | number | Date | null | undefined): string {
  const ymd = parseDateValue(value);
  if (!ymd) return EMPTY_VALUE;
  return `${pad2(ymd.day)}.${pad2(ymd.month)}.${ymd.year}`;
}

/** Короткая дата: ДД.ММ (например, 01.12) */
export function formatShortDate(value: string | number | Date | null | undefined): string {
  const ymd = parseDateValue(value);
  if (!ymd) return EMPTY_VALUE;
  return `${pad2(ymd.day)}.${pad2(ymd.month)}`;
}

/** Диапазон дат: «01.12.2026 — 14.12.2026» */
export function formatDateRange(
  from: string | number | Date | null | undefined,
  to: string | number | Date | null | undefined,
): string {
  const a = parseDateValue(from);
  const b = parseDateValue(to);
  if (!a && !b) return EMPTY_VALUE;
  if (!b) return formatDate(from);
  if (!a) return formatDate(to);
  const start = `${pad2(a.day)}.${pad2(a.month)}.${a.year}`;
  const end = `${pad2(b.day)}.${pad2(b.month)}.${b.year}`;
  return start === end ? start : `${start} — ${end}`;
}

/** Русские формы множественного числа: pluralRu(5, ['запись', 'записи', 'записей']) */
export function pluralRu(n: number, forms: readonly [string, string, string]): string {
  const abs = Math.abs(n);
  if (!Number.isInteger(abs)) return forms[1];

  const mod10 = abs % 10;
  const mod100 = abs % 100;

  if (mod10 === 1 && mod100 !== 11) return forms[0];
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return forms[1];
  return forms[2];
}

/* ==========================================================================
   Метрики
   ========================================================================== */

export type MetricKey =
  | 'cost'
  | 'impressions'
  | 'clicks'
  | 'ctr'
  | 'cpc'
  | 'visits'
  | 'visitors'
  | 'pageviews'
  | 'bounce_rate'
  | 'depth'
  | 'avg_visit_duration'
  | 'goal_visits'
  | 'goal_visitors'
  | 'cr'
  | 'cpa'
  | 'cpo'
  | 'revenue'
  | 'roas'
  | 'romi';

export type MetricKind = 'money' | 'number' | 'percent' | 'seconds' | 'decimal';

export interface MetricMeta {
  label: string;
  unit: string;
  kind: MetricKind;
  /** Рост показателя — это хорошо (false для затрат, отказов, CPA, CPO и т.п.) */
  higherIsBetter: boolean;
}

export const METRICS: Record<MetricKey, MetricMeta> = {
  cost: { label: 'Затраты', unit: '₽', kind: 'money', higherIsBetter: false },
  impressions: { label: 'Показы', unit: '', kind: 'number', higherIsBetter: true },
  clicks: { label: 'Клики', unit: '', kind: 'number', higherIsBetter: true },
  ctr: { label: 'CTR', unit: '%', kind: 'percent', higherIsBetter: true },
  cpc: { label: 'CPC', unit: '₽', kind: 'money', higherIsBetter: false },
  visits: { label: 'Визиты', unit: '', kind: 'number', higherIsBetter: true },
  visitors: { label: 'Посетители', unit: '', kind: 'number', higherIsBetter: true },
  pageviews: { label: 'Просмотры', unit: '', kind: 'number', higherIsBetter: true },
  bounce_rate: { label: 'Отказы', unit: '%', kind: 'percent', higherIsBetter: false },
  depth: { label: 'Глубина просмотра', unit: 'стр.', kind: 'decimal', higherIsBetter: true },
  avg_visit_duration: { label: 'Время на сайте', unit: '', kind: 'seconds', higherIsBetter: true },
  goal_visits: { label: 'Достижения целей', unit: '', kind: 'number', higherIsBetter: true },
  goal_visitors: { label: 'Посетители с целями', unit: '', kind: 'number', higherIsBetter: true },
  cr: { label: 'Конверсия', unit: '%', kind: 'percent', higherIsBetter: true },
  cpa: { label: 'CPA', unit: '₽', kind: 'money', higherIsBetter: false },
  cpo: { label: 'CPO', unit: '₽', kind: 'money', higherIsBetter: false },
  revenue: { label: 'Выручка', unit: '₽', kind: 'money', higherIsBetter: true },
  roas: { label: 'ROAS', unit: '%', kind: 'percent', higherIsBetter: true },
  romi: { label: 'ROMI', unit: '%', kind: 'percent', higherIsBetter: true },
};

export const METRIC_KEYS = Object.keys(METRICS) as MetricKey[];

export function isMetricKey(key: string): key is MetricKey {
  return Object.prototype.hasOwnProperty.call(METRICS, key);
}

export function getMetricMeta(key: string): MetricMeta | undefined {
  return isMetricKey(key) ? METRICS[key] : undefined;
}

/**
 * Форматирует значение метрики по её типу.
 * compact = true включает сокращённую запись для больших чисел (12,4 тыс.).
 */
export function formatMetricValue(
  metricKey: string,
  value: number | null | undefined,
  compact = false,
): string {
  const n = toFinite(value);
  if (n === null) return EMPTY_VALUE;

  const meta = getMetricMeta(metricKey);
  if (!meta) return formatNumber(n, { compact });

  switch (meta.kind) {
    case 'money':
      return formatMoney(n, { compact });
    case 'percent':
      return formatPercent(n, { digits: 2 });
    case 'seconds':
      return formatSeconds(n);
    case 'decimal':
      return formatNumber(n, { maximumFractionDigits: 2, compact });
    case 'number':
    default:
      return formatNumber(n, {
        maximumFractionDigits: compact ? undefined : 0,
        compact,
      });
  }
}
