import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import {
  CheckCircle,
  Copy,
  Key,
  Plus,
  Prohibit,
  WarningCircle,
} from '@phosphor-icons/react';
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Input,
  Modal,
  Skeleton,
  Table,
} from '../../components/ui';
import type { TableColumn } from '../../components/ui';
import { useToast } from '../../components/ui/Toast';
import { api } from '../../api/client';
import type {
  ApiTokenItem,
  ApiTokensResponse,
  ApiTokenUsageItem,
} from '../../api/types';
import { useFormDraft } from '../../utils/useFormDraft';
import { formatMoscowDateTime } from '../../utils/ui';

interface CreateTokenResponse {
  token: string;
  item: ApiTokenItem;
  message: string;
}

interface CreateTokenModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (res: CreateTokenResponse) => void;
}

function CreateTokenModal({ open, onClose, onCreated }: CreateTokenModalProps) {
  const draft = useFormDraft('token-create', { name: '' });
  const [error, setError] = useState<string | undefined>(undefined);
  const [touched, setTouched] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setError(undefined);
      setTouched(false);
      setServerError(null);
    }
  }, [open]);

  const validate = (value: string): string | undefined => {
    if (value.trim().length < 2) return 'Укажите название токена — минимум 2 символа, например «BI-дашборд».';
    return undefined;
  };

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    setTouched(true);
    const err = validate(draft.value.name);
    setError(err);
    if (err) return;
    setSubmitting(true);
    setServerError(null);
    try {
      const res = await api.post<CreateTokenResponse>('/api/api-tokens', { name: draft.value.name.trim() });
      draft.clearDraft();
      draft.reset();
      onCreated(res);
    } catch (e) {
      setServerError((e as Error).message || 'Не удалось создать токен');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Создать API-токен"
      description="Токен даёт read-only доступ к API /v1: агрегированные отчёты, срезы, выводы и недельная динамика. Сырые данные через API недоступны."
      size="S"
      closeOnOverlay={!submitting}
      footer={
        <>
          <Button variant="secondary" size="M" onClick={onClose} disabled={submitting}>
            Отмена
          </Button>
          <Button
            variant="primary"
            size="M"
            type="submit"
            form="create-token-form"
            loading={submitting}
            iconLeft={<Key size={18} weight="bold" />}
          >
            Создать токен
          </Button>
        </>
      }
    >
      <form id="create-token-form" className="inline-form" onSubmit={submit} noValidate>
        {draft.draft ? (
          <div className="draft-banner" role="status">
            <span>Найден черновик названия токена. Восстановить?</span>
            <span className="row-wrap">
              <Button size="XS" variant="soft" onClick={draft.restoreDraft}>
                Восстановить
              </Button>
              <Button size="XS" variant="ghost" onClick={draft.discardDraft}>
                Удалить
              </Button>
            </span>
          </div>
        ) : null}
        <Input
          label="Название токена"
          placeholder="Например, BI-дашборд продаж"
          value={draft.value.name}
          onChange={(e) => {
            draft.update('name', e.target.value);
            if (touched) setError(validate(e.target.value));
            setServerError(null);
          }}
          onBlur={() => {
            setTouched(true);
            setError(validate(draft.value.name));
          }}
          error={error}
          hint="Название нужно, чтобы понимать, какая система использует токен."
          fluid
          size="M"
          autoFocus
        />
        {serverError ? (
          <p className="form-error" role="alert">
            {serverError}
          </p>
        ) : null}
      </form>
    </Modal>
  );
}

interface TokenRevealModalProps {
  data: { token: string; name: string } | null;
  onClose: () => void;
}

function TokenRevealModal({ data, onClose }: TokenRevealModalProps) {
  const { toast } = useToast();

  const copy = async () => {
    if (!data) return;
    try {
      await navigator.clipboard.writeText(data.token);
      toast.success('Токен скопирован', 'Вставьте его в защищённое хранилище секретов.');
    } catch {
      toast.error('Не удалось скопировать автоматически', 'Выделите токен и скопируйте вручную.');
    }
  };

  return (
    <Modal
      open={Boolean(data)}
      onClose={onClose}
      title="Токен создан"
      description={data ? `Токен «${data.name}» готов к использованию.` : undefined}
      size="M"
      footer={
        <Button variant="primary" size="M" onClick={onClose} iconLeft={<CheckCircle size={18} weight="bold" />}>
          Я сохранил токен
        </Button>
      }
    >
      {data ? (
        <div className="token-reveal">
          <div className="confirm-check">
            <WarningCircle size={20} weight="fill" aria-hidden="true" />
            <span>
              Скопируйте токен сейчас. В базе хранится только его хеш — повторно показать токен невозможно.
              Если потеряете, отзовите его и создайте новый.
            </span>
          </div>
          <code className="token-reveal__value" aria-label="Значение API-токена">
            {data.token}
          </code>
          <div className="token-reveal__actions">
            <Button variant="secondary" size="M" iconLeft={<Copy size={18} weight="bold" />} onClick={copy}>
              Скопировать
            </Button>
          </div>
        </div>
      ) : null}
    </Modal>
  );
}

