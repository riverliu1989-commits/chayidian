'use strict';
const $ = (selector, root=document) => root.querySelector(selector);
const $$ = (selector, root=document) => [...root.querySelectorAll(selector)];
const h = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
  file:'M6 2h8l5 5v15H6z M14 2v6h5 M9 12h6 M9 16h6',
  grip:'M9 5h.01 M15 5h.01 M9 12h.01 M15 12h.01 M9 19h.01 M15 19h.01',
  transport:'M5 15l7 .8 5.5-2-4-7 3.3-.8 7.6 5.5 8.2-3.2c3.9-1.5 6.6.4 4.3 3.2l-3.7 2.4-8.7 3.1-3.2 4.6-3.5.8 1.2-4.3-5.4 1.5-6.8-.8z M6 31a4 4 0 0 1 4-4h20c4.4 0 8 2.1 11 5.5l2 2.3c1.2 1.7.2 3.2-2 3.2H7a2 2 0 0 1-2-2z M8 33h9m4 0h7m6-4.7-2.2 4.7h9 M10 42h27',
  hotel:'M7 40V15l11-6 10 5.5v10M4 40h18m-8 0v-7h7m-9-14h2m6 0h2m-10 6h2m6 0h2m-10 6h2 M26 22h11l5 5v16H26z M36 22v6h6 M30 32h8m-8 5h8',
  card:'M3 4h18v16H3z M3 9h18 M17 16h1',
  local:'M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0 M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  car:'m4 10 2-6h12l2 6 M3 10h18v9H3z M6 19v3 M18 19v3 M6 14h2 M16 14h2',
  check:'m5 12 5 5L20 7',
  chevron:'m9 5 7 7-7 7',
  arrow:'M20 12H4 m6-6-6 6 6 6',
  forward:'M4 12h16 m-6-6 6 6-6 6',
  update:'M20 7a9 9 0 1 0 1 9 M20 2v6h-6',
  feedback:'M3 3h18v15H8l-5 4z M7 8h10 M7 12h6',
  folder:'M2 5h8l2 3h10v13H2z',
  print:'M6 8V2h12v6 M6 17H2V8h20v9h-4 M6 14h12v8H6z M18 11h1',
  external:'M14 3h7v7 M21 3 11 13 M10 5H3v17h17v-8',
  info:'M12 10v7 M12 6h.01 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  alert:'M12 5v8 M12 17h.01 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
};
const icon = name => `<svg viewBox="0 0 ${name==='transport'||name==='hotel'?'48 48':'24 24'}" aria-hidden="true"><path d="${paths[name] || paths.file}"/></svg>`;
const currency = value => value === '' || value === null || value === undefined ? '—' : '¥ ' + Number(value).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const shortCurrency = value => currency(value).replace('¥ ','¥');
const kindLabel = kind => ({plane:'飞机',train:'火车',mixed:'飞机、火车',self_drive:'驾车',local:'市内出差'}[kind] || '待核对');
const fieldLabels = {passenger_name:'姓名',ticket_number:'票号',origin:'出发地',destination:'到达地',flight_number:'航班号',travel_datetime:'出行日期',ticket_total:'票款',insurance_fee:'保险费',seat_class:'座席 / 舱位',travel_date:'乘车日期',travel_time:'乘车时间',departure_station:'出发站',arrival_station:'到达站',train_number:'车次',amount:'金额',expense_type:'票据性质',invoice_number:'发票号码',invoice_date:'开票日期',seller_name:'销售方',total_amount:'发票金额',transaction_time:'交易时间',category:'对应费用',display_name:'记录名称'};
const editorFields = {air_ticket:['passenger_name','origin','destination','travel_datetime','ticket_total','ticket_number','flight_number','insurance_fee','seat_class'],train_ticket:['passenger_name','travel_date','travel_time','departure_station','arrival_station','amount','train_number','seat_class'],train_ticket_image:['passenger_name','travel_date','travel_time','departure_station','arrival_station','amount','train_number','seat_class'],lodging_invoice:['invoice_number','total_amount','invoice_date','seller_name'],card_receipt:['transaction_time','amount','category','display_name']};
let state=null, selectedDoc=null, selectedSources=new Set(), expandedDocs=new Set(), expandedGroups=new Set();
let queue=Promise.resolve(), patchTimer=null, modalResolver=null, lastFocus=null, workRunning=false, formEpoch=0;
let paperLodging=false, datesNeedReconfirmation=false;
let updateRequest=null, manualUpdateRequested=false;
function hasPaperLodging(){return state.sources.some(s=>s.paper);}

function button(text, action, options='') {return `<button data-action="${action}" ${options}>${text}</button>`;}
function field(label, key, value, {required=false,type='text',wide=false,scope='form',options=null,disabled=false}={}) {
  const attr = `${scope==='form'?'data-field':'data-edit'}="${key}" ${disabled?'disabled':''}`;
  const control = options ? `<select ${attr}>${options.map(([v,t])=>`<option value="${h(v)}" ${String(value)===v?'selected':''}>${h(t)}</option>`).join('')}</select>` : `<input ${attr} type="${type}" value="${h(value)}" ${key==='special_reason'?'maxlength="500"':''} ${type==='number'?'min="0" step="0.01" inputmode="decimal"':''}>`;
  return `<label class="field ${wide?'wide':''}"><span class="field-label">${h(label)}${required?'<span class="required">*</span>':''}</span>${control}</label>`;
}
function checkbox(text, key, checked, {scope='form',disabled=false}={}) {return `<label class="check"><input type="checkbox" ${scope==='form'?'data-field':'data-event'}="${key}" ${checked?'checked':''} ${disabled?'disabled':''}><span>${h(text)}</span></label>`;}
function breadcrumb(title){return `<div class="breadcrumb"><span>本次报销</span><span class="slash">/</span><b>${title}</b>${state.demo?'<span class="sample">示例数据</span>':''}</div>`;}
function heading(title,subtitle){return `<div class="page-heading"><h1>${title}</h1><p class="subtitle">${subtitle}</p></div>`;}
function routeSummary(){
  const c=state.case;
  const destination=c.destination||'';
  if(c.transport_kind==='self_drive'){
    return [c.departure_city,destination].filter(Boolean).join(' → ')||'地点待核对';
  }
  const byPerson=new Map();
  for(const doc of state.documents){
    if(!['air_ticket','train_ticket','train_ticket_image'].includes(doc.kind)||doc.state==='error')continue;
    const f=doc.fields;
    if(f.expense_type&&f.expense_type!=='ticket')continue;
    const from=f.origin||f.departure_station, to=f.destination||f.arrival_station;
    const when=f.travel_datetime||[f.travel_date,f.travel_time||''].join('T');
    if(!f.passenger_name||!from||!to||!when||when==='T')return destination||'地点待核对';
    const segments=byPerson.get(f.passenger_name)||[];
    segments.push({from,to,when});byPerson.set(f.passenger_name,segments);
  }
  const routes=[...byPerson.values()].map(segments=>segments.sort((a,b)=>a.when.localeCompare(b.when)));
  if(routes.length&&destination){
    const first=routes[0][0].from;
    const closed=routes.every(route=>route.length>1&&route[0].from===first&&route.at(-1).to===first&&
      route.every((segment,index)=>index===0||route[index-1].to===segment.from)&&
      route.some(segment=>segment.to===destination)&&route.every(segment=>[first,destination].includes(segment.from)&&[first,destination].includes(segment.to)));
    if(closed&&first!==destination)return `${first} ⇄ ${destination}`;
  }
  return destination||'地点待核对';
}
function tripLine(){const c=state.case;return `<div class="trip-line"><div class="between"><strong>${h(c.travellers.join('、'))} · 共${c.travellers.length}人</strong>${state.stage===3&&!state.result?`<span class="check-pill ${state.preflight.ready?'':'bad'}">${icon(state.preflight.ready?'check':'alert')}${state.preflight.ready?'关键检查通过':'请先处理以下问题'}</span>`:''}</div><p>${h(routeSummary())} · ${h(c.start_date)} 至 ${h(c.end_date)}${c.days>0?' · '+c.days+'天':''} · ${c.local_trip?'市内出差':kindLabel(c.transport_kind)}${c.reason?' · '+h(c.reason):''}</p></div>`;}
function renderSteps(){const completed=Boolean(state.result);$('#steps').innerHTML=['上传材料','核对信息','生成打印'].map((t,i)=>{let n=i+1,done=n<state.stage||(n===3&&completed);return `<div class="step ${n===state.stage?'active':''} ${done?'complete':''}" ${n===state.stage?'aria-current="step"':''}><span class="step-number">${done?icon('check'):n}</span><span class="step-label">${t}</span></div>`;}).join('');$('#version').textContent=state.version;}
function render(){if(!state)return;hideUploadExample();document.body.dataset.stage=state.stage;renderSteps();$('#page').innerHTML=state.stage===1?uploadPage():state.stage===2?reviewPage():state.result?resultPage():finalPage();renderFooter();}

