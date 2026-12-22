(() => {
  const form = document.querySelector('#account');
  const button = form.querySelector('button');
  const error = document.querySelector('#login-error');
  form.onsubmit = async event => {
    event.preventDefault();
    error.textContent = '';
    if (location.protocol === 'file:') {
      error.textContent = 'Open this site through the VERA server at /web/.';
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(Object.fromEntries(new FormData(form)))
      });
      const data = await response.json();
      if (response.ok && data.user) {
        form.reset();
        location.assign('workspace.html#jobs');
      } else {
        error.textContent = data.error?.message || 'Sign-in failed. Please try again.';
      }
    } catch {
      error.textContent = 'Cannot reach VERA. Check that the server is running.';
    } finally {
      button.disabled = false;
    }
  };
})();
