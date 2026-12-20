(() => {
  const portraits = document.querySelectorAll('.careers-team .team-portrait');
  function show(active) {
    for (const portrait of portraits) {
      const open = portrait === active;
      portrait.classList.toggle('is-open', open);
      portrait.querySelector('.team-toggle').setAttribute('aria-expanded', String(open));
    }
  }
  for (const portrait of portraits) {
    const button = portrait.querySelector('.team-toggle');
    const card = portrait.closest('li');
    card.addEventListener('pointerenter', event => {
      if (event.pointerType === 'mouse') show(portrait);
    });
    card.addEventListener('pointerleave', event => {
      if (event.pointerType === 'mouse' && !portrait.querySelector('a:focus-visible')) show(null);
    });
    button.onclick = () => show(portrait.classList.contains('is-open') ? null : portrait);
    portrait.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        button.focus();
        show(null);
      }
    });
    portrait.addEventListener('focusout', event => {
      if (!portrait.contains(event.relatedTarget) && portrait.classList.contains('is-open')) show(null);
    });
  }
  document.addEventListener('pointerdown', event => {
    if (!event.target.closest('.team-portrait')) show(null);
  });
})();