function uploadCard([ic,title,category,copy,tag]) {
  const hasExample = category !== 'supporting_document';
  const paperOption = category === 'lodging_invoice'
    ? `${checkbox('纸质发票（照片不打印）','paper_lodging',paperLodging,{scope:'local'})}
       <div class="tiny" data-paper-note ${paperLodging?'':'hidden'}>启用后，新增住宿材料按纸质发票处理。打印后请附发票原件。</div>`
    : '';
  const exampleButton = hasExample
    ? ` <button type="button" class="info-circle upload-example-trigger" data-upload-example="${category}" aria-label="查看${title}范例" aria-expanded="false" aria-controls="upload-example">i</button>`
    : '';
  return `<section class="upload-card"><div class="icon-tile">${icon(ic)}</div>
    <div class="upload-copy${hasExample?' upload-copy-with-example':''}">
      <h3>${title}</h3>
      ${paperOption}<p>${copy}${exampleButton}</p>${tag?`<span class="tag">${tag}</span>`:''}
    </div>${button('<span class="plus">＋</span>添加','choose',`class="add-button" data-category="${category}"`)}
  </section>`;
}

function hideUploadExample() {
  const popup = $('#upload-example');
  if (popup.hidden) return;
  popup.hidden = true;
  const trigger = $('[data-upload-example][aria-expanded="true"]');
  if (trigger) trigger.setAttribute('aria-expanded', 'false');
}

function showUploadExample(trigger) {
  if (modalResolver || workRunning) return;
  hideUploadExample();
  const popup = $('#upload-example');
  for (const image of popup.querySelectorAll('img')) {
    image.hidden = image.dataset.exampleImage !== trigger.dataset.uploadExample;
  }
  const bounds = trigger.getBoundingClientRect();
  const inset = 12;
  const gap = 8;
  const above = bounds.top - gap - inset;
  const below = window.innerHeight - bounds.bottom - gap - inset;
  const image = popup.querySelector('img:not([hidden])');
  // Keep the entire example in the viewport, choosing the side with enough room.
  popup.style.maxHeight = `${Math.max(above, below)}px`;
  image.style.maxHeight = popup.style.maxHeight;
  popup.hidden = false;
  const {width, height} = popup.getBoundingClientRect();
  const left = Math.max(inset, Math.min(bounds.left + bounds.width / 2 - width / 2, window.innerWidth - width - inset));
  popup.style.left = `${left}px`;
  popup.style.top = `${below >= height ? bounds.bottom + gap : bounds.top - gap - height}px`;
  trigger.setAttribute('aria-expanded', 'true');
}

const uploadExampleTrigger = '[data-upload-example]';
const uploadPageBody = $('#page');
uploadPageBody.addEventListener('pointerover', event => {
  if (event.pointerType === 'mouse' && event.target.matches(uploadExampleTrigger)) showUploadExample(event.target);
});
uploadPageBody.addEventListener('pointerout', event => {
  if (event.pointerType === 'mouse' && event.target.matches(uploadExampleTrigger) && !event.target.matches(':focus-visible')) hideUploadExample();
});
uploadPageBody.addEventListener('focusin', event => {
  if (event.target.matches(`${uploadExampleTrigger}:focus-visible`)) showUploadExample(event.target);
});
uploadPageBody.addEventListener('focusout', event => {
  if (event.target.matches(uploadExampleTrigger)) hideUploadExample();
});
uploadPageBody.addEventListener('click', event => {
  if (!event.target.matches(uploadExampleTrigger) || event.pointerType === 'mouse') return;
  if (event.target.getAttribute('aria-expanded') === 'true') hideUploadExample();
  else showUploadExample(event.target);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') hideUploadExample();
});
document.addEventListener('pointerdown', event => {
  if (!event.target.matches(uploadExampleTrigger)) hideUploadExample();
});
uploadPageBody.addEventListener('scroll', hideUploadExample, {passive: true});
window.addEventListener('resize', hideUploadExample);
window.addEventListener('blur', hideUploadExample);

