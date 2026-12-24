(() => {
  const form = document.querySelector('#account');
  const destination = location.hash === '#evaluate' ? 'evaluate.html' : 'workspace.html#home';
  const registering = form.hasAttribute('data-register');
  const recovering = form.hasAttribute('data-recover');
  if (!registering && !recovering && location.hash === '#expired') {
    document.querySelector('#description').textContent = 'Your session ended. Sign in again to continue.';
  }
  const checkExistingSession = async () => {
    if (recovering || location.protocol === 'file:') return;
    try {
      const res = await fetch('/api/v1/auth/me', { credentials: 'same-origin', cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json().catch(() => null);
      if (data && data.user) {
        location.replace(destination);
      }
    } catch {
      // Offline or unauthenticated — leave form usable.
    }
  };
  checkExistingSession();
  if (!recovering && typeof BroadcastChannel === 'function') {
    const syncChannel = new BroadcastChannel('vera-session');
    syncChannel.onmessage = event => {
      if (event.data === 'account-changed') checkExistingSession();
    };
  }
  const button = form.querySelector('button');
  const error = document.querySelector('#login-error');
  form.onsubmit = async event => {
    event.preventDefault();
    error.textContent = '';
    if (location.protocol === 'file:') {
      error.textContent = 'Open this site through the VERA server at /web/.';
      return;
    }
    if ((registering || recovering) && new TextEncoder().encode(form.elements.password.value.normalize('NFC')).length > 72) {
      error.textContent = 'Password exceeds the 72-byte limit.';
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch(recovering ? '/api/v1/auth/recover' : registering ? '/api/v1/auth/register' : '/api/v1/auth/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(Object.fromEntries(new FormData(form)))
      });
      const data = await response.json();
      if (response.ok && (data.recovered || data.user) && typeof BroadcastChannel === 'function') {
        const channel = new BroadcastChannel('vera-session');
        channel.postMessage('account-changed');
        channel.close();
      }
      if (response.ok && data.recovered && recovering) {
        form.reset();
        form.hidden = true;
        const title = document.querySelector('#heading');
        title.textContent = 'Password updated';
        title.tabIndex = -1;
        title.focus();
        form.previousElementSibling.textContent = 'Your previous sessions have ended. Sign in with your new password.';
      } else if (response.ok && data.user) {
        form.reset();
        location.assign(destination);
      } else {
        if (recovering) form.elements.code.value = '';
        error.textContent = data.error?.message || (registering ? 'Registration failed. Please try again.' : 'Sign-in failed. Please try again.');
      }
    } catch {
      error.textContent = 'Cannot reach VERA. Check that the server is running.';
    } finally {
      button.disabled = false;
    }
  };
})();
