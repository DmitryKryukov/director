import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { CloudArrowDown, Key, UsersThree } from '@phosphor-icons/react';
import { Tabs } from '../components/ui';
import { useToast } from '../components/ui/Toast';
import { AccountsTab } from './settings/AccountsTab';
import { UsersTab } from './settings/UsersTab';
import { TokensTab } from './settings/TokensTab';

type SettingsTab = 'accounts' | 'users' | 'tokens';

export function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { toast } = useToast();
  const initialTab = (searchParams.get('tab') as SettingsTab) || 'accounts';
  const [tab, setTab] = useState<SettingsTab>(
    initialTab === 'users' || initialTab === 'tokens' ? initialTab : 'accounts',
  );

  useEffect(() => {
    const oauth = searchParams.get('oauth');
    if (!oauth) return;
    if (oauth === 'success') {
      const provider = searchParams.get('provider');
      toast.success(
        'Яндекс подключён',
        provider === 'metrica'
          ? 'Счётчики Метрики найдены и добавлены в список подключённых.'
          : 'Логины Директа найдены и добавлены в список подключённых аккаунтов.',
      );
    } else if (oauth === 'error') {
      toast.error(
        'Не удалось подключить Яндекс',
        searchParams.get('message') || 'Попробуйте ещё раз или обратитесь к администратору.',
      );
    }
    const next = new URLSearchParams(searchParams);
    next.delete('oauth');
    next.delete('provider');
    next.delete('message');
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const handleTabChange = (value: string) => {
    const next = value as SettingsTab;
    setTab(next);
    const params = new URLSearchParams(searchParams);
    if (next === 'accounts') params.delete('tab');
    else params.set('tab', next);
    setSearchParams(params, { replace: true });
  };

  return (
    <div className="page">
      <div className="page-head">
        <div className="page-head__text">
          <h1 className="page-head__title">Настройки</h1>
          <p className="page-head__subtitle">
            Подключение аккаунтов Директа и Метрики, синхронизация данных, пользователи и API-токены.
            Раздел доступен только администратору.
          </p>
        </div>
      </div>

      <div className="reports-tabs-card">
        <Tabs
          ariaLabel="Разделы настроек"
          value={tab}
          onChange={handleTabChange}
          items={[
            {
              value: 'accounts',
              label: 'Аккаунты и синхронизация',
              icon: <CloudArrowDown size={18} weight="regular" />,
              activeIcon: <CloudArrowDown size={18} weight="fill" />,
            },
            {
              value: 'users',
              label: 'Пользователи',
              icon: <UsersThree size={18} weight="regular" />,
              activeIcon: <UsersThree size={18} weight="fill" />,
            },
            {
              value: 'tokens',
              label: 'API-токены',
              icon: <Key size={18} weight="regular" />,
              activeIcon: <Key size={18} weight="fill" />,
            },
          ]}
        />
      </div>

      {tab === 'accounts' ? <AccountsTab /> : null}
      {tab === 'users' ? <UsersTab /> : null}
      {tab === 'tokens' ? <TokensTab /> : null}
    </div>
  );
}
