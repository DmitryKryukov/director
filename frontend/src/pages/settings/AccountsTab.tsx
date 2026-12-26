import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowClockwise,
  CheckCircle,
  Clock,
  CloudArrowDown,
  Key,
  Plus,
  Plugs,
  Prohibit,
  WarningCircle,
} from '@phosphor-icons/react';
import {
  Badge,
  Button,
  Card,
  Checkbox,
  ConfirmDialog,
  DateRangeField,
  EmptyState,
  ErrorState,
  Modal,
  ProgressBar,
  Skeleton,
  Table,
} from '../../components/ui';
import type { TableColumn } from '../../components/ui';
import { useToast } from '../../components/ui/Toast';
import { api } from '../../api/client';
import type {
  AccountsResponse,
  SyncRun,
  SyncStatusResponse,
} from '../../api/types';
import { useMeta } from '../../hooks/useMeta';
import { useFormDraft } from '../../utils/useFormDraft';
import { JOB_LABELS, STATUS_LABELS, formatMoscowDateTime } from '../../utils/ui';

function shiftIso(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return dt.toISOString().slice(0, 10);
}

function statusTone(status: string): 'positive' | 'critical' | 'accent' | 'warning' | 'neutral' {
  if (status === 'success') return 'positive';
  if (status === 'failed') return 'critical';
  if (status === 'running') return 'accent';
  if (status === 'queued') return 'warning';
  return 'neutral';
}

function RunStatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={statusTone(status)} size="S">
      {STATUS_LABELS[status] ?? status}
    </Badge>
  );
}

interface ManualSyncModalProps {
  open: boolean;
  meta: ReturnType<typeof useMeta>['meta'];
  onClose: () => void;
  onStarted: (run: SyncRun) => void;
}

function ManualSyncModal({ open, meta, onClose, onStarted }: ManualSyncModalProps) {
  const { toast } = useToast();
  const maxDate = meta?.max_date ?? '';
  const minDate = meta?.min_date ?? '';
  const initial = useMemo(() => {
    const to = maxDate;
    const from = to ? shiftIso(to, -13) : '';
    return { from, to };
  }, [maxDate]);
  const draft = useFormDraft('sync-manual', initial);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);

  useEffect(() => {
    setError(null);
    setTouched(false);
  }, [open]);

  const rangeError = useMemo(() => {
    const { from, to } = draft.value;
    if (!from || !to) return 'Выберите обе даты периода обновления.';
    if (from > to) return 'Дата начала позже даты окончания — поменяйте даты местами.';
    if (minDate && from < minDate) return `Доступны данные с ${minDate.split('-').reverse().join('.')}.`;
    if (maxDate && to > maxDate) return 'Сегодняшний день не включается: выберите окончание не позже вчерашнего дня.';
    return null;
  }, [draft.value, minDate, maxDate]);

  const submit = async () => {
    setTouched(true);
    if (rangeError) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.post<{ run: SyncRun; message: string }>('/api/sync/manual', {
        date_from: draft.value.from,
        date_to: draft.value.to,
      });
      draft.clearDraft();
      toast.success('Синхронизация запущена', `Период: ${res.run.period_start} — ${res.run.period_end}`);
      onStarted(res.run);
      onClose();
    } catch (err) {
      setError((err as Error).message || 'Не удалось запустить синхронизацию');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Обновить данные за период"
      description="Синхронизация загрузит статистику Директа и Метрики за выбранный период, пересчитает витрины, выводы и недельную динамику. По умолчанию — последние 14 дней."
      size="M"
      footer={
        <>
          <Button variant="secondary" size="M" onClick={onClose} disabled={submitting}>
            Отмена
          </Button>
          <Button variant="primary" size="M" loading={submitting} onClick={submit} iconLeft={<ArrowClockwise size={18} weight="bold" />}>
            Запустить обновление
          </Button>
        </>
      }
    >
      <div className="inline-form">
        {draft.draft ? (
          <div className="draft-banner" role="status">
            <span>Найден черновик выбора периода. Восстановить?</span>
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
        <DateRangeField
          label="Период обновления"
          from={draft.value.from}
          to={draft.value.to}
          onChange={(next) => {
            draft.setValue({ from: next.from ?? '', to: next.to ?? '' });
            setError(null);
          }}
          min={minDate}
          max={maxDate}
          size="M"
          error={touched && rangeError ? rangeError : undefined}
          hint="Доступно не более 2 лет истории. Сегодняшний день не включается."
          fromLabel="С"
          toLabel="По"
        />
        <p className="form-hint">
          Пока идёт синхронизация, повторный запуск недоступен. Прогресс и этапы отображаются на этой странице.
        </p>
        {error ? (
          <p className="form-error" role="alert">
            {error}
          </p>
        ) : null}
      </div>
    </Modal>
  );
}

interface FullReloadModalProps {
  open: boolean;
  onClose: () => void;
  onStarted: (run: SyncRun) => void;
}

function FullReloadModal({ open, onClose, onStarted }: FullReloadModalProps) {
  const { toast } = useToast();
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setConfirmed(false);
      setError(null);
    }
  }, [open]);

  const submit = async () => {
    if (!confirmed) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.post<{ run: SyncRun; message: string }>('/api/sync/full', { confirm: true });
      toast.success('Полная перезагрузка запущена', 'История за 2 года будет загружена заново.');
      onStarted(res.run);
      onClose();
    } catch (err) {
      setError((err as Error).message || 'Не удалось запустить перезагрузку истории');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Перезагрузить историю за 2 года?"
      description="Это отдельное явное действие: данные за 730 дней будут загружены заново, витрины, выводы и недельная динамика пересчитаны."
      size="S"
      closeOnOverlay={!submitting}
      footer={
        <>
          <Button variant="secondary" size="M" onClick={onClose} disabled={submitting}>
            Отмена
          </Button>
          <Button
            variant="danger"
            size="M"
            loading={submitting}
            disabled={!confirmed}
            onClick={submit}
            iconLeft={<CloudArrowDown size={18} weight="bold" />}
          >
            Перезагрузить историю
          </Button>
        </>
      }
    >
      <div className="inline-form">
        <div className="confirm-check">
          <WarningCircle size={20} weight="fill" aria-hidden="true" />
          <span>
            Полная перезагрузка занимает больше времени, чем обычное обновление, и временно создаёт нагрузку на API
            Яндекса. Запускать её стоит только при явной необходимости.
          </span>
        </div>
        <Checkbox
          label="Понимаю, что данные за 2 года будут загружены заново"
          checked={confirmed}
          onChange={(event) => setConfirmed(event.target.checked)}
          disabled={submitting}
        />
        {error ? (
          <p className="form-error" role="alert">
            {error}
          </p>
        ) : null}
      </div>
    </Modal>
  );
}

