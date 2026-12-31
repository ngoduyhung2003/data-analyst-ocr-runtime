const button = document.querySelector('#send-gmail');
const status = document.querySelector('#gmail-status');
const message = document.querySelector('#gmail-message');

button.addEventListener('click', async () => {
  button.disabled = true;
  status.textContent = 'Đang gửi Gmail…';
  try {
    const response = await fetch('/api/send-digest', {
      method: 'POST',
      headers: { 'X-Dashboard-Action': 'send-digest', 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: message.value }),
    });
    const result = await response.json();
    status.textContent = result.message;
  } catch {
    status.textContent = 'Không nhận được phản hồi từ máy chủ. Kiểm tra hộp thư trước khi gửi lại.';
  } finally {
    button.disabled = false;
  }
});
