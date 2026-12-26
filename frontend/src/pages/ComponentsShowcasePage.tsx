import { useMemo, useState } from 'react';
import {
  ArrowClockwise,
  ArrowRight,
  CaretDown,
  ChartLineUp,
  CheckCircle,
  CursorClick,
  DownloadSimple,
  EnvelopeSimple,
  FolderOpen,
  Funnel,
  GearSix,
  Lightning,
  LinkSimple,
  MagnifyingGlass,
  Megaphone,
  Percent,
  Plus,
  Sparkle,
  Target,
  Trash,
  Tray,
  Wallet,
  WarningCircle,
} from '@phosphor-icons/react';
import {
  Badge,
  BarChart,
  Button,
  Card,
  Checkbox,
  ConfirmDialog,
  DateRangeField,
  DeltaBadge,
  Dropdown,
  EmptyState,
  ErrorState,
  IconButton,
  Input,
  KpiCard,
  LineChart,
  Modal,
  MultiSelect,
  Pagination,
  PasswordInput,
  ProgressBar,
  SegmentedControl,
  Select,
  SeverityBadge,
  Skeleton,
  Sparkline,
  Spinner,
  Switch,
  Table,
  Tabs,
  Tag,
  Textarea,
  ToastProvider,
  Tooltip,
  useToast,
} from '../components/ui';
import type { DropdownItem, SortState, TableColumn } from '../components/ui';
import {
  NBSP,
  formatDate,
  formatMetricValue,
  formatMoney,
  formatNumber,
  formatPercent,
} from '../utils/format';
import { useFormDraft } from '../utils/useFormDraft';

/* ==========================================================================
   Демо-данные
   ========================================================================== */

type CampaignStatus = 'active' | 'paused';

interface CampaignRow {
  id: string;
  name: string;
  status: CampaignStatus;
  impressions: number;
  clicks: number;
  ctr: number;
  cost: number;
  cpa: number;
  deltaClicks: number | null;
}

const CAMPAIGNS: CampaignRow[] = [
  { id: 'c1', name: 'Поиск — бренд', status: 'active', impressions: 184200, clicks: 9820, ctr: 5.33, cost: 148300, cpa: 612, deltaClicks: 12.4 },
  { id: 'c2', name: 'Поиск — общие запросы', status: 'active', impressions: 512400, clicks: 14120, ctr: 2.76, cost: 389500, cpa: 1184, deltaClicks: 4.1 },
  { id: 'c3', name: 'РСЯ — ретаргетинг', status: 'active', impressions: 964000, clicks: 6310, ctr: 0.65, cost: 96400, cpa: 842, deltaClicks: -7.8 },
  { id: 'c4', name: 'РСЯ — широкий охват', status: 'paused', impressions: 1204000, clicks: 8420, ctr: 0.7, cost: 121500, cpa: 1490, deltaClicks: -18.3 },
  { id: 'c5', name: 'Мастер кампаний', status: 'active', impressions: 288900, clicks: 5120, ctr: 1.77, cost: 58900, cpa: 921, deltaClicks: 0 },
  { id: 'c6', name: 'Поиск — конкуренты', status: 'active', impressions: 96200, clicks: 2140, ctr: 2.22, cost: 77300, cpa: 1730, deltaClicks: 1.9 },
  { id: 'c7', name: 'Ретаргетинг — корзина', status: 'active', impressions: 41200, clicks: 1890, ctr: 4.59, cost: 21500, cpa: 388, deltaClicks: 22.6 },
  { id: 'c8', name: 'Брендовые товарные', status: 'active', impressions: 74500, clicks: 3320, ctr: 4.46, cost: 44100, cpa: 705, deltaClicks: 3.4 },
  { id: 'c9', name: 'Сезонная распродажа', status: 'paused', impressions: 156000, clicks: 2980, ctr: 1.91, cost: 52600, cpa: 1202, deltaClicks: -2.1 },
  { id: 'c10', name: 'Look-alike аудитория', status: 'active', impressions: 238000, clicks: 4710, ctr: 1.98, cost: 69400, cpa: 990, deltaClicks: 6.7 },
  { id: 'c11', name: 'Видеоохват', status: 'paused', impressions: 845000, clicks: 3920, ctr: 0.46, cost: 41300, cpa: 1670, deltaClicks: -11.5 },
  { id: 'c12', name: 'Поиск — категории', status: 'active', impressions: 312000, clicks: 8760, ctr: 2.81, cost: 204300, cpa: 1020, deltaClicks: 8.2 },
];

const LINE_LABELS = ['01.12', '02.12', '03.12', '04.12', '05.12', '06.12', '07.12', '08.12', '09.12', '10.12', '11.12', '12.12', '13.12', '14.12'];
const LINE_CURRENT = [4200, 4650, 5100, 4800, 5350, 4980, 5620, 5900, 6180, 5710, 6420, 6890, 7040, 7420];
const LINE_BASE = [3900, 4100, 4300, 4050, 4500, 4700, 4400, 4950, 5100, 4880, 5250, 5400, 5600, 5750];

const BAR_DATA = [
  { label: '19 окт', value: 118000 },
  { label: '26 окт', value: 134500 },
  { label: '2 ноя', value: 127300 },
  { label: '9 ноя', value: 146800 },
  { label: '16 ноя', value: 139200 },
  { label: '23 ноя', value: 158400 },
  { label: '30 ноя', value: 151900 },
  { label: '7 дек', value: 172600 },
];

const SPARK_DATA = [12, 18, 15, 22, 19, 26, 24, 31, 28, 35, 33, 41];

const ATTRIBUTION_OPTIONS = [
  { value: 'last_click', label: 'Последний переход', description: 'Конверсия относится к последнему визиту из рекламы' },
  { value: 'last_significant', label: 'Последний значимый переход' },
  { value: 'first_click', label: 'Первый переход' },
  { value: 'last_direct_click', label: 'Последний клик из Директа' },
  { value: 'automated', label: 'Автоматическая атрибуция' },
  { value: 'attribution_free', label: 'Без атрибуции (все визиты)' },
];

