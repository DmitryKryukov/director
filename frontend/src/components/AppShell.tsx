import type { ReactNode } from 'react';
import { Link, useInRouterContext, useLocation } from 'react-router-dom';
import { CaretDown, ChartBar, ChartLineUp, GearSix, Lightbulb, SignOut } from '@phosphor-icons/react';
import { Logo } from './Logo';
import { Dropdown } from './ui/Dropdown';
import type { DropdownItem } from './ui/Dropdown';
import { cx } from './ui/internal/cx';

export type NavKey = 'dashboard' | 'reports' | 'insights' | 'settings';

export interface CurrentUser {
  fullName: string;
  role: 'admin' | 'user' | string;
}

export type ShellRoutes = Record<NavKey, string>;

const DEFAULT_ROUTES: ShellRoutes = {
  dashboard: '/',
  reports: '/reports',
  insights: '/insights',
  settings: '/settings',
};

export interface AppShellProps {
  currentUser: CurrentUser;
  onLogout: () => void;
  children: ReactNode;
  /** Принудительно задать активный раздел; иначе определяется по URL */
  activeNav?: NavKey | null;
  /** Переопределить пути разделов (по умолчанию: /, /reports, /insights, /settings) */
  routes?: Partial<ShellRoutes>;
  /** Путь к витрине компонентов (по умолчанию /showcase) */
  showcasePath?: string;
}

interface NavItemDef {
  key: NavKey;
  label: string;
  icon: ReactNode;
  activeIcon: ReactNode;
  adminOnly?: boolean;
}

const NAV_ITEMS: NavItemDef[] = [
  {
    key: 'dashboard',
    label: 'Дашборд',
    icon: <ChartLineUp size={18} weight="regular" />,
    activeIcon: <ChartLineUp size={18} weight="fill" />,
  },
  {
    key: 'reports',
    label: 'Отчёты',
    icon: <ChartBar size={18} weight="regular" />,
    activeIcon: <ChartBar size={18} weight="fill" />,
  },
  {
    key: 'insights',
    label: 'Выводы',
    icon: <Lightbulb size={18} weight="regular" />,
    activeIcon: <Lightbulb size={18} weight="fill" />,
  },
  {
    key: 'settings',
    label: 'Настройки',
    icon: <GearSix size={18} weight="regular" />,
    activeIcon: <GearSix size={18} weight="fill" />,
    adminOnly: true,
  },
];

function getInitials(fullName: string): string {
  const words = fullName.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return 'П';
  return words
    .slice(0, 2)
    .map((word) => word[0]?.toUpperCase() ?? '')
    .join('');
}

function matchRoute(pathname: string, route: string): boolean {
  if (route === '/') return pathname === '/';
  return pathname === route || pathname.startsWith(`${route}/`);
}

function resolveActive(pathname: string, routes: ShellRoutes): NavKey | null {
  const order: NavKey[] = ['settings', 'insights', 'reports', 'dashboard'];
  for (const key of order) {
    if (matchRoute(pathname, routes[key])) return key;
  }
  return null;
}

interface ShellLinkProps {
  to: string;
  className?: string;
  children: ReactNode;
  'aria-current'?: 'page';
}

function ShellLink({ to, className, children, 'aria-current': ariaCurrent }: ShellLinkProps) {
  const inRouter = useInRouterContext();
  if (inRouter) {
    return (
      <Link to={to} className={className} aria-current={ariaCurrent}>
        {children}
      </Link>
    );
  }
  return (
    <a href={to} className={className} aria-current={ariaCurrent}>
      {children}
    </a>
  );
}

interface AppShellViewProps extends Omit<AppShellProps, 'routes'> {
  routes: ShellRoutes;
  activeKey: NavKey | null;
  pathname: string | null;
}

