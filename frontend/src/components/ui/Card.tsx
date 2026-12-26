import type { HTMLAttributes, ReactNode } from 'react';
import { cx } from './internal/cx';
import { Skeleton } from './Spinner';
import { DeltaBadge } from './Badge';

export type CardVariant = 'surface' | 'soft' | 'accent';
export type CardPadding = 'none' | 'sm' | 'md' | 'lg';

export interface CardProps extends Omit<HTMLAttributes<HTMLDivElement>, 'onClick'> {
  variant?: CardVariant;
  /** none 0 / sm 16px / md 24px (по умолчанию) / lg 32px */
  padding?: CardPadding;
  /** Делает карточку кликабельной (hover/focus эффект, role=button) */
  onClick?: () => void;
  interactive?: boolean;
  as?: 'div' | 'section' | 'article';
  children?: ReactNode;
}

export function Card({
  variant = 'surface',
  padding = 'md',
  onClick,
  interactive = false,
  as = 'div',
  className,
  children,
  ...rest
}: CardProps) {
  const clickable = Boolean(onClick);
  const Tag = as as 'div';
  return (
    <Tag
      {...rest}
      className={cx(
        'ui-card',
        `ui-card--${variant}`,
        `ui-card--pad-${padding}`,
        (clickable || interactive) && 'ui-card--interactive',
        className,
      )}
      onClick={onClick}
      role={clickable ? 'button' : undefined}
      tabIndex={clickable ? 0 : undefined}
      onKeyDown={
        clickable
          ? (event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                onClick?.();
              }
              rest.onKeyDown?.(event);
            }
          : rest.onKeyDown
      }
    >
      {children}
    </Tag>
  );
}

export interface KpiDelta {
  /** Подпись базы сравнения: «к пред. неделе», «к среднему за месяц» */
  label: string;
  /** Изменение в процентах; null — нет данных */
  value: number | null;
  /** Рост — хорошо (по умолчанию true); для отказов/CPA передайте false */
  higherIsBetter?: boolean;
}

export interface KpiCardProps {
  label: string;
  /** Уже отформатированное значение (удобно брать formatMetricValue) */
  value: ReactNode;
  unit?: string;
  icon?: ReactNode;
  /** Дельта к одной или двум базам сравнения */
  deltas?: KpiDelta[];
  loading?: boolean;
  hint?: string;
  variant?: CardVariant;
  className?: string;
}

export function KpiCard({ label, value, unit, icon, deltas, loading = false, hint, variant = 'surface', className }: KpiCardProps) {
  return (
    <Card variant={variant} padding="md" className={cx('ui-kpi', className)}>
      <div className="ui-kpi__head">
        <span className="ui-kpi__label">{label}</span>
        {icon ? (
          <span className="ui-kpi__icon" aria-hidden="true">
            {icon}
          </span>
        ) : null}
      </div>

      {loading ? (
        <div className="ui-kpi__skeleton" aria-hidden="true">
          <Skeleton width={140} height={34} radius="var(--radius-sm)" />
          <Skeleton width="70%" height={20} radius="var(--radius-full)" />
        </div>
      ) : (
        <>
          <div className="ui-kpi__value-row">
            <span className="ui-kpi__value tabular">{value}</span>
            {unit ? <span className="ui-kpi__unit">{unit}</span> : null}
          </div>
          {deltas && deltas.length > 0 ? (
            <ul className="ui-kpi__deltas">
              {deltas.map((delta) => (
                <li key={delta.label} className="ui-kpi__delta">
                  <DeltaBadge percent={delta.value} higherIsBetter={delta.higherIsBetter ?? true} size="S" />
                  <span className="ui-kpi__delta-label">{delta.label}</span>
                </li>
              ))}
            </ul>
          ) : null}
          {hint ? <p className="ui-kpi__hint">{hint}</p> : null}
        </>
      )}
    </Card>
  );
}
