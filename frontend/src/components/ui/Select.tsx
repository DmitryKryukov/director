import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { CaretDown, Check, WarningCircle } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { MOBILE_QUERY, useMediaQuery } from './internal/hooks';
import { Popover } from './internal/Popover';
import type { FieldSize } from './Input';
import { NBSP } from '../../utils/format';

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  disabled?: boolean;
}

export interface SelectProps {
  options: SelectOption[];
  value: string | null | undefined;
  onChange: (value: string) => void;
  label?: string;
  placeholder?: string;
  error?: string;
  hint?: string;
  size?: FieldSize;
  disabled?: boolean;
  optional?: boolean;
  fluid?: boolean;
  id?: string;
  /** Класс обёртки поля */
  containerClassName?: string;
  /** aria-label, если нет видимой подписи label */
  'aria-label'?: string;
  name?: string;
}

/**
 * Выпадающий список с одиночным выбором (role=combobox + listbox).
 * Клавиатура: ArrowUp/Down, Home/End, Enter/Space, Esc; на мобильных — нижняя панель.
 */
export function Select({
  options,
  value,
  onChange,
  label,
  placeholder = 'Выберите значение',
  error,
  hint,
  size = 'M',
  disabled = false,
  optional = false,
  fluid = false,
  id,
  containerClassName,
  'aria-label': ariaLabel,
  name,
}: SelectProps) {
  const autoId = useId();
  const baseId = id ?? `${autoId}-select`;
  const triggerId = `${baseId}-trigger`;
  const labelId = `${baseId}-label`;
  const listboxId = `${baseId}-listbox`;
  const errorId = `${baseId}-error`;
  const hintId = `${baseId}-hint`;

  const isMobile = useMediaQuery(MOBILE_QUERY);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);

  const selectedIndex = useMemo(() => options.findIndex((option) => option.value === value), [options, value]);
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;

  const enabledIndexes = useMemo(
    () => options.map((option, index) => (option.disabled ? -1 : index)).filter((index) => index >= 0),
    [options],
  );

  const optionId = (index: number) => `${baseId}-opt-${index}`;
  const activeOptionId = open && activeIndex >= 0 ? optionId(activeIndex) : undefined;

  const openList = useCallback(
    (mode: 'selected' | 'first' | 'last' = 'selected') => {
      if (disabled) return;
      let next = selectedIndex >= 0 && !options[selectedIndex]?.disabled ? selectedIndex : (enabledIndexes[0] ?? -1);
      if (mode === 'last') next = enabledIndexes[enabledIndexes.length - 1] ?? -1;
      if (mode === 'first') next = enabledIndexes[0] ?? -1;
      setActiveIndex(next);
      setOpen(true);
    },
    [disabled, enabledIndexes, options, selectedIndex],
  );

  const closeList = useCallback(() => setOpen(false), []);

  const moveActive = useCallback(
    (direction: 1 | -1) => {
      if (enabledIndexes.length === 0) return;
      const pos = enabledIndexes.indexOf(activeIndex);
      let nextPos: number;
      if (pos === -1) nextPos = direction === 1 ? 0 : enabledIndexes.length - 1;
      else nextPos = (pos + direction + enabledIndexes.length) % enabledIndexes.length;
      setActiveIndex(enabledIndexes[nextPos]);
    },
    [activeIndex, enabledIndexes],
  );

  const selectActive = useCallback(() => {
    if (activeIndex < 0) return;
    const option = options[activeIndex];
    if (!option || option.disabled) return;
    onChange(option.value);
    setOpen(false);
    triggerRef.current?.focus({ preventScroll: true });
  }, [activeIndex, onChange, options]);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (disabled) return;
      const key = event.key;

      if (!open) {
        if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === ' ') {
          event.preventDefault();
          openList(key === 'ArrowUp' ? 'last' : 'selected');
        }
        return;
      }

      switch (key) {
        case 'ArrowDown':
          event.preventDefault();
          moveActive(1);
          break;
        case 'ArrowUp':
          event.preventDefault();
          moveActive(-1);
          break;
        case 'Home':
          event.preventDefault();
          setActiveIndex(enabledIndexes[0] ?? -1);
          break;
        case 'End':
          event.preventDefault();
          setActiveIndex(enabledIndexes[enabledIndexes.length - 1] ?? -1);
          break;
        case 'Enter':
        case ' ':
          event.preventDefault();
          selectActive();
          break;
        case 'Tab':
          setOpen(false);
          break;
        default:
          break;
      }
    },
    [disabled, enabledIndexes, moveActive, open, openList, selectActive],
  );

  // Прокрутка активной опции в зону видимости
  useEffect(() => {
    if (!open || activeIndex < 0) return;
    const node = document.getElementById(optionId(activeIndex));
    node?.scrollIntoView({ block: 'nearest' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeIndex]);

  // Если список закрылся — сбрасываем подсветку
  useEffect(() => {
    if (!open) setActiveIndex(-1);
  }, [open]);

  const describedBy = [error ? errorId : null, hint ? hintId : null].filter(Boolean).join(' ') || undefined;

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
        <label className="ui-field__label" id={labelId} htmlFor={triggerId}>
          {label}
          {optional ? <span className="ui-field__optional">{NBSP}(не обязательно)</span> : null}
        </label>
      ) : null}

      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        className={cx(
          'ui-input',
          'ui-select__trigger',
          open && 'is-open',
          error && 'ui-input--error',
          disabled && 'ui-input--disabled',
        )}
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-activedescendant={!isMobile && open ? activeOptionId : undefined}
        aria-labelledby={label ? labelId : undefined}
        aria-label={!label ? (ariaLabel ?? placeholder) : undefined}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        disabled={disabled}
        onClick={() => (open ? closeList() : openList('selected'))}
        onKeyDown={handleKeyDown}
      >
        <span className={cx('ui-select__value', !selected && 'is-placeholder')}>{selected ? selected.label : placeholder}</span>
        <CaretDown size={16} weight="bold" className="ui-select__caret" aria-hidden="true" />
      </button>

      {name ? <input type="hidden" name={name} value={value ?? ''} /> : null}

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

      <Popover
        open={open}
        onClose={closeList}
        anchorRef={triggerRef}
        id={listboxId}
        role="listbox"
        ariaLabel={label ?? ariaLabel ?? placeholder}
        ariaActiveDescendant={isMobile ? activeOptionId : undefined}
        onKeyDown={handleKeyDown}
        matchWidth
        mobileTitle={label ?? ariaLabel ?? placeholder}
      >
        {options.length === 0 ? (
          <p className="ui-options__empty">Нет вариантов</p>
        ) : (
          options.map((option, index) => {
            const isSelected = index === selectedIndex;
            const isActive = index === activeIndex;
            return (
              <div
                key={option.value}
                id={optionId(index)}
                role="option"
                aria-selected={isSelected}
                aria-disabled={option.disabled || undefined}
                className={cx(
                  'ui-option',
                  isActive && 'is-active',
                  isSelected && 'is-selected',
                  option.disabled && 'is-disabled',
                )}
                onClick={() => {
                  if (option.disabled) return;
                  onChange(option.value);
                  setOpen(false);
                  triggerRef.current?.focus({ preventScroll: true });
                }}
                onPointerEnter={() => {
                  if (!option.disabled) setActiveIndex(index);
                }}
              >
                <span className="ui-option__content">
                  <span className="ui-option__label">{option.label}</span>
                  {option.description ? <span className="ui-option__desc">{option.description}</span> : null}
                </span>
                {isSelected ? (
                  <span className="ui-option__check" aria-hidden="true">
                    <Check size={16} weight="bold" />
                  </span>
                ) : null}
              </div>
            );
          })
        )}
      </Popover>
    </div>
  );
}
