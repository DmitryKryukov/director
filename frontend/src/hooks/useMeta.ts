import { useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';
import type { MetaResponse } from '../api/types';

let metaCache: MetaResponse | null = null;
let metaPromise: Promise<MetaResponse> | null = null;

function loadMeta(): Promise<MetaResponse> {
  if (!metaPromise) {
    metaPromise = api
      .get<MetaResponse>('/api/meta')
      .then((data) => {
        metaCache = data;
        return data;
      })
      .finally(() => {
        metaPromise = null;
      });
  }
  return metaPromise;
}

export function clearMetaCache() {
  metaCache = null;
}

export function useMeta() {
  const [meta, setMeta] = useState<MetaResponse | null>(metaCache);
  const [loading, setLoading] = useState(!metaCache);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await loadMeta();
      setMeta(data);
    } catch (err) {
      setError((err as Error).message || 'Не удалось загрузить справочники');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!metaCache) void reload();
  }, [reload]);

  return { meta, loading, error, reload };
}
