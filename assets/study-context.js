'use strict';
for (const view of document.querySelectorAll('.ped-view')) {
  const families = JSON.parse(view.querySelector('script[type="application/json"]').textContent);
  const select = view.querySelector('select');
  const en = view.dataset.lang === 'en';
  function render() {
    const f = families[Number(select.value)];
    const node = text => { const span = document.createElement('span'); span.textContent = text; return span; };
    const parents = (f.parents || []).map(id => node((en ? 'Parent · ' : '亲本 · ') + id));
    if (f.sire && f.sire === f.dam) parents.push(node((en ? 'Selfed parent · ' : '自交亲本 · ') + f.sire));
    else if (f.sire) parents.push(node((en ? 'Sire · ' : '父本 · ') + f.sire));
    if (f.dam && f.dam !== f.sire) parents.push(node((en ? 'Dam · ' : '母本 · ') + f.dam));
    view.querySelector('.ped-parents').replaceChildren(...parents);
    view.querySelector('.ped-children').replaceChildren(...f.children.map(node));
    const source = document.createElement('a');
    source.href = f.source; source.textContent = f.table + ' ↗';
    view.querySelector('.ped-cite').replaceChildren((en ? 'Offspring' : '子代') + ' · ' + f.children.length + ' · ', source);
  }
  select.addEventListener('change',render); render();
}

for (const select of document.querySelectorAll('.geo-picker select')) {
  const map = select.closest('.geo-source').querySelector('.sampling-map');
  select.addEventListener('change', () => {
    const choice = select.selectedOptions[0];
    for (const mark of map.querySelectorAll('[data-place], [data-region]')) {
      const matches = mark.dataset.place === choice.value || mark.dataset.region === choice.dataset.code;
      mark.classList.toggle('geo-muted', Boolean(choice.value) && !matches);
    }
  });
}