function tripButton(action, symbol, label, selected, tip) {
  const content = `${icon(symbol)}${selected?'已选':''}${label}<span class="info-circle trip-info" aria-hidden="true">i</span><span role="tooltip" id="${action}-tip" class="trip-tip">${tip}</span>`;
  return button(content, action, `class="trip-option" aria-label="${selected?'已选':''}${label}" aria-describedby="${action}-tip"`);
}
function uploadPage(){const c=state.case;const cards=[
  ['transport','交通票据','transport_ticket','机票、12306 电子票及退改签费用凭证',''],
  ['hotel','住宿发票','lodging_invoice','电子发票 PDF；纸质发票清晰照片',''],
  ['card','支付记录','payment_record','刷卡小票或支付截图（选填）',''],
  ['file','辅助材料','supporting_document','通知、审批单、邀请函等（选填）','PDF / OFD / 图片 / Word / Excel']];
  const rows=state.sources.map(s=>`<tr data-source="${h(s.id)}" class="${selectedSources.has(s.id)?'selected':''}" tabindex="0" aria-selected="${selectedSources.has(s.id)}"><td><span class="filename">${icon('file')}<span>${h(s.name)}</span></span></td><td class="muted">${h(s.label)}</td><td><span class="state-text"><span class="dot ${s.pending?'':'ok'}"></span>${s.pending?'待识别':'已读取'}${s.paper?' · 不打印':''}</span></td></tr>`).join('');
  return `<div class="upload-page">${breadcrumb('上传材料')}${heading('上传材料','添加本次出差材料，支持多人同行报销。')}<div class="upload-grid">${cards.map(uploadCard).join('')}</div><div class="options-row">
    ${tripButton('self-drive','car','驾车出行',c.transport_kind==='self_drive','适用于驾车出差')}
    ${tripButton('local-trip','local','市内出差',c.local_trip,'本市当天往返，票据选填。<br>每人每天未请公车 80 元，请公车 40 元。')}
    ${c.transport_kind==='self_drive'?'<span class="small muted">'+h(c.travellers.join('、'))+'</span>'+button('取消驾车','clear-drive','class="small"'):''}
    ${c.local_trip?'<span class="small muted">'+h(c.travellers.join('、'))+(c.local_vehicle==='official'?' · 请公车':' · 未请公车')+'</span>'+button('取消市内出差','clear-local','class="small"'):''}
    <div class="special-upload">${checkbox('特殊行程','special_trip',c.special_trip)}<span class="small muted">退票、改签、行程调整</span></div></div><section class="source-section"><div class="between"><h2>已选择的材料</h2><span class="muted">${state.sources.length} 个文件</span></div><div class="table-wrap"><table class="source-table"><thead><tr><th>文件名</th><th>类别</th><th>状态</th></tr></thead><tbody>${rows||`<tr><td colspan="3"><div class="empty-state">${icon('file')}<div>${c.local_trip?'无需上传票据，可直接核对信息':'从上方添加本次出差材料'}</div></div></td></tr>`}</tbody></table></div></section></div>`;
}
function tripMetrics(){const c=state.case;let period=c.start_date&&c.end_date?`${Number(c.start_date.slice(5,7))}月${Number(c.start_date.slice(8))}日 — ${Number(c.end_date.slice(5,7))}月${Number(c.end_date.slice(8))}日`:'待核对';return `<section class="trip-metrics"><div class="trip-metric"><div class="label">出差人</div><strong>${h(c.travellers.join('、')||'待核对')}</strong><div class="detail">共${c.travellers.length}人</div></div><div class="trip-metric"><div class="label">日期</div><strong>${period}</strong><div class="detail">${h(c.start_date.slice(0,4))}${c.days>0?'年 · '+c.days+'天':''}</div></div><div class="trip-metric"><div class="label">地点 / 方式</div><strong>${h(routeSummary())}</strong><div class="detail">${c.local_trip?'市内出差':kindLabel(c.transport_kind)}</div></div><div class="trip-metric"><div class="label">票据实际支出${state.counts.error+state.counts.incomplete?' · 暂计':''}</div><strong>${shortCurrency(c.expense)}</strong><div class="detail">交通 ${shortCurrency(c.traffic)} + 住宿 ${shortCurrency(c.lodging.actual_amount||0)}</div></div>${button('修改姓名、日期或地点','edit-trip')}</section>`;}
function historyField(label, key, {required=false, wide=false}={}) {
  const id = key==='contact' ? 'contact-phone' : `history-input-${key}`;
  return `<div class="field ${wide?'wide':''}">
    <label class="field-label" for="${id}">${h(label)}${required?'<span class="required">*</span>':''}</label>
    <div class="history-input-wrap">
      <input id="${id}" data-field="${key}" data-history-input type="${key==='contact'?'tel':'text'}" value="${h(state.case[key])}"
        autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="history-options-${key}"${required?' aria-required="true"':''}>
      <div class="field-history-popup" hidden>
        <div id="history-options-${key}" class="field-history-options" role="listbox" aria-label="${h(label)}历史记录"></div>
        ${key==='contact'?button('清除号码记录','forget-phone','type="button" class="field-history-clear"'):''}
      </div>
    </div>
  </div>`;
}
function basicForm(){
  const c=state.case;
  return `<div class="form-grid">
    ${historyField('单位 / 部门 / 项目','department',{wide:true})}
    ${historyField('联系电话（选填）','contact',{wide:true})}
    ${historyField('出差事由','reason',{required:true,wide:true})}
    ${field('报销日期','reimbursement_date',c.reimbursement_date,{required:true,type:'date'})}
    ${field('目的地','destination',c.destination,{required:c.transport_kind==='self_drive'})}
    ${c.transport_kind==='self_drive'?field('出发地','departure_city',c.departure_city,{required:true}):''}
  </div>`;
}
function allowanceDescription(allowance){
  return allowance.explanation;
}
function reimbursementFields(){
  const c=state.case;
  const lodgingInvoiceAmount=c.lodging.actual_amount;
  return `<section class="allowance-section" aria-label="差旅补助">
    <div class="allowance-header">${checkbox('补助调整','allowance_adjusted',c.allowance_adjusted)}<span class="small muted">默认 ${c.local_trip?(c.local_vehicle==='official'?40:80):180} 元 / 人 / 天</span></div>
    ${c.allowance_adjusted?`<div class="allowance-options">
      <div class="field-label" id="allowance-mode-label">补助计算方式（二选一）</div>
      <div class="allowance-modes" role="radiogroup" aria-labelledby="allowance-mode-label">${[['daily','每日每人补助'],['total','补助总额']].map(([key,label])=>`<label class="radio-choice"><input type="radio" name="allowance_mode" data-field="allowance_mode" value="${key}" ${c.allowance_mode===key?'checked':''}><span>${label}</span></label>`).join('')}</div>
      ${c.allowance_mode==='total'?field('补助总额（元）','allowance_total',c.allowance_total,{type:'number'}):field('每日每人补助（元）','allowance_standard',c.allowance_standard,{type:'number'})}
    </div>`:''}
    ${c.special_trip||c.local_trip?`<p class="caption">${h(allowanceDescription(c.allowance))}</p>`:''}
  </section>
  ${Number(lodgingInvoiceAmount)>0||c.lodging_adjusted?`<section class="allowance-section" aria-label="住宿费">
    <div class="allowance-header">${checkbox('调整住宿费','lodging_adjusted',c.lodging_adjusted)}<span class="small muted">住宿发票金额 ${h(shortCurrency(lodgingInvoiceAmount))}</span></div>
    ${c.lodging_adjusted?`<div class="allowance-options">${field('拟报住宿费（元）','lodging_reimbursement',c.lodging_reimbursement,{type:'number'})}</div>`:''}
  </section>`:''}`;
}
function displayValue(key,value){if(value===undefined||value===null||value==='')return '<span class="muted">待补充</span>';if(['amount','total_amount','ticket_total','insurance_fee'].includes(key))return h(shortCurrency(value));const labels={ticket:'票价',reschedule_fee:'改签费',refund_fee:'退票费',lodging:'住宿费',insurance:'保险费',other:'其他'};return h(key==='category'&&value==='ticket'?'交通费':labels[value]||String(value).replace('T',' '));}
function documentRow(doc){const fields=doc.fields, auxiliary=doc.kind==='supporting_document';const states={ready_to_confirm:['warn','待确认'],confirmed:['ok','已确认'],incomplete:['bad','需补充'],error:['bad','识别失败']};const [cls,label]=states[doc.state];const amount=fields.ticket_total??fields.total_amount??fields.amount;
  let primary=doc.kind==='air_ticket'?['passenger_name','travel_datetime','route','ticket_total']:['train_ticket','train_ticket_image'].includes(doc.kind)?['passenger_name','expense_type','amount','travel_date','departure_station','arrival_station']:doc.kind==='lodging_invoice'?['invoice_number','seller_name','total_amount']:['transaction_time','amount','category','display_name'];
  let open=expandedDocs.has(doc.id), extras=[...new Set([...(editorFields[doc.kind]||[]),...Object.keys(fields)])].filter(k=>!primary.includes(k)&&!(doc.kind==='air_ticket'&&['origin','destination'].includes(k)));
  return `<div class="document-row ${selectedDoc===doc.id?'selected':''}" data-doc="${h(doc.id)}" aria-expanded="${open}" tabindex="0"><div class="doc-name">${icon('chevron').replace('<svg ','<svg class="chevron" ')}<span>${h(doc.name||doc.label)}</span></div><div>${auxiliary?'辅助材料':amount===undefined?'—':h(shortCurrency(amount))}</div><div class="state-text ${auxiliary?'':cls}"><span class="dot ${auxiliary?'':cls}"></span>${auxiliary?'原件保留':label}</div></div>${open&&!auxiliary?`<div class="doc-detail"><div class="key-fields">${primary.map(k=>`<span class="label">${h(k==='route'?'路线':fieldLabels[k]||k)}</span><span>${k==='route'?h((fields.origin||'待补充')+' → '+(fields.destination||'待补充')):displayValue(k,fields[k])}</span>`).join('')}</div>${extras.length?`<details class="extra-fields"><summary>其他识别信息</summary><div class="key-fields">${extras.map(k=>`<span class="label">${h(k==='route'?'路线':fieldLabels[k]||k)}</span><span>${k==='route'?h((fields.origin||'待补充')+' → '+(fields.destination||'待补充')):displayValue(k,fields[k])}</span>`).join('')}</div></details>`:''}${doc.issues.length?`<div class="small" style="color:var(--amber);margin-top:8px">${doc.issues.map(h).join('<br>')}</div>`:''}</div>`:''}`;
}
function documentTable(){const docs=state.documents;if(!docs.length)return '<div class="empty-state">尚无识别结果</div>';if(!selectedDoc||!docs.some(d=>d.id===selectedDoc)){selectedDoc=docs[0].id;expandedDocs.add(selectedDoc);}const first=docs[0];const groups=new Map();for(const doc of docs.slice(1)){let key=['air_ticket','train_ticket','train_ticket_image','unknown_transport'].includes(doc.kind)?'其余交通票据':doc.kind==='lodging_invoice'?'住宿发票':doc.kind==='card_receipt'?'支付记录':'辅助材料';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(doc);}
  const groupRows=[...groups].map(([name,items])=>{if(items.length===1)return documentRow(items[0]);let total=items.reduce((n,d)=>n+Number(d.fields.ticket_total??d.fields.total_amount??d.fields.amount??0),0);let bad=items.some(d=>['incomplete','error'].includes(d.state)),done=items.every(d=>d.state==='confirmed');let cls=bad?'bad':done?'ok':'warn';return `<div class="document-row" data-group="${name}" aria-expanded="${expandedGroups.has(name)}" tabindex="0"><div class="doc-name">${icon('chevron').replace('<svg ','<svg class="chevron" ')}<span>${name}（${items.length}份）</span></div><div>${h(shortCurrency(total))}</div><div class="state-text ${cls}"><span class="dot ${cls}"></span>${bad?(items.some(d=>d.state==='error')?'识别失败':'需补充'):done?'已确认':'待确认'}</div></div>${expandedGroups.has(name)?items.map(documentRow).join(''):''}`;}).join('');
  return `<div class="document-table"><div class="document-header"><span>材料</span><span>关键结果</span><span>状态</span></div>${documentRow(first)}${groupRows}</div>`;
}
function countsHtml(){const c=state.counts;return `<div class="counts"><span><i class="dot ${c.ready_to_confirm?'warn':''}"></i>待确认<b>${c.ready_to_confirm}</b></span><span><i class="dot ${c.confirmed?'ok':''}"></i>已确认<b>${c.confirmed}</b></span><span><i class="dot ${c.incomplete?'bad':''}"></i>需补充<b>${c.incomplete}</b></span><span><i class="dot ${c.error?'bad':''}"></i>识别失败<b>${c.error}</b></span></div>`;}
function specialForm(){const c=state.case;const detected=(c.detected_special_events||[]).map(k=>({refund:'退票费',reschedule:'改签费',itinerary_adjustment:'行程调整'}[k]||k)).join('、');return `<section class="special-box"><div class="between"><h2>${checkbox('特殊行程','special_trip',true)}</h2>${detected?`<span class="badge">已识别${h(detected)}</span>`:''}</div><div class="field-label">特殊事项<span class="required">*</span></div><div class="special-events">${[['refund','退票'],['reschedule','改签'],['itinerary_adjustment','行程调整']].map(([k,t])=>checkbox(t,k,c.special_events.includes(k),{scope:'event'})).join('')}</div><div class="form-grid special-dates">${c.local_trip?localDate(c):field('本次出差开始日期','start_date',c.start_date,{required:true,type:'date'})+field('本次出差结束日期','end_date',c.end_date,{required:true,type:'date'})}</div><div class="special-date-check">${checkbox('我已核对本次出差起止时间','special_dates_confirmed',c.special_dates_confirmed)}<div class="review-bottom-note" data-date-reconfirmation ${datesNeedReconfirmation&&!c.special_dates_confirmed?'':'hidden'}>日期已修改，请重新确认本次出差起止时间。</div></div><label class="field"><span class="field-label">特殊情况原因<span class="required">*</span></span><textarea data-field="special_reason" maxlength="500">${h(c.special_reason)}</textarea></label><div class="char-count">${c.special_reason.length} / 500字</div><p class="caption">说明将随报销材料一同导出。</p>${basicForm()}${reimbursementFields()}</section>`;}
function localVehicle(c,scope='form'){
  return field('市内出差用车','local_vehicle',c.local_vehicle,{scope,wide:true,
    options:[['none','未请公车 · 每人每天 80 元'],['official','请公车 · 每人每天 40 元']]});
}
function localDate(c){
  return field('市内出差日期（当天往返）','start_date',c.start_date,{type:'date',required:true,wide:true})+localVehicle(c);
}
function reviewPage(){const c=state.case,special=c.special_trip;let mainForm=special?specialForm():`<h2>报销信息</h2>${basicForm()}${c.local_trip?localDate(c):c.transport_kind==='self_drive'?`<div class="form-grid special-dates">${field('出发日期','start_date',c.start_date,{required:true,type:'date'})}${field('返回日期','end_date',c.end_date,{required:true,type:'date'})}</div>`:''}${reimbursementFields()}<div class="special-toggle">${checkbox('特殊行程','special_trip',false)}<span class="small muted">适用于退票、改签或行程调整</span></div>`;
  return `<div class="review-page ${special?'special-layout':''}">${breadcrumb('核对信息')}${heading('核对信息',special?'请核对人员、日期、地点及金额，并填写特殊情况说明。':'请核对人员、日期、地点及金额，并确认票据信息。')}${special?tripLine().replace('</strong>','</strong>'+button('修改姓名、日期或地点','edit-trip')):tripMetrics()}<div class="review-columns"><section class="review-left"><div class="between"><h2>票据与识别结果</h2>${special?'':countsHtml()}</div>${c.local_trip&&!state.documents.length?`<div class="empty-state"><div>市内出差可仅报补助</div><div>${h(allowanceDescription(c.allowance))}</div></div>`:documentTable()}${!state.counts.ready_to_confirm&&!state.counts.incomplete&&!state.counts.error&&state.issues.length?`<div class="callout bad">${icon('alert')}<div>${state.issues.map(h).join('<br>')}${state.sources.some(s=>!s.pending)?'<br>已识别材料如需移除，请重新填报。':''}</div></div>`:''}${c.local_trip&&!state.documents.length?'':`<div class="doc-actions">${button('查看原件','open-source')}${button('手动修改','edit-document')}${button('确认选中票据','confirm-one',special?'class="primary"':'')}</div>${!special||state.counts.ready_to_confirm>1?button(`确认 ${state.counts.ready_to_confirm} 张票据`,'confirm-all',`class="primary batch-confirm" ${state.counts.ready_to_confirm?'':'disabled'}`)+(state.counts.incomplete+state.counts.error?'<div class="batch-note">需补充或识别失败的票据须先修改</div>':''):''}`}</section><section class="review-right">${mainForm}</section></div></div>`;
}
function amountStrip(result=false){const s=state.preflight.summary,c=state.case;const entries=result?[['traffic','交通费',`${state.documents.filter(d=>['air_ticket','train_ticket','train_ticket_image'].includes(d.kind)).length} 张交通票据`],['lodging','住宿费（可报销）',`${state.documents.filter(d=>d.kind==='lodging_invoice').length} 张住宿发票`],['allowance','差旅补助',allowanceDescription(c.allowance)],['other','其他费用','—']]:[['traffic','交通费'],['lodging','可报销住宿费'],['other','其他费用'],['allowance','差旅补助'],['reimbursement_total','报销总额']];return `<div class="money-strip">${entries.map(([key,label,detail])=>`<div class="money-item"><div class="money-label">${label}</div><strong>${h(currency(s[key]))}</strong>${detail?`<div class="detail">${h(detail)}</div>`:''}</div>`).join('')}</div>`;}
function materialOrder(){
  const materials = state.preflight.material_order;
  const canSort = materials.filter(item => item.id !== 'paper_lodging_original').length > 1;
  const rows = materials.map((item, index) => {
    const movable = canSort && item.id !== 'paper_lodging_original';
    const attributes = movable ? `data-material-id="${h(item.id)}" draggable="true" tabindex="0" aria-describedby="material-order-help"` : '';
    return `<li ${attributes}>${icon(movable ? 'grip' : 'file')}<span class="number">${String(index+1).padStart(2,'0')}</span><span>${h(item.name)}</span></li>`;
  }).join('');
  return `<section class="material-order"><div class="between"><h2>本次材料顺序</h2>${canSort ? '<span class="small muted" id="material-order-help">可拖动排序，也可使用上下方向键</span>' : ''}</div><ol>${rows}</ol>${(state.preflight.notes||[]).map(t=>`<p class="material-note">${h(t)}</p>`).join('')}</section>`;
}

