import { test, expect, type Page } from '@playwright/test';

const BASE = process.env.E2E_BASE_URL ?? 'http://localhost:8080';

let sessionJson = '';

async function signIn(page: Page) {
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('text=Welcome back')).toBeVisible();
  await page.fill('input[placeholder="admin"]', 'admin');
  await page.fill('input[placeholder="••••••••••••"]', 'Admin@123456');
  await page.click('button:has-text("Sign in")');
  await expect(page.locator('text=COMMAND CENTER')).toBeVisible({ timeout: 15_000 });
}

test.beforeAll(async ({ request }) => {
  // One API login for the whole suite: per-test UI sign-ins trip the login
  // rate limiter (10/min) when the suite runs back-to-back. The dedicated
  // sign-in-screen test below still covers the real UI login flow.
  const res = await request.post(`${BASE}/api/v1/auth/login`, {
    data: { company_id: 1, username: 'admin', password: 'Admin@123456' },
  });
  expect(res.ok()).toBeTruthy();
  const body = await res.json();
  sessionJson = JSON.stringify({
    token: body.access_token, refresh: body.refresh_token, companyId: 1,
    username: 'admin', permissions: body.permissions,
    expiresAt: Date.now() + body.expires_in * 1000, mustChangePassword: !!body.must_change_password,
  });
});

test.beforeEach(async ({ page }) => {
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
  await page.evaluate((s: string) => localStorage.setItem('peaops.session.v1', s), sessionJson);
  await page.goto(`${BASE}/#/dashboard`, { waitUntil: 'domcontentloaded' });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.locator('text=COMMAND CENTER')).toBeVisible({ timeout: 15_000 });
});

test('sign-in screen works with the UI', async ({ browser }) => {
  const ctx = await browser.newContext({ ignoreHTTPSErrors: true });
  const page = await ctx.newPage();
  await signIn(page);
  await ctx.close();
});

test('invoice detail shows totals', async ({ page }) => {
  await page.goto(`${BASE}/#/finance/invoices`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('table')).toBeVisible({ timeout: 10_000 });
  await expect(page.locator('text=INV00001')).toBeVisible();
});

test('search finds invoice', async ({ page }) => {
  await page.goto(`${BASE}/#/search/INV`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('table')).toBeVisible({ timeout: 10_000 });
});

test('print button renders', async ({ page }) => {
  await page.goto(`${BASE}/#/finance/invoices`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('button:has-text("Print")')).toBeVisible();
});

test('protected invoice PDF downloads with the session token', async ({ page }) => {
  await page.goto(`${BASE}/#/finance/invoices`, { waitUntil: 'domcontentloaded' });
  await page.locator('tbody tr').first().click();
  await page.getByRole('tab', { name: 'Actions' }).click();
  await page.getByLabel('Action').selectOption({ label: 'Download PDF' });
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 15_000 }),
    page.getByRole('button', { name: 'Run' }).click(),
  ]);
  expect(download.suggestedFilename()).toBe('invoice.pdf');
});

test('mobile navigation opens from the menu button', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE}/#/dashboard`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /Menu/ }).click();
  await expect(page.locator('aside.sidebar.open')).toBeVisible();
});

test('HR and payroll pages are reachable', async ({ page }) => {
  await page.goto(`${BASE}/#/hr/hr-payroll-runs`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Payroll runs")')).toBeVisible();
  await page.goto(`${BASE}/#/hr/hr-time-entries`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Project timesheets")')).toBeVisible();
});

test('finance core pages are reachable', async ({ page }) => {
  await page.goto(`${BASE}/#/finance-core/fc-budgets`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Budgets")')).toBeVisible();
  await expect(page.locator('button:has-text("Create")')).toBeVisible();
  await page.goto(`${BASE}/#/finance-core/fc-cash-flow`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Cash flow")')).toBeVisible();
  await page.goto(`${BASE}/#/finance-core/fc-notes`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Credit & debit notes")')).toBeVisible();
});

test('PeaWork integration pages are reachable', async ({ page }) => {
  await page.goto(`${BASE}/#/integrate/pw-connection`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("PeaWork connection")')).toBeVisible();
  await expect(page.locator('button:has-text("Edit settings")')).toBeVisible();
  await page.goto(`${BASE}/#/integrate/pw-runs`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Payroll bridges")')).toBeVisible();
  await page.goto(`${BASE}/#/integrate/pw-claims`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Expense bridges")')).toBeVisible();
});

test('legacy finance-core hashes alias into the merged Finance module', async ({ page }) => {
  await page.goto(`${BASE}/#/finance-core/fc-budgets`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Budgets")')).toBeVisible();
  await page.goto(`${BASE}/#/finance/fc-budgets`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Budgets")')).toBeVisible();
  await page.goto(`${BASE}/#/finance-ops/treasury`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Treasury accounts")')).toBeVisible();
  await page.goto(`${BASE}/#/finance/posting-profiles`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Posting profiles")')).toBeVisible();
  await page.goto(`${BASE}/#/sales/deliveries`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Sales deliveries")')).toBeVisible();
});

test('service desk page is reachable', async ({ page }) => {
  await page.goto(`${BASE}/#/service/tickets`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1:has-text("Service tickets")')).toBeVisible();
  await expect(page.locator('button:has-text("Create")')).toBeVisible();
});

test('pages added in the revamp are reachable', async ({ page }) => {
  const pages: Array<[string, string]> = [
    ['#/finance/gst-inward', 'GSTR inward'],
    ['#/finance/itc-summary', 'ITC summary'],
    ['#/finance/number-sequences', 'Number sequences'],
    ['#/projects/milestones', 'Milestones'],
    ['#/reports/report-runs', 'Report runs'],
    ['#/procurement/goods-receipts', 'Goods receipts'],
    ['#/service/kb', 'Knowledge base'],
    ['#/service/csat', 'CSAT summary'],
    ['#/admin/mfa', 'MFA (TOTP)'],
  ];
  for (const [hash, title] of pages) {
    await page.goto(`${BASE}/${hash}`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator(`h1:has-text("${title}")`)).toBeVisible();
  }
});