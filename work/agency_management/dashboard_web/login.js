// Owner login: the key goes only in the request body; the server answers with an HttpOnly session cookie.
const form = document.getElementById('login');
const msg = document.getElementById('msg');
const input = document.getElementById('key');

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  msg.textContent = '';
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const response = await fetch('/api/v2/session/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key: input.value.trim()}),
      credentials: 'same-origin',
    });
    const body = await response.json().catch(() => ({}));
    if (response.ok && body.ok) {
      input.value = '';
      location.replace((body.data && body.data.next) || '/');
      return;
    }
    msg.textContent = (body.error && body.error.message) || `Login failed (${response.status})`;
  } catch {
    msg.textContent = 'The dashboard is not reachable. Is it running?';
  } finally {
    button.disabled = false;
  }
});
input.focus();
