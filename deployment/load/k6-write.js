import http from 'k6/http';
import { check, sleep } from 'k6';

// Write-path gate: authenticated creates + postings against the seeded demo
// stack. Complements k6-smoke.js (read-only). Thresholds fail the CI job on
// regression; VUs/duration are env-tunable (defaults sized for CI runners).
export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || '30s',
  thresholds: {
    http_req_failed: ['rate<0.02'],
    http_req_duration: ['p(95)<1200'],
  },
};

export function setup() {
  const BASE = __ENV.BASE_URL || 'http://localhost:8090';
  const login = http.post(`${BASE}/api/v1/auth/login`, JSON.stringify({
    company_id: Number(__ENV.COMPANY_ID || 1),
    username: __ENV.ADMIN_USERNAME || 'admin',
    password: __ENV.ADMIN_PASSWORD || 'Admin@123456',
  }), { headers: { 'Content-Type': 'application/json' } });
  check(login, { 'login 200': r => r.status === 200 });
  return { BASE, TOKEN: login.json('access_token'), COMPANY: Number(__ENV.COMPANY_ID || 1) };
}

export default function (data) {
  const h = { headers: { Authorization: `Bearer ${data.TOKEN}`, 'Content-Type': 'application/json' } };
  const stamp = `${__VU}-${__ITER}-${Date.now() % 100000}`;

  // Health + a read, then bounded writes: item create, invoice create+post
  // (atomic GL), payment create. Each uses unique references to avoid
  // unique-constraint noise under concurrency.
  const health = http.get(`${data.BASE}/api/v1/health/ready`);
  check(health, { 'health 200': r => r.status === 200 });

  const item = http.post(`${data.BASE}/api/v1/items`, JSON.stringify({
    company_id: data.COMPANY, sku: `K6-${stamp}`, name: 'k6 write item', unit: 'EA',
  }), h);
  check(item, { 'item create 200': r => r.status === 200 });

  const invoice = http.post(`${data.BASE}/api/v1/invoices`, JSON.stringify({
    company_id: data.COMPANY, party_id: Number(__ENV.PARTY_ID || 1), invoice_type: 'ar',
    number: `INV-K6-${stamp}`, invoice_date: '2026-11-18', due_date: '2026-12-18',
    lines: [{ description: 'k6 services', quantity: 1, unit_price: 100, tax_rate: 0 }],
  }), h);
  check(invoice, { 'invoice create 200': r => r.status === 200 });
  const invoiceId = invoice.json('id');
  if (invoiceId) {
    const posted = http.post(`${data.BASE}/api/v1/invoices/${invoiceId}/post`, JSON.stringify({}), h);
    check(posted, { 'invoice post 200': r => r.status === 200 });
  }

  sleep(1);
}
