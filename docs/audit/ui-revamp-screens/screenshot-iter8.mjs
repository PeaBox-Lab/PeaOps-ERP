import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter8';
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

// Knowledge base: create + publish an article through the UI
await page.goto(base + '/#/service/kb', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: /New article/ }).click();
await page.waitForTimeout(800);
await page.getByLabel(/Title/).fill('Reset your password');
await page.getByLabel(/Body/).fill('Open Settings, choose Change password, and enter a 12+ character password.');
await page.getByLabel(/Status/).selectOption('published').catch(() => {});
await page.getByRole('button', { name: /^Save$/ }).click();
await page.waitForTimeout(2500);
await page.getByRole('tab', { name: 'View' }).click().catch(() => {});
await page.waitForTimeout(1500);
const kbText = await page.locator('tbody').innerText().catch(() => '');
results.push(`article listed after create: ${kbText.includes('Reset your password')}`);
await page.screenshot({ path: `${out}/01-kb-list.png`, fullPage: true });

// Select the article -> detail drawer shows body
const row = page.locator('tbody tr').first();
if (await row.count()) { await row.click(); await page.waitForTimeout(700); }
results.push(`detail drawer: ${await page.locator('.detailDrawer').isVisible().catch(() => false)}`);
await page.screenshot({ path: `${out}/02-kb-detail.png`, fullPage: true });

// CSAT summary page renders rows
await page.goto(base + '/#/service/csat', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2200);
const csatText = await page.locator('.panel').first().innerText().catch(() => '');
results.push(`csat rows: ${csatText.includes('Average rating')}`);
await page.screenshot({ path: `${out}/03-csat-summary.png`, fullPage: true });

// Ticket CSAT actions present
await page.goto(base + '/#/service/tickets', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(500);
const labels = await page.locator('select').last().innerText().catch(() => '');
results.push(`ticket CSAT actions: ${labels.includes('CSAT')}`);

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
