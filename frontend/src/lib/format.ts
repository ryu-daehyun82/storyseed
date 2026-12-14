/**
 * Formats an ISO datetime string to a local YYYY-MM-DD string. Returns '' for invalid or empty input.
 */
export function formatYmd(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

/**
 * Combines a formatted date and a sequence number with a separator, omitting empty or falsy parts.
 */
export function formatYmdSeq(iso: string | null | undefined, seq: number | null | undefined, suffix: string): string {
  const datePart = formatYmd(iso);
  const seqPart = seq ? `${seq}${suffix}` : '';
  if (datePart && seqPart) return `${datePart} · ${seqPart}`;
  return datePart || seqPart;
}

/**
 * Returns a sequence label with suffix, or '' if seq is falsy.
 */
export function seqLabel(seq: number | null | undefined, suffix: string): string {
  return seq ? `${seq}${suffix}` : '';
}
