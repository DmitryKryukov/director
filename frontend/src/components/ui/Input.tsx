import { useId, useState } from 'react';
import type { ChangeEvent, InputHTMLAttributes, ReactNode, TextareaHTMLAttributes } from 'react';
import { Eye, EyeSlash, WarningCircle } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { NBSP, pluralRu } from '../../utils/format';

export type FieldSize = 'S' | 'M' | 'L';

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  label?: string;
  /** Текст ошибки под полем (валидация выполняется снаружи, обычно на blur) */
  error?: string;
  hint?: string;
  size?: FieldSize;
  iconLeft?: ReactNode;
  iconRight?: ReactNode;
  /** Добавляет к подписи пометку «(не обязательно)» */
  optional?: boolean;
  /** Растянуть поле на всю ширину колонки (по умолчанию max-width 360px) */
  fluid?: boolean;
  /** Скрыть встроенный переключатель видимости пароля */
  hidePasswordToggle?: boolean;
  /** Класс внешней обёртки (className применяется к <input>) */
  containerClassName?: string;
}

export const Input = ({
  label,
  error,
  hint,
  size = 'M',
  iconLeft,
  iconRight,
  optional = false,
  fluid = false,
  hidePasswordToggle = false,
  containerClassName,
  className,
  id,
  type = 'text',
  disabled,
  'aria-describedby': ariaDescribedBy,
  ...rest
}: InputProps) => {
  const autoId = useId();
  const inputId = id ?? `${autoId}-input`;
  const errorId = `${inputId}-error`;
  const hintId = `${inputId}-hint`;

  const [showPassword, setShowPassword] = useState(false);
  const isPassword = type === 'password';
  const showToggle = isPassword && !hidePasswordToggle;
  const effectiveType = isPassword ? (showPassword ? 'text' : 'password') : type;
  const hasRight = showToggle || Boolean(iconRight);

  const describedBy = [error ? errorId : null, hint ? hintId : null, ariaDescribedBy].filter(Boolean).join(' ') || undefined;

  return (
    <div
      className={cx(
        'ui-field',
        `ui-field--${size.toLowerCase()}`,
        fluid && 'ui-field--fluid',
        error && 'ui-field--error',
        disabled && 'ui-field--disabled',
        containerClassName,
      )}
    >
      {label ? (
        <label className="ui-field__label" htmlFor={inputId}>
          {label}
          {optional ? <span className="ui-field__optional">{NBSP}(не обязательно)</span> : null}
        </label>
      ) : null}
      <div
        className={cx(
          'ui-input',
          iconLeft && 'ui-input--with-left',
          hasRight && 'ui-input--with-right',
          error && 'ui-input--error',
          disabled && 'ui-input--disabled',
        )}
      >
        {iconLeft ? (
          <span className="ui-input__icon ui-input__icon--left" aria-hidden="true">
            {iconLeft}
          </span>
        ) : null}
        <input
          {...rest}
          id={inputId}
          type={effectiveType}
          disabled={disabled}
          className={cx('ui-input__control', className)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
        />
        {iconRight ? (
          <span className="ui-input__icon ui-input__icon--right" aria-hidden="true">
            {iconRight}
          </span>
        ) : null}
        {showToggle ? (
          <button
            type="button"
            className="ui-input__toggle"
            aria-label={showPassword ? 'Скрыть пароль' : 'Показать пароль'}
            aria-pressed={showPassword}
            disabled={disabled}
            onClick={() => setShowPassword((prev) => !prev)}
            onMouseDown={(event) => event.preventDefault()}
          >
            {showPassword ? <EyeSlash size={18} weight="regular" aria-hidden="true" /> : <Eye size={18} weight="regular" aria-hidden="true" />}
          </button>
        ) : null}
      </div>
      {error ? (
        <p className="ui-field__error" id={errorId} role="alert">
          <WarningCircle size={16} weight="fill" aria-hidden="true" />
          <span>{error}</span>
        </p>
      ) : hint ? (
        <p className="ui-field__hint" id={hintId}>
          {hint}
        </p>
      ) : null}
    </div>
  );
};

export type PasswordInputProps = Omit<InputProps, 'type' | 'hidePasswordToggle'>;

/** Поле пароля с переключателем видимости */
export const PasswordInput = (props: PasswordInputProps) => <Input {...props} type="password" />;

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  error?: string;
  hint?: string;
  size?: FieldSize;
  optional?: boolean;
  fluid?: boolean;
  /** Показывать счётчик оставшихся символов (по умолчанию — если задан maxLength) */
  showCount?: boolean;
  containerClassName?: string;
}

export const Textarea = ({
  label,
  error,
  hint,
  size = 'M',
  optional = false,
  fluid = false,
  showCount,
  containerClassName,
  className,
  id,
  maxLength,
  value,
  defaultValue,
  onChange,
  disabled,
  rows = 4,
  'aria-describedby': ariaDescribedBy,
  ...rest
}: TextareaProps) => {
  const autoId = useId();
  const fieldId = id ?? `${autoId}-textarea`;
  const errorId = `${fieldId}-error`;
  const hintId = `${fieldId}-hint`;
  const countId = `${fieldId}-count`;

  const [uncontrolledLength, setUncontrolledLength] = useState(String(defaultValue ?? '').length);
  const currentLength = typeof value === 'string' ? value.length : uncontrolledLength;

  const hasMax = typeof maxLength === 'number' && maxLength > 0;
  const withCount = hasMax && (showCount ?? true);
  const remaining = hasMax ? Math.max(0, maxLength - currentLength) : 0;

  const describedBy =
    [error ? errorId : null, hint ? hintId : null, withCount ? countId : null, ariaDescribedBy].filter(Boolean).join(' ') ||
    undefined;

  const handleChange = (event: ChangeEvent<HTMLTextAreaElement>) => {
    if (value === undefined) setUncontrolledLength(event.target.value.length);
    onChange?.(event);
  };

  const countText = remaining === 0 ? 'Лимит исчерпан' : `Осталось ${remaining}${NBSP}${pluralRu(remaining, ['символ', 'символа', 'символов'])}`;

  return (
    <div
      className={cx(
        'ui-field',
        'ui-field--textarea',
        `ui-field--${size.toLowerCase()}`,
        fluid && 'ui-field--fluid',
        error && 'ui-field--error',
        disabled && 'ui-field--disabled',
        containerClassName,
      )}
    >
      {label ? (
        <label className="ui-field__label" htmlFor={fieldId}>
          {label}
          {optional ? <span className="ui-field__optional">{NBSP}(не обязательно)</span> : null}
        </label>
      ) : null}
      <div className={cx('ui-textarea', error && 'ui-input--error', disabled && 'ui-input--disabled')}>
        <textarea
          {...rest}
          id={fieldId}
          rows={rows}
          maxLength={maxLength}
          value={value}
          defaultValue={defaultValue}
          onChange={handleChange}
          disabled={disabled}
          className={cx('ui-textarea__control', className)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
        />
      </div>
      {error || hint || withCount ? (
        <div className="ui-field__meta">
          {error ? (
            <p className="ui-field__error" id={errorId} role="alert">
              <WarningCircle size={16} weight="fill" aria-hidden="true" />
              <span>{error}</span>
            </p>
          ) : hint ? (
            <p className="ui-field__hint" id={hintId}>
              {hint}
            </p>
          ) : (
            <span />
          )}
          {withCount ? (
            <span className={cx('ui-textarea__count tabular', remaining === 0 && 'is-limit')} id={countId} aria-live="off">
              {countText}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};
