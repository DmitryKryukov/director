import { useCallback, useEffect, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';

/* ==========================================================================
   useFormDraft — автосохранение черновика формы в localStorage.

   Значения сохраняются по мере ввода (с небольшой задержкой). При следующем
   открытии формы хук не подменяет данные молча, а возвращает найденный
   черновик (draft + draftSavedAt), чтобы интерфейс мог предложить
   «Восстановить черновик» / «Начать заново».
   ========================================================================== */

const STORAGE_PREFIX = 'director:form-draft:';

interface DraftEnvelope<T> {
  v: 1;
  value: T;
  savedAt: number;
}

export interface UseFormDraftOptions {
  /** Задержка автосохранения, мс (по умолчанию 300) */
  debounceMs?: number;
}

export interface UseFormDraftResult<T> {
  /** Текущие значения формы */
  value: T;
  setValue: Dispatch<SetStateAction<T>>;
  /** Изменить одно поле: update('title', 'Новое название') */
  update: <K extends keyof T>(field: K, fieldValue: T[K]) => void;
  /** Сбросить форму к начальным значениям и удалить черновик */
  reset: () => void;
  /** Черновик из localStorage, найденный при открытии (если отличается от initial) */
  draft: T | null;
  /** Когда был сохранён найденный черновик (timestamp) */
  draftSavedAt: number | null;
  /** Применить черновик к форме */
  restoreDraft: () => void;
  /** Удалить черновик и скрыть предложение восстановления */
  discardDraft: () => void;
  /** Очистить сохранённый черновик (например, после успешной отправки); значения формы не меняются */
  clearDraft: () => void;
  /** Время последнего автосохранения в текущей сессии */
  savedAt: number | null;
}

function getStorage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    return window.localStorage;
  } catch {
    return null;
  }
}

function readDraft<T>(storageKey: string): DraftEnvelope<T> | null {
  const storage = getStorage();
  if (!storage) return null;
  try {
    const raw = storage.getItem(storageKey);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as DraftEnvelope<T>;
    if (!parsed || typeof parsed !== 'object' || !('value' in parsed)) return null;
    return {
      v: 1,
      value: parsed.value,
      savedAt: typeof parsed.savedAt === 'number' ? parsed.savedAt : Date.now(),
    };
  } catch {
    return null;
  }
}

function removeKey(storageKey: string): void {
  const storage = getStorage();
  if (!storage) return;
  try {
    storage.removeItem(storageKey);
  } catch {
    /* хранилище недоступно — игнорируем */
  }
}

function writeDraft<T>(storageKey: string, value: T, savedAt: number): void {
  const storage = getStorage();
  if (!storage) return;
  try {
    const envelope: DraftEnvelope<T> = { v: 1, value, savedAt };
    storage.setItem(storageKey, JSON.stringify(envelope));
  } catch {
    /* переполнение квоты или приватный режим — игнорируем */
  }
}

export function useFormDraft<T>(
  key: string,
  initialValue: T,
  options: UseFormDraftOptions = {},
): UseFormDraftResult<T> {
  const { debounceMs = 300 } = options;
  const storageKey = `${STORAGE_PREFIX}${key}`;

  const initialRef = useRef(initialValue);
  initialRef.current = initialValue;

  const [value, setValue] = useState<T>(initialValue);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [draftState, setDraftState] = useState<{ value: T; savedAt: number } | null>(() => {
    const stored = readDraft<T>(storageKey);
    if (!stored) return null;
    try {
      if (JSON.stringify(stored.value) === JSON.stringify(initialRef.current)) return null;
    } catch {
      return null;
    }
    return { value: stored.value, savedAt: stored.savedAt };
  });

  const isFirstRun = useRef(true);

  useEffect(() => {
    if (isFirstRun.current) {
      isFirstRun.current = false;
      return;
    }

    const valueJson = JSON.stringify(value);
    const initialJson = JSON.stringify(initialRef.current);

    if (valueJson === initialJson) {
      // Форма вернулась к исходному состоянию — черновик больше не нужен.
      removeKey(storageKey);
      setSavedAt(null);
      return;
    }

    const timer = window.setTimeout(() => {
      const now = Date.now();
      writeDraft(storageKey, value, now);
      setSavedAt(now);
    }, debounceMs);

    return () => window.clearTimeout(timer);
  }, [value, debounceMs, storageKey]);

  const update = useCallback(<K extends keyof T>(field: K, fieldValue: T[K]) => {
    setValue((prev) => ({ ...prev, [field]: fieldValue }));
  }, []);

  const reset = useCallback(() => {
    setValue(initialRef.current);
    removeKey(storageKey);
    setSavedAt(null);
    setDraftState(null);
  }, [storageKey]);

  const restoreDraft = useCallback(() => {
    if (draftState) setValue(draftState.value);
    setDraftState(null);
  }, [draftState]);

  const discardDraft = useCallback(() => {
    removeKey(storageKey);
    setSavedAt(null);
    setDraftState(null);
  }, [storageKey]);

  const clearDraft = useCallback(() => {
    removeKey(storageKey);
    setSavedAt(null);
    setDraftState(null);
  }, [storageKey]);

  return {
    value,
    setValue,
    update,
    reset,
    draft: draftState ? draftState.value : null,
    draftSavedAt: draftState ? draftState.savedAt : null,
    restoreDraft,
    discardDraft,
    clearDraft,
    savedAt,
  };
}
