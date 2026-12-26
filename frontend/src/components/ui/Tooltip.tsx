import { cloneElement, isValidElement, useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import type { ReactElement, ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { cx } from './internal/cx';

export type TooltipSide = 'top' | 'bottom' | 'left' | 'right';

export interface TooltipProps {
  content: ReactNode;
  children: ReactElement;
  side?: TooltipSide;
  /** Задержка появления при наведении, мс */
  delay?: number;
  disabled?: boolean;
  className?: string;
}

interface TipPosition {
  top: number;
  left: number;
  side: TooltipSide;
}

/**
 * Всплывающая подсказка. Появляется при наведении и фокусе с клавиатуры,
 * скрывается по Esc. Позиционируется fixed с учётом краёв экрана.
 */
export function Tooltip({ content, children, side = 'top', delay = 120, disabled = false, className }: TooltipProps) {
  const tooltipId = useId();
  const anchorRef = useRef<HTMLSpanElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<TipPosition | null>(null);

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const show = useCallback(
    (withDelay: boolean) => {
      if (disabled || !content) return;
      clearTimer();
      if (withDelay) {
        timerRef.current = window.setTimeout(() => setOpen(true), delay);
      } else {
        setOpen(true);
      }
    },
    [clearTimer, content, delay, disabled],
  );

  const hide = useCallback(() => {
    clearTimer();
    setOpen(false);
  }, [clearTimer]);

  useEffect(() => clearTimer, [clearTimer]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    const onScroll = () => setOpen(false);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onScroll);
    };
  }, [open]);

  const updatePosition = useCallback(() => {
    const anchor = anchorRef.current;
    const tip = tipRef.current;
    if (!anchor || !tip) return;
    const a = anchor.getBoundingClientRect();
    const t = tip.getBoundingClientRect();
    const gap = 8;
    const margin = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    let actualSide: TooltipSide = side;
    if (side === 'top' && a.top - gap - t.height < margin) actualSide = 'bottom';
    else if (side === 'bottom' && a.bottom + gap + t.height > vh - margin) actualSide = 'top';
    else if (side === 'left' && a.left - gap - t.width < margin) actualSide = 'right';
    else if (side === 'right' && a.right + gap + t.width > vw - margin) actualSide = 'left';

    let top = 0;
    let left = 0;
    if (actualSide === 'top' || actualSide === 'bottom') {
      top = actualSide === 'top' ? a.top - gap - t.height : a.bottom + gap;
      left = a.left + a.width / 2 - t.width / 2;
    } else {
      left = actualSide === 'left' ? a.left - gap - t.width : a.right + gap;
      top = a.top + a.height / 2 - t.height / 2;
    }
    left = Math.min(Math.max(left, margin), Math.max(margin, vw - margin - t.width));
    top = Math.min(Math.max(top, margin), Math.max(margin, vh - margin - t.height));
    setPos({ top: Math.round(top), left: Math.round(left), side: actualSide });
  }, [side]);

  useLayoutEffect(() => {
    if (open) updatePosition();
  }, [open, updatePosition, content]);

  if (disabled || !content) {
    return <span className="ui-tooltip-anchor">{children}</span>;
  }

  const childProps = isValidElement(children) ? (children.props as Record<string, unknown>) : {};
  const describedBy = open ? [childProps['aria-describedby'], tooltipId].filter(Boolean).join(' ') : childProps['aria-describedby'];
  const trigger = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, { 'aria-describedby': describedBy })
    : children;

  return (
    <>
      <span
        ref={anchorRef}
        className="ui-tooltip-anchor"
        onPointerEnter={(event) => {
          if (event.pointerType !== 'touch') show(true);
        }}
        onPointerLeave={hide}
        onPointerDown={hide}
        onFocus={() => show(false)}
        onBlur={hide}
      >
        {trigger}
      </span>
      {open && typeof document !== 'undefined'
        ? createPortal(
            <div
              ref={tipRef}
              id={tooltipId}
              role="tooltip"
              className={cx('ui-tooltip', className)}
              data-side={pos?.side ?? side}
              style={pos ? { top: pos.top, left: pos.left } : { top: 0, left: 0, visibility: 'hidden' }}
            >
              {content}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
