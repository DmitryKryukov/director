import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import {
  CheckCircle,
  DotsThreeVertical,
  Key,
  ShieldCheck,
  Trash,
  User as UserIcon,
  UserPlus,
} from '@phosphor-icons/react';
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dropdown,
  ErrorState,
  IconButton,
  Input,
  Modal,
  PasswordInput,
  SegmentedControl,
  Skeleton,
  Table,
} from '../../components/ui';
import type { DropdownItem, TableColumn } from '../../components/ui';
import { useToast } from '../../components/ui/Toast';
import { api } from '../../api/client';
import type { User } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { useFormDraft } from '../../utils/useFormDraft';
import { formatDate } from '../../utils/format';

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

interface CreateUserModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (user: User) => void;
}

function CreateUserModal({ open, onClose, onCreated }: CreateUserModalProps) {
  const { toast } = useToast();
  const draft = useFormDraft('user-create', { email: '', full_name: '', password: '', role: 'user' });
  const [errors, setErrors] = useState<{ email?: string; password?: string }>({});
  const [touched, setTouched] = useState<{ email?: boolean; password?: boolean }>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setErrors({});
      setTouched({});
      setServerError(null);
    }
  }, [open]);

  const validateEmail = (value: string): string | undefined => {
    if (!value.trim()) return 'Укажите email пользователя.';
    if (!EMAIL_RE.test(value.trim())) return 'Укажите корректный email, например name@company.ru.';
    return undefined;
  };

  const validatePassword = (value: string): string | undefined => {
    if (!value) return 'Придумайте пароль для пользователя.';
    if (value.length < 8) return 'Пароль должен содержать не менее 8 символов.';
    return undefined;
  };

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const emailError = validateEmail(draft.value.email);
    const passwordError = validatePassword(draft.value.password);
    setTouched({ email: true, password: true });
    setErrors({ email: emailError, password: passwordError });
    if (emailError || passwordError) return;
    setSubmitting(true);
    setServerError(null);
    try {
      const res = await api.post<{ user: User }>('/api/users', {
        email: draft.value.email.trim().toLowerCase(),
        full_name: draft.value.full_name.trim(),
        password: draft.value.password,
        role: draft.value.role,
      });
      toast.success('Пользователь создан', `${res.user.email} · роль «${res.user.role === 'admin' ? 'Администратор' : 'Пользователь'}»`);
      draft.clearDraft();
      draft.reset();
      onCreated(res.user);
      onClose();
    } catch (err) {
      setServerError((err as Error).message || 'Не удалось создать пользователя');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Создать пользователя"
      description="Пользователь сможет войти по указанному email и паролю. Пароль хранится только в виде хеша."
      size="M"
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
            form="create-user-form"
            loading={submitting}
            iconLeft={<UserPlus size={18} weight="bold" />}
          >
            Создать пользователя
          </Button>
        </>
      }
    >
      <form id="create-user-form" className="inline-form" onSubmit={submit} noValidate>
        {draft.draft ? (
          <div className="draft-banner" role="status">
            <span>Найден незавершённый черновик формы. Восстановить данные?</span>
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
          label="Email"
          type="email"
          placeholder="name@company.ru"
          value={draft.value.email}
          onChange={(e) => {
            draft.update('email', e.target.value);
            if (touched.email) setErrors((prev) => ({ ...prev, email: validateEmail(e.target.value) }));
            setServerError(null);
          }}
          onBlur={() => {
            setTouched((prev) => ({ ...prev, email: true }));
            setErrors((prev) => ({ ...prev, email: validateEmail(draft.value.email) }));
          }}
          error={errors.email}
          fluid
          size="M"
        />
        <Input
          label="Имя"
          optional
          placeholder="Например, Анна Петрова"
          value={draft.value.full_name}
          onChange={(e) => draft.update('full_name', e.target.value)}
          fluid
          size="M"
        />
        <PasswordInput
          label="Пароль"
          placeholder="Минимум 8 символов"
          value={draft.value.password}
          onChange={(e) => {
            draft.update('password', e.target.value);
            if (touched.password) setErrors((prev) => ({ ...prev, password: validatePassword(e.target.value) }));
            setServerError(null);
          }}
          onBlur={() => {
            setTouched((prev) => ({ ...prev, password: true }));
            setErrors((prev) => ({ ...prev, password: validatePassword(draft.value.password) }));
          }}
          error={errors.password}
          hint="Сообщите пароль пользователю по защищённому каналу."
          fluid
          size="M"
        />
        <div className="stack stack--sm">
          <span className="filter-label" style={{ paddingLeft: 0 }}>
            Роль
          </span>
          <SegmentedControl
            ariaLabel="Роль нового пользователя"
            size="M"
            value={draft.value.role}
            onChange={(next) => draft.update('role', next)}
            options={[
              { value: 'user', label: 'Пользователь' },
              { value: 'admin', label: 'Администратор' },
            ]}
          />
        </div>
        {serverError ? (
          <p className="form-error" role="alert">
            {serverError}
          </p>
        ) : null}
      </form>
    </Modal>
  );
}

