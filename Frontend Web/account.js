(() => {
  const form = document.querySelector('#account');
  const step = document.querySelector('#identity');
  const verify = document.querySelector('#verify');
  const email = document.querySelector('#email');
  const code = document.querySelector('#code');
  const submit = form.querySelector('[type=submit] span');
  const title = document.querySelector('h1');
  const description = document.querySelector('#description');
  const initial = [title.textContent, description.textContent, submit.textContent];
  let sampleCode;

  function error(input, message = '') {
    input.setAttribute('aria-invalid', String(Boolean(message)));
    document.getElementById(input.id + '-error').textContent = message;
  }

  form.addEventListener('input', event => error(event.target));
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!verify.hidden) {
      if (code.value.trim() !== sampleCode) {
        error(code, 'Enter the six digits shown above.');
        code.focus();
        code.select();
        return;
      }
      form.reset();
      location.assign(document.querySelector('#fullname') ? 'workspace.html#setup/0' : 'workspace.html');
      return;
    }

    for (const field of step.querySelectorAll('input')) {
      if (!field.value.trim() || !field.validity.valid) {
        error(field, field === email ? 'Enter a valid work email.' : 'Enter your full name.');
        field.focus();
        return;
      }
    }
    sampleCode = String(100000 + crypto.getRandomValues(new Uint32Array(1))[0] % 900000);
    document.querySelector('#sample').textContent = sampleCode;
    title.textContent = 'Enter your code';
    description.textContent = 'Preview for ' + email.value.trim();
    step.hidden = true;
    document.querySelector('#edit').hidden = verify.hidden = false;
    submit.textContent = 'Open sample workspace';
    code.focus();
  });

  function back() {
    document.querySelector('#edit').hidden = verify.hidden = true;
    step.hidden = false;
    code.value = '';
    error(code);
    [title.textContent, description.textContent, submit.textContent] = initial;
  }

  document.querySelector('#edit').onclick = () => { back(); email.focus(); };
  window.addEventListener('pageshow', event => {
    if (event.persisted) { form.reset(); back(); }
  });
})();
