import type { ReactNode } from 'react';
import {
  ArrowDownRight,
  ArrowUpRight,
  Info,
  Minus,
  TrendUp,
  Warning,
  WarningOctagon,
  X,
} from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { formatPctChange } from '../../utils/format';

/* ==========================================================================
   Badge, Tag, SeverityBadge, DeltaBadge
   ========================================================================== */

export type BadgeTone = 'neutral' | 'accent' | 'positive' | 'warning' | 'critical';
export type BadgeSize = 'S' | 'M';

export interface BadgeProps {
  tone?: BadgeTone;
  size?: BadgeSize;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
  title?: string;
}

/** Небольшой бейдж-пилюля. Тона: neutral, accent, positive, warning, critical. */
export function Badge({ tone = 'neutral', size = 'S', icon, children, className, title }: BadgeProps) {
  return (
    <span
      className={cx('ui-badge', `ui-badge--${tone}`, `ui-badge--${size.toLowerCase()}`, className)}
      title={title}
    >
      {icon ? (
        <span className="ui-badge__icon" aria-hidden="true">
          {icon}
        </span>
      ) : null}
      <span className="ui-badge__label">{children}</span>
    </span>
  );
}

export interface TagProps {
  tone?: BadgeTone;
  size?: BadgeSize;
  icon?: ReactNode;
  onRemove?: () => void;
  removeLabel?: string;
  children: ReactNode;
  className?: string;
}

/** Чип-тег с необязательной кнопкой удаления */
export function Tag({ tone = 'neutral', size = 'M', icon, onRemove, removeLabel, children, className }: TagProps) {
  const label = removeLabel ?? `Удалить «${typeof children === 'string' ? children : ''}»`;
  return (
    <span className={cx('ui-badge', 'ui-tag', `ui-badge--${tone}`, `ui-badge--${size.toLowerCase()}`, className)}>
      {icon ? (
        <span className="ui-badge__icon" aria-hidden="true">
          {icon}
        </span>
      ) : null}
      <span className="ui-badge__label">{children}</span>
      {onRemove ? (
        <button type="button" className="ui-tag__remove" aria-label={label} onClick={onRemove}>
          <X size={12} weight="bold" aria-hidden="true" />
        </button>
      ) : null}
    </span>
  );
}

export type Severity = 'critical' | 'warning' | 'positive' | 'neutral';

export interface SeverityBadgeProps {
  severity: Severity;
  /** Переопределить текст (по умолчанию: Критично / Предупреждение / Позитив / Информация) */
  label?: string;
  size?: BadgeSize;
  className?: string;
}

const SEVERITY_CONFIG: Record<Severity, { tone: BadgeTone; label: string; icon: ReactNode }> = {
  critical: { tone: 'critical', label: 'Критично', icon: <WarningOctagon size={16} weight="fill" /> },
  warning: { tone: 'warning', label: 'Предупреждение', icon: <Warning size={16} weight="fill" /> },
  positive: { tone: 'positive', label: 'Позитив', icon: <TrendUp size={16} weight="bold" /> },
  neutral: { tone: 'neutral', label: 'Информация', icon: <Info size={16} weight="fill" /> },
};

/** Бейдж важности вывода/инсайта */
export function SeverityBadge({ severity, label, size = 'M', className }: SeverityBadgeProps) {
  const config = SEVERITY_CONFIG[severity];
  return (
    <Badge tone={config.tone} size={size} icon={config.icon} className={cx('ui-severity', className)}>
      {label ?? config.label}
    </Badge>
  );
}

export type DeltaDirection = 'up' | 'down' | 'flat';
export type DeltaTone = 'good' | 'bad' | 'neutral';

export interface DeltaBadgeProps {
  /** Относительное изменение в процентах (12.4 → «+12,4 %»); null → «—» */
  percent?: number | null;
  /** Абсолютное изменение в отформатированном виде, например «+1 200 ₽» */
  absolute?: string | null;
  /** Направление; по умолчанию определяется по percent */
  direction?: DeltaDirection;
  /** Рост — это хорошо (по умолчанию true). Для отказов, CPA, CPO передайте false */
  higherIsBetter?: boolean;
  size?: BadgeSize;
  showArrow?: boolean;
  className?: string;
  title?: string;
}

/** Бейдж изменения показателя: направление, тон (good/bad/neutral) и знак */
export function DeltaBadge({
  percent,
  absolute,
  direction,
  higherIsBetter = true,
  size = 'M',
  showArrow = true,
  className,
  title,
}: DeltaBadgeProps) {
  const hasPct = typeof percent === 'number' && Number.isFinite(percent);
  const hasAbs = typeof absolute === 'string' && absolute.length > 0;

  if (!hasPct && !hasAbs) {
    return (
      <span
        className={cx('ui-delta', 'ui-delta--neutral', `ui-delta--${size.toLowerCase()}`, 'ui-delta--empty', className)}
        title={title}
      >
        <span className="ui-delta__value tabular">—</span>
      </span>
    );
  }

  const rounded = hasPct ? Number((percent as number).toFixed(1)) : 0;
  const dir: DeltaDirection = direction ?? (!hasPct || rounded === 0 ? 'flat' : rounded > 0 ? 'up' : 'down');

  let tone: DeltaTone = 'neutral';
  if (dir !== 'flat') {
    if (higherIsBetter) tone = dir === 'up' ? 'good' : 'bad';
    else tone = dir === 'up' ? 'bad' : 'good';
  }

  const arrowIcon =
    dir === 'up' ? (
      <ArrowUpRight size={14} weight="bold" />
    ) : dir === 'down' ? (
      <ArrowDownRight size={14} weight="bold" />
    ) : (
      <Minus size={14} weight="bold" />
    );

  const ariaTone = tone === 'good' ? 'благоприятное изменение' : tone === 'bad' ? 'неблагоприятное изменение' : 'без оценки';

  return (
    <span
      className={cx('ui-delta', `ui-delta--${tone}`, `ui-delta--${size.toLowerCase()}`, className)}
      title={title}
      aria-label={title ? undefined : `Изменение: ${ariaTone}`}
    >
      {showArrow ? (
        <span className="ui-delta__arrow" aria-hidden="true">
          {arrowIcon}
        </span>
      ) : null}
      {hasPct ? <span className="ui-delta__value tabular">{formatPctChange(percent ?? null, { digits: 1 })}</span> : null}
      {hasAbs ? <span className="ui-delta__abs tabular">{absolute}</span> : null}
    </span>
  );
}
