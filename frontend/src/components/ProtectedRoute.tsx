import type { ReactNode } from 'react';
import { Navigate, useInRouterContext, useLocation } from 'react-router-dom';
import type { Location } from 'react-router-dom';
import { Spinner } from './ui/Spinner';

export interface ProtectedRouteProps {
  /** Авторизован ли пользователь */
  authenticated: boolean;
  /** Текущий пользователь (для проверки роли) */
  user?: { role: string } | null;
  /** Требуемая роль, например 'admin'. Если не задана — достаточно авторизации */
  role?: string;
  /** Куда перенаправить неавторизованных (по умолчанию /login) */
  loginPath?: string;
  /** Куда перенаправить при недостатке прав (по умолчанию /) */
  forbiddenPath?: string;
  /** Пока проверяется сессия — показывается индикатор загрузки */
  loading?: boolean;
  children: ReactNode;
}

interface GuardProps extends ProtectedRouteProps {
  location?: Location;
}

function Guard({
  authenticated,
  user,
  role,
  loginPath = '/login',
  forbiddenPath = '/',
  loading = false,
  children,
  location,
}: GuardProps) {
  if (loading) {
    return (
      <div className="page-loader">
        <Spinner size="l" label="Проверка авторизации…" />
      </div>
    );
  }

  if (!authenticated) {
    return location ? <Navigate to={loginPath} replace state={{ from: location }} /> : null;
  }

  if (role && user?.role !== role) {
    return location ? <Navigate to={forbiddenPath} replace /> : null;
  }

  return <>{children}</>;
}

function RoutedProtectedRoute(props: ProtectedRouteProps) {
  const location = useLocation();
  return <Guard {...props} location={location} />;
}

/** Защищает маршрут: проверяет авторизацию и (при необходимости) роль пользователя. */
export function ProtectedRoute(props: ProtectedRouteProps) {
  const inRouter = useInRouterContext();
  if (inRouter) return <RoutedProtectedRoute {...props} />;
  return <Guard {...props} />;
}
