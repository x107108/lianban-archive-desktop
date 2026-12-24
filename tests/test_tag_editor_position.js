// Save at the end of the matrix without reloading the trading day.
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const elements=new Map(), listeners=new Map(), calls=[];
let board={scrollLeft:8500}, resolveOrder, failed=false, paths=[];
const view={scrollX:0,scrollY:4600,scrollTo(position){this.scrollX=position.left;this.scrollY=position.top;}};
function $(id){
  if(!elements.has(id)){
    const el={value:'',hidden:false,disabled:false,open:false,textContent:'',style:{},
      setAttribute(name,value){this[name]=value;},removeAttribute(name){delete this[name];},reportValidity:()=>true,
      querySelector:()=>board,querySelectorAll:selector=>id==='tag-editor-list'&&selector==='[data-tag-path]'?paths:[],
      addEventListener(type,fn){listeners.set(`${id}:${type}`,fn);},
      close(){this.open=false;board.scrollLeft=0;view.scrollY=0;calls.push('close');}};
    let markup='';
    Object.defineProperty(el,'innerHTML',{get:()=>markup,set(value){markup=value;
      if(id==='tag-editor-list') paths=[...value.matchAll(/data-tag-path="([0-9]+)"/g)].map(match=>({dataset:{tagPath:match[1]}}));}});
    elements.set(id,el);
  }
  return elements.get(id);
}
const hierarchy=[{name:'机器人',parent:''},{name:'电机',parent:'机器人'},{name:'驱动<&>',parent:'电机'}];
const context=vm.createContext({$,URLSearchParams,window:view,state:{tab:'date',dateQuery:'date=2026-10-28',requests:{},meta:{tag_hierarchy:hierarchy},
  grouping:'industry',dateData:{rows:[{code:'000678',boards:1,tags:['机器人']}]},
  tagDraft:['机器人','驱动<&>'],tagEditorData:{code:'000678',revision:2,tags:['机器人'],source_tags:['驱动<&>']}},
  canEditTags:()=>true,canEditNotes:()=>false,canEditBlacklist:()=>true,clearTimeout,clearError(){},loadShareholderAlerts(){},
  getDateQuery:()=>new URLSearchParams({date:'2026-10-28'}),
  setView(){throw new Error('quiet refresh must not switch/reset the view');},
  loadingHTML(){throw new Error('quiet refresh must not replace the matrix with loading content');},
  updateIndustryNavigation(){},renderDateDetails(){board={scrollLeft:0};view.scrollY=0;calls.push('render');},
  async request(url,channel,options){
    if(url==='/api/stock-tags') {const data=JSON.parse(options.body);calls.push(data);if(failed)throw new Error('保存失败');return {code:data.code,tags:context.state.tagDraft};}
    if(url==='/api/tags')return new Promise(resolve=>{resolveOrder=()=>resolve({tags:[{name:'机器人',count:10},{name:'驱动<&>',count:1}],hierarchy,revision:'r2'});});
    throw new Error(url);
  }});