interface ResetPasswordModalProps {
  user: User | null;
  onClose: () => void;
}

function ResetPasswordModal({ user, onClose }: ResetPasswordModalProps) {
  const { toast } = useToast();
  const draft = useFormDraft(`reset-password-${user?.id ?? 'none'}`, { password: '' });
  const [error, setError] = useState<string | undefined>(undefined);
  const [touched, setTouched] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  useEffect(() => {
    if (user) {
      draft.reset();
      setError(undefined);
      setTouched(false);
      setServerError(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.id]);

  const validate = (value: string): string | undefined => {
    if (!value) return 'Введите новый пароль.';
    if (value.length < 8) return 'Пароль должен содержать не менее 8 символов.';
    return undefined;
  };

  const submit = async () => {
    if (!user) return;
    setTouched(true);
    const err = validate(draft.value.password);
    setError(err);
    if (err) return;
    setSubmitting(true);
    setServerError(null);
    try {
      await api.post(`/api/users/${user.id}/reset-password`, { new_password: draft.value.password });
      toast.success('Пароль обновлён', `Новый пароль для ${user.email} сохранён. Сообщите его пользователю.`);
      draft.clearDraft();
      onClose();
    } catch (e) {
      setServerError((e as Error).message || 'Не удалось обновить пароль');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={Boolean(user)}
      onClose={onClose}
      title="Сбросить пароль"
      description={user ? `Задайте новый пароль для пользователя ${user.email}. Старый пароль перестанет действовать.` : undefined}
      size="S"
      closeOnOverlay={!submitting}
      footer={
        <>
          <Button variant="secondary" size="M" onClick={onClose} disabled={submitting}>
            Отмена
          </Button>
          <Button variant="primary" size="M" loading={submitting} onClick={submit} iconLeft={<Key size={18} weight="bold" />}>
            Сохранить пароль
          </Button>
        </>
      }
    >
      <div className="inline-form">
        <PasswordInput
          label="Новый пароль"
          placeholder="Минимум 8 символов"
          value={draft.value.password}
          onChange={(e) => {
            draft.update('password', e.target.value);
            if (touched) setError(validate(e.target.value));
            setServerError(null);
          }}
          onBlur={() => {
            setTouched(true);
            setError(validate(draft.value.password));
          }}
          error={error}
          hint="Пароль хранится только в виде хеша и не отображается после сохранения."
          fluid
          size="M"
        />
        {serverError ? (
          <p className="form-error" role="alert">
            {serverError}
          </p>
        ) : null}
      </div>
    </Modal>
  );
}

export function UsersTab() {
  const { user: currentUser } = useAuth();
  const { toast } = useToast();
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [resetTarget, setResetTarget] = useState<User | null>(null);
  const [toggleTarget, setToggleTarget] = useState<{ user: User; nextActive: boolean } | null>(null);
  const [toggleLoading, setToggleLoading] = useState(false);
  const [busyUserId, setBusyUserId] = useState<number | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<{ users: User[] }>('/api/users');
      setUsers(res.users);
    } catch (err) {
      setError((err as Error).message || 'Не удалось загрузить пользователей');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers, reloadTick]);

  const changeRole = async (target: User, role: 'admin' | 'user') => {
    if (target.role === role) return;
    setBusyUserId(target.id);
    try {
      const res = await api.patch<{ user: User }>(`/api/users/${target.id}`, { role });
      setUsers((prev) => prev.map((u) => (u.id === res.user.id ? res.user : u)));
      toast.success('Роль обновлена', `${target.email} — теперь ${role === 'admin' ? 'администратор' : 'пользователь'}.`);
    } catch (err) {
      toast.error('Не удалось изменить роль', (err as Error).message);
    } finally {
      setBusyUserId(null);
    }
  };

  const confirmToggleActive = async () => {
    if (!toggleTarget) return;
    setToggleLoading(true);
    try {
      const res = await api.patch<{ user: User }>(`/api/users/${toggleTarget.user.id}`, {
        is_active: toggleTarget.nextActive,
      });
      setUsers((prev) => prev.map((u) => (u.id === res.user.id ? res.user : u)));
      toast.success(
        toggleTarget.nextActive ? 'Пользователь активирован' : 'Пользователь деактивирован',
        toggleTarget.nextActive
          ? `${res.user.email} снова может входить в систему.`
          : `${res.user.email} больше не сможет войти, активные сессии перестанут работать.`,
      );
      setToggleTarget(null);
    } catch (err) {
      toast.error('Не удалось изменить статус', (err as Error).message);
    } finally {
      setToggleLoading(false);
    }
  };

  const columns = useMemo<Array<TableColumn<User>>>(() => [
    {
      key: 'user',
      header: 'Пользователь',
      sortable: true,
      sortValue: (u) => u.email,
      render: (u) => (
        <span className="campaign-cell">
          <span>
            <span className="campaign-cell__name">{u.full_name || 'Без имени'}</span>
            <span className="campaign-cell__id">{u.email}</span>
          </span>
        </span>
      ),
    },
    {
      key: 'role',
      header: 'Роль',
      render: (u) => (
        <Badge tone={u.role === 'admin' ? 'accent' : 'neutral'} size="S" icon={u.role === 'admin' ? <ShieldCheck size={14} weight="bold" /> : <UserIcon size={14} weight="regular" />}>
          {u.role === 'admin' ? 'Администратор' : 'Пользователь'}
        </Badge>
      ),
    },
    {
      key: 'status',
      header: 'Статус',
      render: (u) => (
        <Badge tone={u.is_active ? 'positive' : 'neutral'} size="S">
          {u.is_active ? 'Активен' : 'Деактивирован'}
        </Badge>
      ),
    },
    {
      key: 'created_at',
      header: 'Создан',
      render: (u) => <span className="tabular">{formatDate(u.created_at)}</span>,
    },
    {
      key: 'actions',
      header: 'Действия',
      align: 'right',
      width: 72,
      render: (u) => {
        const isSelf = currentUser?.id === u.id;
        const items: DropdownItem[] = [
          {
            id: 'role',
            label: u.role === 'admin' ? 'Сделать пользователем' : 'Сделать администратором',
            icon: u.role === 'admin' ? <UserIcon size={18} weight="regular" /> : <ShieldCheck size={18} weight="bold" />,
            disabled: Boolean(busyUserId),
            onSelect: () => void changeRole(u, u.role === 'admin' ? 'user' : 'admin'),
          },
          {
            id: 'reset',
            label: 'Сбросить пароль',
            icon: <Key size={18} weight="regular" />,
            onSelect: () => setResetTarget(u),
          },
          {
            id: 'toggle',
            label: u.is_active ? 'Деактивировать' : 'Активировать',
            icon: u.is_active ? <Trash size={18} weight="regular" /> : <CheckCircle size={18} weight="bold" />,
            tone: u.is_active ? 'danger' : 'default',
            disabled: isSelf,
            description: isSelf ? 'Нельзя деактивировать собственную учётную запись' : undefined,
            groupStart: true,
            onSelect: () => setToggleTarget({ user: u, nextActive: !u.is_active }),
          },
        ];
        return (
          <Dropdown
            align="end"
            ariaLabel={`Действия с пользователем ${u.email}`}
            mobileTitle={u.email}
            items={items}
            trigger={
              <IconButton
                aria-label={`Действия с пользователем ${u.email}`}
                icon={<DotsThreeVertical size={20} weight="bold" />}
                variant="ghost"
                size="S"
                loading={busyUserId === u.id}
              />
            }
          />
        );
      },
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
  ], [busyUserId, currentUser?.id, toast]);

  return (
    <div className="settings-block">
      <div className="section-head">
        <div>
          <h2 className="section-head__title">Пользователи и роли</h2>
          <p className="section-head__sub">
            Администратор управляет подключением аккаунтов, синхронизацией, пользователями и API-токенами.
            Пользователь видит только дашборд, отчёты и выводы.
          </p>
        </div>
        <div className="section-head__actions">
          <Button
            variant="primary"
            size="M"
            iconLeft={<UserPlus size={18} weight="bold" />}
            onClick={() => setCreateOpen(true)}
          >
            Создать пользователя
          </Button>
        </div>
      </div>

      {error ? (
        <Card variant="surface" padding="md">
          <ErrorState title="Не удалось загрузить пользователей" message={error} onRetry={() => setReloadTick((v) => v + 1)} />
        </Card>
      ) : (
        <div className="table-card">
          {loading && users.length === 0 ? (
            <div className="stack stack--sm" aria-busy="true">
              <Skeleton width="100%" height={48} radius="var(--radius-md)" />
              <Skeleton width="100%" height={48} radius="var(--radius-md)" />
              <Skeleton width="100%" height={48} radius="var(--radius-md)" />
            </div>
          ) : (
            <Table<User>
              columns={columns}
              data={users}
              rowKey={(u) => String(u.id)}
              loading={loading}
              ariaLabel="Пользователи системы"
              dense
            />
          )}
        </div>
      )}

      {createOpen ? (
        <CreateUserModal
          open={createOpen}
          onClose={() => setCreateOpen(false)}
          onCreated={(user) => setUsers((prev) => [...prev, user])}
        />
      ) : null}

      <ResetPasswordModal user={resetTarget} onClose={() => setResetTarget(null)} />

      <ConfirmDialog
        open={Boolean(toggleTarget)}
        onClose={() => {
          if (!toggleLoading) setToggleTarget(null);
        }}
        onConfirm={confirmToggleActive}
        title={toggleTarget?.nextActive ? 'Активировать пользователя?' : 'Деактивировать пользователя?'}
        description={
          toggleTarget
            ? toggleTarget.nextActive
              ? `${toggleTarget.user.email} снова сможет входить в систему и просматривать отчёты.`
              : `${toggleTarget.user.email} потеряет доступ: войти в систему будет нельзя, а текущие сессии перестанут работать.`
            : undefined
        }
        confirmLabel={toggleTarget?.nextActive ? 'Активировать' : 'Деактивировать'}
        tone={toggleTarget?.nextActive ? 'default' : 'danger'}
        loading={toggleLoading}
      />
    </div>
  );
}
