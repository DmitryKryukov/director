import { readFile } from 'node:fs/promises';
import { test, expect, type Page } from '@playwright/test';

const SUFFIX = Date.now().toString(36);

async function loginAs(page: Page, role: 'admin' | 'user' = 'admin'): Promise<void> {
  await page.goto('/login');
  await page
    .getByRole('button', { name: role === 'admin' ? 'Заполнить как администратор' : 'Как пользователь' })
    .click();
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
}

test.describe('MVP: основные пользовательские сценарии', () => {
  test('авторизация, роли и защита настроек', async ({ page }) => {
    // Неавторизованный пользователь перенаправляется на /login.
    await page.goto('/reports');
    await expect(page).toHaveURL(/\/login$/);

    // Неверный пароль — понятная ошибка, пользователь остаётся на форме.
    await page.getByRole('button', { name: 'Заполнить как администратор' }).click();
    await page.getByPlaceholder('Введите пароль').fill('wrong-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await expect(page.locator('.form-error')).toBeVisible();
    await expect(page).toHaveURL(/\/login$/);

    // Обычный пользователь не видит «Настройки» и не может открыть /settings.
    await page.getByRole('button', { name: 'Как пользователь' }).click();
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    // После входа возвращаемся на исходный защищённый маршрут (/reports).
    await expect(page).toHaveURL(/\/reports$/);
    await expect(page.getByRole('heading', { name: 'Отчёты', level: 1 })).toBeVisible();
    const desktopNav = page.getByRole('navigation', { name: 'Основная навигация', exact: true });
    await expect(desktopNav.getByRole('link', { name: 'Настройки' })).toHaveCount(0);
    await expect(desktopNav.getByRole('link', { name: 'Дашборд' })).toBeVisible();
    await page.goto('/settings');
    await expect(page).toHaveURL(/\/$/);

    // Выход из аккаунта.
    await page.getByRole('button', { name: /Меню пользователя/ }).click();
    await page.getByRole('menuitem', { name: 'Выйти из аккаунта' }).click();
    await expect(page).toHaveURL(/\/login$/);
  });

  test('дашборд и лента выводов', async ({ page }) => {
    await loginAs(page);
    await expect(page.getByRole('heading', { level: 1 })).toContainText('Сводка по рекламе');
    await expect(page.getByText('Расход за период').first()).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Динамика показателей' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Динамика за неделю' })).toBeVisible();
    await expect(page.getByText('Требует внимания').first()).toBeVisible();

    // Переход в «Выводы» по навигации.
    await page.getByRole('navigation', { name: 'Основная навигация', exact: true }).getByRole('link', { name: 'Выводы' }).click();
    await expect(page).toHaveURL(/\/insights$/);
    await expect(page.getByRole('heading', { name: 'Выводы', level: 1 })).toBeVisible();
    await expect(page.locator('.insight-card').first()).toBeVisible();
    await expect(page.locator('.insights-summary')).toContainText('Критично');

    // Фильтр по важности.
    const severityGroup = page.getByRole('radiogroup', { name: 'Фильтр по важности' });
    await severityGroup.getByRole('radio', { name: 'Позитив' }).click();
    await expect(page.locator('.insight-card, .ui-state--empty').first()).toBeVisible();
    await severityGroup.getByRole('radio', { name: 'Все', exact: true }).click();
    await expect(page.locator('.insight-card').first()).toBeVisible();
  });

  test('конструктор отчёта: несколько группировок, уровни вложенности, поиск, сортировка и CSV', async ({
    page,
  }) => {
    await loginAs(page);
    await page
      .getByRole('navigation', { name: 'Основная навигация', exact: true })
      .getByRole('link', { name: 'Отчёты' })
      .click();
    await expect(page).toHaveURL(/\/reports$/);
    await expect(page.getByRole('heading', { name: 'Отчёты', level: 1 })).toBeVisible();

    const table = page.locator('.grouped-table');
    const rows = table.locator('tbody tr');
    const summary = page.locator('.filter-summary');

    // По умолчанию — одна группировка «Кампания» с полным набором метрик и моделью атрибуции.
    await expect(rows).toHaveCount(4);
    await expect(summary).toContainText('Вложенность: Кампания');
    await expect(page.getByRole('radio', { name: 'Последний переход' })).toBeVisible();
    await expect(table.locator('thead')).toContainText('ROAS');

    // Быстрая схема: Кампания → Группа объявлений → Объявление (3 уровня, 28 строк).
    await page.getByRole('button', { name: 'Кампания → группа → объявление', exact: true }).click();
    await expect(rows).toHaveCount(28);
    await expect(summary).toContainText('Вложенность: Кампания → Группа объявлений → Объявление');
    await expect(summary).toContainText('только данные Директа');
    await expect(page.locator('.reports-note')).toContainText('Директа');
    await expect(page.getByRole('radio', { name: 'Последний переход' })).toHaveCount(0);
    await expect(table.locator('thead')).not.toContainText('ROAS');

    // Сворачивание и разворачивание корневой строки кликом по строке.
    await rows.first().click();
    await expect(rows).toHaveCount(22);
    await rows.first().click();
    await expect(rows).toHaveCount(28);

    // Схема «Группа → объявление», затем добавление кампании и изменение порядка уровней.
    await page.getByRole('button', { name: 'Группа → объявление', exact: true }).click();
    await expect(rows).toHaveCount(24);
    await expect(summary).toContainText('Вложенность: Группа объявлений → Объявление');

    await page.locator('.grouping-builder__select [role="combobox"]').click();
    await page.getByRole('option', { name: /Кампания/ }).first().click();
    await page.keyboard.press('Escape');
    await expect(page.locator('.grouping-level')).toHaveCount(3);

    const moveCampaignUp = page.getByRole('button', { name: /Поднять «Кампания»/ });
    await moveCampaignUp.click();
    await moveCampaignUp.click();
    await expect(summary).toContainText('Вложенность: Кампания → Группа объявлений → Объявление');
    await expect(rows).toHaveCount(28);

    // Сортировка по названию группировки (первый клик — по возрастанию).
    await table.getByRole('button', { name: /Группировка/ }).click();
    await expect(summary).not.toContainText('сортировка');
    await expect(rows.first().locator('.tree-cell__name')).toHaveText('Мастер кампаний — новинки');

    // Поиск по названию на выбранных уровнях: остаётся ветка «Корзина» (кампания → группа → 2 объявления).
    const searchInput = page.getByLabel('Поиск по строкам отчёта');
    await searchInput.fill('Корзина');
    await expect(rows).toHaveCount(4);
    await expect(table).toContainText('Корзина');
    await expect(table).not.toContainText('Бренд и доставка');
    await searchInput.fill('');
    await expect(rows).toHaveCount(28);

    // Экспорт CSV: все строки дерева, включая полный путь и наследуемые колонки группировок.
    const downloadPromise = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Экспорт CSV' }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toMatch(/^grouped_campaign_group_ad_.*\.csv$/);
    const csvPath = await download.path();
    expect(csvPath).toBeTruthy();
    const csvText = await readFile(csvPath as string, 'utf8');
    expect(csvText).toContain('Уровень вложенности;Группировка;Путь;Кампания;Группа объявлений;Объявление');
    expect(csvText).toContain('Поиск — общие запросы');
    expect(csvText.trim().split(/\r?\n/).length).toBeGreaterThanOrEqual(29);

    // Возврат к схеме «По кампаниям» — снова полные метрики и модель атрибуции.
    await page.getByRole('button', { name: 'По кампаниям', exact: true }).click();
    await expect(rows).toHaveCount(4);
    await expect(page.getByRole('radio', { name: 'Последний переход' })).toBeVisible();
    await expect(table.locator('thead')).toContainText('ROAS');
  });

  test('срезы аудитории и ассоциированные конверсии', async ({ page }) => {
    await loginAs(page);
    await page.goto('/reports');
    await expect(page.getByRole('tab', { name: 'Кампании и группировки' })).toHaveAttribute('aria-selected', 'true');

    // Вкладка «Срезы»: по умолчанию — соцдем, полные метрики.
    await page.getByRole('tab', { name: 'Срезы' }).click();
    await expect(page.locator('.ui-table tbody tr').first()).toBeVisible();
    await expect(page.locator('.filter-summary')).toContainText('Директ + Метрика');

    // Добавляем срез «Платёжеспособность» → только директовские метрики и пояснение.
    await page.getByRole('combobox', { name: /Срезы/ }).click();
    await page.getByRole('option', { name: /Платёжеспособность/ }).click();
    await page.keyboard.press('Escape');
    await expect(page.locator('.reports-note')).toContainText('Директа');
    await expect(page.locator('.filter-summary')).toContainText('только данные Директа');
    await expect(page.locator('.ui-table thead')).toContainText('CPA по Директу');
    await expect(page.locator('.ui-table tbody tr').first()).toBeVisible();

    // Вкладка «Ассоциированные конверсии».
    await page.getByRole('tab', { name: 'Ассоциированные конверсии' }).click();
    await expect(page.locator('.summary-grid')).toContainText('Ассоциированные конверсии');
    await expect(page.locator('.summary-grid')).toContainText('Доля от всех конверсий');
    await expect(page.locator('.reports-note')).toContainText('Учитываются конверсии');
    await expect(page.locator('.ui-table tbody tr').first()).toBeVisible();
  });

  test('настройки: синхронизация, пользователи, API-токены и публичный API /v1', async ({ page, request }) => {
    await loginAs(page);
    await page
      .getByRole('navigation', { name: 'Основная навигация', exact: true })
      .getByRole('link', { name: 'Настройки' })
      .click();
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByRole('heading', { name: 'Настройки', level: 1 })).toBeVisible();

    // Аккаунты и счётчик подключены (демо-режим).
    await expect(page.getByText('ООО «Ромашка» — Директ').first()).toBeVisible();
    await expect(page.getByText('Сайт romashka.ru — Метрика').first()).toBeVisible();

    // Модалка подключения Яндекса в демо-режиме объясняет настройку OAuth.
    await page.getByRole('button', { name: 'Подключить Яндекс' }).first().click();
    const connectDialog = page.getByRole('dialog', { name: 'Подключить Яндекс' });
    await expect(connectDialog).toContainText('демо-режим');
    await connectDialog.locator('.ui-modal__footer').getByRole('button', { name: 'Закрыть' }).click();

    // Ручное обновление: модалка с периодом по умолчанию (14 дней), запуск, прогресс и журнал.
    const manualButton = page.getByRole('button', { name: 'Обновить данные' });
    await expect(manualButton).toBeEnabled();
    await manualButton.click();
    const manualDialog = page.getByRole('dialog', { name: 'Обновить данные за период' });
    await expect(manualDialog).toBeVisible();
    await expect(manualDialog.locator('input[type="date"]').first()).not.toHaveValue('');
    await manualDialog.getByRole('button', { name: 'Запустить обновление' }).click();
    await expect(manualDialog).toBeHidden();

    const runsTable = page.getByRole('table', { name: 'Журнал запусков синхронизации' });
    await expect(runsTable.locator('tbody tr').first()).toContainText('Ручное обновление', { timeout: 60_000 });
    await expect(runsTable.locator('tbody tr').first()).toContainText('Успешно');
    await expect(manualButton).toBeEnabled({ timeout: 60_000 });

    // Полная перезагрузка истории: отдельное действие с обязательным подтверждением.
    await page.getByRole('button', { name: 'Перезагрузить историю за 2 года' }).click();
    const fullDialog = page.getByRole('dialog', { name: 'Перезагрузить историю за 2 года?' });
    const fullConfirm = fullDialog.getByRole('button', { name: 'Перезагрузить историю' });
    await expect(fullConfirm).toBeDisabled();
    await fullDialog.getByRole('checkbox').check();
    await expect(fullConfirm).toBeEnabled();
    await fullDialog.getByRole('button', { name: 'Отмена' }).click();
    await expect(fullDialog).toBeHidden();

    // Пользователи: валидация, создание и деактивация.
    await page.getByRole('tab', { name: 'Пользователи' }).click();
    const usersTable = page.getByRole('table', { name: 'Пользователи системы' });
    await expect(usersTable).toContainText('admin@director.local');
    await page.getByRole('button', { name: 'Создать пользователя' }).click();
    const createUserDialog = page.getByRole('dialog', { name: 'Создать пользователя' });
    await createUserDialog.getByRole('button', { name: 'Создать пользователя' }).click();
    await expect(createUserDialog).toContainText('Укажите email пользователя');
    await expect(createUserDialog).toContainText('Придумайте пароль');

    const newUserEmail = `e2e-${SUFFIX}@director.local`;
    await createUserDialog.getByLabel('Email').fill(newUserEmail);
    await createUserDialog.getByLabel('Имя').fill('E2E Проверка');
    await createUserDialog.getByLabel('Пароль', { exact: true }).fill('TestPass12345!');
    await createUserDialog.getByRole('button', { name: 'Создать пользователя' }).click();
    await expect(createUserDialog).toBeHidden();
    const newUserRow = usersTable.locator('tbody tr', { hasText: newUserEmail });
    await expect(newUserRow).toContainText('Активен');

    await page.getByRole('button', { name: `Действия с пользователем ${newUserEmail}` }).click();
    await page.getByRole('menuitem', { name: 'Деактивировать' }).click();
    const deactivateDialog = page.getByRole('dialog', { name: 'Деактивировать пользователя?' });
    await deactivateDialog.getByRole('button', { name: 'Деактивировать' }).click();
    await expect(deactivateDialog).toBeHidden();
    await expect(newUserRow).toContainText('Деактивирован');

    // API-токены: валидация, создание (токен показывается один раз), журнал использования, отзыв.
    await page.getByRole('tab', { name: 'API-токены' }).click();
    await expect(page).toHaveURL(/tab=tokens/);
    await page.getByRole('button', { name: 'Создать токен' }).first().click();
    const createTokenDialog = page.getByRole('dialog', { name: 'Создать API-токен' });
    await createTokenDialog.getByRole('button', { name: 'Создать токен' }).click();
    await expect(createTokenDialog).toContainText('Укажите название токена');
    const tokenName = `E2E BI токен ${SUFFIX}`;
    await createTokenDialog.getByLabel('Название токена').fill(tokenName);
    await createTokenDialog.getByRole('button', { name: 'Создать токен' }).click();

    const revealDialog = page.getByRole('dialog', { name: 'Токен создан' });
    await expect(revealDialog).toBeVisible();
    const token = (await revealDialog.locator('.token-reveal__value').innerText()).trim();
    expect(token).toMatch(/^drc_[A-Za-z0-9_-]+$/);
    await revealDialog.getByRole('button', { name: 'Я сохранил токен' }).click();
    await expect(revealDialog).toBeHidden();

    // Публичный API /v1: отчёт с группировками и единый формат ошибок.
    const authHeaders = { Authorization: `Bearer ${token}` };
    const groupedResponse = await request.get('/v1/reports/grouped?group_by=campaign,group&page_size=10', {
      headers: authHeaders,
    });
    expect(groupedResponse.status()).toBe(200);
    const groupedBody = await groupedResponse.json();
    expect(groupedBody.meta.metric_scope).toBe('direct');
    expect(groupedBody.meta.grouping_keys).toEqual(['campaign', 'group']);
    expect(groupedBody.meta.note).toContain('Директа');
    expect(groupedBody.data.length).toBe(4);
    expect(groupedBody.data[0].children.length).toBe(2);
    expect(groupedBody.pagination.total).toBe(4);

    const fullResponse = await request.get('/v1/reports/grouped?group_by=campaign', { headers: authHeaders });
    expect(fullResponse.status()).toBe(200);
    expect((await fullResponse.json()).meta.metric_scope).toBe('full');

    const badResponse = await request.get('/v1/reports/grouped?group_by=campaign,unknown', { headers: authHeaders });
    expect(badResponse.status()).toBe(422);
    expect((await badResponse.json()).error.code).toBe('validation_error');

    const unauthorized = await request.get('/v1/reports/grouped');
    expect(unauthorized.status()).toBe(401);
    expect((await unauthorized.json()).error.code).toBe('unauthorized');

    // Перезагрузка страницы сохраняет вкладку (query-параметр tab=tokens) и показывает журнал использования.
    await page.reload();
    await expect(page.getByRole('heading', { name: 'API-токены' })).toBeVisible();
    const usageTable = page.getByRole('table', { name: 'Журнал использования API-токенов' });
    await expect(usageTable).toContainText('/v1/reports/grouped');

    // Отзыв токена: статус в таблице и 401 token_revoked в API.
    const tokensTable = page.getByRole('table', { name: 'API-токены', exact: true });
    const tokenRow = tokensTable.getByRole('row', { name: new RegExp(tokenName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) });
    await expect(tokenRow).toContainText('Активен');
    await tokenRow.getByRole('button', { name: 'Отозвать' }).click();
    const revokeDialog = page.getByRole('dialog', { name: 'Отозвать API-токен?' });
    await revokeDialog.getByRole('button', { name: 'Отозвать токен' }).click();
    await expect(revokeDialog).toBeHidden();
    await expect(tokenRow).toContainText('Отозван');

    const revokedResponse = await request.get('/v1/reports/grouped', { headers: authHeaders });
    expect(revokedResponse.status()).toBe(401);
    expect(['token_revoked', 'unauthorized']).toContain((await revokedResponse.json()).error.code);

    // Витрина компонентов доступна администратору.
    await page.goto('/showcase');
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  });
});

