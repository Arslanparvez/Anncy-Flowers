import type { I18n } from './i18n.service';

export async function openReceipt(i: I18n, loadUrl: () => Promise<{download_url: string}>, title = i.text('Receipt', 'الإيصال')) {
  const tab = window.open('', '_blank');
  if (!tab) {
    throw new Error(i.text('Allow pop-ups for this site and try opening the receipt again.',
      'اسمح بالنوافذ المنبثقة لهذا الموقع ثم حاول فتح الإيصال مرة أخرى.'));
  }
  try {
    tab.opener = null;
    tab.document.title = title;
    tab.document.body?.append(i.text('Opening receipt…', 'جار فتح الإيصال…'));
    const { download_url } = await loadUrl();
    if (!tab.closed) tab.location.replace(download_url);
  } catch (error) {
    tab.close();
    throw error;
  }
}
