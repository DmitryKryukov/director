import { describe, expect, it } from 'vitest';
import {
  EMPTY_VALUE,
  METRICS,
  METRIC_KEYS,
  formatDate,
  formatDateRange,
  formatMetricValue,
  formatMoney,
  formatNumber,
  formatPctChange,
  formatPercent,
  formatSeconds,
  formatShortDate,
  pluralRu,
} from './format';

const NBSP = '\u00A0';
const MINUS = '\u2212';

describe('formatNumber', () => {
  it('разделяет разряды неразрывными пробелами', () => {
    expect(formatNumber(1234567)).toBe(`1${NBSP}234${NBSP}567`);
    expect(formatNumber(999)).toBe('999');
    expect(formatNumber(0)).toBe('0');
  });

  it('использует запятую как десятичный разделитель', () => {
    expect(formatNumber(1234.5)).toBe(`1${NBSP}234,5`);
    expect(formatNumber(3.14159, { maximumFractionDigits: 2 })).toBe('3,14');
    expect(formatNumber(1.5, { minimumFractionDigits: 2 })).toBe('1,50');
  });

  it('поддерживает компактный формат', () => {
    const compact = formatNumber(12900, { compact: true });
    expect(compact).toContain('12,9');
    expect(compact).toContain(`тыс.`);
    expect(formatNumber(2500000, { compact: true })).toContain('млн');
  });

  it('возвращает тире для пустых и некорректных значений', () => {
    expect(formatNumber(null)).toBe(EMPTY_VALUE);
    expect(formatNumber(undefined)).toBe(EMPTY_VALUE);
    expect(formatNumber(Number.NaN)).toBe(EMPTY_VALUE);
    expect(formatNumber(Number.POSITIVE_INFINITY)).toBe(EMPTY_VALUE);
  });
});

describe('formatMoney', () => {
  it('без лишних нулей у целых сумм и с NBSP перед знаком рубля', () => {
    expect(formatMoney(1299000)).toBe(`1${NBSP}299${NBSP}000${NBSP}₽`);
    expect(formatMoney(500)).toBe(`500${NBSP}₽`);
    expect(formatMoney(0)).toBe(`0${NBSP}₽`);
  });

  it('показывает два знака после запятой у дробных сумм', () => {
    expect(formatMoney(12.5)).toBe(`12,50${NBSP}₽`);
    expect(formatMoney(1234.567)).toBe(`1${NBSP}234,57${NBSP}₽`);
  });

  it('использует типографский минус и компактный формат', () => {
    expect(formatMoney(-1500)).toBe(`${MINUS}1${NBSP}500${NBSP}₽`);
    const compact = formatMoney(129900, { compact: true });
    expect(compact.startsWith('129,9')).toBe(true);
    expect(compact.endsWith(`${NBSP}₽`)).toBe(true);
  });

  it('возвращает тире для пустых значений', () => {
    expect(formatMoney(null)).toBe(EMPTY_VALUE);
  });
});

describe('formatPercent и formatPctChange', () => {
  it('форматирует процент со знаком и без', () => {
    expect(formatPercent(12.4)).toBe(`12,4${NBSP}%`);
    expect(formatPercent(4.256, { digits: 2 })).toBe(`4,26${NBSP}%`);
    expect(formatPercent(35, { digits: 2 })).toBe(`35${NBSP}%`);
    expect(formatPercent(-3.2)).toBe(`${MINUS}3,2${NBSP}%`);
    expect(formatPercent(12.4, { signed: true })).toBe(`+12,4${NBSP}%`);
  });

  it('formatPctChange показывает знак, запятую и тире при null', () => {
    expect(formatPctChange(12.43)).toBe(`+12,4${NBSP}%`);
    expect(formatPctChange(-3.24)).toBe(`${MINUS}3,2${NBSP}%`);
    expect(formatPctChange(0)).toBe(`0${NBSP}%`);
    expect(formatPctChange(null)).toBe(EMPTY_VALUE);
    expect(formatPctChange(0.01)).toBe(`0${NBSP}%`);
  });
});

describe('formatSeconds', () => {
  it('форматирует секунды, минуты и часы', () => {
    expect(formatSeconds(42)).toBe(`42${NBSP}с`);
    expect(formatSeconds(102)).toBe(`1${NBSP}мин${NBSP}42${NBSP}с`);
    expect(formatSeconds(120)).toBe(`2${NBSP}мин`);
    expect(formatSeconds(3900)).toBe(`1${NBSP}ч${NBSP}5${NBSP}мин`);
    expect(formatSeconds(7200)).toBe(`2${NBSP}ч`);
    expect(formatSeconds(0)).toBe(`0${NBSP}с`);
    expect(formatSeconds(null)).toBe(EMPTY_VALUE);
    expect(formatSeconds(-5)).toBe(EMPTY_VALUE);
  });
});

