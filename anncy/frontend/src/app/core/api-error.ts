export function apiError(error: any, fallback = 'The request could not be completed.'): string {
  const detail = error?.error?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map(item => {
      const field = (item.loc || []).filter((part: unknown) => part !== 'body').join(' · ');
      return `${field ? field + ': ' : ''}${item.msg || 'Invalid value'}`;
    }).join('; ');
  }
  return error?.message || fallback;
}
