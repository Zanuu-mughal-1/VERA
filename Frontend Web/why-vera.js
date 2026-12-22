(() => {
  const figure = document.querySelector('#vera-workflow');
  if (!figure) return;
  const buttons = [...figure.closest('section').querySelectorAll('.c-bgBRGD')];
  const views = [
    ['Participants', ['Recruiters', 'Hiring managers', 'AI agents'], 'Shared workspace', 'VERA AI', ['Hiring criteria', 'Candidate evidence', 'Team decisions'], 'Shared outputs'],
    ['Your preferences', ['Scorecards', 'Hiring process', 'Role criteria'], 'Configurable workflow', 'VERA AI', ['Sourcing', 'Screening', 'Reporting'], 'Tailored outputs'],
    ['Your instructions', ['Role brief', 'Required skills', 'Guardrails'], 'Autonomous agents', 'Alden AI', ['Source', 'Screen', 'Shortlist'], 'Ready for review'],
    ['Connected knowledge', ['Job requirements', 'Interview history', 'Company knowledge'], 'Shared context', 'VERA AI', ['Recommendations', 'Scorecards', 'Reports'], 'Informed decisions']
  ];
  function render(index) {
    const [inputCaption, inputs, core, detail, outputs, outputCaption] = views[index];
    figure.querySelector('[data-flow-caption="input"]').textContent = inputCaption;
    figure.querySelector('[data-flow-caption="output"]').textContent = outputCaption;
    figure.querySelector('[data-flow-core]').textContent = core;
    figure.querySelector('[data-flow-detail]').textContent = detail;
    figure.querySelectorAll('[data-flow-labels="input"] span').forEach((node, i) => node.textContent = inputs[i]);
    figure.querySelectorAll('[data-flow-labels="output"] span').forEach((node, i) => node.textContent = outputs[i]);
  }
  buttons.forEach((button, index) => button.addEventListener('click', () => {
    // Existing accordion handler runs first; reflect the most recently opened item.
    const selected = button.getAttribute('aria-expanded') === 'true' ? index :
      buttons.findIndex(b => b.getAttribute('aria-expanded') === 'true');
    render(Math.max(0, selected));
  }));
})();