let draggedMaterial = null;
function clearMaterialDrag(){
  draggedMaterial = null;
  $$('.material-order .dragging, .material-order [data-drop-side]').forEach(row => {
    row.classList.remove('dragging');
    delete row.dataset.dropSide;
  });
}

async function moveMaterial(sourceId, targetId, after){
  const ids = state.preflight.material_order
    .filter(item => item.id !== 'paper_lodging_original').map(item => item.id);
  const reordered = ids.filter(id => id !== sourceId);
  const targetIndex = reordered.indexOf(targetId);
  if (!ids.includes(sourceId) || targetIndex < 0) return;
  reordered.splice(targetIndex + Number(after), 0, sourceId);
  if (reordered.every((id, index) => id === ids[index])) return;
  try{
    await call('reorder_materials', {ids:reordered});
    $$('[data-material-id]').find(row => row.dataset.materialId === sourceId)?.focus({preventScroll:true});
  }catch(error){
    await alertMessage(error.message, '无法调整材料顺序');
  }
}

function dropAfter(event, row){
  const bounds = row.getBoundingClientRect();
  return event.clientY >= bounds.top + bounds.height / 2;
}

document.addEventListener('dragstart', event => {
  const row = event.target.closest('[data-material-id]');
  if (!row) return;
  if (workRunning || modalResolver) {
    event.preventDefault();
    return;
  }
  draggedMaterial = row.dataset.materialId;
  row.classList.add('dragging');
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('text/plain', draggedMaterial);
});
document.addEventListener('dragover', event => {
  if (!draggedMaterial) return;
  const row = event.target.closest('[data-material-id]');
  $$('.material-order [data-drop-side]').forEach(previous => delete previous.dataset.dropSide);
  if (!row || row.dataset.materialId === draggedMaterial) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'move';
  row.dataset.dropSide = dropAfter(event, row) ? 'after' : 'before';
});
document.addEventListener('drop', event => {
  if (!draggedMaterial) return;
  const row = event.target.closest('[data-material-id]');
  const sourceId = draggedMaterial;
  clearMaterialDrag();
  if (!row || row.dataset.materialId === sourceId) return;
  event.preventDefault();
  void moveMaterial(sourceId, row.dataset.materialId, dropAfter(event, row));
});
document.addEventListener('dragend', clearMaterialDrag);
document.addEventListener('keydown', event => {
  if (workRunning || modalResolver || !['ArrowUp','ArrowDown'].includes(event.key)) return;
  const row = event.target.closest('[data-material-id]');
  if (!row) return;
  const rows = $$('[data-material-id]', row.parentElement);
  const after = event.key === 'ArrowDown';
  const target = rows[rows.indexOf(row) + (after ? 1 : -1)];
  event.preventDefault();
  if (target) void moveMaterial(row.dataset.materialId, target.dataset.materialId, after);
});
function finalPage(){const p=state.preflight,s=p.summary,c=state.case;const checks=p.ready?[
  '票据及必填信息已确认',s.payment_total=== ''?'未附支付记录':`支付记录 ${shortCurrency(s.payment_total)}，票据支出 ${shortCurrency(s.documented_total)}`,
  `住宿实际 / 可报：${shortCurrency(s.lodging_actual)} / ${shortCurrency(s.lodging)}`,
  `补助：${allowanceDescription(c.allowance)}`]:[];
  return `<div class="final-page">${breadcrumb('生成打印')}${heading('生成打印','核对金额和材料顺序，生成报销材料。')}${tripLine()}${amountStrip()}<div class="final-columns"><section class="final-checks"><h2>生成前检查</h2><div class="check-lines">${checks.map(t=>`<div class="check-line"><span class="check-icon">${icon('check')}</span><span>${h(t)}</span></div>`).join('')}</div>${p.blockers.map(t=>`<div class="callout bad">${icon('alert')}<span>${h(t).replace(/\n/g,'<br>')}</span></div>`).join('')}${p.warnings.length?`<div class="callout warn">${icon('alert')}<div><strong>请确认以下事项</strong><div>${p.warnings.map(h).join('<br>')}</div></div></div>`:''}<div class="callout">${icon('info')}<div>打印后请填写报销单附件张数</div></div><div class="back-actions">${button(icon('arrow')+'返回上传材料','stage','data-stage="1"')}${button(icon('arrow')+'返回核对信息','stage','data-stage="2"')}</div>
  </section>${materialOrder()}</div></div>`;
}
function resultPage(){const r=state.result;let filename=String(r.final_pdf).split(/[\\/]/).pop();return `<div class="result-page">${breadcrumb('生成打印')}<div class="result-heading"><span class="success-icon">${icon('check')}</span><div><h1>报销材料已生成</h1><p class="subtitle">${r.direct?'可打开 Excel 补填或修改报销单。':'请预览完整 PDF，确认无误后打印。'}</p></div></div>${tripLine()}${r.direct?'':amountStrip(true)}<div class="result-columns"><section class="result-total"><h2>本次报销总额</h2><div class="grand-total">${h(currency(r.reimbursement_total))}</div><div class="pdf-pages">完整PDF · 共 ${h(r.page_count)} 页${state.demo?'（界面示例）':''}</div><div class="pdf-name">${icon('file')}<span>${h(filename)}</span></div><p class="output-location">输出位置：${h(r.output_directory)}</p><div class="result-actions">${button(icon('file')+'查看完整 PDF','preview','class="primary"')}${button('打开 Excel','excel')}${button(icon('print')+'打印','print')}${button(icon('folder')+'打开输出文件夹','folder')}</div></section><section class="result-reminders"><h2>交付前提醒</h2><ol>${['打印后请填写报销单附件张数。',...(hasPaperLodging()?['打印后请将纸质住宿发票原件附在报销单后。']:[])].map((t,i)=>`<li><span class="number">${i+1}</span><p>${t}</p></li>`).join('')}</ol></section></div></div>`;}
function gateText(){if(state.sources.some(s=>s.pending))return ['warn','新增材料尚未识别，请返回上传并识别'];if(state.counts.incomplete+state.counts.error)return ['bad',`${state.counts.incomplete+state.counts.error}份票据需修正`];if(state.issues.length)return ['warn',state.counts.ready_to_confirm?`请先确认${state.counts.ready_to_confirm}份票据`:'请处理票据核对问题'];if(state.missing.length)return ['warn','请补充：'+state.missing.join('、')];return ['ok','票据与必填信息已确认'];}
function renderFooter(){if(!state)return;let html='';if(state.stage===1){html=button('移除选中','remove',`${[...selectedSources].some(id=>state.sources.some(s=>s.id===id&&s.pending))?'':'disabled'}`)+([...selectedSources].some(id=>state.sources.some(s=>s.id===id&&!s.pending))?`<span class="footer-note">已识别材料暂不支持移除；如需更换，请重新填报</span>`:'')+button((state.case.local_trip&&!state.sources.length?'核对信息 ':'识别并核对 ')+icon('forward'),'recognize',`class="primary right" ${state.sources.length||state.case.local_trip||state.case.transport_kind==='self_drive'?'':'disabled'}`);}else if(state.stage===2){const [cls,text]=gateText();html=button(icon('arrow')+'返回上传','stage','data-stage="1"')+`<span class="footer-note ${cls}"><span class="dot ${cls==='ok'?'ok':cls==='bad'?'bad':'warn'}"></span>${h(text)}</span>`+button('生成前检查 '+icon('forward'),'review-next','class="primary right"');}else if(state.result){html=button(icon('arrow')+'返回核对','stage','data-stage="2"')+button(icon('update')+'重新生成','generate');}else{const {ready,warnings}=state.preflight;html=(state.stale?`<span class="footer-note warn">${icon('info')}信息已修改，请重新生成。</span>`:'')+`<div class="generate-actions">${button('确认现状直接制作材料并打印','direct-print',`class="direct-print" ${ready&&!warnings.length?'disabled':''}`)}${button((warnings.length?'确认并生成材料':'生成报销材料')+' '+icon('forward'),'generate',`class="primary" ${ready?'':'disabled'}`)}</div>`;}$('#footer').innerHTML=html;}

