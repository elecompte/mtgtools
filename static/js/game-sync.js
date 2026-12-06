/* One game per request, using the same reviewed import and persistent ledger. */
(() => {
  const trigger = document.querySelector('#sync-import-all');
  if (!trigger) return;
  const host = document.querySelector('#sync-batch');
  const element = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const hidden = (form, name, value) => {
    const input = element('input');
    input.type = 'hidden'; input.name = name; input.value = value;
    form.append(input);
  };
  async function post(url, body) {
    const response = await fetch(url, {method:'POST', body, headers:{Accept:'application/json'}});
    let result;
    try { result = await response.json(); }
    catch { throw Error('Connection or session interrupted. Check Now and inspect the ledger before retrying.'); }
    if (!response.ok) throw Error(result.error || 'Request failed. Check Now before retrying.');
    return result;
  }
  trigger.addEventListener('click', async () => {
    trigger.disabled = true;
    host.hidden = false;
    host.replaceChildren(element('h2', 'Review batch import'));
    host.scrollIntoView({behavior:'smooth', block:'start'});
    host.append(element('p', 'Check every game below. Turn order defaults to the source player list and must be confirmed or corrected. No games are imported during this preview.'));
    const progress = element('p');
    progress.setAttribute('role', 'status'); host.append(progress);
    const entries = [];
    const candidates = [...document.querySelectorAll('[data-sync-status="Ready for review"] form[action$="/review"]')];
    for (const [index, source] of candidates.entries()) {
      progress.textContent = `Preparing ${index + 1} of ${candidates.length}…`;
      const panel = element('details'); panel.className = 'sync-panel';
      const summary = element('summary', source.closest('[data-sync-status]').querySelector('strong').textContent);
      const status = element('p', 'Preparing review…'); status.setAttribute('role', 'status');
      panel.append(summary, status); host.append(panel);
      try {
        const {match, plan} = await post(source.action, new FormData(source));
        const form = element('form'); form.action = '/game-sync/import'; form.method = 'post';
        form.addEventListener('submit', event => event.preventDefault());
        hidden(form, 'match_id', match.matchId); hidden(form, 'confirm', 'yes');
        panel.append(element('p', `${match.endedAt} · ${match.durationMinutes} min · ${match.endedOnTurn} turns`));
        for (const player of plan) {
          form.append(element('p', `${player.name} → ${player.target} · ${player.commander.name}`));
          hidden(form, 'mapping_' + player.cid, player.id || 'new');
        }
        for (let turn = 0; turn < plan.length; turn++) {
          const label = element('label', `Turn ${turn + 1} `);
          const select = element('select'); select.name = 'order'; select.required = true;
          plan.forEach((player, index) => {
            const option = element('option', player.name);
            option.value = player.cid; option.selected = index === turn;
            select.append(option);
          });
          label.append(select); form.append(label);
        }
        panel.append(form);
        status.textContent = 'Ready for batch';
        entries.push({form, panel, status});
      } catch (error) {
        status.textContent = 'Excluded: ' + error.message;
      }
    }
    if (!entries.length) {
      progress.textContent = 'No games are currently eligible. Use Check Now to refresh the list.';
      return;
    }
    progress.textContent = `${entries.length} games ready. Review their mappings and turn orders before starting.`;
    const approval = element('form');
    const label = element('label'); label.className = 'sync-check';
    const checkbox = element('input'); checkbox.type = 'checkbox'; checkbox.required = true;
    label.append(checkbox, document.createTextNode('I verified the player mappings and turn order for every game in this batch. Import these private games and create any missing player records.'));
    const start = element('button', `Confirm & import ${entries.length} games`); start.type = 'submit';
    approval.append(label, start); host.append(approval);
    let started = false;
    approval.addEventListener('submit', async event => {
      event.preventDefault();
      if (started || !approval.reportValidity()) return;
      for (const entry of entries) {
        const order = new FormData(entry.form).getAll('order');
        if (new Set(order).size !== order.length) {
          entry.panel.open = true;
          entry.status.textContent = 'Choose each player exactly once in turn order.';
          entry.panel.scrollIntoView({behavior:'smooth', block:'center'});
          return;
        }
      }
      started = true;
      const payloads = entries.map(entry => new FormData(entry.form));
      host.querySelectorAll('input, select, button').forEach(input => { input.disabled = true; });
      let completed = 0;
      for (const [index, entry] of entries.entries()) {
        progress.textContent = `Importing ${index + 1} of ${entries.length} · ${completed} verified`;
        entry.status.textContent = 'Importing…';
        try {
          const result = await post(entry.form.action, payloads[index]);
          if (!result.success || !result.mappings) throw Error('Import response incomplete. Inspect the ledger before retrying.');
          completed++;
          const link = element('a', 'View in Mythic Track');
          link.href = 'https://www.mythictrack.com/games/' + encodeURIComponent(result.success);
          link.target = '_blank'; link.rel = 'noopener';
          entry.status.replaceChildren(document.createTextNode('Imported and verified. '), link);
          // Reuse players created earlier in this approved batch.
          for (let next = index + 1; next < payloads.length; next++) {
            for (const [cid, id] of Object.entries(result.mappings)) {
              if (payloads[next].get('mapping_' + cid) === 'new') payloads[next].set('mapping_' + cid, id);
            }
          }
        } catch (error) {
          entry.status.textContent = 'Stopped: ' + error.message;
          entry.panel.open = true;
          for (const remaining of entries.slice(index + 1)) remaining.status.textContent = 'Not attempted · batch stopped';
          progress.textContent = `Batch stopped. ${completed} of ${entries.length} verified. Use Check Now and review the ledger before retrying; this batch will not retry automatically.`;
          return;
        }
      }
      progress.textContent = `Finished · ${completed} games imported and verified. Use Check Now to refresh the game list.`;
    });
  });
})();
