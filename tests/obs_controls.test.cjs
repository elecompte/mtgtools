const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/js/obs.js', 'utf8');
async function open(query, {offline=false, stored='valet', live='valet'}={}) {
  const elements = {'#card-frame':{}, '#card':{value:''}, '#sync':{}, '#display-url':{}, '#copy-url':{}};
  const saved = new Map([['obs-active-card-shared',stored],['obs-cards-shared','{}']]);
  let replaced;
  const context = {
    document:{body:{classList:{contains:()=>true}},querySelector:key=>elements[key]},
    localStorage:{getItem:key=>saved.get(key),setItem:(key,value)=>saved.set(key,value)},
    location:{origin:'https://mtg.test',search:query,href:'https://mtg.test/obs/control'+query},
    URL,URLSearchParams,history:{replaceState:(_a,_b,url)=>replaced=url},setInterval:()=>{},
    fetch:async()=>{if(offline)throw Error('Offline');return {ok:true,json:async()=>({card:live,values:{}})};}
  };
  await vm.runInNewContext(source,context);
  return {elements,saved,get url(){return replaced;}};
}
(async()=>{
  let app=await open('?card=krenko',{live:'mana'});
  assert.equal(app.elements['#card'].value,'krenko');
  assert.equal(app.elements['#card-frame'].src,'/krenko?overlay=1');
  assert.equal(app.url.searchParams.get('card'),'krenko');
  app.elements['#card'].value='animpakal';app.elements['#card'].onchange();
  assert.equal(app.elements['#card-frame'].src,'/animpakal?overlay=1');
  app=await open('?card=invalid',{live:'scuteswarm'});
  assert.equal(app.elements['#card'].value,'scuteswarm');
  app=await open('?card=krenko',{offline:true});
  assert.equal(app.elements['#card-frame'].src,'/krenko?overlay=1');
  app=await open('',{offline:true,stored:'mana'});
  assert.equal(app.elements['#card-frame'].src,'/mana?overlay=1');
  console.log('PASS: calculator deep links, selection changes, invalid choices, offline controls and saved selection');
})().catch(error=>{console.error(error);process.exitCode=1;});