function AppShellView({ currentUser, onLogout, children, routes, showcasePath = '/showcase', activeKey, pathname }: AppShellViewProps) {
  const isAdmin = currentUser.role === 'admin';
  const navItems = NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin);
  const initials = getInitials(currentUser.fullName);
  const roleLabel = isAdmin ? 'Администратор' : 'Пользователь';

  const menuItems: DropdownItem[] = [
    {
      id: 'logout',
      label: 'Выйти из аккаунта',
      icon: <SignOut size={18} weight="regular" />,
      tone: 'danger',
      onSelect: onLogout,
    },
  ];

  const isShowcase = pathname === showcasePath;

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Перейти к содержанию
      </a>

      <header className="app-header">
        <div className="container app-header__inner">
          <ShellLink to={routes.dashboard} className="app-header__logo-link">
            <Logo />
          </ShellLink>

          <nav className="app-nav app-nav--desktop" aria-label="Основная навигация">
            {navItems.map((item) => {
              const active = activeKey === item.key;
              return (
                <ShellLink
                  key={item.key}
                  to={routes[item.key]}
                  className={cx('app-nav__link', active && 'is-active')}
                  aria-current={active ? 'page' : undefined}
                >
                  <span className="app-nav__icon" aria-hidden="true">
                    {active ? item.activeIcon : item.icon}
                  </span>
                  <span>{item.label}</span>
                </ShellLink>
              );
            })}
          </nav>

          <div className="app-header__user">
            <Dropdown
              align="end"
              ariaLabel="Меню пользователя"
              mobileTitle="Профиль"
              items={menuItems}
              header={
                <div className="app-user-card">
                  <span className="app-user-card__avatar" aria-hidden="true">
                    {initials}
                  </span>
                  <div>
                    <p className="app-user-card__name">{currentUser.fullName}</p>
                    <p className="app-user-card__role">{roleLabel}</p>
                  </div>
                </div>
              }
              trigger={
                <button type="button" className="app-user-btn" aria-label={`Меню пользователя: ${currentUser.fullName}`}>
                  <span className="app-user-btn__avatar" aria-hidden="true">
                    {initials}
                  </span>
                  <span className="app-user-btn__name">{currentUser.fullName}</span>
                  <CaretDown size={14} weight="bold" className="app-user-btn__caret" aria-hidden="true" />
                </button>
              }
            />
          </div>
        </div>
      </header>

      <main id="main-content" className="app-main" tabIndex={-1}>
        <div className="container">{children}</div>
      </main>

      <footer className="app-footer">
        <div className="container app-footer__inner">
          <p className="app-footer__copy">Director — аналитика Яндекс Директа и Метрики</p>
          <ShellLink
            to={showcasePath}
            className={cx('app-footer__link', isShowcase && 'is-current')}
            aria-current={isShowcase ? 'page' : undefined}
          >
            Витрина компонентов
          </ShellLink>
        </div>
      </footer>

      <nav className="app-bottom-nav" aria-label="Основная навигация (мобильная)">
        {navItems.map((item) => {
          const active = activeKey === item.key;
          return (
            <ShellLink
              key={item.key}
              to={routes[item.key]}
              className={cx('app-bottom-nav__link', active && 'is-active')}
              aria-current={active ? 'page' : undefined}
            >
              <span className="app-bottom-nav__icon" aria-hidden="true">
                {active ? item.activeIcon : item.icon}
              </span>
              <span className="app-bottom-nav__label">{item.label}</span>
            </ShellLink>
          );
        })}
      </nav>
    </div>
  );
}

function AppShellRouted(props: AppShellProps) {
  const location = useLocation();
  const routes: ShellRoutes = { ...DEFAULT_ROUTES, ...props.routes };
  const activeKey = props.activeNav !== undefined ? props.activeNav : resolveActive(location.pathname, routes);
  return <AppShellView {...props} routes={routes} activeKey={activeKey} pathname={location.pathname} />;
}

/**
 * Каркас приложения: шапка с логотипом и навигацией (Дашборд, Отчёты, Выводы,
 * Настройки — только для admin), меню пользователя, контент в <main>
 * (max-width 1240px), компактный подвал со ссылкой «Витрина компонентов».
 * На экранах ≤ 760px навигация превращается в нижнюю панель.
 */
export function AppShell(props: AppShellProps) {
  const inRouter = useInRouterContext();
  if (inRouter) return <AppShellRouted {...props} />;
  const routes: ShellRoutes = { ...DEFAULT_ROUTES, ...props.routes };
  return <AppShellView {...props} routes={routes} activeKey={props.activeNav ?? null} pathname={null} />;
}