const ACCOUNT_OPTIONS = [
  { value: 'acc-1', label: 'ООО «Ромашка» — Директ', description: 'ID 12345678' },
  { value: 'acc-2', label: 'ИП Иванов — Директ', description: 'ID 87654321' },
];

const SLICE_OPTIONS = [
  { value: 'gender', label: 'Пол' },
  { value: 'age', label: 'Возраст' },
  { value: 'devices', label: 'Устройства', description: 'Смартфоны, планшеты, десктопы' },
  { value: 'geo', label: 'География', description: 'Регионы показа и визитов' },
  { value: 'solvency', label: 'Платёжеспособность', description: 'Только метрики Директа' },
  { value: 'interests', label: 'Интересы', description: 'Тематические сегменты Метрики' },
];

/* ==========================================================================
   Вспомогательные элементы страницы
   ========================================================================== */

function pad2(value: number): string {
  return value < 10 ? `0${value}` : String(value);
}

function formatTime(timestamp: number | null): string {
  if (!timestamp) return '';
  const d = new Date(timestamp);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

interface SectionHeadProps {
  num: string;
  title: string;
  lead?: string;
  id?: string;
}

function SectionHead({ num, title, lead, id }: SectionHeadProps) {
  return (
    <div className="showcase-section__head">
      <p className="eyebrow showcase-section__num">{num}</p>
      <h2 className="section-title" id={id}>
        {title}
      </h2>
      {lead ? <p className="section-lead">{lead}</p> : null}
    </div>
  );
}

/* ==========================================================================
   01 — Hero
   ========================================================================== */

function HeroBlock() {
  return (
    <Card variant="accent" padding="lg" className="showcase-hero">
      <p className="eyebrow showcase-hero__eyebrow">Дизайн-система · T-002</p>
      <h1 className="page-title">Витрина компонентов Director</h1>
      <p className="page-lead">
        Единый набор элементов интерфейса для дашборда, отчётов, выводов и настроек: светлая тема, ультрамариновый
        акцент, токены OKLCH с проверкой контраста по APCA, концентрические радиусы и анимации 300 / 150 / 100 мс.
      </p>
      <div className="showcase-hero__meta">
        <Badge tone="neutral" size="M" icon={<Sparkle size={16} weight="fill" />}>
          36 компонентов и утилит
        </Badge>
        <Badge tone="neutral" size="M">
          Inter Variable
        </Badge>
        <Badge tone="neutral" size="M">
          OKLCH · APCA
        </Badge>
        <Badge tone="positive" size="M" icon={<CheckCircle size={16} weight="fill" />}>
          Загрузка · пусто · ошибка
        </Badge>
      </div>
    </Card>
  );
}

/* ==========================================================================
   02 — Кнопки
   ========================================================================== */

function ButtonsSection() {
  const { success, info, error } = useToast();

  return (
    <section className="showcase-section" aria-labelledby="showcase-buttons">
      <SectionHead
        num="01 — Кнопки"
        title="Кнопки и иконки-действия"
        lead="Шкала высот L 52 / M 44 / S 36 / XS 24 px. Кнопки занимают ширину по содержимому, нажатие — scale(0.96) за 100 мс, иконки — Phosphor."
        id="showcase-buttons"
      />
      <Card padding="md" className="showcase-block showcase-block--lg">
        <div className="showcase-block">
          <p className="eyebrow">Варианты</p>
          <div className="showcase-row">
            <Button variant="primary" iconLeft={<Lightning size={18} weight="bold" />} onClick={() => success('Синхронизация запущена', 'Данные за 14 дней обновятся в течение 2–3 минут.')}>
              Запустить синхронизацию
            </Button>
            <Button variant="secondary" iconLeft={<Plus size={18} weight="bold" />} onClick={() => info('Черновик отчёта создан')}>
              Новый отчёт
            </Button>
            <Button variant="soft" iconLeft={<DownloadSimple size={18} weight="bold" />} onClick={() => info('Выгрузка CSV готовится')}>
              Скачать CSV
            </Button>
            <Button variant="ghost" iconRight={<ArrowRight size={16} weight="bold" />} onClick={() => info('Переход к отчётам')}>
              Подробнее
            </Button>
            <Button variant="positive" iconLeft={<CheckCircle size={18} weight="fill" />} onClick={() => success('Изменения сохранены')}>
              Подключить
            </Button>
            <Button variant="danger" iconLeft={<Trash size={18} weight="bold" />} onClick={() => error('Действие отменено', 'Для удаления нужно подтверждение.')}>
              Очистить историю
            </Button>
          </div>
        </div>

        <div className="showcase-block">
          <p className="eyebrow">Размеры и состояния</p>
          <div className="showcase-row">
            <Button variant="primary" size="L">
              Размер L
            </Button>
            <Button variant="primary" size="M">
              Размер M
            </Button>
            <Button variant="primary" size="S">
              Размер S
            </Button>
            <Button variant="primary" size="XS">
              Размер XS
            </Button>
          </div>
          <div className="showcase-row">
            <Button variant="secondary" size="M" iconLeft={<MagnifyingGlass size={18} weight="bold" />}>
              Найти
            </Button>
            <Button variant="primary" size="M" loading>
              Сохраняем…
            </Button>
            <Button variant="secondary" size="M" loading>
              Загружаем…
            </Button>
            <Button variant="primary" size="M" disabled>
              Недоступно
            </Button>
            <Button variant="secondary" size="M" disabled iconLeft={<ArrowClockwise size={18} weight="bold" />}>
              Обновить
            </Button>
            <Button variant="soft" size="S" iconRight={<ArrowRight size={16} weight="bold" />}>
              К отчёту
            </Button>
          </div>
        </div>

        <div className="showcase-block">
          <p className="eyebrow">Кнопки с иконкой</p>
          <div className="showcase-row showcase-row--gap3">
            <IconButton aria-label="Поиск" icon={<MagnifyingGlass size={20} weight="regular" />} variant="ghost" tooltip="Поиск" />
            <IconButton aria-label="Фильтры" icon={<Funnel size={20} weight="regular" />} variant="secondary" tooltip="Фильтры отчёта" />
            <IconButton aria-label="Скачать" icon={<DownloadSimple size={20} weight="regular" />} variant="soft" tooltip="Скачать выгрузку" />
            <IconButton aria-label="Добавить" icon={<Plus size={20} weight="bold" />} variant="primary" tooltip="Добавить кампанию" />
            <IconButton aria-label="Удалить" icon={<Trash size={20} weight="regular" />} variant="danger" tooltip="Удалить" />
            <IconButton aria-label="Настройки" icon={<GearSix size={20} weight="regular" />} variant="secondary" shape="square" tooltip="Настройки столбцов" />
            <IconButton aria-label="Обновить" icon={<ArrowClockwise size={20} weight="regular" />} variant="ghost" loading />
            <IconButton aria-label="Недоступное действие" icon={<GearSix size={20} weight="regular" />} variant="secondary" disabled />
          </div>
          <div className="showcase-row showcase-row--gap3">
            <IconButton aria-label="Крупная кнопка" icon={<Plus size={22} weight="bold" />} variant="primary" size="L" />
            <IconButton aria-label="Средняя кнопка" icon={<Plus size={20} weight="bold" />} variant="secondary" size="M" />
            <IconButton aria-label="Малая кнопка" icon={<Plus size={18} weight="bold" />} variant="secondary" size="S" />
            <IconButton aria-label="Мини-кнопка" icon={<Plus size={14} weight="bold" />} variant="secondary" size="XS" shape="square" />
            <span className="showcase-caption">L 52 / M 44 / S 36 / XS 24 px</span>
          </div>
        </div>
      </Card>
    </section>
  );
}

/* ==========================================================================
   03 — Поля и формы
   ========================================================================== */

function FormsSection() {
  const { info } = useToast();
  const [comment, setComment] = useState('Учесть запуск новой кампании 8 декабря.');
  const [attribution, setAttribution] = useState<string | null>('last_click');
  const [account, setAccount] = useState<string | null>(null);
  const [slices, setSlices] = useState<string[]>(['devices']);
  const [range, setRange] = useState<{ from: string | null; to: string | null }>({
    from: '2026-12-01',
    to: '2026-12-14',
  });
  const [checkA, setCheckA] = useState(true);
  const [checkB, setCheckB] = useState(false);
  const [checkIndeterminate, setCheckIndeterminate] = useState(false);
  const [switchA, setSwitchA] = useState(true);
  const [switchB, setSwitchB] = useState(false);
  const [period, setPeriod] = useState('week');
  const [density, setDensity] = useState('comfortable');
  const [tab, setTab] = useState('overview');
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<string | null>('all');

  const draft = useFormDraft('showcase-note', { title: '', note: '' });

  const draftText = draft.draft
    ? `Найден черновик от ${formatDate(draft.draftSavedAt)} в ${formatTime(draft.draftSavedAt)}. Восстановить данные?`
    : null;

  return (
    <section className="showcase-section" aria-labelledby="showcase-forms">
      <SectionHead
        num="02 — Поля и формы"
        title="Поля ввода и элементы выбора"
        lead="Ошибка показывается под полем и подсвечивает заливку; обязательные поля без звёздочки, необязательные помечены «(не обязательно)». Outline — только у поля в фокусе."
        id="showcase-forms"
      />

      <Card padding="md">
        <div className="showcase-grid">
          <Input
            label="Название проекта"
            placeholder="Например, Основной сайт"
            hint="Отображается в отчётах и выгрузках"
          />
          <Input
            label="Email для отчётов"
            type="email"
            placeholder="name@company.ru"
            defaultValue="ivan@"
            error="Введите адрес полностью — например, name@company.ru."
          />
          <PasswordInput label="Пароль" placeholder="Не менее 8 символов" hint="Используйте буквы и цифры" />
          <Input label="ID аккаунта" defaultValue="12345678" disabled hint="Назначается автоматически" />
          <Input
            label="Поиск по кампаниям"
            size="S"
            placeholder="Название или ID"
            iconLeft={<MagnifyingGlass size={16} weight="regular" />}
          />
          <Input
            label="Логин в Яндексе"
            size="L"
            placeholder="name@yandex.ru"
            optional
            iconLeft={<EnvelopeSimple size={18} weight="regular" />}
          />
          <Textarea
            label="Комментарий к периоду"
            placeholder="Что важно учесть при чтении отчёта"
            maxLength={140}
            rows={4}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
          />
          <Textarea
            label="Название отчёта"
            placeholder="Например, Неделя 49 — бренд"
            rows={4}
            defaultValue="Отчёт"
            error="Название слишком короткое — добавьте период или направление."
            maxLength={80}
          />
        </div>
      </Card>

      <Card padding="md">
        <div className="showcase-grid">
          <Select
            label="Модель атрибуции"
            placeholder="Выберите модель"
            options={ATTRIBUTION_OPTIONS}
            value={attribution}
            onChange={setAttribution}
            hint="Используется для расчёта конверсий и ROAS"
          />
          <Select
            label="Аккаунт Директа"
            placeholder="Выберите аккаунт"
            options={ACCOUNT_OPTIONS}
            value={account}
            onChange={setAccount}
            error="Выберите аккаунт, чтобы запустить синхронизацию."
          />
          <MultiSelect
            label="Срезы отчёта"
            placeholder="Добавьте срезы"
            options={SLICE_OPTIONS}
            value={slices}
            onChange={setSlices}
            max={3}
            hint={`Можно выбрать не более 3 срезов${NBSP}одновременно`}
          />
          <DateRangeField
            label="Период"
            from={range.from}
            to={range.to}
            onChange={setRange}
            min="2025-01-01"
            max="2026-12-26"
            hint="Доступны данные за последние 2 года"
          />
        </div>
      </Card>

      <div className="showcase-grid">
        <Card padding="md" className="showcase-block">
          <h3 className="showcase-panel-card__title">Флажки и переключатели</h3>
          <div className="showcase-block">
            <Checkbox
              label="Сравнивать с предыдущей неделей"
              description="База по умолчанию для дашборда"
              checked={checkA}
              onChange={(event) => setCheckA(event.target.checked)}
            />
            <Checkbox
              label="Учитывать ассоциированные конверсии"
              checked={checkB}
              onChange={(event) => setCheckB(event.target.checked)}
            />
            <Checkbox
              label="Скрыть кампании без показов"
              indeterminate={checkIndeterminate}
              onChange={(event) => setCheckIndeterminate(event.target.checked)}
            />
            <Checkbox label="Автоматически обновлять отчёт" defaultChecked disabled />
            <Checkbox
              label="Согласие на обработку данных"
              error="Отметьте согласие, чтобы продолжить."
            />
          </div>
          <div className="showcase-block">
            <Switch
              checked={switchA}
              onChange={setSwitchA}
              label="Ежедневное автообновление"
              description="Каждый день в 00:00 МСК"
            />
            <Switch checked={switchB} onChange={setSwitchB} label="Уведомлять о резких отклонениях" />
            <Switch checked={false} onChange={() => undefined} label="Отключённый переключатель" disabled />
          </div>
        </Card>

        <Card padding="md" className="showcase-block showcase-block--lg">
          <div className="showcase-block">
            <h3 className="showcase-panel-card__title">Сегментированный переключатель</h3>
            <div className="showcase-row">
              <SegmentedControl
                ariaLabel="Период сравнения"
                value={period}
                onChange={setPeriod}
                options={[
                  { value: 'week', label: 'Неделя' },
                  { value: 'month', label: 'Месяц' },
                  { value: 'quarter', label: 'Квартал' },
                ]}
              />
              <SegmentedControl
                ariaLabel="Плотность таблицы"
                size="S"
                value={density}
                onChange={setDensity}
                options={[
                  { value: 'comfortable', label: 'Комфортно' },
                  { value: 'compact', label: 'Компактно' },
                ]}
              />
            </div>
            <p className="showcase-caption">
              Внешний радиус 12 px, padding 4 px → внутренние кнопки 8 px (calc). Активная опция — белая заливка.
            </p>
          </div>

          <div className="showcase-block">
            <h3 className="showcase-panel-card__title">Вкладки</h3>
            <Tabs
              ariaLabel="Разделы витрины"
              value={tab}
              onChange={setTab}
              items={[
                {
                  value: 'overview',
                  label: 'Обзор',
                  icon: <ChartLineUp size={18} weight="regular" />,
                  activeIcon: <ChartLineUp size={18} weight="fill" />,
                },
                {
                  value: 'campaigns',
                  label: 'Кампании',
                  icon: <Megaphone size={18} weight="regular" />,
                  activeIcon: <Megaphone size={18} weight="fill" />,
                },
                {
                  value: 'slices',
                  label: 'Срезы',
                  icon: <Funnel size={18} weight="regular" />,
                  activeIcon: <Funnel size={18} weight="fill" />,
                  badge: 3,
                },
              ]}
            >
              <p className="showcase-caption">
                {tab === 'overview' && 'Активна вкладка «Обзор»: сводные показатели и динамика за период.'}
                {tab === 'campaigns' && 'Активна вкладка «Кампании»: таблица с сортировкой и детализацией до групп.'}
                {tab === 'slices' && 'Активна вкладка «Срезы»: соцдем, устройства и география — до трёх одновременно.'}
              </p>
            </Tabs>
          </div>
        </Card>
      </div>

      <div className="showcase-grid">
        <Card padding="md" className="showcase-block">
          <h3 className="showcase-panel-card__title">Горизонтальная форма</h3>
          <p className="showcase-caption">
            До четырёх полей в одну строку: gap 4 px, одинаковая высота 44 px. На узком экране поля переносятся.
          </p>
          <div className="showcase-hform">
            <Input
              aria-label="Поиск по кампаниям"
              placeholder="Название кампании"
              iconLeft={<MagnifyingGlass size={18} weight="regular" />}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              containerClassName="showcase-hform__field"
            />
            <Select
              aria-label="Статус кампании"
              placeholder="Все статусы"
              options={[
                { value: 'all', label: 'Все статусы' },
                { value: 'active', label: 'Активные' },
                { value: 'paused', label: 'На паузе' },
              ]}
              value={status}
              onChange={setStatus}
              containerClassName="showcase-hform__select"
            />
            <Button
              variant="primary"
              iconLeft={<MagnifyingGlass size={18} weight="bold" />}
              onClick={() =>
                info(
                  'Фильтр применён',
                  `Запрос: «${search.trim() || 'все кампании'}», статус: ${
                    status === 'active' ? 'активные' : status === 'paused' ? 'на паузе' : 'все'
                  }.`,
                )
              }
            >
              Найти
            </Button>
          </div>
        </Card>

        <Card padding="md" className="showcase-block">
          <h3 className="showcase-panel-card__title">Черновик формы</h3>
          <p className="showcase-caption">
            Хук useFormDraft сохраняет значения в localStorage. Обновите страницу — появится предложение восстановить
            черновик.
          </p>
          {draft.draft ? (
            <div className="showcase-draft">
              <p className="showcase-draft__text">{draftText}</p>
              <div className="showcase-draft__actions">
                <Button size="S" variant="primary" onClick={draft.restoreDraft}>
                  Восстановить
                </Button>
                <Button size="S" variant="ghost" onClick={draft.discardDraft}>
                  Удалить
                </Button>
              </div>
            </div>
          ) : null}
          <div className="showcase-block">
            <Input
              label="Заголовок заметки"
              placeholder="Например, итоги недели"
              maxLength={60}
              value={draft.value.title}
              onChange={(event) => draft.update('title', event.target.value)}
            />
            <Textarea
              label="Текст заметки"
              optional
              placeholder="Что важно учесть на следующей неделе"
              maxLength={180}
              rows={3}
              value={draft.value.note}
              onChange={(event) => draft.update('note', event.target.value)}
            />
          </div>
          <div className="showcase-form-footer">
            <p className="showcase-caption">
              {draft.savedAt
                ? `Черновик сохранён в ${formatTime(draft.savedAt)}.`
                : 'Черновик сохраняется автоматически по мере ввода.'}
            </p>
            <Button variant="ghost" size="S" onClick={draft.reset}>
              Сбросить
            </Button>
          </div>
        </Card>
      </div>
    </section>
  );
}

/* ==========================================================================
   04 — Карточки, KPI и бейджи
   ========================================================================== */

function DataSection() {
  const { info } = useToast();
  const [tags, setTags] = useState(['Бренд', 'Поиск', 'РСЯ', 'Ретаргетинг']);

  return (
    <section className="showcase-section" aria-labelledby="showcase-data">
      <SectionHead
        num="03 — Данные и статусы"
        title="Карточки, показатели и бейджи"
        lead="KPI-карточки с дельтой к двум базам сравнения, бейджи важности выводов и бейджи изменений, где тон зависит от флага «рост — хорошо»."
        id="showcase-data"
      />

      <div className="showcase-grid showcase-grid--cards">
        <KpiCard
          label="Клики"
          value={formatMetricValue('clicks', 148230)}
          icon={<CursorClick size={18} weight="regular" />}
          deltas={[
            { label: 'к пред. неделе', value: 12.4 },
            { label: 'к среднему за месяц', value: 5.8 },
          ]}
        />
        <KpiCard
          label="Затраты"
          value={formatMetricValue('cost', 1299000)}
          icon={<Wallet size={18} weight="regular" />}
          deltas={[
            { label: 'к пред. неделе', value: 8.1, higherIsBetter: false },
            { label: 'к среднему за месяц', value: -2.4, higherIsBetter: false },
          ]}
        />
        <KpiCard
          label="CPA"
          value={formatMetricValue('cpa', 856.4)}
          icon={<Target size={18} weight="regular" />}
          deltas={[
            { label: 'к пред. неделе', value: -3.2, higherIsBetter: false },
            { label: 'к среднему за месяц', value: -6.7, higherIsBetter: false },
          ]}
        />
        <KpiCard
          label="Конверсия"
          value={formatMetricValue('cr', 4.82)}
          icon={<Percent size={18} weight="regular" />}
          deltas={[
            { label: 'к пред. неделе', value: 0.6 },
            { label: 'к среднему за месяц', value: null },
          ]}
        />
      </div>

      <div className="showcase-grid showcase-grid--cards">
        <Card variant="surface" padding="md" className="showcase-block">
          <p className="eyebrow">Surface</p>
          <h3 className="ui-card__title">Белая карточка</h3>
          <p className="ui-card__desc">Основная поверхность для контента на фоне страницы. Радиус 24 px, padding 24 px.</p>
        </Card>
        <Card variant="soft" padding="md" className="showcase-block">
          <p className="eyebrow">Soft</p>
          <h3 className="ui-card__title">Мягкая плашка</h3>
          <p className="ui-card__desc">Второй уровень группировки: блоки внутри страницы, пояснения, вторичные действия.</p>
        </Card>
        <Card variant="accent" padding="md" className="showcase-block">
          <p className="eyebrow showcase-section__num">Accent</p>
          <h3 className="ui-card__title">Акцентная карточка</h3>
          <p className="ui-card__desc">Для ключевых сообщений и баннеров — не более 10% площади экрана.</p>
        </Card>
        <Card variant="surface" padding="md" interactive onClick={() => info('Карточка нажата', 'Интерактивные карточки получают hover-заливку и фокус.')} className="showcase-block">
          <p className="eyebrow">Interactive</p>
          <h3 className="ui-card__title">Кликабельная карточка</h3>
          <p className="ui-card__desc">Нажмите или сфокусируйтесь с клавиатуры — заливка меняется на мягкую.</p>
        </Card>
      </div>

      <Card padding="md" className="showcase-block showcase-block--lg">
        <div className="showcase-grid">
          <div className="showcase-block">
            <p className="eyebrow">Бейджи · размер S</p>
            <div className="showcase-row">
              <Badge tone="neutral">Черновик</Badge>
              <Badge tone="accent">В работе</Badge>
              <Badge tone="positive" icon={<CheckCircle size={14} weight="fill" />}>
                Выполнено
              </Badge>
              <Badge tone="warning">Проверить</Badge>
              <Badge tone="critical">Ошибка</Badge>
            </div>
            <p className="eyebrow">Бейджи · размер M</p>
            <div className="showcase-row">
              <Badge tone="neutral" size="M">
                Все аккаунты
              </Badge>
              <Badge tone="accent" size="M" icon={<Sparkle size={16} weight="fill" />}>
                Новое
              </Badge>
              <Badge tone="positive" size="M">
                Активна
              </Badge>
              <Badge tone="warning" size="M">
                На паузе
              </Badge>
              <Badge tone="critical" size="M">
                Отклонение
              </Badge>
            </div>
            <p className="eyebrow">Теги с удалением</p>
            <div className="showcase-row">
              {tags.length > 0 ? (
                tags.map((tag) => (
                  <Tag key={tag} tone="accent" onRemove={() => setTags((prev) => prev.filter((item) => item !== tag))}>
                    {tag}
                  </Tag>
                ))
              ) : (
                <Button variant="ghost" size="XS" onClick={() => setTags(['Бренд', 'Поиск', 'РСЯ', 'Ретаргетинг'])}>
                  Вернуть теги
                </Button>
              )}
            </div>
          </div>

          <div className="showcase-block">
            <p className="eyebrow">Важность вывода</p>
            <div className="showcase-row">
              <SeverityBadge severity="critical" />
              <SeverityBadge severity="warning" />
              <SeverityBadge severity="positive" />
              <SeverityBadge severity="neutral" />
            </div>
            <div className="showcase-row">
              <SeverityBadge severity="critical" size="S" />
              <SeverityBadge severity="warning" size="S" />
              <SeverityBadge severity="positive" size="S" />
              <SeverityBadge severity="neutral" size="S" />
            </div>
            <p className="eyebrow">Изменение показателей</p>
            <div className="showcase-grid">
              <div className="showcase-example">
                <DeltaBadge percent={12.4} />
                <span className="showcase-caption">Рост кликов — хорошо</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={-8.2} />
                <span className="showcase-caption">Падение кликов — плохо</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={-8.2} higherIsBetter={false} />
                <span className="showcase-caption">Отказы снизились — хорошо</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={14.6} higherIsBetter={false} />
                <span className="showcase-caption">CPA вырос — плохо</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={0} />
                <span className="showcase-caption">Без изменений — нейтрально</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={null} />
                <span className="showcase-caption">Нет данных — «—»</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={12.4} absolute={`+${formatMoney(1200)}`} />
                <span className="showcase-caption">Процент и абсолютное изменение</span>
              </div>
              <div className="showcase-example">
                <DeltaBadge percent={-4.1} higherIsBetter={false} size="S" absolute={formatMoney(-350)} />
                <span className="showcase-caption">Размер S, экономия затрат</span>
              </div>
            </div>
          </div>
        </div>
      </Card>
    </section>
  );
}

/* ==========================================================================
   05 — Таблица и пагинация
   ========================================================================== */

type TableMode = 'data' | 'loading' | 'empty';
type CampaignSortKey = 'name' | 'impressions' | 'clicks' | 'ctr' | 'cost' | 'cpa' | 'deltaClicks';

const PAGE_SIZE = 6;

function TableSection() {
  const { toast: pushToast } = useToast();
  const [mode, setMode] = useState<TableMode>('data');
  const [sort, setSort] = useState<SortState | null>({ key: 'clicks', direction: 'desc' });
  const [page, setPage] = useState(1);

  const sortedRows = useMemo(() => {
    const rows = [...CAMPAIGNS];
    if (!sort) return rows;
    const key = sort.key as CampaignSortKey;
    const factor = sort.direction === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const va = a[key];
      const vb = b[key];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * factor;
      return String(va).localeCompare(String(vb), 'ru') * factor;
    });
    return rows;
  }, [sort]);

  const pageCount = Math.max(1, Math.ceil(CAMPAIGNS.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount);
  const pageRows = sortedRows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  const columns: Array<TableColumn<CampaignRow>> = [
    {
      key: 'name',
      header: 'Кампания',
      sortable: true,
      sortValue: (row) => row.name,
      render: (row) => (
        <div className="showcase-campaign">
          <span className="showcase-campaign__name">{row.name}</span>
          <Badge tone={row.status === 'active' ? 'positive' : 'neutral'} size="S">
            {row.status === 'active' ? 'Активна' : 'На паузе'}
          </Badge>
        </div>
      ),
    },
    {
      key: 'impressions',
      header: 'Показы',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.impressions,
      render: (row) => formatNumber(row.impressions),
    },
    {
      key: 'clicks',
      header: 'Клики',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.clicks,
      render: (row) => formatNumber(row.clicks),
    },
    {
      key: 'ctr',
      header: 'CTR',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.ctr,
      render: (row) => formatPercent(row.ctr, { digits: 2 }),
    },
    {
      key: 'cost',
      header: 'Затраты',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.cost,
      render: (row) => formatMoney(row.cost),
    },
    {
      key: 'cpa',
      header: 'CPA',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.cpa,
      render: (row) => formatMoney(row.cpa),
    },
    {
      key: 'deltaClicks',
      header: 'Δ кликов',
      align: 'right',
      sortable: true,
      sortValue: (row) => row.deltaClicks,
      render: (row) => <DeltaBadge percent={row.deltaClicks} size="S" />,
    },
  ];

  return (
    <section className="showcase-section" aria-labelledby="showcase-table">
      <SectionHead
        num="04 — Таблица"
        title="Таблица данных и пагинация"
        lead="Сортировка по клику на заголовок (aria-sort), skeleton при загрузке, пустое состояние. Без линий-разделителей: строки группируются заливкой при наведении; на мобильных таблица прокручивается внутри контейнера."
        id="showcase-table"
      />

      <div>
        <div className="showcase-table-toolbar">
          <h3 className="showcase-table-toolbar__title">Кампании за 01.12.2026 — 14.12.2026</h3>
          <SegmentedControl
            ariaLabel="Состояние таблицы"
            size="S"
            value={mode}
            onChange={(next) => setMode(next as TableMode)}
            options={[
              { value: 'data', label: 'Данные' },
              { value: 'loading', label: 'Загрузка' },
              { value: 'empty', label: 'Пусто' },
            ]}
          />
        </div>

        <Table
          ariaLabel="Кампании за период"
          columns={columns}
          data={mode === 'data' ? pageRows : []}
          rowKey={(row) => row.id}
          loading={mode === 'loading'}
          skeletonRows={PAGE_SIZE}
          sort={sort}
          onSortChange={(next) => {
            setSort(next);
            setPage(1);
          }}
          empty={
            mode === 'empty' ? (
              <EmptyState
                size="S"
                icon={<FolderOpen size={24} weight="regular" />}
                title="Кампаний не найдено"
                description="Попробуйте изменить период или сбросить фильтры."
                action={
                  <Button variant="secondary" size="S" onClick={() => setMode('data')}>
                    Сбросить фильтры
                  </Button>
                }
              />
            ) : undefined
          }
          onRowClick={(row) =>
            pushToast({
              title: row.name,
              description: `Клики: ${formatNumber(row.clicks)} · Затраты: ${formatMoney(row.cost)} · CPA: ${formatMoney(row.cpa)}`,
            })
          }
        />

        <div style={{ marginTop: 'var(--space-4)' }}>
          <Pagination
            page={safePage}
            pageCount={pageCount}
            total={mode === 'data' ? CAMPAIGNS.length : undefined}
            onPageChange={setPage}
            itemForms={['кампания', 'кампании', 'кампаний']}
          />
        </div>
      </div>
    </section>
  );
}

