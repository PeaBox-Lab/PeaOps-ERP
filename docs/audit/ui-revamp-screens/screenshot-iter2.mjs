import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter2';
fs.mkdirSync(out, { recursive: true });
const results = [];
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 950 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage();
await page.goto(base + '/#/dashboard', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(1200);
await page.getByLabel(/Username/).fill('admin');
await page.getByLabel(/Password/).fill('Admin@123456');
await page.getByRole('button', { name: /^Sign in$/ }).click();
await page.waitForTimeout(3000);

// Module root redirects to first page
await page.goto(base + '/#/finance', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
results.push(`module root redirect -> ${page.url()}`);
await page.screenshot({ path: `${out}/01-module-root-redirect.png`, fullPage: true });

// Invoices: row click opens detail drawer
await page.goto(base + '/#/finance/invoices', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2500);
const firstRow = page.locator('tbody tr').first();
if (await firstRow.count()) {
  await firstRow.click();
  await page.waitForTimeout(700);
  results.push(`detail drawer visible: ${await page.locator('.detailDrawer').isVisible().catch(() => false)}`);
}
await page.screenshot({ path: `${out}/02-invoice-detail-drawer.png`, fullPage: true });

// Deep link with ?tab=create
await page.goto(base + '/#/finance/invoices?tab=create', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(1800);
results.push(`tab=create form visible: ${await page.locator('h2:has-text("New customer invoice")').isVisible().catch(() => false)}`);

// Page search combobox
await page.getByLabel('Find a page').fill('trial');
await page.waitForTimeout(600);
await page.screenshot({ path: `${out}/03-page-search.png`, fullPage: true });
await page.locator('.pageSearchResults button').first().click();
await page.waitForTimeout(2000);
results.push(`page search navigated -> ${page.url()}`);

// GET action result panel: project profitability via Projects page select action? Use payslip detail on HR payslips (GET action toasts before; now panel).
await page.goto(base + '/#/hr/hr-payslips', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2500);
await page.screenshot({ path: `${out}/04-payslips.png`, fullPage: true });

// 404 state
await page.goto(base + '/#/finance/no-such-page', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(1500);
results.push(`404 panel visible: ${await page.locator('text=Page not found').first().isVisible().catch(() => false)}`);
await page.screenshot({ path: `${out}/05-not-found.png`, fullPage: true });

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
