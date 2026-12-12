import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter1';
fs.mkdirSync(out, { recursive: true });

const browser = await chromium.launch({ headless: true });
const results = [];

// Desktop flow
{
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 950 }, ignoreHTTPSErrors: true });
  const page = await ctx.newPage();
  page.on('console', m => { if (m.type() === 'error') results.push(`console-error: ${m.text()}`); });
  await page.goto(base + '/#/dashboard', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${out}/01-login.png` });
  // Login form fields (labels)
  await page.getByLabel(/Username/).fill('admin');
  await page.getByLabel(/Password/).fill('Admin@123456');
  await page.getByRole('button', { name: /^Sign in$/ }).click();
  await page.waitForTimeout(3500);
  await page.screenshot({ path: `${out}/02-dashboard.png`, fullPage: true });
  const title = await page.title();
  results.push(`desktop title: ${title}`);

  // Finance invoices list + row selection
  await page.goto(base + '/#/finance/invoices', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(3000);
  await page.screenshot({ path: `${out}/03-invoices-list.png`, fullPage: true });
  const firstRow = page.locator('tbody tr').first();
  if (await firstRow.count()) {
    await firstRow.click();
    await page.waitForTimeout(800);
    const chip = await page.locator('.selectedChip').count();
    results.push(`selected chip visible: ${chip > 0}`);
    await page.screenshot({ path: `${out}/04-invoices-selected.png`, fullPage: true });
  } else results.push('no invoice rows found');

  // Create invoice (typed form): party must NOT be pre-selected
  await page.getByRole('tab', { name: /New|Create/ }).first().click().catch(() => {});
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${out}/05-invoice-create.png`, fullPage: true });
  await ctx.close();
}

// Mobile flow: drawer navigation at 390px (P0 regression test)
{
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, ignoreHTTPSErrors: true, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  await page.goto(base + '/#/dashboard', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1500);
  await page.getByLabel(/Username/).fill('admin').catch(() => {});
  await page.getByLabel(/Password/).fill('Admin@123456').catch(() => {});
  await page.getByRole('button', { name: /^Sign in$/ }).click().catch(() => {});
  await page.waitForTimeout(3500);
  await page.screenshot({ path: `${out}/06-mobile-dashboard.png` });
  const toggle = page.locator('.mobileNavToggle');
  results.push(`mobile toggle visible: ${await toggle.isVisible().catch(() => false)}`);
  await toggle.click().catch(e => results.push(`toggle click failed: ${e.message}`));
  await page.waitForTimeout(700);
  const sidebarVisible = await page.locator('.sidebar.open').isVisible().catch(() => false);
  results.push(`mobile drawer opens: ${sidebarVisible}`);
  await page.screenshot({ path: `${out}/07-mobile-drawer.png` });
  await page.keyboard.press('Escape');
  await page.waitForTimeout(500);
  const closed = await page.locator('.sidebar.open').count() === 0;
  results.push(`escape closes drawer: ${closed}`);
  await ctx.close();
}

await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
