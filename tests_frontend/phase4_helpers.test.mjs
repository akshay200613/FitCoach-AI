import test from 'node:test';
import assert from 'node:assert/strict';
import { parseSetSubmissionValues } from '../src/utils/workoutSet.js';
import { parseUtcDate, formatShortDate, formatFullDate } from '../src/utils/date.js';

test('parseSetSubmissionValues preserves explicit zero repetitions and optional blank weights', () => {
  const res = parseSetSubmissionValues({
    reps: '0',
    targetReps: '8-12',
    weight: '',
  });
  assert.equal(res.ok, true);
  assert.equal(res.reps, 0);
  assert.equal(res.weightKg, null);
});

test('parseSetSubmissionValues preserves explicit zero kg distinctly from blank weight', () => {
  const res = parseSetSubmissionValues({
    reps: '12',
    targetReps: '10',
    weight: '0',
  });
  assert.equal(res.ok, true);
  assert.equal(res.reps, 12);
  assert.equal(res.weightKg, 0);
});

test('parseSetSubmissionValues rejects negative, fractional, and non-numeric values cleanly', () => {
  assert.equal(parseSetSubmissionValues({ reps: '-2', targetReps: '10', weight: '' }).ok, false);
  assert.equal(parseSetSubmissionValues({ reps: '8.5', targetReps: '10', weight: '' }).ok, false);
  assert.equal(parseSetSubmissionValues({ reps: '10', targetReps: '10', weight: '-5' }).ok, false);
  assert.equal(parseSetSubmissionValues({ reps: 'abc', targetReps: '10', weight: '' }).ok, false);
});

test('date helpers parse SQLite timestamps and ISO dates consistently in UTC', () => {
  const sqliteTs = parseUtcDate('2026-11-15 08:30:00');
  assert.ok(sqliteTs instanceof Date);
  assert.equal(sqliteTs.toISOString(), '2026-11-15T08:30:00.000Z');

  const dateOnly = parseUtcDate('2026-11-15');
  assert.equal(dateOnly.toISOString(), '2026-11-15T00:00:00.000Z');
  assert.equal(formatShortDate('2026-11-15'), 'Nov 15');
  assert.equal(formatFullDate('2026-11-15 08:30:00'), 'Nov 15, 2026');
  assert.equal(parseUtcDate(''), null);
});
