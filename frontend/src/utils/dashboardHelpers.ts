import { formatMetricValue } from './format';

export {
  defaultFilterState,
  filterQuery,
  validateFilterDates,
  metaDateLimits,
  higherIsBetter,
  metricLabel,
  metricUnit,
  deltaAbsoluteText,
} from './ui';
export type { FilterState, PeriodPreset, BasePreset } from './ui';

export function formatMetricValueSafe(key: string, value: number | null | undefined, compact = false): string {
  return formatMetricValue(key, value, compact);
}