for(const [from,to] of [['function escapeHTML','function debounce'],['function stockTags','function canEditTags'],
  ['function industryTagBoardCounts','function industryGroupRank'],['function refreshIndustryOrder','function toggleIndustryCellSort'],
  ['function renderTagEditor','function renderTable'],['async function loadDate','function renderDate(data)']]){
  vm.runInContext(source.slice(source.indexOf(from),source.indexOf(to)),context);
}
vm.runInContext(source.slice(source.indexOf('$("tag-editor-list").addEventListener('),source.indexOf('$("tag-new").addEventListener("input"')),context);
$('trade-date').value='2026-10-28';$('tag-dialog').open=true;$('date-table-area').innerHTML='original matrix';
context.renderTagEditor();
assert.equal(paths.find(p=>p.dataset.tagPath==='0').hidden,true,'explicit root remains its own membership');
assert.equal(paths.find(p=>p.dataset.tagPath==='1').textContent,'机器人 / 电机 / ');
const markup=$('tag-editor-list').innerHTML;
assert.doesNotMatch(markup,/<input|<textarea|contenteditable/);
assert.equal(listeners.has('tag-editor-list:input'),false);
assert.ok(markup.includes('</span>驱动&lt;&amp;&gt;</span>'),'the name is escaped, selectable text beside the parent path');
const clickTag=listeners.get('tag-editor-list:click');
clickTag({target:{closest:()=>null}});
assert.deepEqual(context.state.tagDraft,['机器人','驱动<&>'],'selecting text leaves the draft unchanged');
context.state.tagDraft.push('机器人/电机/草稿子级');context.renderTagEditor();
assert.equal(paths.find(p=>p.dataset.tagPath==='2').textContent,'机器人 / 电机 / ');
assert.match($('tag-editor-list').innerHTML,/data-remove-tag="2" aria-label="移除标签 机器人\/电机\/草稿子级"/);
clickTag({target:{closest:selector=>selector==='[data-remove-tag]'?{dataset:{removeTag:'2'}}:null}});
assert.deepEqual(context.state.tagDraft,['机器人','驱动<&>'],'removing a child keeps its explicit ancestor and other memberships');
assert.doesNotMatch($('tag-editor-list').innerHTML,/草稿子级/);
context.state.meta.tag_order = ['机器人','驱动<&>','AI/算力'];
context.state.tagDraft.push('AI/算力');context.renderTagEditor();
assert.ok($('tag-editor-list').innerHTML.includes('</span>AI/算力</span>'));
assert.equal(paths.find(p=>p.dataset.tagPath==='2').hidden,true);
clickTag({target:{closest:()=>({dataset:{removeTag:'2'}})}});
(async()=>{
  const save=context.finishStockEditor(true);
  assert.equal($('tag-dialog').open,true,'dialog stays open while the write is pending');
  assert.equal($('save-tags').textContent,'正在保存…');assert.equal($('save-tags').disabled,true);
  await save;
  assert.equal($('tag-dialog').open,false,'confirmed write closes the dialog before the background refresh');
  assert.deepEqual(Array.from(context.state.dateData.rows[0].tags),['机器人','驱动<&>'],'the stock is updated before the catalog arrives');
  assert.equal($('date-table-area').innerHTML,'original matrix');
  assert.equal(board.scrollLeft,8500);assert.equal(view.scrollY,4600);
  resolveOrder();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(context.state.dateData.tag_board_counts['驱动<&>'][1],1);
  assert.deepEqual(calls[0].tags,['机器人','驱动<&>'],'paths do not add parents to the submitted payload');
  assert.equal(calls.at(-2),'close');assert.equal(calls.at(-1),'render');
  assert.equal(board.scrollLeft,8500,'horizontal end position survives replacing the matrix and dialog focus restoration');
  assert.equal(view.scrollY,4600,'page end position survives refresh and dialog closure');
  assert.equal(context.state.stockEditorFinishing,false);
  $('tag-dialog').open=true;context.state.tagEditorData={code:'000678',revision:3,tags:['机器人']};
  failed=true;await context.finishStockEditor(true);
  assert.equal($('tag-dialog').open,true);assert.equal($('tag-editor-error').hidden,false);
  assert.equal($('save-tags').disabled,false);assert.equal(board.scrollLeft,8500);assert.equal(view.scrollY,4600);
  failed=false;
  const stock={code:'000678',name:'测试股票',tags:['旧标签']}, chip={};
  Object.assign(context.state,{tab:'intraday',intradayDate:'2026-10-28',intradayPane:'mainboard',
    minuteTimelineData:{pool:[stock]},tagDraft:['新标签']});
  $('minute-timeline-list').querySelector=selector=>{
    assert.equal(selector,'[data-day-stock="000678"] .minute-timeline-tags');
    return chip;
  };
  context.renderMinuteChartHeading=()=>{};
  context.loadMinuteTagGroups=()=>{};
  vm.runInContext(source.slice(source.indexOf('function minuteTimelineTagsHTML'),source.indexOf('function updateMinuteTimelineControls')),context);
  await context.finishStockEditor(true);
  resolveOrder();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(stock.tags,['新标签']);
  assert.match(chip.outerHTML,/新标签/);
  assert.doesNotMatch(chip.outerHTML,/旧标签/);
  console.log('Tag editor: full hierarchy paths, confirmed close before refresh, retained XY scroll and failure drafts passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
