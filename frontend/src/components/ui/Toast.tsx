import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { CheckCircle, Info, Warning, WarningCircle, X } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { usePresence } from './internal/hooks';

export type ToastTone = 'neutral' | 'positive' | 'warning' | 'critical';

export interface ToastOptions {
  title: string;
  description?: string;
  tone?: ToastTone;
  /** Длительность показа в мс (по умолчанию 5000; для critical — 8000). 0 — не скрывать автоматически */
  duration?: number;
  action?: { label: string; onClick: () => void };
}

export interface ToastFn {
  (options: ToastOptions): string;
  success: (title: string, description?: string) => string;
  error: (title: string, description?: string) => string;
  info: (title: string, description?: string) => string;
  warning: (title: string, description?: string) => string;
  dismiss: (id?: string) => void;
}

export interface ToastApi {
  /** Вызов как функции: toast({ title, description, tone }) */
  toast: ToastFn;
  success: (title: string, description?: string) => string;
  error: (title: string, description?: string) => string;
  info: (title: string, description?: string) => string;
  warning: (title: string, description?: string) => string;
  dismiss: (id?: string) => void;
}

interface ToastRecord extends ToastOptions {
  id: string;
  tone: ToastTone;
  duration: number;
  open: boolean;
}

const ToastContext = createContext<ToastApi | null>(null);

const ICONS: Record<ToastTone, ReactNode> = {
  neutral: <Info size={20} weight="fill" />,
  positive: <CheckCircle size={20} weight="fill" />,
  warning: <Warning size={20} weight="fill" />,
  critical: <WarningCircle size={20} weight="fill" />,
};

interface ToastCardProps {
  item: ToastRecord;
  onDismiss: (id: string) => void;
  onRemove: (id: string) => void;
}

function ToastCard({ item, onDismiss, onRemove }: ToastCardProps) {
  const { mounted, state } = usePresence(item.open, 150);
  const [paused, setPaused] = useState(false);
  const remainingRef = useRef(item.duration);
  const startedRef = useRef(0);

  useEffect(() => {
    if (!mounted) onRemove(item.id);
  }, [mounted, onRemove, item.id]);

  useEffect(() => {
    if (!item.open || item.duration <= 0 || paused) return;
    startedRef.current = Date.now();
    const timer = window.setTimeout(() => onDismiss(item.id), Math.max(0, remainingRef.current));
    return () => {
      window.clearTimeout(timer);
      remainingRef.current = Math.max(0, remainingRef.current - (Date.now() - startedRef.current));
    };
  }, [paused, item.open, item.duration, item.id, onDismiss]);

  if (!mounted) return null;

  return (
    <div
      className={cx('ui-toast', `ui-toast--${item.tone}`)}
      data-state={state}
      role={item.tone === 'critical' ? 'alert' : 'status'}
      onPointerEnter={() => setPaused(true)}
      onPointerLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <span className="ui-toast__icon" aria-hidden="true">
        {ICONS[item.tone]}
      </span>
      <div className="ui-toast__content">
        <p className="ui-toast__title">{item.title}</p>
        {item.description ? <p className="ui-toast__desc">{item.description}</p> : null}
        {item.action ? (
          <button
            type="button"
            className="ui-toast__action"
            onClick={() => {
              item.action?.onClick();
              onDismiss(item.id);
            }}
          >
            {item.action.label}
          </button>
        ) : null}
      </div>
      <button type="button" className="ui-toast__close" aria-label="Закрыть уведомление" onClick={() => onDismiss(item.id)}>
        <X size={16} weight="bold" aria-hidden="true" />
      </button>
    </div>
  );
}

/**
 * Провайдер уведомлений (тостов). Разместите один раз в корне приложения,
 * затем вызывайте useToast() в любом компоненте.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastRecord[]>([]);
  const counter = useRef(0);

  const dismiss = useCallback((id?: string) => {
    setItems((prev) =>
      prev.map((item) => (id === undefined || item.id === id ? (item.open ? { ...item, open: false } : item) : item)),
    );
  }, []);

  const remove = useCallback((id: string) => {
    setItems((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const toast = useCallback((options: ToastOptions): string => {
    counter.current += 1;
    const id = `toast-${Date.now()}-${counter.current}`;
    const tone: ToastTone = options.tone ?? 'neutral';
    const record: ToastRecord = {
      ...options,
      id,
      tone,
      duration: options.duration ?? (tone === 'critical' ? 8000 : 5000),
      open: true,
    };
    setItems((prev) => [...prev.slice(-4), record]);
    return id;
  }, []);

  // toast — вызываемая функция с методами .success / .error / .info / .warning / .dismiss
  const toastFn = useMemo<ToastFn>(() => {
    const fn = ((options: ToastOptions) => toast(options)) as ToastFn;
    fn.success = (title, description) => toast({ title, description, tone: 'positive' });
    fn.error = (title, description) => toast({ title, description, tone: 'critical' });
    fn.info = (title, description) => toast({ title, description, tone: 'neutral' });
    fn.warning = (title, description) => toast({ title, description, tone: 'warning' });
    fn.dismiss = dismiss;
    return fn;
  }, [toast, dismiss]);

  const api = useMemo<ToastApi>(
    () => ({
      toast: toastFn,
      success: toastFn.success,
      error: toastFn.error,
      info: toastFn.info,
      warning: toastFn.warning,
      dismiss,
    }),
    [toastFn, dismiss],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      {typeof document !== 'undefined'
        ? createPortal(
            <div className="ui-toast-viewport" aria-live="polite" aria-relevant="additions text">
              {items.map((item) => (
                <ToastCard key={item.id} item={item} onDismiss={dismiss} onRemove={remove} />
              ))}
            </div>,
            document.body,
          )
        : null}
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error('useToast должен использоваться внутри <ToastProvider>');
  }
  return ctx;
}
