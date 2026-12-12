import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter6';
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
await page.waitForTimeout(4000);
results.push(`alert strip visible: ${await page.locator('.alertStrip').isVisible().catch(() => false)}`);
await page.screenshot({ path: `${out}/01-dashboard-alerts.png`, fullPage: true });

// Money formatting in tables
await page.goto(base + '/#/finance/invoices', { waitForTimeout: 10, waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2500);
const bodyText = await page.locator('tbody').innerText().catch(() => '');
results.push(`money formatted (₹ in table): ${bodyText.includes('₹')}`);
await page.screenshot({ path: `${out}/02-invoices-money.png`, fullPage: true });

// Project tasks: List tasks action
await page.goto(base + '/#/projects/tasks', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(500);
const taskLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`List tasks action: ${taskLabels.includes('List tasks')}`);
await page.screenshot({ path: `${out}/03-project-tasks.png`, fullPage: true });

// Deliveries: e-way status action
await page.goto(base + '/#/sales/deliveries', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(500);
const delLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`e-way status action on deliveries: ${delLabels.includes('e-way bill status')}`);
await page.screenshot({ path: `${out}/04-deliveries-eway.png`, fullPage: true });

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
