import { describe, it, expect } from 'vitest';
import { parseSetSubmissionValues } from '../src/utils/workoutSet.js';
import {
  parseUtcDate,
  formatShortDate,
  formatFullDate,
  formatLongDate,
  formatDateTime,
  getRollingWindowBounds,
  disambiguateDateLabels,
} from '../src/utils/date.js';

describe('workoutSet helpers', () => {
  it('preserves explicit zero repetitions and optional blank weights', () => {
    const res = parseSetSubmissionValues({
      reps: '0',
      targetReps: '8-12',
      weight: '',
    });
    expect(res).toEqual({ ok: true, reps: 0, weightKg: null });
  });

  it('preserves explicit zero kg distinctly from blank weight', () => {
    const res = parseSetSubmissionValues({
      reps: '12',
      targetReps: '10',
      weight: '0',
    });
    expect(res).toEqual({ ok: true, reps: 12, weightKg: 0 });
  });

  it('rejects negative, fractional, and non-numeric values cleanly', () => {
    expect(parseSetSubmissionValues({ reps: '-2', targetReps: '10', weight: '' }).ok).toBe(false);
    expect(parseSetSubmissionValues({ reps: '8.5', targetReps: '10', weight: '' }).ok).toBe(false);
    expect(parseSetSubmissionValues({ reps: '10', targetReps: '10', weight: '-5' }).ok).toBe(false);
    expect(parseSetSubmissionValues({ reps: 'abc', targetReps: '10', weight: '' }).ok).toBe(false);
  });
});

describe('date utilities and UTC window boundaries', () => {
  it('parses SQLite naive DATETIME and ISO dates consistently in UTC', () => {
    const sqliteTs = parseUtcDate('2026-11-15 08:30:00');
    expect(sqliteTs).toBeInstanceOf(Date);
    expect(sqliteTs.toISOString()).toBe('2026-11-15T08:30:00.000Z');

    const dateOnly = parseUtcDate('2026-11-15');
    expect(dateOnly.toISOString()).toBe('2026-11-15T00:00:00.000Z');
    expect(formatShortDate('2026-11-15')).toBe('Nov 15');
    expect(formatFullDate('2026-11-15 08:30:00')).toBe('Nov 15, 2026');
    expect(formatLongDate('2026-11-15 08:30:00')).toBe('November 15, 2026');
    expect(formatDateTime('2026-11-15 08:30:00')).toContain('Nov 15');
  });

  it('handles empty and invalid timestamps safely without throwing', () => {
    expect(parseUtcDate('')).toBeNull();
    expect(parseUtcDate(null)).toBeNull();
    expect(parseUtcDate('not-a-date')).toBeNull();
    expect(formatShortDate('not-a-date')).toBe('');
    expect(formatFullDate(undefined)).toBe('');
  });

  it('computes an exact 7-day rolling UTC window without off-by-one 8th day', () => {
    const bounds = getRollingWindowBounds(7, '2026-12-04T23:50:00Z');
    expect(bounds.startDate).toBe('2026-11-28');
    expect(bounds.endDate).toBe('2026-12-04');
    // Nov 27 (8 days window outside) is strictly < startMs; Nov 28 is >= startMs
    expect(Date.parse('2026-11-27T23:59:59Z') < bounds.startMs).toBe(true);
    expect(Date.parse('2026-11-28T00:00:00Z') >= bounds.startMs).toBe(true);
    expect(Date.parse('2026-12-04T23:59:59Z') <= bounds.endMs).toBe(true);
  });

  it('disambiguates multiple measurements logged on the same UTC calendar date', () => {
    const labels = disambiguateDateLabels(
      [
        { measured_at: '2026-12-04 07:00:00' },
        { measured_at: '2026-12-04 19:00:00' },
        { measured_at: '2026-12-05 08:00:00' },
      ],
      (m) => m.measured_at
    );
    expect(labels).toEqual(['Dec 4 (#1)', 'Dec 4 (#2)', 'Dec 5']);
  });
});
