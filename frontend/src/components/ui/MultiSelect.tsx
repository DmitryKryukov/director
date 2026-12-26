import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { CaretDown, Check, WarningCircle, X } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { MOBILE_QUERY, useMediaQuery } from './internal/hooks';
import { Popover } from './internal/Popover';
import type { FieldSize } from './Input';
import type { SelectOption } from './Select';
import { NBSP } from '../../utils/format';

export interface MultiSelectProps {
  options: SelectOption[];
  value: string[];
  onChange: (value: string[]) => void;
  label?: string;
  placeholder?: string;
  error?: string;
  hint?: string;
  size?: FieldSize;
  disabled?: boolean;
  optional?: boolean;
  fluid?: boolean;
  /** Максимальное количество выбираемых значений */
  max?: number;
  id?: string;
  containerClassName?: string;
  'aria-label'?: string;
  name?: string;
}

/**
 * Множественный выбор с чекбоксами в выпадающем списке и чипами выбранных значений.
 * Контролируется извне: value: string[], onChange(next).
 */
export function MultiSelect({
  options,
  value,
  onChange,
  label,
  placeholder = 'Выберите значения',
  error,
  hint,
  size = 'M',
  disabled = false,
  optional = false,
  fluid = false,
  max,
  id,
  containerClassName,
  'aria-label': ariaLabel,
  name,
}: MultiSelectProps) {
  const autoId = useId();
  const baseId = id ?? `${autoId}-multiselect`;
  const triggerId = `${baseId}-trigger`;
  const labelId = `${baseId}-label`;
  const listboxId = `${baseId}-listbox`;
  const errorId = `${baseId}-error`;
  const hintId = `${baseId}-hint`;

  const isMobile = useMediaQuery(MOBILE_QUERY);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);

  const selectedSet = useMemo(() => new Set(value), [value]);
  const selectedOptions = useMemo(() => options.filter((option) => selectedSet.has(option.value)), [options, selectedSet]);

  const isDisabledOption = useCallback(
    (option: SelectOption): boolean => {
      if (option.disabled) return true;
      if (max !== undefined && selectedSet.has(option.value) === false && value.length >= max) return true;
      return false;
    },
    [max, selectedSet, value.length],
  );

  const enabledIndexes = useMemo(
    () => options.map((option, index) => (isDisabledOption(option) ? -1 : index)).filter((index) => index >= 0),
    [isDisabledOption, options],
  );

  const optionId = (index: number) => `${baseId}-opt-${index}`;
  const activeOptionId = open && activeIndex >= 0 ? optionId(activeIndex) : undefined;

  const openList = useCallback(() => {
    if (disabled) return;
    setActiveIndex(enabledIndexes[0] ?? (options.length > 0 ? 0 : -1));
    setOpen(true);
  }, [disabled, enabledIndexes, options.length]);

  const closeList = useCallback(() => setOpen(false), []);

  const moveActive = useCallback(
    (direction: 1 | -1) => {
      if (options.length === 0) return;
      const step = (from: number) => {
        for (let i = 1; i <= options.length; i += 1) {
          const candidate = (from + direction * i + options.length * i) % options.length;
          if (!isDisabledOption(options[candidate])) return candidate;
        }
        return -1;
      };
      if (activeIndex < 0) {
        setActiveIndex(direction === 1 ? (enabledIndexes[0] ?? 0) : (enabledIndexes[enabledIndexes.length - 1] ?? 0));
        return;
      }
      const next = step(activeIndex);
      if (next >= 0) setActiveIndex(next);
    },
    [activeIndex, enabledIndexes, isDisabledOption, options],
  );

  const toggleValue = useCallback(
    (optionValue: string) => {
      if (selectedSet.has(optionValue)) {
        onChange(value.filter((item) => item !== optionValue));
        return;
      }
      if (max !== undefined && value.length >= max) return;
      onChange([...value, optionValue]);
    },
    [max, onChange, selectedSet, value],
  );

  const toggleActive = useCallback(() => {
    if (activeIndex < 0) return;
    const option = options[activeIndex];
    if (!option || isDisabledOption(option)) return;
    toggleValue(option.value);
  }, [activeIndex, isDisabledOption, options, toggleValue]);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (disabled) return;
      const key = event.key;

      if (!open) {
        if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === ' ') {
          event.preventDefault();
          openList();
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
          setActiveIndex(enabledIndexes[0] ?? 0);
          break;
        case 'End':
          event.preventDefault();
          setActiveIndex(enabledIndexes[enabledIndexes.length - 1] ?? Math.max(0, options.length - 1));
          break;
        case 'Enter':
        case ' ':
          event.preventDefault();
          toggleActive();
          break;
        case 'Tab':
          setOpen(false);
          break;
        default:
          break;
      }
    },
    [disabled, enabledIndexes, moveActive, open, openList, options.length, toggleActive],
  );

  useEffect(() => {
    if (!open || activeIndex < 0) return;
    document.getElementById(optionId(activeIndex))?.scrollIntoView({ block: 'nearest' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeIndex]);

  useEffect(() => {
    if (!open) setActiveIndex(-1);
  }, [open]);

  const summary =
    selectedOptions.length === 0
      ? placeholder
      : selectedOptions.length <= 2
        ? selectedOptions.map((option) => option.label).join(', ')
        : `${selectedOptions
            .slice(0, 2)
            .map((option) => option.label)
            .join(', ')} и ещё ${selectedOptions.length - 2}`;

  const limitReached = max !== undefined && value.length >= max;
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
          'ui-multiselect__trigger',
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
        onClick={() => (open ? closeList() : openList())}
        onKeyDown={handleKeyDown}
      >
        <span className={cx('ui-select__value', selectedOptions.length === 0 && 'is-placeholder')}>{summary}</span>
        <span className="ui-multiselect__meta">
          {selectedOptions.length > 0 ? (
            <span className="ui-multiselect__count tabular" aria-hidden="true">
              {selectedOptions.length}
            </span>
          ) : null}
          <CaretDown size={16} weight="bold" className="ui-select__caret" aria-hidden="true" />
        </span>
      </button>

      {name
        ? value.map((item) => <input key={item} type="hidden" name={name} value={item} />)
        : null}

      {selectedOptions.length > 0 ? (
        <ul className="ui-chips" aria-label="Выбранные значения">
          {selectedOptions.map((option) => (
            <li key={option.value} className="ui-chip">
              <span className="ui-chip__label">{option.label}</span>
              {!disabled ? (
                <button
                  type="button"
                  className="ui-chip__remove"
                  aria-label={`Убрать «${option.label}»`}
                  onClick={() => toggleValue(option.value)}
                >
                  <X size={12} weight="bold" aria-hidden="true" />
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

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
        className="ui-popover--multi"
      >
        {options.length === 0 ? (
          <p className="ui-options__empty">Нет вариантов</p>
        ) : (
          <>
            {options.map((option, index) => {
              const checked = selectedSet.has(option.value);
              const optionDisabled = isDisabledOption(option);
              const isActive = index === activeIndex;
              return (
                <div
                  key={option.value}
                  id={optionId(index)}
                  role="option"
                  aria-selected={checked}
                  aria-disabled={optionDisabled || undefined}
                  className={cx(
                    'ui-option',
                    'ui-option--check',
                    isActive && 'is-active',
                    checked && 'is-selected',
                    optionDisabled && 'is-disabled',
                  )}
                  onClick={() => {
                    if (optionDisabled) return;
                    toggleValue(option.value);
                  }}
                  onPointerEnter={() => {
                    if (!optionDisabled) setActiveIndex(index);
                  }}
                >
                  <span className={cx('ui-option__box', checked && 'is-checked')} aria-hidden="true">
                    {checked ? <Check size={14} weight="bold" /> : null}
                  </span>
                  <span className="ui-option__content">
                    <span className="ui-option__label">{option.label}</span>
                    {option.description ? <span className="ui-option__desc">{option.description}</span> : null}
                  </span>
                </div>
              );
            })}
            {max !== undefined ? (
              <p className={cx('ui-options__note', limitReached && 'is-limit')}>
                {limitReached
                  ? `Достигнут лимит: можно выбрать не более ${max}. Снимите отметку, чтобы выбрать другое.`
                  : `Можно выбрать не более ${max}.`}
              </p>
            ) : null}
          </>
        )}
      </Popover>
    </div>
  );
}
