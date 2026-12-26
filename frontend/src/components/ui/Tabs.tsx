import { useId, useRef } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { cx } from './internal/cx';

export interface TabItem {
  value: string;
  label: string;
  /** Иконка в неактивном состоянии (weight="regular") */
  icon?: ReactNode;
  /** Иконка в активном состоянии (weight="fill") */
  activeIcon?: ReactNode;
  badge?: ReactNode;
  disabled?: boolean;
}

export interface TabsProps {
  items: TabItem[];
  value: string;
  onChange: (value: string) => void;
  ariaLabel: string;
  size?: 'M' | 'S';
  className?: string;
  /** Если передан children, Tabs отрисует и панель с role=tabpanel */
  children?: ReactNode;
}

/**
 * Вкладки (role=tablist). Клавиатура: стрелки влево/вправо, Home/End.
 * Контент можно передать дочерними элементами — тогда он окажется в tabpanel,
 * связанной с активной вкладкой через aria-controls / aria-labelledby.
 */
export function Tabs({ items, value, onChange, ariaLabel, size = 'M', className, children }: TabsProps) {
  const baseId = useId();
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = items.findIndex((item) => item.value === value);
  const enabledIndexes = items.map((item, index) => (item.disabled ? -1 : index)).filter((index) => index >= 0);
  const hasPanel = children !== undefined;

  const focusAndSelect = (index: number) => {
    const item = items[index];
    if (!item || item.disabled) return;
    onChange(item.value);
    refs.current[index]?.focus();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (enabledIndexes.length === 0) return;
    const pos = enabledIndexes.indexOf(index);
    let nextPos = -1;

    switch (event.key) {
      case 'ArrowRight':
        event.preventDefault();
        nextPos = pos === -1 ? 0 : (pos + 1) % enabledIndexes.length;
        break;
      case 'ArrowLeft':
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

  const tabId = (itemValue: string) => `${baseId}-tab-${itemValue}`;
  const panelId = `${baseId}-panel`;

  return (
    <div className={cx('ui-tabs-block', className)}>
      <div className={cx('ui-tabs', `ui-tabs--${size.toLowerCase()}`)} role="tablist" aria-label={ariaLabel}>
        {items.map((item, index) => {
          const active = index === selectedIndex;
          const tabbable = active || (selectedIndex === -1 && enabledIndexes[0] === index);
          return (
            <button
              key={item.value}
              ref={(node) => {
                refs.current[index] = node;
              }}
              id={tabId(item.value)}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls={hasPanel ? panelId : undefined}
              disabled={item.disabled}
              tabIndex={tabbable ? 0 : -1}
              className={cx('ui-tabs__tab', active && 'is-active')}
              onClick={() => {
                if (!item.disabled) onChange(item.value);
              }}
              onKeyDown={(event) => handleKeyDown(event, index)}
            >
              {item.icon || item.activeIcon ? (
                <span className="ui-tabs__icon" aria-hidden="true">
                  {active ? (item.activeIcon ?? item.icon) : item.icon}
                </span>
              ) : null}
              <span className="ui-tabs__label">{item.label}</span>
              {item.badge !== undefined && item.badge !== null ? (
                <span className="ui-tabs__badge tabular">{item.badge}</span>
              ) : null}
            </button>
          );
        })}
      </div>
      {hasPanel ? (
        <div
          className="ui-tabs__panel"
          id={panelId}
          role="tabpanel"
          aria-labelledby={selectedIndex >= 0 ? tabId(items[selectedIndex].value) : undefined}
          tabIndex={0}
        >
          {children}
        </div>
      ) : null}
    </div>
  );
}