/* ==========================================================================
   06 — Графики
   ========================================================================== */

function ChartsSection() {
  return (
    <section className="showcase-section" aria-labelledby="showcase-charts">
      <SectionHead
        num="05 — Графики"
        title="Графики динамики"
        lead="SVG-графики адаптируются по ширине контейнера. Цвета серий — только из токенов, подсказка появляется при наведении и с клавиатуры (стрелки влево/вправо)."
        id="showcase-charts"
      />

      <div className="showcase-grid showcase-grid--charts">
        <Card padding="md" className="showcase-panel-card">
          <div>
            <h3 className="showcase-panel-card__title">Визиты по дням</h3>
            <p className="showcase-caption">Текущая неделя в сравнении с предыдущей</p>
          </div>
          <LineChart
            ariaLabel="Визиты по дням, текущая и предыдущая неделя"
            labels={LINE_LABELS}
            series={[
              { key: 'current', label: 'Текущая неделя', data: LINE_CURRENT, color: 'accent' },
              { key: 'base', label: 'Предыдущая неделя', data: LINE_BASE, kind: 'base' },
            ]}
            formatValue={(value) => formatNumber(value, { maximumFractionDigits: 0 })}
            height={290}
          />
        </Card>

        <Card padding="md" className="showcase-panel-card">
          <div>
            <h3 className="showcase-panel-card__title">Расходы по неделям</h3>
            <p className="showcase-caption">Сумма затрат по всем кампаниям, ₽</p>
          </div>
          <BarChart
            ariaLabel="Расходы по неделям в рублях"
            data={BAR_DATA}
            color="accent"
            formatValue={(value) => formatMoney(value)}
            formatAxis={(value) => formatNumber(value, { compact: true })}
            height={240}
          />
          <div className="showcase-row showcase-row--gap3">
            <Sparkline data={SPARK_DATA} color="accent" ariaLabel="Динамика кликов за 12 недель" />
            <div>
              <p className="showcase-caption">Sparkline для KPI и строк таблицы</p>
              <p className="showcase-caption">Без осей, масштабируется под размер контейнера</p>
            </div>
          </div>
        </Card>
      </div>
    </section>
  );
}

