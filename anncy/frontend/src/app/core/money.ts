export function scaled(value: string | number, places = 3): number {
  const text = String(value).trim();
  const pattern = new RegExp(`^\\d+(?:\\.\\d{1,${places}})?$`);
  if (!pattern.test(text)) throw new Error(`Use a nonnegative value with at most ${places} decimal places`);
  const [whole, fraction = ''] = text.split('.');
  const result = Number(whole) * 10 ** places + Number(fraction.padEnd(places, '0'));
  if (!Number.isSafeInteger(result) || result > 1_000_000_000) throw new Error('Value is too large');
  return result;
}

export function fils(value: number): string {
  const absolute = Math.abs(value || 0);
  return `${value < 0 ? '-' : ''}${Math.floor(absolute / 1000)}.${String(absolute % 1000).padStart(3, '0')}`;
}

export function isWholeSaleQuantity(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 1 && value <= 1000;
}

export function formatQuantity(qtyMilli: number): string {
  if (!Number.isSafeInteger(qtyMilli)) return '—';
  const absolute = Math.abs(qtyMilli);
  const fraction = String(absolute % 1000).padStart(3, '0').replace(/0+$/, '');
  return `${qtyMilli < 0 ? '-' : ''}${Math.floor(absolute / 1000)}${fraction ? '.' + fraction : ''}`;
}

export function ratio(numerator: number, denominator: number, multiplier = 1): number {
  const value = BigInt(numerator) * BigInt(multiplier), divisor = BigInt(denominator);
  const result = Number((2n * value + divisor) / (2n * divisor));
  if (!Number.isSafeInteger(result)) throw new Error('Amount exceeds the supported range');
  return result;
}

export function businessDate(value = new Date()): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kuwait', year: 'numeric', month: '2-digit', day: '2-digit' }).format(value);
}
