import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const read = (name) => readFileSync(new URL(name, import.meta.url));
const run = promisify(execFile);
const senderScript = fileURLToPath(new URL('send-gmail.ps1', import.meta.url));
const localHosts = new Set(['localhost:3000', '127.0.0.1:3000']);
let sending = false;
const assets = new Map([
  ['/', ['text/html; charset=utf-8', read('index.html')]],
  ['/styles.css', ['text/css; charset=utf-8', read('styles.css')]],
  ['/gmail.js', ['text/javascript; charset=utf-8', read('gmail.js')]],
  ['/ban-tin-mau.txt', ['text/plain; charset=utf-8', read('ban-tin-mau.txt')]],
  ['/healthz', ['text/plain; charset=utf-8', 'data-analyst-local']],
]);

async function sendDigest(request, response) {
  const reply = (status, message) => response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
  }).end(JSON.stringify({ message }));

  if (request.method !== 'POST') {
    response.setHeader('Allow', 'POST');
    return reply(405, 'Dùng nút gửi trên bảng điều khiển.');
  }
  if (request.headers.origin !== 'http://' + request.headers.host ||
      request.headers['x-dashboard-action'] !== 'send-digest') {
    return reply(403, 'Yêu cầu gửi không đến từ bảng điều khiển local.');
  }
  if (request.headers['content-type'] !== 'application/json') {
    return reply(415, 'Nội dung gửi phải được soạn trên bảng điều khiển.');
  }
  const chunks = [];
  let size = 0;
  let message;
  try {
    for await (const chunk of request.iterator({ destroyOnReturn: false })) {
      size += chunk.length;
      if (size > 32768) {
        response.setHeader('Connection', 'close');
        return reply(413, 'Tin nhắn quá dài.');
      }
      chunks.push(chunk);
    }
    message = JSON.parse(Buffer.concat(chunks).toString('utf8'))?.message;
  } catch {
    return reply(400, 'Không đọc được nội dung tin nhắn.');
  }
  if (typeof message !== 'string' || message.length > 2000 || message.includes('\0')) {
    return reply(400, 'Tin nhắn phải là văn bản tối đa 2.000 ký tự.');
  }
  const password = process.env.DATA_ANALYST_GMAIL_APP_PASSWORD?.replaceAll(' ', '');
  if (!password) return reply(503, 'Chưa cấu hình mật khẩu ứng dụng Gmail cho máy chủ local.');
  if (sending) return reply(409, 'Đang gửi bản tin. Vui lòng đợi kết quả.');

  sending = true;
  try {
    await run('powershell.exe', ['-NoProfile', '-NonInteractive', '-File', senderScript], {
      env: {
        ...process.env,
        DATA_ANALYST_GMAIL_APP_PASSWORD: password,
        DATA_ANALYST_GMAIL_MESSAGE: message.trim(),
      },
      timeout: 22000,
      windowsHide: true,
    });
    reply(200, 'Gmail đã chấp nhận thư gửi tới dangngoquanghungcuc@gmail.com.');
  } catch {
    reply(502, 'Không xác nhận được Gmail đã nhận thư. Kiểm tra hộp thư trước khi gửi lại.');
  } finally {
    sending = false;
  }
}

createServer((request, response) => {
  response.setHeader('Content-Security-Policy', "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
  response.setHeader('X-Content-Type-Options', 'nosniff');
  response.setHeader('Referrer-Policy', 'no-referrer');
  response.setHeader('Cache-Control', 'no-store');
  if (!localHosts.has(request.headers.host)) {
    response.writeHead(403).end();
    return;
  }
  if (request.url === '/api/send-digest') {
    void sendDigest(request, response);
    return;
  }
  if (!['GET', 'HEAD'].includes(request.method)) {
    response.writeHead(405, { Allow: 'GET, HEAD' }).end();
    return;
  }
  const asset = assets.get(request.url);
  if (!asset) {
    response.writeHead(404).end();
    return;
  }
  response.writeHead(200, { 'Content-Type': asset[0] });
  response.end(request.method === 'HEAD' ? undefined : asset[1]);
}).listen(3000, '127.0.0.1', () => console.log('http://localhost:3000'));
