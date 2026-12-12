import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter5';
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

// MFA page: reset action present
await page.goto(base + '/#/admin/mfa', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2200);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(600);
const mfaLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`MFA reset action: ${mfaLabels.includes('Reset MFA')}`);
await page.screenshot({ path: `${out}/01-mfa-reset.png`, fullPage: true });

// Bulk import + DSR pages reachable (super-admin gated tabs for company admin)
for (const [hash, name] of [['#/admin/bulk-import', 'bulk-import'], ['#/admin/dsr', 'dsr']]) {
  await page.goto(base + '/' + hash, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1500);
  results.push(`${name} page h1: ${await page.locator('h1').first().isVisible().catch(() => false)} (${await page.locator('h1').first().innerText().catch(() => '?')})`);
}
await page.screenshot({ path: `${out}/02-bulk-import-dsr.png`, fullPage: true });

// Milestones page + list action
await page.goto(base + '/#/projects/milestones', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2200);
results.push(`milestones h1: ${await page.locator('h1:has-text("Milestones")').isVisible().catch(() => false)}`);
await page.screenshot({ path: `${out}/03-milestones.png`, fullPage: true });

// Tickets: View comments action
await page.goto(base + '/#/service/tickets', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(500);
const ticketLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`ticket View comments action: ${ticketLabels.includes('View comments')}`);

// Invoices: IRN status + XML actions
await page.goto(base + '/#/finance/invoices', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2000);
await page.getByRole('tab', { name: 'Actions' }).click().catch(() => {});
await page.waitForTimeout(500);
const invLabels = await page.locator('select').last().innerText().catch(() => '');
results.push(`IRN status action: ${invLabels.includes('e-invoice status')}`);
results.push(`e-invoice XML action: ${invLabels.includes('XML')}`);
await page.screenshot({ path: `${out}/04-invoice-actions.png`, fullPage: true });

// Forbidden deep link: smtp as admin:* user IS permitted; use a bogus page check instead
await page.goto(base + '/#/admin/nope', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(1200);
results.push(`unknown admin page -> not-exist panel: ${await page.locator('text=Page not found').isVisible().catch(() => false)}`);

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
