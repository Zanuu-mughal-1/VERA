(() => {
  const layer = document.querySelector('.screen-waves')
  const ns = 'http://www.w3.org/2000/svg'
  function svg(parent, tag, attrs) {
    const el = document.createElementNS(ns, tag)
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value)
    parent.append(el)
    return el
  }

  // Two voices converge on the transcript below the headline.
  for (const side of ['left', 'right']) {
    const root = svg(layer, 'svg', {viewBox:'0 0 500 600',preserveAspectRatio:'none',class:side})
    const defs = svg(root, 'defs', {})
    const id = 'voice-' + side
    const gradient = svg(defs, 'linearGradient', {id, x2:'60%', y2:'100%'})
    const stops = [[0,'#079d7a',0],[.28,'#42dfaa',.54],[.5,'#adffb7',1],[.72,'#57edbd',.72],[1,'#0b986b',0]]
    for (const [offset,color,opacity] of stops) {
      svg(gradient,'stop',{offset,'stop-color':color,'stop-opacity':opacity})
    }
    for (const direction of [-1,1]) {
      const group = svg(root,'g',{fill:'none',stroke:'url(#'+id+')','stroke-width':.95})
      for (let i=0; i<38; i++) {
        const t = i/37
        const bend = direction * (side === 'left' ? 1 : -1)
        const spread = bend * (t - .35)
        const path = [
          'M-10', 195 + 245*spread,
          'C', 94+95*spread, 165-95*spread, 90-72*spread, 305+110*spread, 160,310,
          'C', 245+140*spread, 316-115*spread, 125-76*spread, 530+66*spread, 246,555,
          'S', 390, 568+86*spread, 505,625
        ]
        svg(group,'path',{d:path.join(' '),opacity:(1-t*.85)*(bend>0?.72:.49)})
      }
    }
    const badge = document.createElement('div')
    badge.className = 'voice-node voice-' + side
    layer.append(badge)
    const icon = svg(badge,'svg',{viewBox:'0 0 32 32',fill:'none',stroke:'currentColor','stroke-width':2,'stroke-linecap':'round'})
    if (side === 'left') {
      for(const [i,h] of [3,7,11,6,9,5,2].entries()) {
        svg(icon,'path',{d:'M'+(4+i*4)+' '+(16-h)+'v'+(2*h)})
      }
    } else {
      svg(icon,'rect',{x:12,y:4,width:8,height:15,rx:4})
      svg(icon,'path',{d:'M7 14a9 9 0 0 0 18 0M16 23v5M12 28h8'})
    }
  }
  const hero = document.querySelector('.screen-intro')
  new IntersectionObserver(([entry])=>hero.classList.toggle('offscreen',!entry.isIntersecting)).observe(hero)

  const example = hero.querySelector('.call-example')
  const topics = example.querySelector('.call-topics')
  const fields = ['question','answer','skill','note'].map(key => example.querySelector('[data-' + key + ']'))
  const excerpts = [
    fields.map(field => field.textContent),
    [
      'What did you do when a prospect said they already had a vendor?',
      'I asked what they liked about it. They loved the reports but spent hours preparing them, so I offered to show them our automated reports.',
      'Handling objections',
      'Alex asked about the current tool and tailored the demo to the time spent preparing reports.'
    ],
    [
      'How did you follow up after the demo?',
      'I sent a sample report using their own categories. We agreed to review it with their operations lead the next Tuesday.',
      'Agreeing on next steps',
      'Alex shared a tailored report and scheduled a review with the person who would use it.'
    ]
  ]
  const buttons = [...topics.querySelectorAll('button')]
  buttons.forEach((button, index) => {
    button.onclick = () => {
      buttons.forEach(item => item.setAttribute('aria-pressed', String(item === button)))
      fields.forEach((field, i) => { field.textContent = excerpts[index][i] })
    }
  })
  topics.hidden = false

  const metrics = hero.querySelector('.screen-metrics')
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)')
  if (!metrics || reducedMotion.matches) return

  const counters = Array.from(metrics.querySelectorAll('strong span'), node => {
    const value = node.textContent
    return {node, target: Number(value), decimals: value.split('.')[1]?.length || 0}
  })
  const observer = new IntersectionObserver(([entry]) => {
    if (entry.intersectionRatio < 0.25) return
    observer.disconnect()
    const start = performance.now()
    function tick(now) {
      const progress = reducedMotion.matches ? 1 : Math.min(1, Math.max(0, now - start) / 1500)
      const eased = 1 - (1 - progress) ** 2
      for (const {node, target, decimals} of counters) {
        const value = (target * eased).toFixed(decimals)
        if (node.textContent !== value) node.textContent = value
      }
      if (progress < 1) requestAnimationFrame(tick)
    }
    tick(start)
  }, {threshold: 0.25})
  observer.observe(metrics)
})()
