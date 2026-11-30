'use strict';
(() => {
  const input = document.getElementById('registry-query');
  const select = document.getElementById('registry-type');
  const rows = Array.from(document.querySelectorAll('#registry-rows tr'));
  const apply = () => {
    const words = input.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    let count = 0;
    for (const row of rows) {
      row.hidden = (select.value && select.value !== row.dataset.type) ||
        !words.every(word => row.textContent.toLowerCase().includes(word));
      if (!row.hidden) count++;
    }
    document.getElementById('registry-count').textContent = count + (document.documentElement.lang === 'en' ? ' records' : ' 条记录');
  };
  input.addEventListener('input', apply);
  select.addEventListener('change', apply);
  apply();
})();