function busy(text){workRunning=Boolean(text);$('#busy').hidden=!text;if(text)$('#busy-text').textContent=text;}
function call(action,payload={},options={}){const task=async()=>{if(options.busy)busy(options.busy);try{const reply=await window.pywebview.api.dispatch(action,payload);if(reply.state&&(!state||reply.state.revision>=state.revision)){const changedView=!state||state.stage!==reply.state.stage||Boolean(state.result)!==Boolean(reply.state.result);if(state&&state.case.special_trip&&state.case.special_dates_confirmed&&!reply.state.case.special_dates_confirmed&&(state.case.start_date!==reply.state.case.start_date||state.case.end_date!==reply.state.case.end_date))datesNeedReconfirmation=true;if(reply.state.case.special_dates_confirmed)datesNeedReconfirmation=false;state=reply.state;renderDraftActions();if(options.render!==false||changedView)render();else renderFooter();}if(!reply.ok)throw new Error(reply.message||'操作未完成，请重试。');return reply;}finally{if(options.busy)busy('');}};const result=queue.then(task,task);queue=result.catch(()=>{});return result;}
function collectForm(){const values={};for(const input of $$('[data-field]',$('#page'))){if(input.disabled||(input.type==='radio'&&!input.checked))continue;values[input.dataset.field]=input.type==='checkbox'?input.checked:input.value;}const events=$$('[data-event]',$('#page')).filter(el=>['refund','reschedule','itinerary_adjustment'].includes(el.dataset.event));if(events.length)values.special_events=events.filter(el=>el.checked).map(el=>el.dataset.event);return values;}
async function flushForm(renderPage=false){
  for(;;){
    clearTimeout(patchTimer);patchTimer=null;
    const epoch=formEpoch, values=collectForm();
    if(Object.keys(values).length)await call('patch',values,{render:false});
    if(epoch===formEpoch)break;
  }
  const check=$('[data-field="special_dates_confirmed"]');if(check)check.checked=state.case.special_dates_confirmed;const dateNote=$('[data-date-reconfirmation]');if(dateNote)dateNote.hidden=!datesNeedReconfirmation||state.case.special_dates_confirmed;
  if(renderPage)render();
}
function showModal(title,body,{confirm='确定',cancel='取消',onSubmit=null,extra=''}={}){if(modalResolver)modalResolver(false);lastFocus=document.activeElement;return new Promise(resolve=>{modalResolver=resolve;$('#modal-root').innerHTML=`<div class="modal-mask"><section class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title"><form id="dialog-form"><h2 id="modal-title">${h(title)}</h2>${body}<div class="modal-error" role="alert"></div><div class="modal-actions">${extra}${cancel?'<button type="button" data-modal="cancel">'+h(cancel)+'</button>':''}<button type="submit" class="primary">${h(confirm)}</button></div></form></section></div>`;let form=$('#dialog-form');form.addEventListener('submit',async e=>{e.preventDefault();const submit=$('button[type=submit]',form);submit.disabled=true;try{if(onSubmit)await onSubmit(form);closeModal(true);}catch(error){$('.modal-error',form).textContent=error.message;}finally{if(submit.isConnected)submit.disabled=false;}});$('input,textarea,select,button',form)?.focus();});}
function showContact(trigger) {
  lastFocus = trigger;
  return new Promise(resolve => {
    modalResolver = resolve;
    const root = $('#modal-root');
    root.replaceChildren($('#contact-template').content.cloneNode(true));
    $('.contact-close', root).focus();
  });
}
function closeModal(value){const resolve=modalResolver;modalResolver=null;$('#modal-root').innerHTML='';lastFocus?.focus?.();resolve?.(value);}
function alertMessage(text,title='请核对'){return showModal(title,`<p>${h(text)}</p>`,{confirm:'确定',cancel:''});}
function queryUpdate() {
  if (!updateRequest) {
    updateRequest = window.pywebview.api.dispatch('check_update', {}).then(reply => {
      if (!reply.ok) throw new Error(reply.message || '暂时无法检查更新，请稍后重试。');
      return reply;
    }).finally(() => { updateRequest = null; });
  }
  return updateRequest;
}

