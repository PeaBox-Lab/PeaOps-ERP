import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter4';
fs.mkdirSync(out, { recursive: true });
const results = [];
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 950 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage();
page.on('pageerror', e => results.push(`pageerror: ${e.message}`));
await page.goto(base + '/#/dashboard', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(1200);
await page.getByLabel(/Username/).fill('admin');
await page.getByLabel(/Password/).fill('Admin@123456');
await page.getByRole('button', { name: /^Sign in$/ }).click();
await page.waitForTimeout(3500);
await page.screenshot({ path: `${out}/01-dashboard-linked-tiles.png`, fullPage: true });
results.push(`metric links: ${await page.locator('a.metricLink').count()}`);

// Renovated sales order form: item is a select in lines
await page.goto(base + '/#/sales/orders?tab=create', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2500);
await page.screenshot({ path: `${out}/02-sales-order-create.png`, fullPage: true });
results.push(`line item selects: ${await page.locator('.lineRow select').count()}`);

// Quotes page: convert action present in Actions tab
await page.goto(base + '/#/sales/quotes', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(600);
const actionLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`convert on Quotes page: ${actionLabels.includes('Convert quote')}`);
await page.screenshot({ path: `${out}/03-quotes-actions.png`, fullPage: true });

// Payroll runs: statutory downloads in Actions
await page.goto(base + '/#/hr/hr-payroll-runs', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(600);
const runLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`statutory summary action: ${runLabels.includes('statutory summary')}`);
await page.screenshot({ path: `${out}/04-payroll-runs-actions.png`, fullPage: true });

// Settings page tab reads Edit settings
await page.goto(base + '/#/admin/smtp', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
results.push(`settings tab label: ${await page.getByRole('tab', { name: /Edit settings/ }).isVisible().catch(() => false)}`);
await page.screenshot({ path: `${out}/05-smtp-settings.png`, fullPage: true });

// Orders: deliver action warehouse is a select; integrated invoice present
await page.goto(base + '/#/sales/orders', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(500);
await page.getByLabel('Action').selectOption({ label: 'Deliver order' }).catch(e => results.push(`deliver select failed: ${e.message}`));
await page.waitForTimeout(1500);
results.push(`warehouse select in deliver form: ${await page.locator('select').count() >= 2}`);
await page.screenshot({ path: `${out}/06-deliver-order.png`, fullPage: true });

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
