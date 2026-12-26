import { BrowserRouter, Navigate, Outlet, Route, Routes } from 'react-router-dom';
import { AuthProvider, useAuth } from './auth/AuthContext';
import { ToastProvider } from './components/ui';
import { AppShell } from './components/AppShell';
import { ProtectedRoute } from './components/ProtectedRoute';
import { LoginPage } from './pages/LoginPage';
import { DashboardPage } from './pages/DashboardPage';
import { ReportsPage } from './pages/ReportsPage';
import { InsightsPage } from './pages/InsightsPage';
import { SettingsPage } from './pages/SettingsPage';
import { ComponentsShowcasePage } from './pages/ComponentsShowcasePage';

function ProtectedLayout() {
  const { user, loading, logout } = useAuth();
  return (
    <ProtectedRoute authenticated={Boolean(user)} loading={loading}>
      <AppShell
        currentUser={{
          fullName: user?.full_name || user?.email || 'Пользователь',
          role: user?.role || 'user',
        }}
        onLogout={logout}
      >
        <Outlet />
      </AppShell>
    </ProtectedRoute>
  );
}

function AdminLayout() {
  const { user, loading } = useAuth();
  return (
    <ProtectedRoute authenticated={Boolean(user)} user={user} role="admin" loading={loading}>
      <Outlet />
    </ProtectedRoute>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route element={<ProtectedLayout />}>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/reports" element={<ReportsPage />} />
              <Route path="/insights" element={<InsightsPage />} />
              <Route path="/showcase" element={<ComponentsShowcasePage />} />
              <Route element={<AdminLayout />}>
                <Route path="/settings" element={<SettingsPage />} />
              </Route>
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  );
}
