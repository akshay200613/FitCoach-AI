/**
 * Shared UTC-safe date parsing and formatting helpers so backend SQLite
 * ('YYYY-MM-DD HH:MM:SS') and ISO-8601 UTC timestamps stay aligned across pages.
 */

export function parseUtcDate(value) {
  if (!value) return null;
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value;
  }
  const text = String(value).trim();
  if (!text) return null;

  // Date-only ISO string 'YYYY-MM-DD' -> explicit UTC midnight to avoid timezone day-shift
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    const d = new Date(`${text}T00:00:00Z`);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  // SQLite DATETIME 'YYYY-MM-DD HH:MM:SS' -> treat as UTC
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/.test(text) && !text.endsWith('Z') && !text.includes('+')) {
    const d = new Date(`${text.replace(' ', 'T')}Z`);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  const d = new Date(text);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatShortDate(value) {
  const date = parseUtcDate(value);
  if (!date) return '';
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

export function formatFullDate(value) {
  const date = parseUtcDate(value);
  if (!date) return '';
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  });
}

export function formatLongDate(value) {
  const date = parseUtcDate(value);
  if (!date) return '';
  return date.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

export function formatDateTime(value) {
  const date = parseUtcDate(value);
  if (!date) return '';
  return date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    timeZone: 'UTC',
  });
}

export function formatTimeOnly(value) {
  const date = parseUtcDate(value);
  if (!date) return '';
  return date.toLocaleTimeString('en-US', {
    hour: '2-digit',
    minute: '2-digit',
  });
}

/**
 * Compute exact inclusive N-day UTC rolling window bounds (e.g. 7 days = today + prior 6 days).
 */
export function getRollingWindowBounds(days = 7, referenceDate = new Date()) {
  const safeDays = Math.max(1, Math.floor(Number(days) || 7));
  const ref = parseUtcDate(referenceDate) || new Date();
  const endUtcDayStart = Date.UTC(ref.getUTCFullYear(), ref.getUTCMonth(), ref.getUTCDate());
  const msPerDay = 86400000;
  const startMs = endUtcDayStart - (safeDays - 1) * msPerDay;
  const endMs = endUtcDayStart + msPerDay - 1;
  return {
    startMs,
    endMs,
    startDate: new Date(startMs).toISOString().slice(0, 10),
    endDate: new Date(endUtcDayStart).toISOString().slice(0, 10),
  };
}

/**
 * Disambiguate chart labels when multiple entries fall on the same UTC calendar day
 * so Recharts x-axis points remain distinct while preserving chronological order.
 */
export function disambiguateDateLabels(entries, getDateValue) {
  if (!Array.isArray(entries)) return [];
  const counts = new Map();
  const rawLabels = entries.map((entry) => formatShortDate(getDateValue(entry)) || 'Entry');
  for (const label of rawLabels) {
    counts.set(label, (counts.get(label) || 0) + 1);
  }
  const seen = new Map();
  return rawLabels.map((label) => {
    if ((counts.get(label) || 0) <= 1) return label;
    const idx = (seen.get(label) || 0) + 1;
    seen.set(label, idx);
    return `${label} (#${idx})`;
  });
}
