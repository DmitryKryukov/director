import { useState } from 'react';
import { ChartBar, FunnelSimple, LinkBreak } from '@phosphor-icons/react';
import { Tabs } from '../components/ui';
import { CampaignsTab } from './reports/CampaignsTab';
import { SlicesTab } from './reports/SlicesTab';
import { AssociatedTab } from './reports/AssociatedTab';

type ReportTab = 'campaigns' | 'slices' | 'associated';

export function ReportsPage() {
  const [tab, setTab] = useState<ReportTab>('campaigns');

  return (
    <div className="page">
      <div className="page-head">
        <div className="page-head__text">
          <h1 className="page-head__title">Отчёты</h1>
          <p className="page-head__subtitle">
            Конструктор отчёта с выбором нескольких группировок и уровней вложенности, срезы аудитории и
            ассоциированные конверсии. Период и база сравнения настраиваются для каждого отчёта, экспорт — в CSV.
          </p>
        </div>
      </div>

      <div className="reports-tabs-card">
        <Tabs
          ariaLabel="Разделы отчётов"
          value={tab}
          onChange={(value) => setTab(value as ReportTab)}
          items={[
            {
              value: 'campaigns',
              label: 'Кампании и группировки',
              icon: <ChartBar size={18} weight="regular" />,
              activeIcon: <ChartBar size={18} weight="fill" />,
            },
            {
              value: 'slices',
              label: 'Срезы',
              icon: <FunnelSimple size={18} weight="regular" />,
              activeIcon: <FunnelSimple size={18} weight="fill" />,
            },
            {
              value: 'associated',
              label: 'Ассоциированные конверсии',
              icon: <LinkBreak size={18} weight="regular" />,
              activeIcon: <LinkBreak size={18} weight="fill" />,
            },
          ]}
        />
      </div>

      {tab === 'campaigns' ? <CampaignsTab /> : null}
      {tab === 'slices' ? <SlicesTab /> : null}
      {tab === 'associated' ? <AssociatedTab /> : null}
    </div>
  );
}
