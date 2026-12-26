import { cloneElement, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, MouseEvent, ReactElement, ReactNode } from 'react';
import { cx } from './internal/cx';
import { MOBILE_QUERY, useMediaQuery } from './internal/hooks';
import { Popover } from './internal/Popover';

export interface DropdownItem {
  id: string;
  label: string;
  icon?: ReactNode;
  description?: string;
  onSelect?: () => void;
  tone?: 'default' | 'danger';
  disabled?: boolean;
  /** Начать новую визуальную группу (увеличенный отступ сверху, без линии) */
  groupStart?: boolean;
}

export interface DropdownProps {
  /** Триггер-кнопка. Dropdown добавит ref, onClick, onKeyDown и aria-атрибуты */
  trigger: ReactElement;
  items: DropdownItem[];
  /** Шапка меню (например, имя и роль пользователя) */
  header?: ReactNode;
  align?: 'start' | 'end';
  ariaLabel?: string;
  /** Заголовок нижней панели на мобильных */
  mobileTitle?: string;
  className?: string;
}

type TriggerProps = Record<string, unknown> & {
  onClick?: (event: MouseEvent<HTMLElement>) => void;
  onKeyDown?: (event: KeyboardEvent<HTMLElement>) => void;
};

/**
 * Меню действий / меню пользователя. Привязано к триггеру, закрывается по Esc,
 * клику вне и выбору пункта; на мобильных открывается нижней панелью.
 */
export function Dropdown({
  trigger,
  items,
  header,
  align = 'end',
  ariaLabel = 'Меню',
  mobileTitle,
  className,
}: DropdownProps) {
  const menuId = useId();
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const triggerRef = useRef<HTMLElement | null>(null);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);

  const enabledIndexes = useMemo(
    () => items.map((item, index) => (item.disabled ? -1 : index)).filter((index) => index >= 0),
    [items],
  );

  const itemId = (index: number) => `${menuId}-item-${index}`;
  const activeId = open && activeIndex >= 0 ? itemId(activeIndex) : undefined;

  const openMenu = useCallback(
    (from: 'first' | 'last' = 'first') => {
      const next = from === 'last' ? enabledIndexes[enabledIndexes.length - 1] : enabledIndexes[0];
      setActiveIndex(next ?? -1);
      setOpen(true);
    },
    [enabledIndexes],
  );

  const closeMenu = useCallback(() => setOpen(false), []);

  const moveActive = useCallback(
    (direction: 1 | -1) => {
      if (enabledIndexes.length === 0) return;
      const pos = enabledIndexes.indexOf(activeIndex);
      const nextPos = pos === -1 ? (direction === 1 ? 0 : enabledIndexes.length - 1) : (pos + direction + enabledIndexes.length) % enabledIndexes.length;
      setActiveIndex(enabledIndexes[nextPos]);
    },
    [activeIndex, enabledIndexes],
  );

  const selectItem = useCallback(
    (item: DropdownItem | undefined) => {
      if (!item || item.disabled) return;
      setOpen(false);
      triggerRef.current?.focus({ preventScroll: true });
      item.onSelect?.();
    },
    [],
  );

  const selectActive = useCallback(() => {
    selectItem(items[activeIndex]);
  }, [activeIndex, items, selectItem]);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      const key = event.key;
      if (!open) {
        if (key === 'ArrowDown' || key === 'ArrowUp') {
          event.preventDefault();
          openMenu(key === 'ArrowUp' ? 'last' : 'first');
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
    [enabledIndexes, moveActive, open, openMenu, selectActive],
  );

  useEffect(() => {
    if (!open) setActiveIndex(-1);
  }, [open]);

  useEffect(() => {
    if (!open || activeIndex < 0) return;
    document.getElementById(itemId(activeIndex))?.scrollIntoView({ block: 'nearest' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeIndex]);

  const triggerProps = (trigger.props ?? {}) as TriggerProps;

  const clonedTrigger = cloneElement(trigger as ReactElement<Record<string, unknown>>, {
    ref: (node: HTMLElement | null) => {
      triggerRef.current = node;
    },
    onClick: (event: MouseEvent<HTMLElement>) => {
      triggerProps.onClick?.(event);
      if (open) setOpen(false);
      else openMenu('first');
    },
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      triggerProps.onKeyDown?.(event);
      handleKeyDown(event);
    },
    'aria-haspopup': 'menu',
    'aria-expanded': open,
    'aria-controls': open ? menuId : undefined,
    'aria-activedescendant': !isMobile ? activeId : undefined,
  });

  return (
    <>
      {clonedTrigger}
      <Popover
        open={open}
        onClose={closeMenu}
        anchorRef={triggerRef}
        id={menuId}
        role="menu"
        ariaLabel={ariaLabel}
        ariaActiveDescendant={isMobile ? activeId : undefined}
        onKeyDown={handleKeyDown}
        align={align}
        mobileTitle={mobileTitle ?? ariaLabel}
        className={cx('ui-menu-popover', className)}
      >
        {header ? <div className="ui-menu__header">{header}</div> : null}
        <div className="ui-menu__list">
          {items.map((item, index) => {
            const isActive = index === activeIndex;
            return (
              <button
                key={item.id}
                id={itemId(index)}
                type="button"
                role="menuitem"
                tabIndex={-1}
                disabled={item.disabled}
                aria-disabled={item.disabled || undefined}
                className={cx(
                  'ui-menu__item',
                  isActive && 'is-active',
                  item.tone === 'danger' && 'ui-menu__item--danger',
                  item.groupStart && index > 0 && 'is-group-start',
                )}
                onClick={() => selectItem(item)}
                onPointerEnter={() => {
                  if (!item.disabled) setActiveIndex(index);
                }}
              >
                {item.icon ? (
                  <span className="ui-menu__icon" aria-hidden="true">
                    {item.icon}
                  </span>
                ) : null}
                <span className="ui-menu__content">
                  <span className="ui-menu__label">{item.label}</span>
                  {item.description ? <span className="ui-menu__desc">{item.description}</span> : null}
                </span>
              </button>
            );
          })}
        </div>
      </Popover>
    </>
  );
}
