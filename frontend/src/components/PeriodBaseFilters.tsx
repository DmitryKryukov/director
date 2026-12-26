import type { ReactNode } from 'react';
import { Select } from './ui';
import type { MetaResponse } from '../api/types';
import {
  baseOptions,
  PERIOD_OPTIONS,
  type BasePreset,
  type FilterState,
  type PeriodPreset,
} from '../utils/ui';

interface PeriodBaseFiltersProps {
  meta: MetaResponse | null;
  value: FilterState;
  onChange: (next: FilterState) => void;
  showBase?: boolean;
  showAccount?: boolean;
  disabled?: boolean;
  dateError?: string | null;
  extra?: ReactNode;
  ariaLabel?: string;
}

export function PeriodBaseFilters({
  meta,
  value,
  onChange,
  showBase = true,
  showAccount = true,
  disabled = false,
  dateError,
  extra,
  ariaLabel = 'Фильтры периода и базы сравнения',
}: PeriodBaseFiltersProps) {
  const accounts = meta?.accounts ?? [];
  const accountOptions = accounts.map((a) => ({ value: String(a.id), label: a.name }));
  const update = (patch: Partial<FilterState>) => onChange({ ...value, ...patch });

  return (
    <div className="filter-panel" role="group" aria-label={ariaLabel}>
      <div className="filter-row">
        {showAccount && accounts.length > 1 ? (
          <Select
            label="Аккаунт"
            size="S"
            options={accountOptions}
            value={value.accountId || (accounts[0] ? String(accounts[0].id) : '')}
            onChange={(next) => update({ accountId: next })}
            disabled={disabled}
            containerClassName="filter-field filter-field--account"
          />
        ) : null}

        <Select
          label="Период"
          size="S"
          options={PERIOD_OPTIONS}
          value={value.periodPreset}
          onChange={(next) => update({ periodPreset: next as PeriodPreset })}
          disabled={disabled}
          containerClassName="filter-field"
        />

        {showBase ? (
          <Select
            label="База сравнения"
            size="S"
            options={baseOptions(value.periodPreset)}
            value={value.basePreset}
            onChange={(next) => update({ basePreset: next as BasePreset })}
            disabled={disabled}
            containerClassName="filter-field filter-field--base"
          />
        ) : null}

        {extra}
      </div>

      {value.periodPreset === 'custom' || (showBase && value.basePreset === 'custom') ? (
        <div className="filter-row filter-row--dates">
          {value.periodPreset === 'custom' ? (
            <div className="filter-dates" role="group" aria-label="Даты анализируемого периода">
              <label className="filter-date">
                <span className="filter-date__label">Период с</span>
                <input
                  type="date"
                  className="filter-date__input"
                  value={value.dateFrom}
                  min={meta?.min_date}
                  max={meta?.max_date}
                  onChange={(e) => update({ dateFrom: e.target.value })}
                  disabled={disabled}
                  aria-label="Дата начала периода"
                />
              </label>
              <label className="filter-date">
                <span className="filter-date__label">по</span>
                <input
                  type="date"
                  className="filter-date__input"
                  value={value.dateTo}
                  min={meta?.min_date}
                  max={meta?.max_date}
                  onChange={(e) => update({ dateTo: e.target.value })}
                  disabled={disabled}
                  aria-label="Дата окончания периода"
                />
              </label>
            </div>
          ) : null}

          {showBase && value.basePreset === 'custom' ? (
            <div className="filter-dates" role="group" aria-label="Даты базы сравнения">
              <label className="filter-date">
                <span className="filter-date__label">База с</span>
                <input
                  type="date"
                  className="filter-date__input"
                  value={value.baseFrom}
                  min={meta?.min_date}
                  max={meta?.max_date}
                  onChange={(e) => update({ baseFrom: e.target.value })}
                  disabled={disabled}
                  aria-label="Дата начала базы сравнения"
                />
              </label>
              <label className="filter-date">
                <span className="filter-date__label">по</span>
                <input
                  type="date"
                  className="filter-date__input"
                  value={value.baseTo}
                  min={meta?.min_date}
                  max={meta?.max_date}
                  onChange={(e) => update({ baseTo: e.target.value })}
                  disabled={disabled}
                  aria-label="Дата окончания базы сравнения"
                />
              </label>
            </div>
          ) : null}
        </div>
      ) : null}

      {dateError ? (
        <p className="filter-error" role="alert">
          {dateError}
        </p>
      ) : null}
    </div>
  );
}
