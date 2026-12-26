import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode, RefObject } from 'react';
import { createPortal } from 'react-dom';
import { X } from '@phosphor-icons/react';
import { cx } from './cx';
import { MOBILE_QUERY, lockBodyScroll, useLatest, useMediaQuery, usePresence } from './hooks';

export interface PopoverProps {
  open: boolean;
  onClose: () => void;
  anchorRef: RefObject<HTMLElement | null>;
  id?: string;
  role?: string;
  ariaLabel?: string;
  ariaLabelledBy?: string;
  ariaActiveDescendant?: string;
  onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => void;
  className?: string;
  /** Ширина панели равна ширине триггера (как у Select) */
  matchWidth?: boolean;
  align?: 'start' | 'end';
  /** Заголовок мобильной нижней панели */
  mobileTitle?: string;
  initialFocusRef?: RefObject<HTMLElement | null>;
  children: ReactNode;
}

interface PopoverPosition {
  top: number;
  left: number;
  width?: number;
  placement: 'top' | 'bottom';
}

/**
 * Всплывающая панель, привязанная к триггеру.
 * На десктопе позиционируется относительно anchorRef (с переворотом и сдвигом
 * от краёв экрана), на экранах ≤ 640px превращается в нижнюю выдвижную панель
 * (закрывается свайпом вниз, кликом по оверлею и кнопкой «Закрыть»).
 */
