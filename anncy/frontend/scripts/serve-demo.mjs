import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { resolve, extname, sep } from 'node:path';
const root = resolve('dist/anncy-demo/browser');
const types = {'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp','.webmanifest':'application/manifest+json'};
http.createServer(async (request,response)=>{
  let pathname;
  try { pathname = decodeURIComponent(new URL(request.url,'http://localhost').pathname); } catch {response.writeHead(400).end();return;}
  const target = resolve(root,'.'+pathname);
  if(target!==root&&!target.startsWith(root+sep)){response.writeHead(403).end();return;}
  try {const file = extname(target)?target:resolve(root,'index.html');const body=await readFile(file);response.writeHead(200,{'Content-Type':types[extname(file)]||'application/octet-stream','Cache-Control':'no-cache'});response.end(body);}
  catch {response.writeHead(404).end();}
}).listen(4210,'127.0.0.1',()=>process.stdout.write('Fictional local demo: http://127.0.0.1:4210\n'));
