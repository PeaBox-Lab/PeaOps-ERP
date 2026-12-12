import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter3';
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
await page.waitForTimeout(3000);

// Merged Finance sidebar with groups
await page.goto(base + '/#/finance/invoices', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2500);
await page.screenshot({ path: `${out}/01-finance-merged.png`, fullPage: true });
const sidebarText = await page.locator('.sidebar').innerText();
for (const g of ['Accounting & GL', 'Receivables & payables', 'Banking & treasury', 'Budgets, FX & assets', 'India tax (GST / TDS)'])
  results.push(`group "${g}" in sidebar: ${sidebarText.toLowerCase().includes(g.toLowerCase())}`);
results.push(`old Finance core label gone: ${!sidebarText.includes('Finance core')}`);

// Legacy alias resolves
await page.goto(base + '/#/finance-core/fc-budgets', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
results.push(`alias fc-budgets -> budgets h1: ${await page.locator('h1:has-text("Budgets")').isVisible().catch(() => false)} url=${page.url()}`);
await page.screenshot({ path: `${out}/02-alias-budgets.png`, fullPage: true });

// Folded duplicate alias
await page.goto(base + '/#/finance-core/fc-journal-reversals', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
results.push(`alias journal-reversals -> Journal entries h1: ${await page.locator('h1:has-text("Journal entries")').isVisible().catch(() => false)}`);

// New list-backed pages
for (const [hash, name] of [['#/finance/posting-profiles', 'posting-profiles'], ['#/finance/number-sequences', 'number-sequences'], ['#/sales/deliveries', 'deliveries'], ['#/procurement/goods-receipts', 'goods-receipts'], ['#/reports/report-runs', 'report-runs']]) {
  await page.goto(base + '/' + hash, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1800);
  results.push(`${name} rendered: ${await page.locator('.panel').first().isVisible().catch(() => false)} url=${page.url().split('#')[1]}`);
}
await page.screenshot({ path: `${out}/03-report-runs.png`, fullPage: true });

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