test.describe('MVP: мобильная версия', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('мобильная навигация, конструктор отчёта и bottom sheet', async ({ page }) => {
    await loginAs(page);
    const mobileNav = page.getByRole('navigation', { name: 'Основная навигация (мобильная)' });
    await expect(mobileNav).toBeVisible();
    await mobileNav.getByRole('link', { name: 'Отчёты' }).click();
    await expect(page).toHaveURL(/\/reports$/);

    const rows = page.locator('.grouped-table tbody tr');
    await expect(rows).toHaveCount(4);

    // Страница не переполняется по горизонтали (таблица прокручивается внутри контейнера).
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);

    // Множественный выбор группировок открывается как bottom sheet.
    await page.locator('.grouping-builder__select [role="combobox"]').click();
    const sheet = page.locator('.ui-sheet');
    await expect(sheet).toBeVisible();
    await expect(sheet).toContainText('Группировки');
    await page.getByRole('option', { name: /Группа объявлений/ }).click();
    await sheet.getByRole('button', { name: 'Закрыть' }).click();
    await expect(sheet).toBeHidden();

    // Добавлена вторая группировка → директовские метрики и пояснение.
    await expect(page.locator('.reports-note')).toContainText('Директа');
    await expect(page.locator('.grouped-table thead')).not.toContainText('ROAS');
    await expect(rows).toHaveCount(12);
  });
});
