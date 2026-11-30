import http from 'k6/http';
import { check, sleep } from 'k6';

// Baseline: VUS=25, DURATION=30s, ~2143 requests, 0 failures, p95 ~406ms.
// Gates below are deliberately looser than the baseline to catch regressions.
export const options = {
  vus: Number(__ENV.VUS || 25),
  duration: __ENV.DURATION || '30s',
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<800'],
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
  return { BASE, TOKEN: login.json('access_token') };
}

export default function (data) {
  const h = { headers: { Authorization: `Bearer ${data.TOKEN}` } };
  const company = __ENV.COMPANY_ID || 1;

  const endpoints = [
    `${data.BASE}/api/v1/health/ready`,
    `${data.BASE}/api/v1/items?company_id=${company}`,
    `${data.BASE}/api/v1/accounts?company_id=${company}`,
    `${data.BASE}/api/v1/reports/kpis?company_id=${company}`,
    `${data.BASE}/api/v1/reports/sales-performance?company_id=${company}`,
    `${data.BASE}/api/v1/invoices?company_id=${company}`,
    `${data.BASE}/api/v1/search?company_id=${company}&q=Bench&limit=5`,
  ];

  for (const url of endpoints) {
    const res = http.get(url, h);
    check(res, { '200': r => r.status === 200 });
  }
  sleep(1);
}
