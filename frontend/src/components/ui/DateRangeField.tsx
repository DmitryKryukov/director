import { useId, useState } from 'react';
import { WarningCircle } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import type { FieldSize } from './Input';
import { NBSP, formatDate } from '../../utils/format';

export interface DateRangeFieldProps {
  /** ISO-дата YYYY-MM-DD или null */
  from: string | null | undefined;
  /** ISO-дата YYYY-MM-DD или null */
  to: string | null | undefined;
  onChange: (range: { from: string | null; to: string | null }) => void;
  label?: string;
  /** Минимально допустимая дата (ISO) */
  min?: string;
  /** Максимально допустимая дата (ISO) */
  max?: string;
  /** Внешняя ошибка (например, с сервера) */
  error?: string;
  hint?: string;
  size?: FieldSize;
  disabled?: boolean;
  optional?: boolean;
  fluid?: boolean;
  containerClassName?: string;
  fromLabel?: string;
  toLabel?: string;
}

function validateRange(from: string | null, to: string | null, min?: string, max?: string): string | null {
  if (from && to && from > to) {
    return 'Дата начала позже даты окончания — поменяйте даты местами.';
  }
  if (from && min && from < min) {
    return `Дата начала раньше допустимой (${formatDate(min)}).`;
  }
  if (from && max && from > max) {
    return `Дата начала позже допустимой (${formatDate(max)}).`;
  }
  if (to && min && to < min) {
    return `Дата окончания раньше допустимой (${formatDate(min)}).`;
  }
  if (to && max && to > max) {
    return `Дата окончания позже допустимой (${formatDate(max)}).`;
  }
  return null;
}

/**
 * Диапазон дат: два поля type="date" (формат ДД.ММ.ГГГГ в русской локали)
 * с проверкой диапазона при потере фокуса и поддержкой min/max.
 */
export function DateRangeField({
  from,
  to,
  onChange,
  label,
  min,
  max,
  error,
  hint,
  size = 'M',
  disabled = false,
  optional = false,
  fluid = false,
  containerClassName,
  fromLabel = 'Дата начала',
  toLabel = 'Дата окончания',
}: DateRangeFieldProps) {
  const autoId = useId();
  const labelId = `${autoId}-label`;
  const errorId = `${autoId}-error`;
  const hintId = `${autoId}-hint`;

  const [touched, setTouched] = useState(false);
  const fromValue = from ?? '';
  const toValue = to ?? '';
  const internalError = validateRange(from || null, to || null, min, max);
  const shownError = error ?? (touched ? internalError : null);
  const describedBy = [shownError ? errorId : null, hint ? hintId : null].filter(Boolean).join(' ') || undefined;

  const handleFrom = (value: string) => onChange({ from: value || null, to: to || null });
  const handleTo = (value: string) => onChange({ from: from || null, to: value || null });

  return (
    <div
      className={cx(
        'ui-field',
        'ui-daterange',
        `ui-field--${size.toLowerCase()}`,
        fluid && 'ui-field--fluid',
        shownError && 'ui-field--error',
        disabled && 'ui-field--disabled',
        containerClassName,
      )}
    >
      {label ? (
        <span className="ui-field__label" id={labelId}>
          {label}
          {optional ? <span className="ui-field__optional">{NBSP}(не обязательно)</span> : null}
        </span>
      ) : null}
      <div className="ui-daterange__row" role="group" aria-labelledby={label ? labelId : undefined}>
        <div className={cx('ui-input', 'ui-daterange__field', shownError && 'ui-input--error', disabled && 'ui-input--disabled')}>
          <input
            type="date"
            className="ui-input__control ui-daterange__input tabular"
            value={fromValue}
            min={min}
            max={max}
            disabled={disabled}
            aria-label={fromLabel}
            aria-invalid={shownError ? true : undefined}
            aria-describedby={describedBy}
            onChange={(event) => handleFrom(event.target.value)}
            onBlur={() => setTouched(true)}
          />
          <span className={cx('ui-daterange__display tabular', !fromValue && 'is-placeholder')} aria-hidden="true">
            {fromValue ? formatDate(fromValue) : 'ДД.ММ.ГГГГ'}
          </span>
        </div>
        <span className="ui-daterange__sep" aria-hidden="true">
          —
        </span>
        <div className={cx('ui-input', 'ui-daterange__field', shownError && 'ui-input--error', disabled && 'ui-input--disabled')}>
          <input
            type="date"
            className="ui-input__control ui-daterange__input tabular"
            value={toValue}
            min={min}
            max={max}
            disabled={disabled}
            aria-label={toLabel}
            aria-invalid={shownError ? true : undefined}
            aria-describedby={describedBy}
            onChange={(event) => handleTo(event.target.value)}
            onBlur={() => setTouched(true)}
          />
          <span className={cx('ui-daterange__display tabular', !toValue && 'is-placeholder')} aria-hidden="true">
            {toValue ? formatDate(toValue) : 'ДД.ММ.ГГГГ'}
          </span>
        </div>
      </div>
      {shownError ? (
        <p className="ui-field__error" id={errorId} role="alert">
          <WarningCircle size={16} weight="fill" aria-hidden="true" />
          <span>{shownError}</span>
        </p>
      ) : hint ? (
        <p className="ui-field__hint" id={hintId}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}
