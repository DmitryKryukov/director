import { useEffect, useId, useRef } from 'react';
import type { InputHTMLAttributes, ReactNode } from 'react';
import { Check, Minus, WarningCircle } from '@phosphor-icons/react';
import { cx } from './internal/cx';

export interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'size'> {
  label?: ReactNode;
  description?: string;
  error?: string;
  indeterminate?: boolean;
  containerClassName?: string;
}

export function Checkbox({
  label,
  description,
  error,
  indeterminate = false,
  disabled = false,
  className,
  containerClassName,
  id,
  ...rest
}: CheckboxProps) {
  const autoId = useId();
  const inputId = id ?? `${autoId}-checkbox`;
  const errorId = `${inputId}-error`;
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (inputRef.current) inputRef.current.indeterminate = indeterminate;
  }, [indeterminate]);

  return (
    <div className={cx('ui-checkbox-field', containerClassName)}>
      <label
        className={cx(
          'ui-checkbox',
          disabled && 'is-disabled',
          error && 'is-error',
          indeterminate && 'is-indeterminate',
        )}
        htmlFor={inputId}
      >
        <input
          {...rest}
          ref={inputRef}
          id={inputId}
          type="checkbox"
          disabled={disabled}
          className={cx('ui-checkbox__input', className)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
        />
        <span className="ui-checkbox__box" aria-hidden="true">
          <span className="ui-checkbox__mark ui-checkbox__mark--check">
            <Check size={14} weight="bold" />
          </span>
          <span className="ui-checkbox__mark ui-checkbox__mark--minus">
            <Minus size={14} weight="bold" />
          </span>
        </span>
        {label || description ? (
          <span className="ui-checkbox__text">
            {label ? <span className="ui-checkbox__label">{label}</span> : null}
            {description ? <span className="ui-checkbox__desc">{description}</span> : null}
          </span>
        ) : null}
      </label>
      {error ? (
        <p className="ui-field__error" id={errorId} role="alert">
          <WarningCircle size={16} weight="fill" aria-hidden="true" />
          <span>{error}</span>
        </p>
      ) : null}
    </div>
  );
}

export interface SwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label?: ReactNode;
  description?: string;
  disabled?: boolean;
  id?: string;
  className?: string;
  'aria-label'?: string;
}

export function Switch({ checked, onChange, label, description, disabled = false, id, className, 'aria-label': ariaLabel }: SwitchProps) {
  const autoId = useId();
  const switchId = id ?? `${autoId}-switch`;

  return (
    <div className={cx('ui-switch-field', className)}>
      <button
        id={switchId}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={!label ? ariaLabel : undefined}
        disabled={disabled}
        className={cx('ui-switch', checked && 'is-checked', disabled && 'is-disabled')}
        onClick={() => onChange(!checked)}
      >
        <span className="ui-switch__track" aria-hidden="true">
          <span className="ui-switch__thumb" />
        </span>
        {label ? (
          <span className="ui-switch__text">
            <span className="ui-switch__label">{label}</span>
            {description ? <span className="ui-switch__desc">{description}</span> : null}
          </span>
        ) : null}
      </button>
    </div>
  );
}
