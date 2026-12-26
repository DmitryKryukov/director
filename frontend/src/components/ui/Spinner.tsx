import type { CSSProperties } from 'react';
import { cx } from './internal/cx';

/* ==========================================================================
   Spinner и Skeleton
   ========================================================================== */

export type SpinnerSize = 'xs' | 's' | 'm' | 'l';

export interface SpinnerProps {
  size?: SpinnerSize;
  /** Текст для скринридеров (визуально скрыт) */
  label?: string;
  className?: string;
}

export function Spinner({ size = 'm', label = 'Загрузка…', className }: SpinnerProps) {
  return (
    <span className={cx('ui-spinner', `ui-spinner--${size}`, className)} role="status" aria-live="polite">
      <svg className="ui-spinner__svg" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <circle className="ui-spinner__track" cx="12" cy="12" r="9" fill="none" strokeWidth="2.6" />
        <circle className="ui-spinner__arc" cx="12" cy="12" r="9" fill="none" strokeWidth="2.6" strokeLinecap="round" />
      </svg>
      <span className="visually-hidden">{label}</span>
    </span>
  );
}

export interface SkeletonProps {
  width?: string | number;
  height?: string | number;
  /** Радиус в px или CSS-значение; по умолчанию --radius-sm */
  radius?: string | number;
  circle?: boolean;
  className?: string;
  style?: CSSProperties;
}

export function Skeleton({ width, height, radius, circle = false, className, style }: SkeletonProps) {
  return (
    <span
      className={cx('ui-skeleton', className)}
      aria-hidden="true"
      style={{
        width,
        height,
        borderRadius: circle ? '50%' : radius,
        ...style,
      }}
    />
  );
}
