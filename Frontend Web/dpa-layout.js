(() => {
  const toc = document.querySelector('.dpa-toc');
  if (!toc) return;
  const compact = matchMedia('(max-width: 800px)');
  const sync = () => { toc.open = !compact.matches; };
  sync();
  compact.addEventListener('change', sync);
  const links = [...toc.querySelectorAll('a')];
  const mark = () => {
    const hash = location.hash;
    links.forEach(a => {
      if (hash && a.getAttribute('href') === hash) a.setAttribute('aria-current', 'location');
      else a.removeAttribute('aria-current');
    });
  };
  toc.addEventListener('click', e => {
    if (compact.matches && e.target.closest('a')) toc.open = false;
  });
  addEventListener('hashchange', mark);
  mark();
})();
