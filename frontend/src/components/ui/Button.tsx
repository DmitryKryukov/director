import { forwardRef } from 'react';
import type { ButtonHTMLAttributes, MouseEventHandler, ReactNode } from 'react';
import { cx } from './internal/cx';
import { Spinner } from './Spinner';
import { Tooltip } from './Tooltip';
import type { TooltipSide } from './Tooltip';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'soft' | 'danger' | 'positive';
export type ButtonSize = 'L' | 'M' | 'S' | 'XS';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** primary — основное действие, secondary — нейтральное, ghost — без заливки, soft — мягкий акцент, danger — опасное, positive — позитивное */
  variant?: ButtonVariant;
  /** L 52px / M 44px (по умолчанию) / S 36px / XS 24px */
  size?: ButtonSize;
  loading?: boolean;
  iconLeft?: ReactNode;
  iconRight?: ReactNode;
  /** Растянуть на ширину контейнера (по умолчанию кнопка по содержимому) */
  block?: boolean;
  children?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = 'primary',
    size = 'M',
    loading = false,
    iconLeft,
    iconRight,
    block = false,
    className,
    children,
    disabled,
    type = 'button',
    onClick,
    ...rest
  },
  ref,
) {
  const handleClick: MouseEventHandler<HTMLButtonElement> = (event) => {
    if (loading) {
      event.preventDefault();
      return;
    }
    onClick?.(event);
  };

  const hasLabel = children !== undefined && children !== null && children !== false && children !== '';

  return (
    <button
      {...rest}
      ref={ref}
      type={type}
      className={cx(
        'ui-btn',
        `ui-btn--${variant}`,
        `ui-btn--${size.toLowerCase()}`,
        loading && 'ui-btn--loading',
        block && 'ui-btn--block',
        !hasLabel && 'ui-btn--icon-only',
        className,
      )}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      onClick={handleClick}
    >
      {loading ? (
        <Spinner size="s" label="Выполняется…" className="ui-btn__icon ui-btn__spinner" />
      ) : iconLeft ? (
        <span className="ui-btn__icon ui-btn__icon--left" aria-hidden="true">
          {iconLeft}
        </span>
      ) : null}
      {hasLabel ? <span className="ui-btn__label">{children}</span> : null}
      {iconRight && !loading ? (
        <span className="ui-btn__icon ui-btn__icon--right" aria-hidden="true">
          {iconRight}
        </span>
      ) : null}
    </button>
  );
});

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'aria-label'> {
  /** Обязательная доступная подпись */
  'aria-label': string;
  icon: ReactNode;
  variant?: ButtonVariant;
  size?: ButtonSize;
  shape?: 'circle' | 'square';
  loading?: boolean;
  /** Всплывающая подсказка (необязательно) */
  tooltip?: string;
  tooltipSide?: TooltipSide;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  {
    icon,
    'aria-label': ariaLabel,
    variant = 'ghost',
    size = 'M',
    shape = 'circle',
    loading = false,
    tooltip,
    tooltipSide = 'top',
    className,
    disabled,
    type = 'button',
    onClick,
    ...rest
  },
  ref,
) {
  const handleClick: MouseEventHandler<HTMLButtonElement> = (event) => {
    if (loading) {
      event.preventDefault();
      return;
    }
    onClick?.(event);
  };

  const button = (
    <button
      {...rest}
      ref={ref}
      type={type}
      aria-label={ariaLabel}
      className={cx(
        'ui-icon-btn',
        `ui-icon-btn--${variant}`,
        `ui-icon-btn--${size.toLowerCase()}`,
        shape === 'square' && 'ui-icon-btn--square',
        loading && 'ui-icon-btn--loading',
        className,
      )}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      onClick={handleClick}
    >
      {loading ? (
        <Spinner size="s" label="Выполняется…" className="ui-icon-btn__spinner" />
      ) : (
        <span className="ui-icon-btn__icon" aria-hidden="true">
          {icon}
        </span>
      )}
    </button>
  );

  if (tooltip) {
    return (
      <Tooltip content={tooltip} side={tooltipSide}>
        {button}
      </Tooltip>
    );
  }
  return button;
});
