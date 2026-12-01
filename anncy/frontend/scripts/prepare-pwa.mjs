import { readdir, writeFile, readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
const root = new URL(process.argv[2] || '../dist/anncy-flowers/browser/', import.meta.url);
const files = (await readdir(root, { recursive: true }))
  .map(name => name.replaceAll('\\', '/'))
  .filter(name => /\.(js|css|html|svg|webmanifest|png|jpe?g|webp|ico)$/.test(name) && name !== 'sw.js')
  .sort();
const hash = createHash('sha256');
for (const file of files) {
  hash.update(file);
  hash.update(await readFile(new URL(file, root)));
}
const cache = `anncy-shell-${hash.digest('hex').slice(0, 12)}`;
await writeFile(new URL('sw.js', root), `const CACHE=${JSON.stringify(cache)}, ASSETS=${JSON.stringify(files.map(name=>'/'+name))};
self.addEventListener('install',event=>event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(ASSETS))));
self.addEventListener('activate',event=>event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key.startsWith('anncy-shell-')&&key!==CACHE).map(key=>caches.delete(key)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',event=>{const url=new URL(event.request.url);if(url.origin!==self.location.origin||event.request.method!=='GET')return;if(event.request.mode==='navigate'){event.respondWith(fetch(event.request).catch(()=>caches.match('/index.html')));return;}if(ASSETS.includes(url.pathname))event.respondWith(caches.match(event.request).then(cached=>cached||fetch(event.request)));});`);
