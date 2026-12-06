// No browser or network dependencies; exercise the batch's actual event handlers.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag, text = '') { this.tag = tag; this.children = []; this.handlers = {}; this.text = text; }
  set textContent(text) { this.text = text; this.children = []; }
  get textContent() { return this.text + this.children.map(child => child.textContent).join(''); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text = ''; this.children = children; }
  setAttribute() {}
  scrollIntoView() {}
  addEventListener(event, callback) { this.handlers[event] = callback; }
  async emit(event) { return this.handlers[event]({preventDefault() {}}); }
  querySelectorAll(tags) {
    const names = tags.split(',').map(tag => tag.trim());
    return this.children.flatMap(child => [
      ...(names.includes(child.tag) ? [child] : []), ...child.querySelectorAll(tags)
    ]);
  }
  reportValidity() { return this.querySelectorAll('input').every(input => !input.required || input.checked); }
}
class FormData {
  constructor(form) {
    this.values = [];
    for (const input of form.querySelectorAll('input, select')) {
      if (input.disabled || !input.name) continue;
      const value = input.tag === 'select' ? input.children.find(option => option.selected).value : input.value;
      this.values.push([input.name, value]);
    }
  }
  get(name) { return this.values.find(value => value[0] === name)?.[1] ?? null; }
  getAll(name) { return this.values.filter(value => value[0] === name).map(value => value[1]); }
  set(name, value) { this.values = this.values.filter(item => item[0] !== name); this.values.push([name, value]); }
}

async function scenario({failImport = false, failPreview = false, duplicateOrder = false} = {}) {
  const trigger = new Element('button'), host = new Element('section');
  const candidates = [1, 2].map(id => {
    const form = new Element('form'); form.action = '/game-sync/review';
    const input = new Element('input'); input.name = 'match_id'; input.value = String(id); form.append(input);
    form.closest = () => ({querySelector: () => new Element('strong', 'Game ' + id)});
    return form;
  });
  const calls = [];
  const context = {
    document: {
      querySelector: selector => selector === '#sync-import-all' ? trigger : host,
      querySelectorAll: () => candidates,
      createElement: tag => new Element(tag), createTextNode: text => new Element('#text', text)
    }, FormData,
    fetch: async (url, {body}) => {
      const id = body.get('match_id');
      calls.push({url, id, mapping: body.get('mapping_200')});
      if (url.endsWith('/review')) {
        if (failPreview && id === '2') return {ok:false, json:async () => ({error:'No longer eligible'})};
        return {ok:true, json:async () => ({match:{matchId:id, endedAt:'2026-01-01', durationMinutes:60, endedOnTurn:8},
          plan:[{cid:'100', id:'self', name:'You', target:'You', commander:{name:'A'}},
                {cid:'200', id:null, name:'Opponent', target:'Create new player', commander:{name:'B'}}]})};
      }
      if (failImport) return {ok:false, json:async () => ({error:'Verification interrupted'})};
      return {ok:true, json:async () => ({success:'game-' + id, mappings:{100:'self', 200:'created-player'}})};
    }
  };
  vm.runInNewContext(fs.readFileSync('static/js/game-sync.js', 'utf8'), context);
  await trigger.emit('click');
  assert.equal(calls.length, 2, 'preview must not import anything');
  const forms = host.querySelectorAll('form');
  const approval = forms.at(-1);
  await approval.emit('submit');
  assert.equal(calls.length, 2, 'confirmation required');
  approval.querySelectorAll('input')[0].checked = true;
  if (duplicateOrder) {
    forms[0].querySelectorAll('select')[1].children.forEach((option, index) => { option.selected = index === 0; });
  }
  await approval.emit('submit');
  const imports = calls.filter(call => call.url.endsWith('/import'));
  if (duplicateOrder) {
    assert.equal(imports.length, 0);
    assert.match(host.textContent, /exactly once/);
  } else if (failImport) {
    assert.equal(imports.length, 1, 'stop on first failure');
    assert.match(host.textContent, /Not attempted/);
  } else if (failPreview) {
    assert.equal(imports.length, 1, 'exclude failed preview');
  } else {
    assert.equal(imports.length, 2);
    assert.equal(imports[0].mapping, 'new');
    assert.equal(imports[1].mapping, 'created-player', 'reuse player from verified import');
    assert.match(host.textContent, /2 games imported and verified/);
  }
  const count = calls.length;
  await approval.emit('submit');
  assert.equal(calls.length, count, 'do not submit batch twice');
}
(async () => {
  await scenario();
  await scenario({failImport:true});
  await scenario({failPreview:true});
  await scenario({duplicateOrder:true});
  console.log('PASS: batch preview, confirmation, sequential imports, player reuse, exclusions, failure stop, turn order and repeat-submit guards');
})().catch(error => { console.error(error); process.exitCode = 1; });
