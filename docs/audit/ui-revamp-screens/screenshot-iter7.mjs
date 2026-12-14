process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';
import { chromium } from '@playwright/test';
import fs from 'node:fs';

const base = process.env.E2E_BASE_URL ?? 'https://localhost';
const out = 'C:/Users/Rajesh/Documents/My Apps/GitHub/PeaOps-ERP/docs/audit/ui-revamp-screens/iter7';
fs.mkdirSync(out, { recursive: true });
const results = [];

// Seed via API: inter-state supplier + posted AP invoice (₹5,000 @18% -> IGST 900)
const loginRes = await fetch(`${base}/api/v1/auth/login`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ company_id: 1, username: 'admin', password: 'Admin@123456' }),
});
const loginText = await loginRes.text();
results.push(`api login: ${loginRes.status} ${loginText.slice(0, 80)}`);
const login = JSON.parse(loginText);
const H = { 'Content-Type': 'application/json', Authorization: `Bearer ${login.access_token}` };
const today = new Date().toISOString().slice(0, 10);
const partyRes = await fetch(`${base}/api/v1/parties`, {
  method: 'POST', headers: H,
  body: JSON.stringify({ company_id: 1, party_type: 'supplier', code: `ITC-${Date.now() % 100000}`, name: 'Inter State Supplier', gstin: '27FGHIJ5678K1Z2', credit_limit: 1000000 }),
});
const party = await partyRes.json();
results.push(`party create: ${partyRes.status} id=${party.id}`);
if (party.id) {
  const invRes = await fetch(`${base}/api/v1/invoices`, {
    method: 'POST', headers: H,
    body: JSON.stringify({ company_id: 1, party_id: party.id, invoice_type: 'ap', invoice_date: today, due_date: today, lines: [{ description: 'ITC screenshot goods', quantity: 1, unit_price: 5000, tax_rate: 18 }] }),
  });
  const inv = await invRes.json();
  results.push(`ap invoice create: ${invRes.status} ${inv.number || JSON.stringify(inv).slice(0, 120)}`);
  if (inv.id) {
    const postRes = await fetch(`${base}/api/v1/invoices/${inv.id}/post`, { method: 'POST', headers: H, body: '{}' });
    results.push(`ap invoice post: ${postRes.status}`);
  }
}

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

await page.goto(base + '/#/finance/gst-inward', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2800);
const inwardText = await page.locator('.panel').first().innerText().catch(() => '');
results.push(`inward shows IGST row: ${inwardText.includes('900')}`);
await page.screenshot({ path: `${out}/01-gst-inward.png`, fullPage: true });

await page.goto(base + '/#/finance/itc-summary', { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(2500);
const itcText = await page.locator('.panel').first().innerText().catch(() => '');
results.push(`itc summary rows visible: ${itcText.includes('IGST') && itcText.includes('Total')}`);
await page.screenshot({ path: `${out}/02-itc-summary.png`, fullPage: true });

await ctx.close();
await browser.close();
fs.writeFileSync(`${out}/qa-notes.txt`, results.join('\n') + '\n');
console.log(results.join('\n'));
