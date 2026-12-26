import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode, RefObject } from 'react';
import { createPortal } from 'react-dom';
import { X } from '@phosphor-icons/react';
import { Button } from './Button';
import { cx } from './internal/cx';
import { MOBILE_QUERY, getFocusableElements, lockBodyScroll, useLatest, useMediaQuery, usePresence } from './internal/hooks';

export type ModalSize = 'S' | 'M' | 'L';

export interface ModalProps {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  description?: string;
  children?: ReactNode;
  footer?: ReactNode;
  /** S 440px / M 600px / L 800px (на мобильных — нижняя панель на всю ширину) */
  size?: ModalSize;
  closeOnOverlay?: boolean;
  showClose?: boolean;
  /** Доступное имя, если не задан title */
  ariaLabel?: string;
  initialFocusRef?: RefObject<HTMLElement | null>;
  className?: string;
}

/**
 * Модальное окно. Фокус при открытии переходит внутрь, Tab зациклен,
 * после закрытия фокус возвращается на триггер. Закрытие: Esc, клик по оверлею,
 * кнопка «Закрыть»; на экранах ≤ 640px — нижняя выдвижная панель со свайпом вниз.
 */
export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = 'M',
  closeOnOverlay = true,
  showClose = true,
  ariaLabel,
  initialFocusRef,
  className,
}: ModalProps) {
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const { mounted, state } = usePresence(open, 150);
  const dialogRef = useRef<HTMLDivElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useLatest(onClose);
  const titleId = useId();
  const descId = useId();

  /* Запоминаем триггер, блокируем скролл и возвращаем фокус при закрытии */
  useEffect(() => {
    if (!open) return;
    prevFocusRef.current = (document.activeElement as HTMLElement | null) ?? null;
    const release = lockBodyScroll();
    return () => {
      release();
      const prev = prevFocusRef.current;
      if (prev && document.contains(prev) && typeof prev.focus === 'function') {
        prev.focus({ preventScroll: true });
      }
    };
  }, [open]);

  /* Переводим фокус внутрь, как только окно появилось в DOM */
  useLayoutEffect(() => {
    if (!open || !mounted) return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const target = initialFocusRef?.current ?? getFocusableElements(dialog)[0] ?? dialog;
    target.focus({ preventScroll: true });
  }, [open, mounted, initialFocusRef]);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      event.preventDefault();
      onCloseRef.current();
      return;
    }
    if (event.key !== 'Tab') return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const focusables = getFocusableElements(dialog);
    if (focusables.length === 0) {
      event.preventDefault();
      dialog.focus({ preventScroll: true });
      return;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const active = document.activeElement;
    if (event.shiftKey) {
      if (active === first || !dialog.contains(active)) {
        event.preventDefault();
        last.focus();
      }
    } else if (active === last || !dialog.contains(active)) {
      event.preventDefault();
      first.focus();
    }
  };

  /* Свайп вниз для мобильной нижней панели */
  const dragStart = useRef<{ y: number; time: number } | null>(null);
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);

  const handleGrabDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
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
    setDragY(Math.max(0, event.clientY - dragStart.current.y));
  };
  const handleGrabEnd = () => {
    const start = dragStart.current;
    dragStart.current = null;
    setDragging(false);
    if (!start) return;
    const elapsed = Math.max(1, Date.now() - start.time);
    const velocity = dragY / elapsed;
    const shouldClose = dragY > 100 || (dragY > 30 && velocity > 0.45);
    setDragY(0);
    if (shouldClose) onCloseRef.current();
  };

  const close = useCallback(() => onCloseRef.current(), [onCloseRef]);

  if (!mounted || typeof document === 'undefined') return null;

  const hasHead = Boolean(title) || Boolean(description) || showClose;

  return createPortal(
    <div className="ui-modal-layer" data-state={state} data-mobile={isMobile || undefined}>
      <div
        className="ui-modal-overlay"
        aria-hidden="true"
        onPointerDown={(event) => {
          if (event.target === event.currentTarget && closeOnOverlay) close();
        }}
      />
      <div
        ref={dialogRef}
        className={cx('ui-modal', `ui-modal--${size.toLowerCase()}`, className)}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        aria-label={!title ? ariaLabel : undefined}
        aria-describedby={description ? descId : undefined}
        tabIndex={-1}
        onKeyDown={handleKeyDown}
        style={dragY ? { transform: `translateY(${dragY}px)`, transition: 'none' } : undefined}
        data-dragging={dragging || undefined}
      >
        {isMobile ? (
          <div
            className="ui-modal__grab"
            onPointerDown={handleGrabDown}
            onPointerMove={handleGrabMove}
            onPointerUp={handleGrabEnd}
            onPointerCancel={handleGrabEnd}
          >
            <span className="ui-modal__handle" aria-hidden="true" />
          </div>
        ) : null}

        {hasHead ? (
          <div className={cx('ui-modal__head', !title && !description && 'ui-modal__head--bare')}>
            <div className="ui-modal__heading">
              {title ? (
                <h2 className="ui-modal__title" id={titleId}>
                  {title}
                </h2>
              ) : null}
              {description ? (
                <p className="ui-modal__desc" id={descId}>
                  {description}
                </p>
              ) : null}
            </div>
            {showClose ? (
              <button type="button" className="ui-icon-btn ui-icon-btn--ghost ui-icon-btn--s ui-modal__close" aria-label="Закрыть" onClick={close}>
                <X size={18} weight="bold" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        ) : null}

        {children ? <div className="ui-modal__body">{children}</div> : null}
        {footer ? <div className="ui-modal__footer">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}

export interface ConfirmDialogProps {
  open: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  /** danger — для необратимых действий */
  tone?: 'default' | 'danger';
  loading?: boolean;
  children?: ReactNode;
}

/** Диалог подтверждения действия на основе Modal */
export function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  description,
  confirmLabel,
  cancelLabel = 'Отмена',
  tone = 'default',
  loading = false,
  children,
}: ConfirmDialogProps) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      description={description}
      size="S"
      closeOnOverlay={!loading}
      showClose={false}
      initialFocusRef={tone === 'danger' ? cancelRef : confirmRef}
      footer={
        <>
          <Button ref={cancelRef} variant="secondary" size="M" onClick={onClose} disabled={loading}>
            {cancelLabel}
          </Button>
          <Button
            ref={confirmRef}
            variant={tone === 'danger' ? 'danger' : 'primary'}
            size="M"
            loading={loading}
            onClick={onConfirm}
          >
            {confirmLabel ?? (tone === 'danger' ? 'Удалить' : 'Подтвердить')}
          </Button>
        </>
      }
    >
      {children}
    </Modal>
  );
}
