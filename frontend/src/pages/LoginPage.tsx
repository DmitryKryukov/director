import { useState, type FormEvent } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight, ChartLineUp, ShieldCheck, Sparkle, CheckCircle } from '@phosphor-icons/react';
import { Logo } from '../components/Logo';
import { Button, PasswordInput, Input } from '../components/ui';
import { useAuth } from '../auth/AuthContext';
import { useFormDraft } from '../utils/useFormDraft';

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

interface LoginDraft {
  email: string;
}

export function LoginPage() {
  const { user, login, loading } = useAuth();
  const navigate = useNavigate();
  const location = useLocation() as { state?: { from?: { pathname?: string } } };
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [emailError, setEmailError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const emailDraft = useFormDraft<LoginDraft>('login-email', { email: '' });

  if (!loading && user) {
    return <Navigate to={location.state?.from?.pathname || '/'} replace />;
  }

  const validateEmail = (value: string): string | null => {
    if (!value.trim()) return 'Введите логин (адрес электронной почты).';
    if (!EMAIL_RE.test(value.trim())) return 'Похоже, в адресе ошибка. Пример: name@company.ru.';
    return null;
  };

  const validatePassword = (value: string): string | null => {
    if (!value) return 'Введите пароль.';
    if (value.length < 6) return 'Пароль слишком короткий — минимум 6 символов.';
    return null;
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const eErr = validateEmail(email);
    const pErr = validatePassword(password);
    setEmailError(eErr);
    setPasswordError(pErr);
    if (eErr || pErr) return;
    setSubmitting(true);
    setServerError(null);
    try {
      await login(email.trim().toLowerCase(), password);
      emailDraft.reset();
      navigate(location.state?.from?.pathname || '/', { replace: true });
    } catch (err) {
      setServerError((err as Error).message || 'Не удалось войти. Попробуйте ещё раз.');
    } finally {
      setSubmitting(false);
    }
  };

  const fillDemo = (role: 'admin' | 'user') => {
    if (role === 'admin') {
      setEmail('admin@director.local');
      setPassword('Admin12345!');
    } else {
      setEmail('user@director.local');
      setPassword('User12345!');
    }
    setEmailError(null);
    setPasswordError(null);
    setServerError(null);
  };

  return (
    <div className="login-page">
      <header className="login-header">
        <Logo />
        <a className="app-footer__link" href="/docs" target="_blank" rel="noreferrer">
          API-документация
        </a>
      </header>

      <main className="login-main">
        <div className="login-layout">
          <section className="login-hero" aria-label="О сервисе">
            <div className="stack">
              <p className="hero__eyebrow">Аналитика рекламы в одном месте</p>
              <h1 className="login-hero__title">
                Директ и Метрика — единая картина без ручных сводок
              </h1>
              <p className="login-hero__text">
                Расход, поведение на сайте, заявки и выручка в одном отчёте. Динамика к прошлой неделе
                и среднему за месяц, срезы, модели атрибуции и автоматические выводы.
              </p>
            </div>
            <ul className="login-hero__list">
              <li>
                <ChartLineUp size={18} weight="bold" aria-hidden="true" />
                Дашборд с KPI, графиками и недельной динамикой
              </li>
              <li>
                <Sparkle size={18} weight="fill" aria-hidden="true" />
                Выводы по правилам: что выросло, что просело и что делать
              </li>
              <li>
                <ShieldCheck size={18} weight="bold" aria-hidden="true" />
                Роли, OAuth-подключение и read-only API для BI
              </li>
            </ul>
          </section>

          <section className="login-card" aria-label="Вход в систему">
            <div>
              <h2 className="login-card__title">Вход в Director</h2>
              <p className="login-card__sub">Используйте логин и пароль, выданные администратором.</p>
            </div>

            {emailDraft.draft?.email ? (
              <div className="draft-banner" role="status">
                <span>Найден сохранённый логин: {emailDraft.draft.email}</span>
                <Button size="XS" variant="soft" onClick={() => { setEmail(emailDraft.draft?.email ?? ''); emailDraft.restoreDraft(); }}>
                  Восстановить
                </Button>
              </div>
            ) : null}

            <form className="login-form" onSubmit={handleSubmit} noValidate>
              <Input
                label="Логин"
                type="email"
                autoComplete="username"
                placeholder="name@company.ru"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (emailError) setEmailError(null);
                  setServerError(null);
                }}
                onBlur={() => {
                  setEmailError(validateEmail(email));
                  if (EMAIL_RE.test(email.trim())) emailDraft.update('email', email.trim());
                }}
                error={emailError ?? undefined}
                size="M"
                fluid
              />
              <PasswordInput
                label="Пароль"
                autoComplete="current-password"
                placeholder="Введите пароль"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (passwordError) setPasswordError(null);
                  setServerError(null);
                }}
                onBlur={() => setPasswordError(validatePassword(password))}
                error={passwordError ?? undefined}
                size="M"
                fluid
              />
              {serverError ? (
                <p className="form-error" role="alert">
                  {serverError}
                </p>
              ) : null}
              <div className="row-wrap">
                <Button type="submit" variant="primary" size="M" loading={submitting} iconRight={<ArrowRight size={18} weight="bold" />}>
                  Войти
                </Button>
              </div>
            </form>

            <div className="login-demo">
              <p className="login-demo__title">Демо-доступ</p>
              <p className="login-demo__text">
                Администратор: admin@director.local / Admin12345!
                <br />
                Пользователь: user@director.local / User12345!
              </p>
              <div className="login-demo__actions">
                <Button size="XS" variant="ghost" iconLeft={<CheckCircle size={16} weight="fill" />} onClick={() => fillDemo('admin')}>
                  Заполнить как администратор
                </Button>
                <Button size="XS" variant="ghost" onClick={() => fillDemo('user')}>
                  Как пользователь
                </Button>
              </div>
            </div>
          </section>
        </div>
      </main>

      <footer className="login-footer">
        Director — сервис аналитики Яндекс Директа и Яндекс Метрики
      </footer>
    </div>
  );
}