export function TokensTab() {
  const { toast } = useToast();
  const [data, setData] = useState<ApiTokensResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [revealed, setRevealed] = useState<{ token: string; name: string } | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<ApiTokenItem | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  const loadTokens = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<ApiTokensResponse>('/api/api-tokens');
      setData(res);
    } catch (err) {
      setError((err as Error).message || 'Не удалось загрузить API-токены');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTokens();
  }, [loadTokens, reloadTick]);

  const handleCreated = (res: CreateTokenResponse) => {
    setCreateOpen(false);
    setRevealed({ token: res.token, name: res.item.name });
    setReloadTick((v) => v + 1);
  };

  const handleRevoke = async () => {
    if (!revokeTarget) return;
    setRevoking(true);
    try {
      await api.delete(`/api/api-tokens/${revokeTarget.id}`);
      toast.success('Токен отозван', `Запросы с токеном «${revokeTarget.name}» больше не принимаются.`);
      setRevokeTarget(null);
      setReloadTick((v) => v + 1);
    } catch (err) {
      toast.error('Не удалось отозвать токен', (err as Error).message);
    } finally {
      setRevoking(false);
    }
  };

  const tokenColumns = useMemo<Array<TableColumn<ApiTokenItem>>>(() => [
    {
      key: 'name',
      header: 'Токен',
      render: (token) => (
        <span className="campaign-cell">
          <span>
            <span className="campaign-cell__name">{token.name}</span>
            <span className="campaign-cell__id">
              <code className="inline-code">{token.token_prefix}</code>
            </span>
          </span>
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Статус',
      render: (token) => (
        <Badge tone={token.is_active ? 'positive' : 'neutral'} size="S">
          {token.is_active ? 'Активен' : 'Отозван'}
        </Badge>
      ),
    },
    {
      key: 'created_at',
      header: 'Создан',
      render: (token) => (
        <span className="cell-value cell-value--left">
          <span className="cell-value__main">{formatMoscowDateTime(token.created_at)}</span>
          {token.created_by ? <span className="cell-value__delta">{token.created_by}</span> : null}
        </span>
      ),
    },
    {
      key: 'last_used_at',
      header: 'Последнее использование',
      render: (token) => (
        <span className="tabular">{token.last_used_at ? formatMoscowDateTime(token.last_used_at) : 'не использовался'}</span>
      ),
    },
    {
      key: 'request_count',
      header: 'Запросов',
      align: 'right',
      render: (token) => <span className="tabular">{token.request_count}</span>,
    },
    {
      key: 'actions',
      header: 'Действия',
      align: 'right',
      render: (token) =>
        token.is_active ? (
          <Button
            variant="danger"
            size="S"
            iconLeft={<Prohibit size={16} weight="bold" />}
            onClick={() => setRevokeTarget(token)}
          >
            Отозвать
          </Button>
        ) : (
          <span className="cell-value__delta">отозван {token.revoked_at ? formatMoscowDateTime(token.revoked_at) : ''}</span>
        ),
    },
  ], []);

  const usageColumns = useMemo<Array<TableColumn<ApiTokenUsageItem>>>(() => [
    {
      key: 'created_at',
      header: 'Время',
      render: (u) => <span className="tabular">{formatMoscowDateTime(u.created_at)}</span>,
    },
    {
      key: 'token_name',
      header: 'Токен',
      render: (u) => u.token_name,
    },
    {
      key: 'request',
      header: 'Запрос',
      render: (u) => (
        <code className="inline-code">
          {u.method} {u.path}
        </code>
      ),
    },
    {
      key: 'status_code',
      header: 'Код ответа',
      align: 'right',
      render: (u) => (
        <Badge tone={u.status_code < 400 ? 'positive' : u.status_code === 429 || u.status_code === 401 ? 'warning' : 'critical'} size="S">
          {u.status_code}
        </Badge>
      ),
    },
  ], []);

  return (
    <div className="settings-block">
      <div className="section-head">
        <div>
          <h2 className="section-head__title">API-токены</h2>
          <p className="section-head__sub">
            Внешние системы и BI получают агрегированные отчёты, срезы, выводы и недельную динамику через read-only
            API <code className="inline-code">/v1</code> по заголовку{' '}
            <code className="inline-code">Authorization: Bearer &lt;token&gt;</code>. В базе хранится только хеш
            токена.
          </p>
        </div>
        <div className="section-head__actions">
          <Button
            variant="primary"
            size="M"
            iconLeft={<Plus size={18} weight="bold" />}
            onClick={() => setCreateOpen(true)}
          >
            Создать токен
          </Button>
        </div>
      </div>

      <p className="reports-note">
        Пример запроса: <code className="inline-code">curl -H "Authorization: Bearer &lt;token&gt;" {window.location.origin}/v1/reports/campaigns</code>.
        Лимит — {data?.rate_limit_per_minute ?? 120} запросов в минуту на токен. Полное описание эндпоинтов — в{' '}
        <a className="text-link" href="/docs" target="_blank" rel="noreferrer">
          OpenAPI-документации
        </a>
        . Токены не отзываются автоматически — отзывайте вручную при увольнении сотрудника или смене системы.
      </p>

      {error ? (
        <Card variant="surface" padding="md">
          <ErrorState title="Не удалось загрузить API-токены" message={error} onRetry={() => setReloadTick((v) => v + 1)} />
        </Card>
      ) : (
        <>
          <div className="table-card">
            {loading && !data ? (
              <div className="stack stack--sm" aria-busy="true">
                <Skeleton width="100%" height={48} radius="var(--radius-md)" />
                <Skeleton width="100%" height={48} radius="var(--radius-md)" />
              </div>
            ) : (
              <Table<ApiTokenItem>
                columns={tokenColumns}
                data={data?.tokens ?? []}
                rowKey={(t) => String(t.id)}
                loading={loading}
                dense
                ariaLabel="API-токены"
                empty={
                  <EmptyState
                    icon={<Key size={28} weight="regular" />}
                    title="API-токенов пока нет"
                    description="Создайте токен, чтобы внешние системы (BI, внутренние сервисы) могли читать агрегированные отчёты, срезы, выводы и недельную динамику через /v1."
                    action={
                      <Button variant="primary" size="M" iconLeft={<Plus size={18} weight="bold" />} onClick={() => setCreateOpen(true)}>
                        Создать токен
                      </Button>
                    }
                  />
                }
              />
            )}
          </div>

          <div className="table-card">
            <div className="section-head" style={{ marginBottom: 0 }}>
              <div>
                <h3 className="section-head__title" style={{ fontSize: 'var(--text-lg)' }}>
                  Журнал использования
                </h3>
                <p className="section-head__sub">Последние 30 запросов к публичному API</p>
              </div>
            </div>
            <Table<ApiTokenUsageItem>
              columns={usageColumns}
              data={data?.usage ?? []}
              rowKey={(u) => String(u.id)}
              loading={loading && !data}
              dense
              ariaLabel="Журнал использования API-токенов"
              empty={
                <EmptyState
                  size="S"
                  icon={<Key size={24} weight="regular" />}
                  title="Запросов ещё не было"
                  description="Как только внешняя система обратится к /v1 с токеном, здесь появится запись: время, метод, путь и код ответа."
                />
              }
            />
          </div>
        </>
      )}

      {createOpen ? (
        <CreateTokenModal open={createOpen} onClose={() => setCreateOpen(false)} onCreated={handleCreated} />
      ) : null}
      <TokenRevealModal data={revealed} onClose={() => setRevealed(null)} />
      <ConfirmDialog
        open={Boolean(revokeTarget)}
        onClose={() => {
          if (!revoking) setRevokeTarget(null);
        }}
        onConfirm={handleRevoke}
        title="Отозвать API-токен?"
        description={
          revokeTarget
            ? `Токен «${revokeTarget.name}» (${revokeTarget.token_prefix}) перестанет работать сразу. Все системы, использующие его, начнут получать 401. Это действие нельзя отменить.`
            : undefined
        }
        confirmLabel="Отозвать токен"
        tone="danger"
        loading={revoking}
      />
    </div>
  );
}
