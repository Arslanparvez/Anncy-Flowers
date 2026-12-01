import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const angular = fileURLToPath(new URL('../node_modules/@angular/cli/bin/ng.js', import.meta.url));
const args = [angular, 'build', ...process.argv.slice(2)];
const apiBaseUrl = process.env.ANNCY_API_BASE_URL?.trim();

if (apiBaseUrl) {
  const url = URL.parse(apiBaseUrl);
  if (url?.protocol !== 'https:' || url.username || url.password || url.search || url.hash) {
    throw new Error('ANNCY_API_BASE_URL must be a public HTTPS URL without credentials, a query, or a fragment.');
  }
  const baseUrl = url.href.replace(/\/+$/, '');
  args.push('--define', `ANNCY_API_BASE_URL=${JSON.stringify(baseUrl)}`);
} else if (process.env.VERCEL === '1') {
  throw new Error('Set ANNCY_API_BASE_URL in the Vercel frontend project before deploying.');
}

const result = spawnSync(process.execPath, args, { stdio: 'inherit' });
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