/* ==========================================================================
   07 — Всплывающие элементы
   ========================================================================== */

function OverlaysSection() {
  const { toast: pushToast, success, info, error } = useToast();
  const [modalOpen, setModalOpen] = useState(false);
  const [modalAccountType, setModalAccountType] = useState<string | null>('direct');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmLoading, setConfirmLoading] = useState(false);

  const handleConfirm = () => {
    setConfirmLoading(true);
    window.setTimeout(() => {
      setConfirmLoading(false);
      setConfirmOpen(false);
      success('История очищена', 'Данные загрузятся заново при следующей синхронизации.');
    }, 1100);
  };

  const actionItems: DropdownItem[] = [
    {
      id: 'csv',
      label: 'Скачать CSV',
      icon: <DownloadSimple size={18} weight="regular" />,
      onSelect: () => info('Выгрузка готовится', 'Файл появится в разделе «Отчёты» через несколько секунд.'),
    },
    {
      id: 'send',
      label: 'Отправить на почту',
      description: 'Недоступно в демо-режиме',
      icon: <EnvelopeSimple size={18} weight="regular" />,
      disabled: true,
    },
    {
      id: 'copy',
      label: 'Скопировать ссылку',
      icon: <LinkSimple size={18} weight="regular" />,
      onSelect: () => success('Ссылка скопирована', 'Отправьте её коллеге — отчёт откроется в том же виде.'),
    },
    {
      id: 'delete',
      label: 'Удалить отчёт',
      icon: <Trash size={18} weight="regular" />,
      tone: 'danger',
      groupStart: true,
      onSelect: () => setConfirmOpen(true),
    },
  ];

  return (
    <section className="showcase-section" aria-labelledby="showcase-overlays">
      <SectionHead
        num="06 — Всплывающие элементы"
        title="Модальные окна, меню, подсказки и тосты"
        lead="Фокус при открытии переходит внутрь, Esc и клик вне закрывают; на экранах ≤ 640 px модальные окна и меню превращаются в нижнюю выдвижную панель со свайпом вниз."
        id="showcase-overlays"
      />

      <Card padding="md" className="showcase-block showcase-block--lg">
        <div className="showcase-block">
          <p className="eyebrow">Окна и меню</p>
          <div className="showcase-row">
            <Button variant="primary" onClick={() => setModalOpen(true)}>
              Открыть модальное окно
            </Button>
            <Button variant="danger" onClick={() => setConfirmOpen(true)}>
              Подтвердить удаление
            </Button>
            <Dropdown
              align="start"
              ariaLabel="Действия с отчётом"
              mobileTitle="Действия с отчётом"
              items={actionItems}
              trigger={
                <Button variant="secondary" iconRight={<CaretDown size={16} weight="bold" />}>
                  Действия
                </Button>
              }
            />
          </div>
        </div>

        <div className="showcase-block">
          <p className="eyebrow">Подсказки</p>
          <div className="showcase-row showcase-row--gap3">
            <Tooltip content="Скопировать ссылку на отчёт">
              <IconButton aria-label="Скопировать ссылку" icon={<LinkSimple size={20} weight="regular" />} variant="secondary" />
            </Tooltip>
            <Tooltip content="Настроить видимые столбцы таблицы" side="bottom">
              <IconButton aria-label="Настроить столбцы" icon={<GearSix size={20} weight="regular" />} variant="secondary" shape="square" />
            </Tooltip>
            <Tooltip content="Среднее значение за предыдущий календарный месяц без сегодняшнего дня">
              <Badge tone="neutral" size="M">
                Среднее за месяц
              </Badge>
            </Tooltip>
          </div>
        </div>

        <div className="showcase-block">
          <p className="eyebrow">Уведомления (Toast)</p>
          <div className="showcase-row">
            <Button variant="positive" size="S" onClick={() => success('Отчёт сохранён', 'Файл доступен в разделе «Отчёты».')}>
              Успех
            </Button>
            <Button
              variant="secondary"
              size="S"
              onClick={() => info('Синхронизация запущена', 'Данные обновятся в течение 2–3 минут.')}
            >
              Информация
            </Button>
            <Button
              variant="secondary"
              size="S"
              onClick={() =>
                pushToast({
                  title: 'Приближается лимит API',
                  description: 'Осталось 12% дневной квоты Яндекс Директа.',
                  tone: 'warning',
                })
              }
            >
              Предупреждение
            </Button>
            <Button
              variant="danger"
              size="S"
              onClick={() => error('Не удалось подключить аккаунт', 'Проверьте доступ к API и попробуйте снова.')}
            >
              Ошибка
            </Button>
            <Button
              variant="ghost"
              size="S"
              onClick={() =>
                pushToast({
                  title: 'Отчёт готов',
                  description: 'Выгрузка за 14 дней собрана.',
                  action: { label: 'Скачать CSV', onClick: () => success('Загрузка началась') },
                })
              }
            >
              С действием
            </Button>
          </div>
        </div>
      </Card>

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Подключить аккаунт"
        description="Токен сохранится на сервере и будет обновляться автоматически."
        size="M"
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)}>
              Отмена
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                setModalOpen(false);
                success('Аккаунт подключён', 'Синхронизация истории за 2 года запустится автоматически.');
              }}
            >
              Подключить
            </Button>
          </>
        }
      >
        <div className="showcase-block">
          <Input label="Логин в Яндексе" type="email" placeholder="name@yandex.ru" hint="Откроется окно подтверждения Яндекса" />
          <Select
            label="Тип аккаунта"
            options={[
              { value: 'direct', label: 'Яндекс Директ' },
              { value: 'metric', label: 'Яндекс Метрика' },
              { value: 'both', label: 'Директ и Метрика' },
            ]}
            value={modalAccountType}
            onChange={setModalAccountType}
          />
        </div>
      </Modal>

      <ConfirmDialog
        open={confirmOpen}
        onClose={() => {
          if (!confirmLoading) setConfirmOpen(false);
        }}
        onConfirm={handleConfirm}
        title="Очистить загруженную историю?"
        description="Все данные Директа и Метрики за 2 года будут удалены. Действие необратимо."
        confirmLabel="Очистить"
        tone="danger"
        loading={confirmLoading}
      />
    </section>
  );
}

