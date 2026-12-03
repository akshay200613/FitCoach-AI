/**
 * Helpers for validating and normalizing active workout set inputs without
 * losing explicit zero repetitions or coercing missing weights to zero.
 */

export function parseDefaultReps(repsValue) {
  if (!repsValue) return '';
  const match = String(repsValue).match(/(\d+)/);
  return match ? match[1] : '';
}

export function parseSetSubmissionValues(currentSet) {
  if (!currentSet || typeof currentSet !== 'object') {
    return { ok: false, error: 'Invalid set entry.' };
  }

  const rawReps =
    currentSet.reps === '' || currentSet.reps === null || currentSet.reps === undefined
      ? parseDefaultReps(currentSet.targetReps) || '0'
      : String(currentSet.reps).trim();

  if (!/^-?\d+(\.\d+)?$/.test(rawReps)) {
    return { ok: false, error: 'Reps must be a whole number.' };
  }
  const numericReps = Number(rawReps);
  if (!Number.isInteger(numericReps) || numericReps < 0 || numericReps > 1000) {
    return { ok: false, error: 'Reps must be a whole number between 0 and 1000.' };
  }

  let weightKg = null;
  const rawWeight =
    currentSet.weight === null || currentSet.weight === undefined
      ? ''
      : String(currentSet.weight).trim();

  if (rawWeight !== '') {
    if (!/^-?\d+(\.\d+)?$/.test(rawWeight)) {
      return { ok: false, error: 'Weight must be a valid number.' };
    }
    const numericWeight = Number(rawWeight);
    if (!Number.isFinite(numericWeight) || numericWeight < 0 || numericWeight > 2000) {
      return { ok: false, error: 'Weight must be between 0 and 2000 kg.' };
    }
    weightKg = numericWeight;
  }

  return {
    ok: true,
    reps: numericReps,
    weightKg,
  };
}
