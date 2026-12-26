import { useRef } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { cx } from './internal/cx';

export interface SegmentedOption {
  value: string;
  label: string;
  icon?: ReactNode;
  disabled?: boolean;
}

export interface SegmentedControlProps {
  options: SegmentedOption[];
  value: string;
  onChange: (value: string) => void;
  /** Доступное имя группы (role=radiogroup) */
  ariaLabel: string;
  size?: 'M' | 'S';
  className?: string;
}

/**
 * Сегментированный переключатель (radiogroup, 2–5 опций).
 * Стрелки влево/вправо переключают значение, как в нативном radiogroup.
 */
export function SegmentedControl({ options, value, onChange, ariaLabel, size = 'M', className }: SegmentedControlProps) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = options.findIndex((option) => option.value === value);
  const enabledIndexes = options.map((option, index) => (option.disabled ? -1 : index)).filter((index) => index >= 0);

  const focusAndSelect = (index: number) => {
    const option = options[index];
    if (!option || option.disabled) return;
    onChange(option.value);
    refs.current[index]?.focus();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (enabledIndexes.length === 0) return;
    const pos = enabledIndexes.indexOf(index);
    let nextPos = -1;

    switch (event.key) {
      case 'ArrowRight':
      case 'ArrowDown':
        event.preventDefault();
        nextPos = pos === -1 ? 0 : (pos + 1) % enabledIndexes.length;
        break;
      case 'ArrowLeft':
      case 'ArrowUp':
        event.preventDefault();
        nextPos = pos === -1 ? enabledIndexes.length - 1 : (pos - 1 + enabledIndexes.length) % enabledIndexes.length;
        break;
      case 'Home':
        event.preventDefault();
        nextPos = 0;
        break;
      case 'End':
        event.preventDefault();
        nextPos = enabledIndexes.length - 1;
        break;
      default:
        return;
    }

    focusAndSelect(enabledIndexes[nextPos]);
  };

  return (
    <div
      className={cx('ui-segmented', `ui-segmented--${size.toLowerCase()}`, className)}
      role="radiogroup"
      aria-label={ariaLabel}
    >
      {options.map((option, index) => {
        const active = index === selectedIndex;
        const tabbable = active || (selectedIndex === -1 && enabledIndexes[0] === index);
        return (
          <button
            key={option.value}
            ref={(node) => {
              refs.current[index] = node;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            disabled={option.disabled}
            tabIndex={tabbable ? 0 : -1}
            className={cx('ui-segmented__item', active && 'is-active')}
            onClick={() => {
              if (!option.disabled) onChange(option.value);
            }}
            onKeyDown={(event) => handleKeyDown(event, index)}
          >
            {option.icon ? (
              <span className="ui-segmented__icon" aria-hidden="true">
                {option.icon}
              </span>
            ) : null}
            <span className="ui-segmented__label">{option.label}</span>
          </button>
        );
      })}
    </div>
  );
}
