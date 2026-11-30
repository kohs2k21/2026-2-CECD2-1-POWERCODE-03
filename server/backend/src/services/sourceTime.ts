/**
 * 원천 시각 원문 해석 — Detector `server/worker/trend_aggregation.py`의 `parse_source_time`·`source_timezone`과 같은 결과를 내도록 옮긴 것.
 * 파이썬은 `datetime.fromisoformat`(CPython 3.11+ C 구현)을 쓰므로 그 해석 순서(날짜·시각 구분 위치, 시각 성분, 오프셋)를 그대로 따른다.
 * 시험 벡터: server/backend/tests/source-time-vectors.json(trend_aggregation.py를 CPython으로 실행해 적은 값 — tests/trend-read-model.test.mjs가 이 값과 같은지 본다).
 * 칸 배정 결과는 공용 벡터 server/contracts/trend-aggregation-vectors.json `bins`의 시각 원문으로도 확인한다.
 */

/** 시간대 없는 원문에 붙이는 가정 시간대(원본 clock_basis가 verified가 아니면 — trend_aggregation.py TIMEZONE). */
export const ASSUMED_TIMEZONE = 'Asia/Seoul';
const MINUTE_SEC = 60;
const DAY_MS = 86_400_000;

/** Python `str.strip()`이 지우는 공백(유니코드 공백 + \x1c~\x1f). JS `trim()`과 달리 ﻿는 지우지 않는다. */
const PY_SPACE = '\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000';
const PY_STRIP = new RegExp(`^[${PY_SPACE}]+|[${PY_SPACE}]+$`, 'g');

const isDigit = (c: string) => c >= '0' && c <= '9';

/** CPython `parse_digits`: 정확히 n자리 숫자. 문자열 끝 너머는 '\0'(C 문자열)로 본다. */
function digits(s: string, pos: number, n: number): [number, number] | null {
  let value = 0;
  for (let i = 0; i < n; i++) {
    const c = s[pos + i] ?? '\0';
    if (!isDigit(c)) return null;
    value = value * 10 + (c.charCodeAt(0) - 48);
  }
  return [value, pos + n];
}

/** CPython `_find_isoformat_datetime_separator`. -1 = 잘못된 형식. */
function separatorAt(s: string): number {
  const len = s.length;
  if (len === 7) return 7;
  if (s[4] === '-') {
    if (s[5] === 'W') {
      if (len < 8) return -1;
      if (len > 8 && s[8] === '-') {
        if (len === 9) return -1;
        if (len > 10 && isDigit(s[10])) return 8;
        return 10;
      }
      return 8;
    }
    return 10;
  }
  if (s[4] === 'W') {
    let idx = 7;
    for (; idx < len; idx++) if (!isDigit(s[idx])) break;
    if (idx < 9) return idx;
    return idx % 2 === 0 ? 7 : 8;
  }
  return 8;
}

