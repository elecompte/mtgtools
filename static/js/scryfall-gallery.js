/* Select Scryfall cards before starting live store checks. Images stay local. */
(() => {
  const form = document.querySelector('#scryfallForm');
  if (!form) return;
  const gallery = document.querySelector('#scryfall-gallery');
  const grid = document.querySelector('#scryfall-cards');
  const search = document.querySelector('#gallery-search');
  const more = document.querySelector('#gallery-more');
  const count = document.querySelector('#gallery-count');
  const progress = document.querySelector('#gallery-progress');
  const status = document.querySelector('#scryfallStatus');
  const watch = document.querySelector('#gallery-watch');
  const watchStatus = document.querySelector('#gallery-watch-status');
  let cards = [], query = '', cursor = null, nextCount = 0;
  let loading = false, searching = false, checked = false, total = 0;
  const element = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  async function post(url, body) {
    const response = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body || {})});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Could not complete the request. Try again.');
    return data;
  }
  function controls() {
    const selected = cards.filter(card => card.input.checked).length;
    count.textContent = checked ? cards.length + ' cards in this search' :
      cards.length + ' of ' + total + ' cards loaded · ' + selected + ' selected';
    search.disabled = loading || searching || !selected || !navigator.onLine;
    search.textContent = searching ? 'Checking stores…' : checked ? 'Check again' : 'Search selected cards' + (selected ? ' (' + selected + ')' : '');
    more.hidden = loading || checked || !nextCount;
    more.disabled = loading || searching || !navigator.onLine;
    more.textContent = 'Next ' + nextCount;
    document.querySelector('#gallery-selection').hidden = checked;
    watch.hidden = searching || !cards.some(card => card.state === 'unavailable');
    watch.disabled = !navigator.onLine;
    document.querySelectorAll('#gallery-selection button').forEach(button => { button.disabled = loading || searching; });
    form.querySelector('button').disabled = loading || searching || !navigator.onLine;
  }
  function appendCard(entry) {
    const node = element('article', null, 'scryfall-card');
    node.dataset.state = 'preview';
    const frame = element('div', null, 'gallery-image');
    const image = element('img');
    // Never send the user's browser to Scryfall for artwork.
    if (entry.image?.startsWith('/watchlist/media/')) image.src = entry.image;
    image.alt = entry.name;
    image.loading = 'lazy';
    image.width = 488;
    image.height = 680;
    image.addEventListener('error', () => { image.hidden = true; frame.classList.add('image-missing'); });
    if (!image.getAttribute('src')) { image.hidden = true; frame.classList.add('image-missing'); }
    const fallback = element('span', entry.name, 'gallery-image-fallback');
    const toggle = element('label', null, 'gallery-select');
    const input = element('input');
    input.type = 'checkbox';
    input.setAttribute('aria-label', 'Select ' + entry.name);
    toggle.append(input);
    const badge = element('span', null, 'gallery-badge');
    badge.hidden = true;
    badge.setAttribute('role', 'img');
    frame.append(image, fallback, toggle, badge);
    const result = element('p', '', 'gallery-availability');
    node.append(frame, result);
    const card = {entry, node, input, toggle, badge, result, state:'preview'};
    input.addEventListener('change', controls);
    node.addEventListener('click', event => {
      if (checked || event.target.closest('label, input, button, a')) return;
      input.checked = !input.checked;
      controls();
    });
    cards.push(card);
    grid.append(node);
  }
  async function loadBatch(reset) {
    if (loading || searching) return;
    if (reset) {
      query = document.querySelector('#scryfallQuery').value.trim();
      if (!query) { status.textContent = 'Enter a Scryfall search query.'; return; }
      const url = new URL(location.href);
      url.searchParams.set('q', query);
      history.replaceState(null, '', url);
      cursor = null; nextCount = 0; checked = false; total = 0;
      cards = []; grid.replaceChildren(); progress.textContent = '';
      watchStatus.textContent = '';
    }
    loading = true; controls();
    status.textContent = 'Loading card images…';
    try {
      do {
        const data = await post('/scryfall_batch', {query, cursor});
        (data.entries || []).forEach(appendCard);
        total = data.total_cards ?? cards.length;
        cursor = data.next_cursor; nextCount = data.next_count || 0;
        gallery.hidden = !cards.length;
        status.textContent = cursor && nextCount ? 'Loading cards… ' + cards.length + ' of ' + total : '';
        controls();
      } while (cursor && nextCount);
      status.textContent = cards.length ? '' : 'No cards matched this query.';
    } catch (error) { status.textContent = error.message; }
    finally { loading = false; controls(); }
  }
  function showResult(card, result) {
    card.state = result.state;
    card.node.dataset.state = result.state;
    const matches = result.matches || [];
    card.badge.textContent = matches.length ? '✓' : result.state === 'unavailable' ? '✕' : result.state === 'pending' ? '…' : '!';
    const label = matches.length ? 'Available' : ({unavailable:'Unavailable', pending:'Waiting to check', error:'Check failed'}[result.state] || 'Check failed');
    card.badge.setAttribute('aria-label', label);
    card.badge.title = label;
    const stores = [...new Set(matches.map(match => match.store))].join(' · ');
    card.result.textContent = matches.length ? 'Available · ' + stores : label;
    if (result.error) card.result.textContent += ' · ' + result.error;
    // Partial store failures must not hide known in-stock results.
    card.node.classList.toggle('gallery-unavailable', result.state === 'unavailable' && !matches.length);
    if (matches.length) {
      card.node.dataset.matches = JSON.stringify(matches);
      card.node.tabIndex = 0;
      card.node.setAttribute('role', 'button');
      card.node.setAttribute('aria-haspopup', 'dialog');
      card.node.setAttribute('aria-controls', 'match-dialog');
      card.node.setAttribute('aria-label', 'View available matches for ' + card.entry.name);
    } else {
      delete card.node.dataset.matches;
      card.node.removeAttribute('tabindex');
      card.node.removeAttribute('role');
      card.node.removeAttribute('aria-haspopup');
      card.node.removeAttribute('aria-controls');
      card.node.removeAttribute('aria-label');
    }
  }
  async function checkSelected() {
    if (loading || searching) return;
    const selected = cards.filter(card => card.input.checked);
    if (!selected.length) return;
    cards.filter(card => !card.input.checked).forEach(card => card.node.remove());
    cards = selected; checked = true; searching = true;
    cards.forEach(card => {
      card.toggle.hidden = true; card.badge.hidden = false;
      showResult(card, {state:'pending', matches:[]});
    });
    controls();
    progress.textContent = 'Checking 0 of ' + cards.length + ' cards…';
    try {
      let job = await post('/import_job', {cardNames:cards.map(card => ({name:card.entry.name, set:card.entry.set, exact:true}))});
      let offset = 0;
      while (offset < cards.length) {
        const response = await fetch('/import_job/' + job.job_id + '/progress', {cache:'no-store'});
        const data = await response.json();
        if (!response.ok) throw Error(data.error || 'Could not check inventory.');
        (data.cards || []).forEach((result, index) => { if (cards[offset + index]) showResult(cards[offset + index], result); });
        progress.textContent = 'Checked ' + (offset + data.current) + ' of ' + cards.length + ' cards';
        if (data.status === 'done') {
          offset += data.total;
          if (offset < cards.length) job = await post('/import_job/' + job.job_id + '/next');
        } else {
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
      }
    } catch (error) {
      progress.textContent = error.message + ' Use Check again to retry.';
      cards.filter(card => card.state === 'pending').forEach(card => showResult(card, {state:'error', matches:[]}));
    } finally { searching = false; controls(); }
  }
  form.addEventListener('submit', event => { event.preventDefault(); loadBatch(true); });
  more.addEventListener('click', () => loadBatch(false));
  search.addEventListener('click', checkSelected);
  watch.addEventListener('click', async () => {
    watch.disabled = true; watchStatus.textContent = 'Adding…';
    const body = new FormData();
    [...new Set(cards.filter(card => card.state === 'unavailable').map(card => card.entry.name))]
      .forEach(name => body.append('names', name));
    try {
      const response = await fetch('/watchlist', {method:'POST', body});
      if (!response.ok) throw Error();
      watchStatus.textContent = 'Unavailable cards added to your watchlist.';
    } catch {
      watchStatus.textContent = 'Could not add cards. Try again.';
      watch.disabled = false;
    }
  });
  document.querySelector('#gallery-all').addEventListener('click', () => { cards.forEach(card => { card.input.checked = true; }); controls(); });
  document.querySelector('#gallery-none').addEventListener('click', () => { cards.forEach(card => { card.input.checked = false; }); controls(); });
  addEventListener('online', controls);
  addEventListener('offline', controls);
  if (document.querySelector('#scryfallQuery').value.trim()) loadBatch(true);
})();
