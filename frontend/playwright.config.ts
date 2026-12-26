import { defineConfig, devices } from '@playwright/test';

/**
 * E2E-конфигурация MVP (T-023).
 *
 * Тесты запускаются против поднятых backend (http://127.0.0.1:8000) и frontend
 * (http://localhost:5173, Vite проксирует /api, /v1, /docs, /openapi.json на backend).
 * Другой адрес frontend можно задать через E2E_BASE_URL.
 *
 * Запуск:
 *   cd frontend && npm run test:e2e
 *   cd frontend && npm run test:e2e -- --headed
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL: process.env.E2E_BASE_URL || 'http://localhost:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
    locale: 'ru-RU',
    viewport: { width: 1440, height: 1000 },
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 1440, height: 1000 },
      },
    },
  ],
});