const isLeap = (y: number) => y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
const daysInMonth = (y: number, m: number) => [31, isLeap(y) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
/** 서기 1년 1월 1일 = 1인 서수(proleptic Gregorian, Python `date.toordinal`). */
function toOrdinal(y: number, m: number, d: number) {
  const py = y - 1;
  let days = py * 365 + Math.floor(py / 4) - Math.floor(py / 100) + Math.floor(py / 400);
  for (let month = 1; month < m; month++) days += daysInMonth(y, month);
  return days + d;
}
function fromOrdinal(n: number): [number, number, number] {
  // 1970-01-01 = 서수 719163
  const date = new Date(0);
  date.setUTCFullYear(1970, 0, 1);
  date.setUTCDate(1 + (n - 719163));
  return [date.getUTCFullYear(), date.getUTCMonth() + 1, date.getUTCDate()];
}

/** CPython `iso_to_ymd`: ISO 주 1~52(그해가 53주면 53), 요일 1~7. */
function isoToYmd(year: number, week: number, day: number): [number, number, number] | null {
  if (week <= 0 || week >= 53) {
    let outOfRange = true;
    if (week === 53) {
      const firstWeekday = (toOrdinal(year, 1, 1) + 6) % 7; // 월 = 0
      if (firstWeekday === 3 || (firstWeekday === 2 && isLeap(year))) outOfRange = false;
    }
    if (outOfRange) return null;
  }
  if (day <= 0 || day >= 8) return null;
  const firstWeekday = (toOrdinal(year, 1, 1) + 6) % 7;
  let weekOneMonday = toOrdinal(year, 1, 1) - firstWeekday;
  if (firstWeekday > 3) weekOneMonday += 7;
  return fromOrdinal(weekOneMonday + (week - 1) * 7 + (day - 1));
}

/** CPython `parse_isoformat_date`(구분 위치까지만 넘긴다). */
function parseDate(s: string): [number, number, number] | null {
  let p = 0;
  const y = digits(s, p, 4);
  if (!y) return null;
  p = y[1];
  const sep = s[p] === '-';
  if (sep) p++;
  if (s[p] === 'W') {
    p++;
    const w = digits(s, p, 2);
    if (!w) return null;
    p = w[1];
    let day = 1;
    if (p < s.length) {
      if (sep && s[p++] !== '-') return null;
      const d = digits(s, p, 1);
      if (!d) return null;
      day = d[0];
    }
    return isoToYmd(y[0], w[0], day);
  }
  const m = digits(s, p, 2);
  if (!m) return null;
  p = m[1];
  if (sep && s[p++] !== '-') return null;
  const d = digits(s, p, 2);
  if (!d) return null;
  return [y[0], m[0], d[0]];
}

type HmsF = { rv: number; h: number; m: number; s: number; us: number };
/**
 * CPython `parse_hh_mm_ss_ff(tstr, tstr_end)`. `full`는 시각 문자열 전체(끝 너머 '\0'), [start, end)를 읽는다.
 * rv: 음수 = 실패, 0 = 문자열 끝에서 끝남, 1 = 끝 전에 멈춤(뒤에 오프셋 등).
 */
function parseHmsF(full: string, start: number, end: number): HmsF {
  const out: HmsF = { rv: 0, h: 0, m: 0, s: 0, us: 0 };
  const at = (i: number) => full[i] ?? '\0';
  let p = start;
  let hasSep = true;
  const set = (i: number, v: number) => { if (i === 0) out.h = v; else if (i === 1) out.m = v; else out.s = v; };
  for (let i = 0; i < 3; i++) {
    const r = digits(full, p, 2);
    if (!r) return { ...out, rv: -3 };
    set(i, r[0]);
    p = r[1];
    const c = at(p++);
    if (i === 0) hasSep = c === ':';
    if (p >= end) return { ...out, rv: c !== '\0' ? 1 : 0 };
    if (hasSep && c === ':') continue;
    if (c === '.' || c === ',') break;
    if (!hasSep) p--;
    else return { ...out, rv: -4 };
  }
  const remains = end - p;
  const toParse = remains >= 6 ? 6 : remains;
  if (toParse < 0) return { ...out, rv: -3 };
  const f = digits(full, p, toParse);
  if (!f) return { ...out, rv: -3 };
  p = f[1];
  out.us = toParse > 0 && toParse < 6 ? f[0] * 10 ** (6 - toParse) : f[0];
  while (isDigit(at(p))) p++;
  return { ...out, rv: at(p) !== '\0' ? 1 : 0 };
}

type ParsedTime = { h: number; m: number; s: number; us: number; offset: { sec: number; us: number } | null };
/** CPython `parse_isoformat_time`. */
function parseTime(t: string): ParsedTime | null {
  const end = t.length;
  let tz = 0;
  do {
    const c = t[tz] ?? '\0';
    if (c === 'Z' || c === '+' || c === '-') break;
  } while (++tz < end);
  const time = parseHmsF(t, 0, tz);
  if (time.rv < 0) return null;
  if (tz >= end) return time.rv === 1 ? null : { ...time, offset: null };
  if (t[tz] === 'Z') return (t[tz + 1] ?? '\0') !== '\0' ? null : { ...time, offset: { sec: 0, us: 0 } };
  const sign = t[tz] === '-' ? -1 : 1;
  const zone = parseHmsF(t, tz + 1, end);
  if (zone.rv !== 0) return null;
  return { ...time, offset: { sec: sign * (zone.h * 3600 + zone.m * 60 + zone.s), us: sign * zone.us } };
}

/** 벽시계 → epoch 초(정수, 서기 1~9999년 모두 안전). */
const wallSeconds = (y: number, mo: number, d: number, h: number, mi: number, s: number) =>
  (toOrdinal(y, mo, d) - 719163) * 86400 + h * 3600 + mi * 60 + s;

/** 그 순간(epoch ms)의 IANA 시간대 UTC 오프셋(초). */
function zoneOffsetSec(zone: string, utcMs: number): number {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: zone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', era: 'short' }).formatToParts(new Date(utcMs));
  const value = (type: string) => Number(parts.find((part) => part.type === type)?.value);
  const era = parts.find((part) => part.type === 'era')?.value;
  const year = era === 'BC' || era === 'B' ? 1 - value('year') : value('year');
  const local = wallSeconds(year, value('month'), value('day'), value('hour'), value('minute'), value('second'));
  return local - Math.floor(utcMs / 1000);
}

const IANA_NAME = /^[A-Za-z][A-Za-z0-9_+\-]*(\/[A-Za-z0-9_+\-]+)*$/;
/** Python `ZoneInfo(name)`가 받는 이름인지(대소문자 구분 — 리눅스 tzdata 파일 이름). 못 받으면 null. */
function validZone(name: string): string | null {
  // IANA 이름 꼴만(Detector 운영자 CLI validate_timezone과 같은 정규식). `+09:00`·`+0900` 같은 오프셋 꼴은 Intl은 받지만 ZoneInfo는 열지 못해 None이다.
  if (!name || !IANA_NAME.test(name)) return null;
  try {
    const resolved = new Intl.DateTimeFormat('en-US', { timeZone: name }).resolvedOptions().timeZone;
    if (resolved !== name && resolved.toLowerCase() === name.toLowerCase()) return null;
    return name;
  } catch {
    return null;
  }
}

/**
 * 시간대 없는 벽시계(초)를 zone으로 UTC 초로(Python zoneinfo fold=0): 겹친 시각·없는 시각(일광절약 경계) 모두 경계 앞 오프셋을 쓴다.
 * 하루 안에 경계가 둘 이상인 시간대는 없다고 본다.
 */
function zonedToUtcSec(zone: string, wallSec: number): number {
  const wallMs = wallSec * 1000;
  const before = zoneOffsetSec(zone, wallMs - DAY_MS);
  const after = zoneOffsetSec(zone, wallMs + DAY_MS);
  const useBefore = wallSec - before;
  if (before === after || zoneOffsetSec(zone, useBefore * 1000) === before) return useBefore;
  const useAfter = wallSec - after;
  if (zoneOffsetSec(zone, useAfter * 1000) === after) return useAfter;
  return useBefore;
}

/**
 * `parse_source_time(value, timezone_name)` → UTC 순간(epoch 초 + 마이크로초) 또는 null.
 * 문자열이 아니거나, 앞뒤 공백을 지운 값이 "" 또는 `\N`, `fromisoformat`이 받지 않는 형식, 시간대 없는 원문인데 zone이 없거나 잘못됨,
 * UTC로 바꿀 때 범위(1~9999년) 밖이면 null.
 */
export function parseSourceTime(raw: unknown, zone: string | null): { sec: number; us: number } | null {
  if (typeof raw !== 'string') return null;
  const value = raw.replace(PY_STRIP, '');
  if (value === '' || value === '\\N') return null;
  // 날짜·시각 구분 문자는 아무 문자 1개(ASCII 밖·NUL 포함)다. 그 밖의 자리는 ASCII 숫자·기호만 해석된다(NUL은 C 문자열 끝이라 받지 않는다).
  const chars = Array.from(value);
  if (chars.length < 7) return null;
  const separator = separatorAt(chars.map((c) => (/^[\x01-\x7f]$/.test(c) ? c : '?')).join(''));
  if (separator < 0) return null;
  if (chars.some((c, index) => index !== separator && !/^[\x01-\x7f]$/.test(c))) return null;
  const date = parseDate(chars.slice(0, separator).join(''));
  if (!date) return null;
  let time: ParsedTime = { h: 0, m: 0, s: 0, us: 0, offset: null };
  if (chars.length > separator) {
    const parsed = parseTime(chars.slice(separator + 1).join(''));
    if (!parsed) return null;
    time = parsed;
  }
  const [y, mo, d] = date;
  if (y < 1 || y > 9999 || mo < 1 || mo > 12 || d < 1 || d > daysInMonth(y, mo)) return null;
  if (time.h > 23 || time.m > 59 || time.s > 59) return null;
  const wall = wallSeconds(y, mo, d, time.h, time.m, time.s);
  let sec: number;
  let us = time.us;
  if (time.offset) {
    // CPython tzinfo_from_isoformat_results: 초 단위 오프셋이 0이면 마이크로초가 있어도 UTC로 본다(`-00:00:00.2` = UTC).
    if (time.offset.sec === 0) time.offset = { sec: 0, us: 0 };
    // timezone(timedelta)는 -24h < offset < 24h만 받는다.
    const offsetUs = time.offset.sec * 1_000_000 + time.offset.us;
    if (Math.abs(offsetUs) >= 86_400 * 1_000_000) return null;
    sec = wall - time.offset.sec;
    us -= time.offset.us;
  } else {
    const valid = zone ? validZone(zone) : null;
    if (!valid) return null;
    sec = zonedToUtcSec(valid, wall);
  }
  sec += Math.floor(us / 1_000_000);
  us = ((us % 1_000_000) + 1_000_000) % 1_000_000;
  // astimezone(utc) 결과가 서기 1년 1월 1일 ~ 9999년 12월 31일 밖이면 OverflowError → None.
  if (sec < wallSeconds(1, 1, 1, 0, 0, 0) || sec > wallSeconds(9999, 12, 31, 23, 59, 59)) return null;
  return { sec, us };
}

/** 원천 시각 원문 → UTC 분 경계(epoch ms). 해석하지 못하면 null. */
export function sourceTimeMinute(raw: unknown, zone: string | null): number | null {
  const parsed = parseSourceTime(raw, zone);
  if (!parsed) return null;
  return Math.floor(parsed.sec / MINUTE_SEC) * MINUTE_SEC * 1000;
}

/**
 * `source_timezone(clock_basis)`: verified가 아니면 가정 시간대(Asia/Seoul). verified면 그 `timezone` 문자열(없거나 문자열이 아니면 null —
 * 파이썬의 빈 이름과 같이 시간대 없는 원문은 해석하지 못한다). 이름이 잘못됐는지는 parseSourceTime이 본다(파이썬 `_zone`과 같은 자리).
 */
export function sourceTimezone(clockBasis: unknown): string | null {
  const basis = typeof clockBasis === 'object' && clockBasis !== null && !Array.isArray(clockBasis) ? clockBasis as Record<string, unknown> : {};
  if (basis.status !== 'verified') return ASSUMED_TIMEZONE;
  return typeof basis.timezone === 'string' && basis.timezone ? basis.timezone : null;
}

/** 키 값(어댑터 유형·프로세스 ID)이 비었는지: 문자열이 아니거나, 앞뒤 공백을 지운 값이 "" 또는 `\N`(trend_aggregation.py 키 없음 규칙). */
export function blankKey(value: unknown): boolean {
  if (typeof value !== 'string') return true;
  const trimmed = value.replace(PY_STRIP, '');
  return trimmed === '' || trimmed === '\\N';
}
