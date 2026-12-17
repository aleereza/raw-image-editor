// The catalog stores times in UTC, as ISO 8601 with an offset ("2026-12-17T05:56:06+00:00"). Its first ten
// characters are the UTC date, which is a day off for part of each day: pages show the owner's local date instead.
export function localDate(iso: string): string {
  const time = new Date(iso);
  if (Number.isNaN(time.getTime())) return iso.slice(0, 10);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${time.getFullYear()}-${pad(time.getMonth() + 1)}-${pad(time.getDate())}`;
}