async function showUpdate(update) {
  if (!update) return;
  if (update.remote) {
    const sizeText = update.size ? `（约 ${Math.max(1, Math.ceil(update.size / (1024 * 1024)))} MB）` : '';
    const yes = await showModal('发现新版本',
      `<p>当前版本：${h(state.version)}\n新版本：V${h(update.version)}${h(sizeText)}${update.notes?'\n'+h(update.notes):''}\n\n是否直接在软件内下载新版安装包？下载并校验完成后会再次询问是否安装。</p>`,
      {confirm:'下载新版'});
    if (yes) {
      const reply = await call('download_update', {}, {busy:'正在下载并核对新版安装包…', render:false});
      await showUpdate(reply.update);
    }
  } else {
    const yes = await showModal('新版安装包已核验',
      `<p>更新版本：V${h(update.version)}${update.notes?'\n'+h(update.notes):''}\n\n文件完整性及发布签名已核验。\n\n安装会关闭当前窗口，未完成的填报不会保留。已生成文件保留。</p>`,
      {confirm:'关闭并安装'});
    if (yes) await call('install_update', {confirmed:true}, {render:false});
  }
}

async function checkStartupUpdate() {
  if (manualUpdateRequested) return;
  let update;
  try {
    ({update} = await queryUpdate());
  } catch (_) {
    // Automatic checks stay silent if the release service is unavailable.
    return;
  }
  if (!update) return;
  while (!manualUpdateRequested &&
    (modalResolver || workRunning || document.activeElement?.matches('input,textarea,select'))) {
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  if (manualUpdateRequested) return;
  try {
    await showUpdate(update);
  } catch (error) {
    await alertMessage(error.message, '更新未完成');
  }
}

function renderDraftActions(){
  $('[data-action="save-draft"]').disabled=!state.has_progress||Boolean(state.result);
  $('[data-action="resume-draft"]').disabled=!state.draft_available;
}
async function saveDraft(){
  const overwrite=state.draft_available;
  if(overwrite&&!await showModal('覆盖已保存的草稿','<p>本次保存将覆盖已有草稿。</p>',{confirm:'覆盖草稿'}))return false;
  await call('save_draft',{overwrite:Boolean(overwrite)},{render:false});
  return true;
}
async function resumeDraft(){
  const replace=state.has_progress;
  if(replace&&!await showModal('继续草稿','<p>打开草稿将替换当前填报内容。</p>',{confirm:'打开草稿'}))return;
  const reply=await call('resume_draft',{replace:Boolean(replace)},{render:false});
  selectedSources.clear();
  selectedDoc=null;
  expandedDocs.clear();
  expandedGroups.clear();
  paperLodging=false;
  datesNeedReconfirmation=false;
  render();
  $('#page').scrollTop=0;
  if(reply.message)await alertMessage(reply.message);
}
async function requestClose(){
  if(workRunning||!state||modalResolver)return;
  await flushForm();
  if(state.has_progress&&!state.result){
    const choice=showModal('退出差1点','<p>是否将本次填报保存为本机草稿？</p>',{
      confirm:'保存草稿并退出',
      extra:'<button type="button" data-discard-and-close>不保存并退出</button>',
    });
    $('[data-discard-and-close]').addEventListener('click',()=>closeModal('discard'),{once:true});
    $('#dialog-form [data-modal="cancel"]').focus();
    const exit=await choice;
    if(!exit||(exit===true&&!await saveDraft()))return;
  }
  await call('window',{command:'close',confirmed:true},{render:false});
}
function closeFieldHistory(input){
  $('.field-history-popup',input.parentElement).hidden=true;
  input.setAttribute('aria-expanded','false');
  input.removeAttribute('aria-activedescendant');
}
function showFieldHistory(input, filter=''){
  const key=input.dataset.field;
  const history=state?.field_history?.[key]||[];
  const values=history.filter(value=>value.toLocaleLowerCase().includes(filter));
  const popup=$('.field-history-popup',input.parentElement);
  const options=$('.field-history-options',popup);
  const clear=$('.field-history-clear',popup);
  options.innerHTML=values.map((value,index)=>
    `<div id="history-${key}-${index}" role="option" aria-selected="false" data-history-option>${h(value)}</div>`
  ).join('');
  if(clear)clear.hidden=!history.length;
  input.removeAttribute('aria-activedescendant');
  const visible=Boolean(values.length||clear&&!clear.hidden);
  popup.hidden=!visible;
  input.setAttribute('aria-expanded',String(visible));
  if(visible){
    const field=input.getBoundingClientRect();
    const page=$('#page').getBoundingClientRect();
    const below=page.bottom-field.bottom;
    popup.classList.toggle('above',below<popup.offsetHeight&&field.top-page.top>below);
  }
}
async function commitHistoryField(input,value){
  formEpoch++;
  await flushForm();
  const field=input.dataset.field;
  if(value&&value!==state?.field_history?.[field]?.[0]){
    await call('remember_field',{field,value},{render:false});
  }
}
function selectHistoryOption(input,option){
  input.value=option.textContent;
  input.focus({preventScroll:true});
  closeFieldHistory(input);
  void commitHistoryField(input,input.value).catch(error=>alertMessage(error.message));
}
document.addEventListener('focusin',event=>{
  if(event.target.matches('[data-history-input]'))showFieldHistory(event.target);
});
document.addEventListener('focusout',event=>{
  const wrap=event.target.closest('.history-input-wrap');
  if(wrap&&!wrap.contains(event.relatedTarget))closeFieldHistory($('[data-history-input]',wrap));
});
document.addEventListener('input',event=>{
  const input=event.target;
  if(input.matches('[data-history-input]'))showFieldHistory(input,input.value.trim().toLocaleLowerCase());
});
document.addEventListener('mousedown',event=>{
  if(event.target.closest('[data-history-option]'))event.preventDefault();
});
document.addEventListener('click',event=>{
  if(workRunning||modalResolver)return;
  const option=event.target.closest('[data-history-option]');
  if(option)selectHistoryOption($('[data-history-input]',option.closest('.history-input-wrap')),option);
  else if(event.target.matches('[data-history-input]'))showFieldHistory(event.target);
});
document.addEventListener('keydown',event=>{
  const input=event.target;
  if(workRunning||modalResolver||event.isComposing||event.keyCode===229||!input.matches('[data-history-input]'))return;
  const popup=$('.field-history-popup',input.parentElement);
  if(event.key==='Escape'&&!popup.hidden){
    event.preventDefault();
    closeFieldHistory(input);
  }else if(event.key==='Enter'){
    event.preventDefault();
    const active=popup.querySelector('[aria-selected="true"]');
    if(!popup.hidden&&active)selectHistoryOption(input,active);
    else{
      closeFieldHistory(input);
      void commitHistoryField(input,input.value.trim()).catch(error=>alertMessage(error.message));
    }
  }else if(event.key==='ArrowDown'||event.key==='ArrowUp'){
    if(popup.hidden)showFieldHistory(input);
    const options=$$('[data-history-option]',popup);
    if(!options.length)return;
    event.preventDefault();
    const active=options.findIndex(option=>option.getAttribute('aria-selected')==='true');
    const next=event.key==='ArrowDown' ? Math.min(active+1,options.length-1)
      : active<0 ? options.length-1 : Math.max(active-1,0);
    if(active>=0)options[active].setAttribute('aria-selected','false');
    options[next].setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant',options[next].id);
    options[next].scrollIntoView({block:'nearest'});
  }
});
async function tripDialog(){const c=state.case;await showModal('修改本次出差信息',`<p>请填写本次全部同行人员与共同起止日期。</p><div class="form-grid">${field('出差人（多人姓名以空格分隔）','travellers',c.travellers.join(' '),{wide:true,scope:'edit'})}${field('目的地','destination',c.destination,{wide:true,scope:'edit'})}${field('出发日期','start_date',c.start_date,{type:'date',scope:'edit'})}${c.local_trip?'':field('返回日期','end_date',c.end_date,{type:'date',scope:'edit'})}</div>`,{confirm:'保存修改',onSubmit:async form=>{const values=Object.fromEntries($$('[data-edit]',form).map(i=>[i.dataset.edit,i.value]));if(c.local_trip)values.end_date=values.start_date;await call('edit_trip',values);}});}
async function documentDialog(){let doc=state.documents.find(d=>d.id===selectedDoc);if(!doc)throw Error('请先选择一张票据。');if(doc.kind==='supporting_document')throw Error('辅助材料只保留原件，不参与金额计算。');let kind=doc.kind;if(kind==='unknown_transport'){await showModal('选择票据类型','<p>无法确定票据类型，请手动选择。</p>'+field('票据类型','kind','air_ticket',{scope:'edit',options:[['air_ticket','飞机票'],['train_ticket','火车票']]}),{confirm:'继续填写',onSubmit:form=>{kind=$('[data-edit="kind"]',form).value;}});if(kind==='unknown_transport')return;}
  const fields=editorFields[kind];if(!fields)throw Error('该材料尚不支持修改，请检查原件或重新填报。');await showModal('核对票据信息',`<p>${h(doc.name)}</p><div class="form-grid">${fields.map(key=>{let options=key==='category'?[['ticket','交通费'],['lodging','住宿费'],['insurance','保险费'],['other','其他']]:key==='expense_type'?[['ticket','票价'],['reschedule_fee','改签费'],['refund_fee','退票费']]:null;return field(fieldLabels[key]||key,key,doc.fields[key]??(options?options[0][0]:''),{scope:'edit',options});}).join('')}</div>`,{confirm:'保存并确认票据',onSubmit:async form=>{const values=Object.fromEntries($$('[data-edit]',form).map(i=>[i.dataset.edit,i.value]));await call('edit_document',{id:doc.id,kind,values});}});}
async function handleAction(action,target){if(workRunning)return;const formActions=new Set(['recognize','stage','review-next','confirm-all','confirm-one','edit-trip','edit-document','direct-print','generate','preview','excel','print','folder','self-drive','clear-drive','local-trip','clear-local','choose','restart','save-draft','resume-draft']);if(formActions.has(action))await flushForm();
  switch(action){
    case 'save-draft':
      if(await saveDraft())await alertMessage('可通过「继续草稿」打开本次填报。','草稿已保存');
      break;
    case 'resume-draft': await resumeDraft(); break;
    case 'forget-phone': {
      const input=$('#contact-phone');
      await flushForm();
      await call('forget_field',{field:'contact'},{render:false});
      if(input?.isConnected){
        input.focus({preventScroll:true});
        closeFieldHistory(input);
      }
      break;
    }
    case 'contact': await showContact(target); break;
    case 'check-update': {
      manualUpdateRequested = true;
      busy('正在检查可用的新版本…');
      let reply;
      try {
        reply = await queryUpdate();
      } finally {
        busy('');
      }
      if (reply.update) await showUpdate(reply.update);
      else await alertMessage(reply.message, '检查更新');
      break;
    }
    case 'choose':{let category=target.dataset.category;if(category==='lodging_invoice'&&$('[data-event="paper_lodging"]')?.checked)category='paper_lodging_invoice';let switch_confirmed=false;if(category==='transport_ticket'&&state.case.transport_kind==='self_drive'){switch_confirmed=await showModal('切换交通方式','<p>继续添加交通票据将切换为票据识别模式。</p>',{confirm:'继续添加'});if(!switch_confirmed)return;}const reply=await call('choose',{category,switch_confirmed});selectedSources.clear();if(reply.message)await alertMessage(reply.message);break;}
    case 'remove':await call('remove',{ids:[...selectedSources]});selectedSources.clear();render();break;
    case 'local-trip':
      await showModal('市内出差',`<p>限当天在本市办理公务，票据可选。请按实际用车情况选择补助标准。</p>${field('全部出差人（多人用空格分隔）','names',state.case.travellers.join(' '),{scope:'edit'})}${localVehicle(state.case,'edit')}`,
        {confirm:'选择市内出差',onSubmit:async form=>{await call('local_trip',{names:$('[data-edit="names"]',form).value,local_vehicle:$('[data-edit="local_vehicle"]',form).value});}});
      break;
    case 'clear-local':await call('clear_local');break;
    case 'self-drive':await showModal('选择驾车出行',`<p>请输入全部同行人员姓名，姓名之间以空格分隔。出差日期及地点请在核对页填写。</p>${field('全部出差人','names',state.case.travellers.join(' '),{scope:'edit'})}`,{confirm:'选择驾车',onSubmit:async form=>{await call('self_drive',{names:$('[data-edit="names"]',form).value});}});break;
    case 'clear-drive':await call('clear_drive');break;
    case 'recognize':await call('recognize',{}, {busy:'正在读取并识别票据，请稍候…'});{const problem=state.documents.find(d=>['incomplete','error'].includes(d.state));if(problem){selectedDoc=problem.id;expandedDocs.add(problem.id);const key=['air_ticket','train_ticket','train_ticket_image','unknown_transport'].includes(problem.kind)?'其余交通票据':problem.kind==='lodging_invoice'?'住宿发票':problem.kind==='card_receipt'?'支付记录':'辅助材料';expandedGroups.add(key);render();}}$('#page').scrollTop=0;break;
    case 'stage':await call('stage',{stage:Number(target.dataset.stage)});$('#page').scrollTop=0;break;
    case 'review-next':await call('stage',{stage:3,preview:true});$('#page').scrollTop=0;break;
    case 'confirm-one':case 'confirm-all':{const reply=await call('confirm',action==='confirm-one'?{id:selectedDoc}:{});if(reply.message)await alertMessage(reply.message,'部分材料需要补充');break;}
    case 'edit-document':await documentDialog();break;
    case 'edit-trip':await tripDialog();break;
    case 'open-source':await call('open_source',{id:selectedDoc},{render:false});break;
    case 'generate':{if(state.result?.direct){await call('generate',{direct_confirmed:true},{busy:'正在重新制作材料…'});break;}let confirmed=false;if(state.preflight?.warnings.length){confirmed=await showModal('确认生成前提示',`<p>${state.preflight.warnings.map(h).join('\n\n')}</p>`,{confirm:'确认并生成'});if(!confirmed)return;}await call('generate',{warnings_confirmed:confirmed},{busy:'正在填写表单、排版票据并合并 PDF…'});$('#page').scrollTop=0;break;}
    case 'direct-print': {
      const confirmed = await showModal('确认直接制作并打印',
        '<p>将按现有信息生成可编辑的 Excel 和打印材料。未填写的内容留空，打印件不附缺项说明。</p>',
        {confirm:'制作并打印'});
      if (!confirmed) return;
      await call('generate', {direct_confirmed:true}, {busy:'正在制作材料…'});
      $('#page').scrollTop = 0;
      await call('output', {target:'final_pdf',print:true,confirmed:true}, {render:false});
      break;
    }
    case 'preview':await call('output',{target:'final_pdf'},{render:false});break;
    case 'excel':await call('output',{target:'claim_xlsx'},{render:false});break;
    case 'folder':await call('output',{target:'output_directory'},{render:false});break;
    case 'print':if(await showModal('确认打印',`<p>将使用系统默认程序打印完整 PDF。请确认已预览并核对全部页面。${hasPaperLodging()?'\n\n打印后请将纸质住宿发票原件附在报销单后。':''}</p>`,{confirm:'开始打印'}))await call('output',{target:'final_pdf',print:true,confirmed:true},{render:false});break;
    case 'restart':if(!state.has_progress||await showModal('重新填报','<p>重新填报将清除当前未完成的填报信息。是否继续？\n\n已生成的材料保留在输出文件夹中。</p>',{confirm:'清空并重新填报'})){selectedSources.clear();selectedDoc=null;expandedDocs.clear();expandedGroups.clear();paperLodging=false;datesNeedReconfirmation=false;await call('restart',{confirmed:true});}break;
  }
}
document.addEventListener('click',async event=>{const modalButton=event.target.closest('[data-modal]');if(modalButton){if(modalButton.dataset.modal==='cancel')closeModal(false);return;}const command=event.target.closest('[data-command]');if(command){try{if(command.dataset.command==='close')await requestClose();else await call('window',{command:command.dataset.command},{render:false});}catch(e){await alertMessage(e.message);}return;}if(modalResolver)return;const action=event.target.closest('[data-action]');if(action){try{await handleAction(action.dataset.action,action);}catch(e){await alertMessage(e.message,'操作未完成');}return;}const source=event.target.closest('[data-source]');if(source){const id=source.dataset.source;if(!(event.ctrlKey||event.metaKey))selectedSources.clear();selectedSources.has(id)?selectedSources.delete(id):selectedSources.add(id);$$('[data-source]').forEach(row=>{row.classList.toggle('selected',selectedSources.has(row.dataset.source));row.setAttribute('aria-selected',selectedSources.has(row.dataset.source));});renderFooter();return;}const doc=event.target.closest('[data-doc]');if(doc){await flushForm();selectedDoc=doc.dataset.doc;expandedDocs.has(selectedDoc)?expandedDocs.delete(selectedDoc):expandedDocs.add(selectedDoc);render();return;}const group=event.target.closest('[data-group]');if(group){await flushForm();const key=group.dataset.group;expandedGroups.has(key)?expandedGroups.delete(key):expandedGroups.add(key);render();}});
document.addEventListener('input',event=>{if(event.target.matches('[data-field]')&&event.target.type!=='checkbox'){formEpoch++;clearTimeout(patchTimer);patchTimer=setTimeout(()=>flushForm(false).catch(e=>alertMessage(e.message)),200);if(event.target.dataset.field==='special_reason'){const count=$('.char-count');if(count)count.textContent=event.target.value.length+' / 500字';}}});
document.addEventListener('change',async event=>{if(event.target.dataset.event==='paper_lodging'){paperLodging=event.target.checked;const note=$('[data-paper-note]');if(note)note.hidden=!paperLodging;return;}if(!event.target.matches('[data-field],[data-event]'))return;clearTimeout(patchTimer);patchTimer=null;const key=event.target.dataset.field;try{if(event.target.matches('[data-history-input]')){await commitHistoryField(event.target,event.target.value.trim());return;}if(key==='special_trip'&&!event.target.checked&&(state.case.detected_special_events||[]).length){event.target.checked=true;const yes=await showModal('取消特殊行程','<p>票据中已识别特殊费用。取消后，系统将在生成前检查是否需要补充说明。是否继续？</p>',{confirm:'取消特殊行程'});if(!yes){await flushForm();return;}event.target.checked=false;}formEpoch++;await flushForm(['local_vehicle','special_trip','allowance_adjusted','allowance_mode','lodging_adjusted'].includes(key));if(key==='lodging_adjusted'){$('[data-field=lodging_adjusted]')?.focus({preventScroll:true});}}catch(e){await alertMessage(e.message);render();}});
document.addEventListener('keydown',event=>{if(modalResolver){if(event.key==='Escape'){event.preventDefault();closeModal(false);}if(event.key==='Tab'){const focusable=$$('button:not(:disabled),input:not(:disabled),textarea,select,summary',$('.modal'));const first=focusable[0],last=focusable.at(-1);if(event.shiftKey&&document.activeElement===first){last.focus();event.preventDefault();}else if(!event.shiftKey&&document.activeElement===last){first.focus();event.preventDefault();}}return;}if(['Enter',' '].includes(event.key)&&event.target.matches('[data-source],[data-doc],[data-group]')){event.preventDefault();event.target.click();}});
window.addEventListener('error',e=>{window.__uiErrors=(window.__uiErrors||[]).concat(String(e.message));});
window.addEventListener('unhandledrejection',e=>{window.__uiErrors=(window.__uiErrors||[]).concat(String(e.reason));});
async function initialize() {
  try {
    $('#update-icon').innerHTML=icon('update');
    $('#contact-icon').innerHTML=icon('feedback');
    await call('state');
    if (!window.__verification) setTimeout(checkStartupUpdate, 3500);
  } catch (error) {
    await alertMessage(error.message,'界面加载失败');
  }
}
window.addEventListener('pywebviewready',initialize,{once:true});

document.addEventListener('mousedown',event=>{const edge=event.target.closest('[data-resize]');if(edge&&event.button===0&&!workRunning&&!modalResolver){event.preventDefault();call('window',{command:'resize',edge:edge.dataset.resize},{render:false}).catch(()=>{});}});
