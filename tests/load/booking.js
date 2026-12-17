// k6 alternative:  k6 run -e GW=http://localhost:8080 tests/load/booking.js
import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  stages: [{ duration: '1m', target: 50 }, { duration: '8m', target: 200 }, { duration: '1m', target: 0 }],
  thresholds: { 'http_req_duration{name:book}': ['p(95)<800'], 'http_req_failed{name:book}': ['rate<0.01'] },
};
const GW = __ENV.GW || 'http://localhost:8080';
const DEPTS = ['general_medicine', 'dermatology', 'cardiology', 'orthopaedics', 'paediatrics', 'ent'];

export function setup() {
  const r = http.post(`${GW}/identity/v1/auth/login`, JSON.stringify({ username: 'reception1', password: __ENV.PW || 'Synthetic#2026' }),
    { headers: { 'Content-Type': 'application/json' } });
  return { h: { Authorization: `Bearer ${r.json('access_token')}`, 'Content-Type': 'application/json' } };
}

export default function (data) {
  const d = new Date(Date.now() + (1 + Math.floor(Math.random() * 6)) * 86400000).toISOString().slice(0, 10);
  const dept = DEPTS[Math.floor(Math.random() * DEPTS.length)];
  const s = http.get(`${GW}/appointment/v1/appointments/slots?date=${d}&department=${dept}`, { headers: data.h, tags: { name: 'search' } });
  const slots = s.status === 200 ? s.json() : [];
  if (slots.length) {
    const b = http.post(`${GW}/appointment/v1/appointments`, JSON.stringify({ slot_id: slots[0].slot_id, patient_id: 'P-000001', channel: 'reception' }),
      { headers: data.h, tags: { name: 'book' }, responseCallback: http.expectedStatuses(201, 409) });
    check(b, { 'booked or conflict': (r) => r.status === 201 || r.status === 409 });
  }
  sleep(1);
}
