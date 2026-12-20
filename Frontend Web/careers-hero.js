(() => {
  const form = document.querySelector('.careers-finder');
  const roles = document.querySelector('#open-roles');
  if (!form || !roles) return;
  const [team, type] = form.querySelectorAll('select');
  const feedback = document.querySelector('.careers-feedback');
  const count = roles.querySelector('.c-icgmV');
  const originalCount = count.textContent;
  const groups = [...roles.querySelectorAll('.c-icWNJo')].map(element => ({
    element,
    name: element.querySelector('h3').textContent.trim(),
    jobs: [...element.querySelectorAll('li')].map(row => ({
      row,
      type: row.querySelector('.c-keQWZm').lastChild.textContent.trim()
    }))
  }));
  for (const group of groups) team.add(new Option(group.name, group.name));
  const modes = new Set(groups.flatMap(group => group.jobs.map(job => job.type)));
  for (const mode of modes) type.add(new Option(mode, mode));
  const clear = document.createElement('button');
  clear.type = 'button';
  clear.className = 'careers-clear';
  clear.textContent = 'Show all';
  const matches = (group, job) => (!team.value || team.value === group.name) &&
    (!type.value || type.value === job.type);
  function apply() {
    let total = 0;
    for (const group of groups) {
      let visible = 0;
      for (const job of group.jobs) {
        job.row.hidden = !matches(group, job);
        if (!job.row.hidden) visible++;
      }
      group.element.hidden = !visible;
      total += visible;
    }
    count.textContent = originalCount;
    if (team.value || type.value) {
      count.textContent = total + (total === 1 ? ' open role' : ' open roles');
      count.append(clear);
    }
  }
  function reset() {
    form.reset();
    feedback.textContent = '';
    apply();
  }
  clear.addEventListener('click', () => {
    reset();
    roles.querySelector('h2').focus({preventScroll:true});
  });
  roles.querySelector('h2').tabIndex = -1;
  document.querySelectorAll('a[href="#open-roles"]').forEach(a => a.addEventListener('click', reset));
  form.addEventListener('change', () => { feedback.textContent = ''; });
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!groups.some(g => g.jobs.some(j => matches(g, j)))) {
      feedback.textContent = 'No openings for this combination. Try another department or work type.';
      return;
    }
    feedback.textContent = '';
    apply();
    if (location.hash !== '#open-roles') location.hash = 'open-roles';
    roles.scrollIntoView({block:'start'});
    roles.querySelector('h2').focus({preventScroll:true});
  });
  form.querySelector('.careers-filters').hidden = false;
})();