/* ==========================================================================
   08 — Состояния и загрузка
   ========================================================================== */

function StatesSection() {
  const { success, info } = useToast();

  return (
    <section className="showcase-section" aria-labelledby="showcase-states">
      <SectionHead
        num="07 — Состояния"
        title="Загрузка, пусто и ошибка"
        lead="Каждый экран и блок предусматривает скелетон загрузки, пустое состояние с действием и ошибку с кнопкой «Повторить»."
        id="showcase-states"
      />

      <div className="showcase-grid showcase-grid--cards">
        <Card padding="none">
          <EmptyState
            icon={<Tray size={26} weight="regular" />}
            title="Выводов пока нет"
            description="Запустите синхронизацию, чтобы получить первые инсайты по кампаниям за неделю."
            action={
              <Button variant="primary" iconLeft={<Lightning size={18} weight="bold" />} onClick={() => success('Синхронизация запущена')}>
                Запустить синхронизацию
              </Button>
            }
          />
        </Card>

        <Card padding="none">
          <ErrorState
            title="Не удалось загрузить отчёт"
            message="Сервер не ответил за 30 секунд. Проверьте соединение и попробуйте ещё раз."
            onRetry={() => info('Повторяем запрос…', 'Если ошибка повторится, проверьте статус синхронизации в настройках.')}
          />
        </Card>

        <KpiCard
          loading
          label="Визиты"
          value=""
          icon={<ChartLineUp size={18} weight="regular" />}
        />

        <Card padding="md" className="showcase-skeleton-card" aria-busy="true">
          <div className="showcase-row">
            <Skeleton circle width={36} height={36} />
            <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <Skeleton width="55%" height={12} radius="var(--radius-full)" />
              <Skeleton width="35%" height={10} radius="var(--radius-full)" />
            </div>
          </div>
          <Skeleton height={14} radius="var(--radius-full)" />
          <Skeleton width="92%" height={14} radius="var(--radius-full)" />
          <Skeleton width="74%" height={14} radius="var(--radius-full)" />
          <div className="showcase-row">
            <Spinner size="s" />
            <span className="showcase-caption">Загружаем данные за период…</span>
          </div>
        </Card>
      </div>

      <Card padding="md">
        <div className="showcase-grid">
          <div className="showcase-block">
            <h3 className="showcase-panel-card__title">Прогресс синхронизации</h3>
            <ProgressBar label="Яндекс Директ · 14 дней" value={64} showValue />
            <ProgressBar label="Яндекс Метрика · 14 дней" value={null} showValue />
            <ProgressBar label="История за 2 года" value={100} showValue tone="positive" />
          </div>
          <div className="showcase-block">
            <h3 className="showcase-panel-card__title">Индикаторы загрузки</h3>
            <div className="showcase-row showcase-row--gap3">
              <Spinner size="xs" label="Загрузка (XS)" />
              <Spinner size="s" label="Загрузка (S)" />
              <Spinner size="m" label="Загрузка (M)" />
              <Spinner size="l" label="Загрузка (L)" />
              <span className="showcase-caption">Наследуют цвет текста: в кнопке — белый</span>
            </div>
            <div className="showcase-row">
              <Badge tone="accent" icon={<Spinner size="xs" label="Обновление" />}>
                Обновляем данные
              </Badge>
              <Badge tone="warning" icon={<WarningCircle size={16} weight="fill" />}>
                Данные устарели
              </Badge>
            </div>
            <p className="showcase-caption">
              Состояния «Загрузка», «Пусто» и «Ошибка» встроены в Table, Select, MultiSelect, KpiCard, графики и
              страницы целиком.
            </p>
          </div>
        </div>
      </Card>
    </section>
  );
}

/* ==========================================================================
   Страница витрины
   ========================================================================== */

function ShowcaseContent() {
  return (
    <div className="showcase">
      <HeroBlock />
      <ButtonsSection />
      <FormsSection />
      <DataSection />
      <TableSection />
      <ChartsSection />
      <OverlaysSection />
      <StatesSection />
    </div>
  );
}

export function ComponentsShowcasePage() {
  return (
    <ToastProvider>
      <ShowcaseContent />
    </ToastProvider>
  );
}

export default ComponentsShowcasePage;
