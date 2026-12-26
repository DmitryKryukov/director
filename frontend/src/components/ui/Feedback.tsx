import type { ReactNode } from 'react';
import { ArrowClockwise, WarningCircle } from '@phosphor-icons/react';
import { Button } from './Button';
import { cx } from './internal/cx';

/* ==========================================================================
   EmptyState, ErrorState, ProgressBar
   ========================================================================== */

export interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  size?: 'M' | 'S';
  className?: string;
}

export function EmptyState({ icon, title, description, action, size = 'M', className }: EmptyStateProps) {
  return (
    <div className={cx('ui-state', 'ui-state--empty', size === 'S' && 'ui-state--s', className)} role="status">
      {icon ? (
        <div className="ui-state__icon ui-state__icon--neutral" aria-hidden="true">
          {icon}
        </div>
      ) : null}
      <div className="ui-state__text">
        <p className="ui-state__title">{title}</p>
        {description ? <p className="ui-state__desc">{description}</p> : null}
      </div>
      {action ? <div className="ui-state__action">{action}</div> : null}
    </div>
  );
}

export interface ErrorStateProps {
  title?: string;
  message?: string;
  onRetry?: () => void;
  retryLabel?: string;
  icon?: ReactNode;
  size?: 'M' | 'S';
  className?: string;
}

export function ErrorState({
  title = 'Не удалось загрузить данные',
  message,
  onRetry,
  retryLabel = 'Повторить',
  icon,
  size = 'M',
  className,
}: ErrorStateProps) {
  return (
    <div className={cx('ui-state', 'ui-state--error', size === 'S' && 'ui-state--s', className)} role="alert">
      <div className="ui-state__icon ui-state__icon--critical" aria-hidden="true">
        {icon ?? <WarningCircle size={28} weight="fill" />}
      </div>
      <div className="ui-state__text">
        <p className="ui-state__title">{title}</p>
        {message ? <p className="ui-state__desc">{message}</p> : null}
      </div>
      {onRetry ? (
        <div className="ui-state__action">
          <Button variant="secondary" size="M" iconLeft={<ArrowClockwise size={18} weight="bold" />} onClick={onRetry}>
            {retryLabel}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

export interface ProgressBarProps {
  /** Текущее значение (0..max). null — неопределённый прогресс */
  value: number | null;
  max?: number;
  label?: string;
  /** Показывать процент справа от подписи */
  showValue?: boolean;
  valueText?: string;
  size?: 'S' | 'M';
  tone?: 'accent' | 'positive';
  className?: string;
}

export function ProgressBar({
  value,
  max = 100,
  label,
  showValue = false,
  valueText,
  size = 'M',
  tone = 'accent',
  className,
}: ProgressBarProps) {
  const indeterminate = value === null;
  const safeMax = max > 0 ? max : 100;
  const clamped = indeterminate ? 0 : Math.min(Math.max(value, 0), safeMax);
  const percent = indeterminate ? 0 : (clamped / safeMax) * 100;
  const displayValue = valueText ?? (indeterminate ? 'Загрузка…' : `${Math.round(percent)}%`);

  return (
    <div
      className={cx(
        'ui-progress',
        `ui-progress--${size.toLowerCase()}`,
        `ui-progress--${tone}`,
        indeterminate && 'ui-progress--indeterminate',
        className,
      )}
    >
      {label || showValue ? (
        <div className="ui-progress__head">
          {label ? <span className="ui-progress__label">{label}</span> : <span />}
          {showValue ? <span className="ui-progress__value tabular">{indeterminate ? '…' : `${Math.round(percent)}%`}</span> : null}
        </div>
      ) : null}
      <div
        className="ui-progress__track"
        role="progressbar"
        aria-label={label ?? 'Прогресс'}
        aria-valuemin={0}
        aria-valuemax={safeMax}
        aria-valuenow={indeterminate ? undefined : clamped}
        aria-valuetext={indeterminate ? 'Загрузка…' : displayValue}
      >
        <div className="ui-progress__fill" style={indeterminate ? undefined : { width: `${percent}%` }} />
      </div>
    </div>
  );
}