export function AccountsTab() {
  const { toast } = useToast();
  const { meta } = useMeta();
  const [accountsData, setAccountsData] = useState<AccountsResponse | null>(null);
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [connectOpen, setConnectOpen] = useState(false);
  const [manualOpen, setManualOpen] = useState(false);
  const [fullOpen, setFullOpen] = useState(false);
  const [disconnectTarget, setDisconnectTarget] = useState<{ id: number; name: string } | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [oauthStarting, setOauthStarting] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const prevActiveRef = useRef<boolean | null>(null);

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const [accounts, status, runsRes] = await Promise.all([
        api.get<AccountsResponse>('/api/accounts'),
        api.get<SyncStatusResponse>('/api/sync/status'),
        api.get<{ runs: SyncRun[] }>('/api/sync/runs', { limit: 12 }),
      ]);
      setAccountsData(accounts);
      setSyncStatus(status);
      setRuns(runsRes.runs);
      prevActiveRef.current = status.active;
    } catch (err) {
      setError((err as Error).message || 'Не удалось загрузить настройки синхронизации');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll, reloadTick]);

  // Poll progress while a sync run is active.
  const active = Boolean(syncStatus?.active);
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(async () => {
      try {
        const status = await api.get<SyncStatusResponse>('/api/sync/status');
        setSyncStatus(status);
        if (!status.active) {
          const finished = status.last_run;
          if (finished?.status === 'success') {
            toast.success('Синхронизация завершена', `Этап: ${finished.stage}. Данные и выводы обновлены.`);
          } else if (finished?.status === 'failed') {
            toast.error('Синхронизация завершилась с ошибкой', finished.error_message || 'Проверьте журнал запусков.');
          }
          prevActiveRef.current = false;
          void loadAll(true);
        }
      } catch {
        /* transient network error — keep polling */
      }
    }, 1200);
    return () => window.clearInterval(timer);
  }, [active, loadAll, toast]);

  const startOAuth = async (provider: string) => {
    setOauthStarting(provider);
    try {
      const res = await api.get<{ authorize_url: string }>(`/api/oauth/${provider}/start`, {
        redirect_after: '/settings',
      });
      window.location.assign(res.authorize_url);
    } catch (err) {
      toast.error('Не удалось начать подключение', (err as Error).message);
      setOauthStarting(null);
    }
  };

  const handleDisconnect = async () => {
    if (!disconnectTarget) return;
    setDisconnecting(true);
    try {
      await api.delete(`/api/accounts/${disconnectTarget.id}`);
      toast.success('Аккаунт отключён', 'Сохранённые OAuth-токены удалены с сервера.');
      setDisconnectTarget(null);
      setReloadTick((v) => v + 1);
    } catch (err) {
      toast.error('Не удалось отключить аккаунт', (err as Error).message);
    } finally {
      setDisconnecting(false);
    }
  };

  const handleSyncStarted = (run: SyncRun) => {
    setSyncStatus((prev) => ({
      running: run,
      active: true,
      last_run: prev?.last_run ?? null,
      last_success: prev?.last_success ?? null,
      last_failed: prev?.last_failed ?? null,
      accounts: prev?.accounts ?? [],
      counters: prev?.counters ?? [],
      server_time: prev?.server_time ?? new Date().toISOString(),
    }));
    setReloadTick((v) => v + 1);
  };

  const running = syncStatus?.running ?? null;
  const lastSuccess = syncStatus?.last_success ?? null;
  const lastFailed = syncStatus?.last_failed ?? null;

  const accountNameById = useMemo(() => {
    const map: Record<number, string> = {};
    accountsData?.accounts.forEach((a) => {
      map[a.id] = a.name;
    });
    return map;
  }, [accountsData]);

  const runColumns = useMemo<Array<TableColumn<SyncRun>>>(() => [
    {
      key: 'job_type',
      header: 'Запуск',
      render: (run) => (
        <span className="campaign-cell">
          <span>
            <span className="campaign-cell__name">{JOB_LABELS[run.job_type] ?? run.job_type}</span>
            <span className="campaign-cell__id">#{run.id}</span>
          </span>
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Статус',
      render: (run) => <RunStatusBadge status={run.status} />,
    },
    {
      key: 'period',
      header: 'Период',
      render: (run) =>
        run.period_start && run.period_end ? (
          <span className="cell-value cell-value--left">
            <span className="cell-value__main">
              {run.period_start.split('-').reverse().join('.')} — {run.period_end.split('-').reverse().join('.')}
            </span>
          </span>
        ) : (
          '—'
        ),
    },
    {
      key: 'progress',
      header: 'Прогресс',
      align: 'right',
      render: (run) => <span className="tabular">{run.progress}%</span>,
    },
    {
      key: 'created_at',
      header: 'Создан / завершён',
      render: (run) => (
        <span className="cell-value cell-value--left">
          <span className="cell-value__main">{formatMoscowDateTime(run.created_at)}</span>
          <span className="cell-value__delta">{run.finished_at ? formatMoscowDateTime(run.finished_at) : 'ещё идёт'}</span>
        </span>
      ),
    },
    {
      key: 'attempts',
      header: 'Попытки',
      align: 'right',
      render: (run) => <span className="tabular">{run.attempts}</span>,
    },
    {
      key: 'error',
      header: 'Ошибка',
      render: (run) =>
        run.error_message ? (
          <span className="cell-value__delta cell-value__delta--bad" title={run.error_message}>
            {run.error_message.slice(0, 64)}
            {run.error_message.length > 64 ? '…' : ''}
          </span>
        ) : (
          <span className="cell-value__delta">—</span>
        ),
    },
  ], []);

  const steps = running?.details?.steps ?? [];

  return (
    <div className="settings-block">
      {error ? (
        <Card variant="surface" padding="md">
          <ErrorState title="Не удалось загрузить настройки" message={error} onRetry={() => setReloadTick((v) => v + 1)} />
        </Card>
      ) : null}

      {/* Connected accounts */}
      <section className="settings-section" aria-labelledby="accounts-title">
        <div className="section-head">
          <div>
            <h2 id="accounts-title" className="section-head__title">
              Подключённые аккаунты
            </h2>
            <p className="section-head__sub">
              Директ и Метрика подключаются через Яндекс OAuth. Токены хранятся на сервере в зашифрованном виде
              и никогда не отображаются в интерфейсе.
            </p>
          </div>
          <div className="section-head__actions">
            <Button
              variant="primary"
              size="M"
              iconLeft={<Plus size={18} weight="bold" />}
              onClick={() => setConnectOpen(true)}
            >
              Подключить Яндекс
            </Button>
          </div>
        </div>

        {loading && !accountsData ? (
          <div className="settings-grid" aria-busy="true">
            <Card variant="surface" padding="md">
              <Skeleton width="50%" height={24} />
              <div style={{ marginTop: 12 }}>
                <Skeleton width="80%" height={18} />
              </div>
            </Card>
            <Card variant="surface" padding="md">
              <Skeleton width="50%" height={24} />
              <div style={{ marginTop: 12 }}>
                <Skeleton width="80%" height={18} />
              </div>
            </Card>
          </div>
        ) : accountsData && accountsData.accounts.length === 0 ? (
          <Card variant="surface" padding="md">
            <EmptyState
              icon={<Plugs size={28} weight="regular" />}
              title="Аккаунты не подключены"
              description="Нажмите «Подключить Яндекс», чтобы авторизовать аккаунт Директа и счётчик Метрики. После подключения автоматически загрузится история за 2 года."
              action={
                <Button variant="primary" size="M" onClick={() => setConnectOpen(true)}>
                  Подключить Яндекс
                </Button>
              }
            />
          </Card>
        ) : accountsData ? (
          <div className="settings-grid">
            {accountsData.accounts.map((account) => (
              <Card key={account.id} variant="surface" padding="md" className="account-card">
                <div className="account-card__head">
                  <div>
                    <h3 className="account-card__title">{account.name}</h3>
                    <p className="account-card__meta">
                      Логин: {account.login || '—'} · ID: {account.external_id} · Валюта: {account.currency}
                    </p>
                  </div>
                  <Badge tone={account.status === 'active' ? 'positive' : 'warning'} size="S">
                    {account.status === 'active' ? 'Активен' : account.status}
                  </Badge>
                </div>
                <p className="account-card__meta">
                  Последняя синхронизация:{' '}
                  {account.last_synced_at ? formatMoscowDateTime(account.last_synced_at) : 'ещё не выполнялась'}
                </p>
                <div className="account-card__actions">
                  <Badge tone="neutral" size="S" icon={<Key size={14} weight="regular" />}>
                    OAuth-токены на сервере
                  </Badge>
                  <Button
                    variant="danger"
                    size="S"
                    iconLeft={<Prohibit size={16} weight="bold" />}
                    onClick={() => setDisconnectTarget({ id: account.id, name: account.name })}
                  >
                    Отключить
                  </Button>
                </div>
              </Card>
            ))}
          </div>
        ) : null}

        {accountsData ? (
          <div className="settings-grid">
            {accountsData.counters.length > 0 ? (
              accountsData.counters.map((counter) => (
                <Card key={`counter-${counter.id}`} variant="soft" padding="md" className="account-card">
                  <div className="account-card__head">
                    <div>
                      <h3 className="account-card__title">{counter.name}</h3>
                      <p className="account-card__meta">
                        Счётчик Метрики №{counter.external_id} · {counter.site || 'сайт не указан'}
                      </p>
                    </div>
                    <Badge tone="positive" size="S">
                      Метрика
                    </Badge>
                  </div>
                  <p className="account-card__meta">
                    Привязан к аккаунту: {counter.linked_account_id ? accountNameById[counter.linked_account_id] ?? `#${counter.linked_account_id}` : 'не привязан'}
                    <br />
                    Последняя синхронизация: {counter.last_synced_at ? formatMoscowDateTime(counter.last_synced_at) : '—'}
                  </p>
                </Card>
              ))
            ) : (
              <Card variant="soft" padding="md">
                <p className="soft-panel__title">Счётчики Метрики</p>
                <p className="soft-panel__text">
                  Счётчики Метрики не подключены. Подключите Метрику через OAuth, чтобы видеть визиты, поведение,
                  целевых посетителей и выручку.
                </p>
              </Card>
            )}
          </div>
        ) : null}
      </section>

      {/* Synchronization */}
      <section className="settings-section" aria-labelledby="sync-title">
        <div className="section-head">
          <div>
            <h2 id="sync-title" className="section-head__title">
              Синхронизация
            </h2>
            <p className="section-head__sub">
              Автообновление — ежедневно в 00:00 по Москве. Ручное обновление по умолчанию охватывает последние
              14 дней. Полная перезагрузка истории за 2 года — отдельное действие с подтверждением.
            </p>
          </div>
        </div>

        <Card variant="surface" padding="md" className="sync-status-card">
          {loading && !syncStatus ? (
            <>
              <Skeleton width="35%" height={24} />
              <Skeleton width="100%" height={48} radius="var(--radius-md)" />
              <Skeleton width="60%" height={18} />
            </>
          ) : syncStatus ? (
            <>
              <div className="sync-status-grid">
                <div className="sync-stat">
                  <span className="sync-stat__label">Последняя успешная синхронизация</span>
                  <span className="sync-stat__value">
                    {lastSuccess?.finished_at ? formatMoscowDateTime(lastSuccess.finished_at) : '—'}
                  </span>
                  <span className="sync-stat__hint">
                    {lastSuccess
                      ? `${JOB_LABELS[lastSuccess.job_type] ?? lastSuccess.job_type} · период ${lastSuccess.period_start?.split('-').reverse().join('.')} — ${lastSuccess.period_end?.split('-').reverse().join('.')}`
                      : 'Синхронизация ещё не запускалась'}
                  </span>
                </div>
                <div className="sync-stat">
                  <span className="sync-stat__label">Расписание</span>
                  <span className="sync-stat__value">Ежедневно, 00:00 МСК</span>
                  <span className="sync-stat__hint">Часовой пояс Europe/Moscow · последние 14 дней</span>
                </div>
                <div className="sync-stat">
                  <span className="sync-stat__label">Аккаунты и счётчики</span>
                  <span className="sync-stat__value">
                    {syncStatus.accounts.length} акк. · {syncStatus.counters.length} счётч.
                  </span>
                  <span className="sync-stat__hint">
                    Последняя синхронизация аккаунта:{' '}
                    {syncStatus.accounts[0]?.last_synced_at
                      ? formatMoscowDateTime(syncStatus.accounts[0].last_synced_at)
                      : '—'}
                  </span>
                </div>
              </div>

              {active && running ? (
                <div className="stack stack--sm">
                  <ProgressBar
                    value={running.progress}
                    label={`${JOB_LABELS[running.job_type] ?? running.job_type}: ${running.stage}`}
                    showValue
                    tone="accent"
                  />
                  {steps.length > 0 ? (
                    <ul className="sync-steps" aria-label="Этапы синхронизации">
                      {steps.map((step) => {
                        const done = step.progress <= running.progress && step.status !== 'running' && step.status !== 'failed';
                        const current = step.progress === running.progress || step.status === 'running';
                        const failed = step.status === 'failed';
                        return (
                          <li
                            key={step.key}
                            className={`sync-step${current ? ' sync-step--running' : ''}${failed ? ' sync-step--failed' : ''}`}
                          >
                            {done ? (
                              <CheckCircle size={16} weight="fill" aria-hidden="true" />
                            ) : failed ? (
                              <WarningCircle size={16} weight="fill" aria-hidden="true" />
                            ) : (
                              <Clock size={16} weight={current ? 'fill' : 'regular'} aria-hidden="true" />
                            )}
                            <span>{step.label}</span>
                            {current ? <Badge tone="accent" size="S">сейчас</Badge> : null}
                          </li>
                        );
                      })}
                    </ul>
                  ) : null}
                  <p className="chart-legend-note">
                    Запуск #{running.id} · попытка {running.attempts || 1}. Параллельный запуск заблокирован до завершения.
                  </p>
                </div>
              ) : null}

              {active ? (
                <p className="reports-note" role="status">
                  Синхронизация уже выполняется. Кнопки ручного обновления и полной перезагрузки недоступны до её
                  завершения.
                </p>
              ) : null}

              {lastFailed && !active ? (
                <div className="sync-error" role="alert">
                  <strong>Последняя попытка завершилась с ошибкой ({formatMoscowDateTime(lastFailed.finished_at)}):</strong>{' '}
                  {lastFailed.error_message || 'неизвестная ошибка'}
                </div>
              ) : null}

              <div className="sync-actions">
                <Button
                  variant="primary"
                  size="M"
                  iconLeft={<ArrowClockwise size={18} weight="bold" />}
                  onClick={() => setManualOpen(true)}
                  disabled={active}
                  title={active ? 'Дождитесь завершения текущей синхронизации' : undefined}
                >
                  Обновить данные
                </Button>
                <Button
                  variant="secondary"
                  size="M"
                  iconLeft={<CloudArrowDown size={18} weight="bold" />}
                  onClick={() => setFullOpen(true)}
                  disabled={active}
                  title={active ? 'Дождитесь завершения текущей синхронизации' : undefined}
                >
                  Перезагрузить историю за 2 года
                </Button>
              </div>
            </>
          ) : null}
        </Card>

        <div className="table-card">
          <div className="section-head" style={{ marginBottom: 0 }}>
            <div>
              <h3 className="section-head__title" style={{ fontSize: 'var(--text-lg)' }}>
                Журнал запусков
              </h3>
            </div>
            <Button
              variant="ghost"
              size="S"
              iconLeft={<ArrowClockwise size={16} weight="bold" />}
              onClick={() => setReloadTick((v) => v + 1)}
            >
              Обновить список
            </Button>
          </div>
          <Table<SyncRun>
            columns={runColumns}
            data={runs}
            rowKey={(run) => String(run.id)}
            loading={loading && runs.length === 0}
            dense
            ariaLabel="Журнал запусков синхронизации"
            empty={
              <EmptyState
                size="S"
                title="Запусков пока не было"
                description="После первого обновления здесь появится история запусков: статус, прогресс, период и ошибки."
              />
            }
          />
        </div>
      </section>

      <Modal
        open={connectOpen}
        onClose={() => setConnectOpen(false)}
        title="Подключить Яндекс"
        description="OAuth-авторизация открывает доступ к API Директа и Метрики. Права — только чтение."
        size="M"
        footer={
          <Button variant="secondary" size="M" onClick={() => setConnectOpen(false)}>
            Закрыть
          </Button>
        }
      >
        {accountsData?.oauth.configured ? (
          <div className="inline-form">
            <p className="form-hint">Выберите сервис, для которого хотите авторизовать аккаунт:</p>
            <div className="row-wrap">
              <Button
                variant="primary"
                size="M"
                loading={oauthStarting === 'direct'}
                onClick={() => startOAuth('direct')}
              >
                Яндекс Директ
              </Button>
              <Button
                variant="secondary"
                size="M"
                loading={oauthStarting === 'metrica'}
                onClick={() => startOAuth('metrica')}
              >
                Яндекс Метрика
              </Button>
            </div>
            <p className="form-hint">
              После подтверждения на стороне Яндекса вы вернётесь в настройки. Список логинов Директа и счётчиков
              Метрики определится автоматически, токены будут сохранены на сервере в зашифрованном виде.
            </p>
          </div>
        ) : (
          <div className="inline-form">
            <div className="soft-panel">
              <p className="soft-panel__title">Сейчас включён демо-режим</p>
              <p className="soft-panel__text">
                OAuth-приложение Яндекса не настроено: задайте <code className="inline-code">YANDEX_CLIENT_ID</code> и{' '}
                <code className="inline-code">YANDEX_CLIENT_SECRET</code> в окружении backend и перезапустите сервис.
                В демо-режиме используется подключённый демонстрационный аккаунт с историей за 2 года.
              </p>
            </div>
            <p className="form-hint">
              Кнопка «Подключить Яндекс» станет активной для реальной авторизации сразу после настройки OAuth.
            </p>
          </div>
        )}
      </Modal>

      {manualOpen ? (
        <ManualSyncModal
          open={manualOpen}
          meta={meta}
          onClose={() => setManualOpen(false)}
          onStarted={handleSyncStarted}
        />
      ) : null}

      {fullOpen ? (
        <FullReloadModal open={fullOpen} onClose={() => setFullOpen(false)} onStarted={handleSyncStarted} />
      ) : null}

      <ConfirmDialog
        open={Boolean(disconnectTarget)}
        onClose={() => {
          if (!disconnecting) setDisconnectTarget(null);
        }}
        onConfirm={handleDisconnect}
        title="Отключить аккаунт?"
        description={
          disconnectTarget
            ? `Аккаунт «${disconnectTarget.name}» и связанные счётчики Метрики будут отключены. Сохранённые OAuth-токены удалятся с сервера, история статистики останется в базе до повторного подключения.`
            : undefined
        }
        confirmLabel="Отключить"
        tone="danger"
        loading={disconnecting}
      />
    </div>
  );
}