export function Popover({
  open,
  onClose,
  anchorRef,
  id,
  role,
  ariaLabel,
  ariaLabelledBy,
  ariaActiveDescendant,
  onKeyDown,
  className,
  matchWidth = false,
  align = 'start',
  mobileTitle,
  initialFocusRef,
  children,
}: PopoverProps) {
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const { mounted, state } = usePresence(open, 150);
  const panelRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useLatest(onClose);
  const [pos, setPos] = useState<PopoverPosition | null>(null);

  /* ---------- Позиционирование на десктопе ---------- */
  const updatePosition = useCallback(() => {
    if (isMobile) return;
    const anchor = anchorRef.current;
    const panel = panelRef.current;
    if (!anchor || !panel) return;

    const a = anchor.getBoundingClientRect();
    const gap = 6;
    const margin = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    panel.style.width = matchWidth ? `${a.width}px` : '';
    const p = panel.getBoundingClientRect();

    let placement: 'top' | 'bottom' = 'bottom';
    let top = a.bottom + gap;
    if (top + p.height > vh - margin && a.top - gap - p.height >= margin) {
      placement = 'top';
      top = a.top - gap - p.height;
    } else if (top + p.height > vh - margin) {
      top = Math.max(margin, vh - margin - p.height);
    }

    let left = align === 'end' ? a.right - p.width : a.left;
    left = Math.min(Math.max(left, margin), Math.max(margin, vw - margin - p.width));

    setPos({
      top: Math.round(top),
      left: Math.round(left),
      width: matchWidth ? Math.round(a.width) : undefined,
      placement,
    });
  }, [align, anchorRef, isMobile, matchWidth]);

  useLayoutEffect(() => {
    if (!mounted || isMobile) {
      setPos(null);
      return;
    }
    updatePosition();
  }, [mounted, isMobile, updatePosition, children]);

  useEffect(() => {
    if (!mounted || isMobile) return;
    const handle = () => updatePosition();
    window.addEventListener('resize', handle);
    window.addEventListener('scroll', handle, true);
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(handle);
      if (panelRef.current) ro.observe(panelRef.current);
      if (anchorRef.current) ro.observe(anchorRef.current);
    }
    return () => {
      window.removeEventListener('resize', handle);
      window.removeEventListener('scroll', handle, true);
      ro?.disconnect();
    };
  }, [mounted, isMobile, updatePosition, anchorRef]);

  /* ---------- Закрытие: Esc и клик вне ---------- */
  useEffect(() => {
    if (!open) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onCloseRef.current();
        anchorRef.current?.focus({ preventScroll: true });
      }
    };
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (panelRef.current?.contains(target)) return;
      if (anchorRef.current?.contains(target)) return;
      onCloseRef.current();
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onPointerDown, true);
    };
  }, [open, anchorRef, onCloseRef]);

  /* ---------- Мобильная панель: фокус и блокировка скролла ---------- */
  useEffect(() => {
    if (!mounted || !isMobile) return;
    const release = lockBodyScroll();
    const raf = window.setTimeout(() => {
      const target = initialFocusRef?.current ?? panelRef.current;
      target?.focus({ preventScroll: true });
    }, 30);
    return () => {
      window.clearTimeout(raf);
      release();
    };
  }, [mounted, isMobile, initialFocusRef]);

  useEffect(() => {
    if (open || !isMobile) return;
    if (panelRef.current && panelRef.current.contains(document.activeElement)) {
      anchorRef.current?.focus({ preventScroll: true });
    }
  }, [open, isMobile, anchorRef]);

  /* ---------- Свайп вниз для мобильной панели ---------- */
  const dragStart = useRef<{ y: number; time: number } | null>(null);
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);

  const handleGrabDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    // Не перехватываем указатель на кнопках внутри шапки панели
    if ((event.target as HTMLElement | null)?.closest('button')) return;
    dragStart.current = { y: event.clientY, time: Date.now() };
    setDragging(true);
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
  };
  const handleGrabMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragStart.current) return;
    const dy = Math.max(0, event.clientY - dragStart.current.y);
    setDragY(dy);
  };
  const handleGrabEnd = () => {
    const start = dragStart.current;
    dragStart.current = null;
    setDragging(false);
    if (!start) return;
    const elapsed = Math.max(1, Date.now() - start.time);
    const velocity = dragY / elapsed;
    if (dragY > 90 || (dragY > 28 && velocity > 0.45)) {
      setDragY(0);
      onCloseRef.current();
    } else {
      setDragY(0);
    }
  };

  if (!mounted || typeof document === 'undefined') return null;

  const commonPanelProps = {
    ref: panelRef,
    id,
    role,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-activedescendant': ariaActiveDescendant,
    tabIndex: -1,
    onKeyDown,
  };

  if (isMobile) {
    return createPortal(
      <div className="ui-sheet-layer" data-state={state}>
        <div className="ui-sheet-overlay" onPointerDown={() => onCloseRef.current()} aria-hidden="true" />
        <div
          {...commonPanelProps}
          className={cx('ui-sheet ui-popover-sheet', className)}
          style={dragY ? { transform: `translateY(${dragY}px)`, transition: 'none' } : undefined}
          data-dragging={dragging || undefined}
        >
          <div
            className="ui-sheet__grab"
            onPointerDown={handleGrabDown}
            onPointerMove={handleGrabMove}
            onPointerUp={handleGrabEnd}
            onPointerCancel={handleGrabEnd}
          >
            <span className="ui-sheet__handle" aria-hidden="true" />
            <div className="ui-sheet__head">
              <span className="ui-sheet__title">{mobileTitle ?? ''}</span>
              <button
                type="button"
                className="ui-icon-btn ui-icon-btn--ghost ui-icon-btn--s"
                aria-label="Закрыть"
                onClick={() => onCloseRef.current()}
              >
                <X size={18} weight="bold" aria-hidden="true" />
              </button>
            </div>
          </div>
          <div className="ui-sheet__body">{children}</div>
        </div>
      </div>,
      document.body,
    );
  }

  return createPortal(
    <div
      {...commonPanelProps}
      className={cx('ui-popover', className)}
      data-state={state}
      data-placement={pos?.placement ?? 'bottom'}
      style={
        pos
          ? { top: pos.top, left: pos.left, width: pos.width, visibility: 'visible' }
          : { top: 0, left: 0, visibility: 'hidden' }
      }
    >
      {children}
    </div>,
    document.body,
  );
}
