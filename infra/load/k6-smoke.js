import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  vus: 10,
  duration: '30s',
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<800'],
  },
};

export default function () {
  const base = __ENV.CITRAMAC_BASE_URL || 'http://localhost:8011';
  const response = http.get(`${base}/healthz`);
  check(response, { 'healthz is successful': (r) => r.status === 200 });
  sleep(1);
}