describe('formatDate, formatShortDate, formatDateRange', () => {
  it('форматирует ISO-дату без сдвига часового пояса', () => {
    expect(formatDate('2026-12-01')).toBe('01.12.2026');
    expect(formatDate('2026-01-05T23:30:00Z')).toBe('05.01.2026');
    expect(formatDate('01.12.2026')).toBe('01.12.2026');
    expect(formatDate(new Date(2026, 11, 26))).toBe('26.12.2026');
  });

  it('возвращает тире для некорректных дат', () => {
    expect(formatDate('2026-02-31')).toBe(EMPTY_VALUE);
    expect(formatDate('')).toBe(EMPTY_VALUE);
    expect(formatDate(null)).toBe(EMPTY_VALUE);
    expect(formatDate('не дата')).toBe(EMPTY_VALUE);
  });

  it('formatShortDate возвращает ДД.ММ', () => {
    expect(formatShortDate('2026-12-01')).toBe('01.12');
    expect(formatShortDate(null)).toBe(EMPTY_VALUE);
  });

  it('formatDateRange склеивает диапазон', () => {
    expect(formatDateRange('2026-12-01', '2026-12-14')).toBe('01.12.2026 — 14.12.2026');
    expect(formatDateRange('2026-12-01', '2026-12-01')).toBe('01.12.2026');
    expect(formatDateRange('2026-12-01', null)).toBe('01.12.2026');
    expect(formatDateRange(null, null)).toBe(EMPTY_VALUE);
  });
});

describe('pluralRu', () => {
  const forms: [string, string, string] = ['запись', 'записи', 'записей'];

  it('выбирает форму для разных чисел', () => {
    expect(pluralRu(1, forms)).toBe('запись');
    expect(pluralRu(2, forms)).toBe('записи');
    expect(pluralRu(5, forms)).toBe('записей');
    expect(pluralRu(11, forms)).toBe('записей');
    expect(pluralRu(12, forms)).toBe('записей');
    expect(pluralRu(14, forms)).toBe('записей');
    expect(pluralRu(21, forms)).toBe('запись');
    expect(pluralRu(22, forms)).toBe('записи');
    expect(pluralRu(101, forms)).toBe('запись');
    expect(pluralRu(111, forms)).toBe('записей');
    expect(pluralRu(0, forms)).toBe('записей');
    expect(pluralRu(-3, forms)).toBe('записи');
    expect(pluralRu(1.5, forms)).toBe('записи');
  });
});

describe('formatMetricValue', () => {
  it('содержит все требуемые метрики', () => {
    const keys = [
      'cost',
      'impressions',
      'clicks',
      'ctr',
      'cpc',
      'visits',
      'visitors',
      'pageviews',
      'bounce_rate',
      'depth',
      'avg_visit_duration',
      'goal_visits',
      'goal_visitors',
      'cr',
      'cpa',
      'cpo',
      'revenue',
      'roas',
      'romi',
    ];
    expect(METRIC_KEYS).toEqual(expect.arrayContaining(keys));
    for (const key of keys) {
      expect(METRICS[key as keyof typeof METRICS].label.length).toBeGreaterThan(0);
    }
  });

  it('форматирует значения по типу метрики', () => {
    expect(formatMetricValue('cost', 129900)).toBe(`129${NBSP}900${NBSP}₽`);
    expect(formatMetricValue('impressions', 1234567)).toBe(`1${NBSP}234${NBSP}567`);
    expect(formatMetricValue('clicks', 12345.6)).toBe(`12${NBSP}346`);
    expect(formatMetricValue('ctr', 4.256)).toBe(`4,26${NBSP}%`);
    expect(formatMetricValue('cpc', 12.5)).toBe(`12,50${NBSP}₽`);
    expect(formatMetricValue('bounce_rate', 35.2)).toBe(`35,2${NBSP}%`);
    expect(formatMetricValue('depth', 3.456)).toBe('3,46');
    expect(formatMetricValue('avg_visit_duration', 102)).toBe(`1${NBSP}мин${NBSP}42${NBSP}с`);
    expect(formatMetricValue('roas', 320)).toBe(`320${NBSP}%`);
    expect(formatMetricValue('romi', -15.5)).toBe(`${MINUS}15,5${NBSP}%`);
    expect(formatMetricValue('cpa', 850)).toBe(`850${NBSP}₽`);
  });

  it('поддерживает компактный режим и пустые значения', () => {
    const compact = formatMetricValue('impressions', 12500, true);
    expect(compact).toContain('12,5');
    expect(compact).toContain('тыс.');
    expect(formatMetricValue('cost', null)).toBe(EMPTY_VALUE);
    expect(formatMetricValue('unknown_metric', 1000)).toBe(`1${NBSP}000`);
  });
});
