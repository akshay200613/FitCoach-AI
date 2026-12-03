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
  if (!date) return String(value || '');
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

export function formatFullDate(value) {
  const date = parseUtcDate(value);
  if (!date) return String(value || '');
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  });
}
