"use strict";
const BASE = "/doll-admin", $ = id => document.getElementById(id);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const paths = {
  grid:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  devices:'<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M9 6h6M10 18h4"/>',
  release:'<path d="M4 13V9l13-5v14L4 13Z"/><path d="M4 13v6h4v-5"/><path d="M19 9h2M19 13h2"/>',
  sparkles:'<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3ZM20 2v4M18 4h4"/>',
  route:'<circle cx="5" cy="6" r="2"/><circle cx="19" cy="18" r="2"/><path d="M7 6h9a4 4 0 0 1 0 8H8a4 4 0 0 0 0 4h9"/>',
  activity:'<path d="M2 12h5l3-8 4 16 3-8h5"/>',
  list:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 12h8M8 17h5"/>',
  settings:'<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
  shield:'<path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3Z"/><path d="m8 12 3 3 5-6"/>',
  'arrow-right':'<path d="M4 12h16m-6-6 6 6-6 6"/>', close:'<path d="m6 6 12 12M18 6 6 18"/>',
  refresh:'<path d="M20 7V3l-4 4M4 17v4l4-4M20 7a9 9 0 0 0-15 0M4 17a9 9 0 0 0 15 0"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  menu:'<path d="M4 6h16M4 12h16M4 18h16"/>', logout:'<path d="M10 4H4v16h6M10 12h11m-5-5 5 5-5 5"/>',
  eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
  check:'<path d="m5 12 4 4L19 6"/>', alert:'<path d="m12 3 10 18H2L12 3ZM12 9v5M12 17h.01"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
  copy:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 8V3H3v12h5"/>',
  edit:'<path d="m16 3 5 5-12 12H4v-5L16 3ZM14 5l5 5"/>', trash:'<path d="M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7M14 10v7"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>', cloud:'<path d="M7 18h11a4 4 0 0 0 0-8 6 6 0 0 0-12-1 4.5 4.5 0 0 0 1 9Z"/>',
  mic:'<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/>',
  upload:'<path d="M12 16V3m-5 5 5-5 5 5M4 16v5h16v-5"/>', download:'<path d="M12 3v13m-5-5 5 5 5-5M4 17v4h16v-4"/>',
  left:'<path d="m15 5-7 7 7 7"/>', right:'<path d="m9 5 7 7-7 7"/>', link:'<path d="M10 14l4-4M8 16l-2 2a4 4 0 0 1-5-5l5-5a4 4 0 0 1 5 0M16 8l2-2a4 4 0 0 1 5 5l-5 5a4 4 0 0 1-5 0"/>'
};
const icon = name => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.info}</svg>`;
function hydrateIcons(root = document) { root.querySelectorAll('[data-icon]').forEach(el => el.innerHTML = icon(el.dataset.icon)); }
const badge = (label,type='neutral') => `<span class="badge ${type}">${esc(label)}</span>`;
const action = (name,text,glyph,primary=false,extra='') => `<button class="button${primary?' primary':''}" data-action="${name}" ${extra}>${glyph?icon(glyph):''}${esc(text)}</button>`;
const roleStates = {draft:['草稿','warning'],active:['启用','success'],archived:['归档','neutral']};
const roleBadge = status => badge(...(roleStates[status] || ['未知状态','warning']));
function timestamp(value, relative=false) {
  if (!value) return '从未连接';
  const date = new Date(value.replace(' ','T')+'Z'); if (Number.isNaN(date.getTime())) return value;
  if (relative) { const n = Math.max(0,(Date.now()-date.getTime())/1000); return n<60?'刚刚':n<3600?`${Math.floor(n/60)} 分钟前`:n<86400?`${Math.floor(n/3600)} 小时前`:`${Math.floor(n/86400)} 天前`; }
  return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(date);
}
const pages = {
  overview:['工作台','OVERVIEW','设备、角色与语音服务，一览有序。'],devices:['设备中心','DEVICE FLEET','从设备登记到角色绑定，管理每一位陪伴伙伴。'],
  roles:['角色工作室','AGENT STUDIO','赋予小智清晰的人格，让每一台设备拥有自己的声音。'],releases:['发布中心','RELEASE CENTER','草稿、灰度与线上版本分开管理，改完不等于上线。'],models:['模型与语音','VOICE & MODELS','区分配置档案与实际选路，清楚知道每次对话走向哪里。'],
  diagnostics:['接入诊断','CONNECTION CHECK','检查接入路径与服务可达性，不触发付费模型调用。'],audit:['操作审计','ACTIVITY LOG','每一次管理变更，都有迹可循。'],settings:['系统设置','WORKSPACE SETTINGS','管理默认角色与工作空间，保留清晰的安全边界。']
};
const kinds = [['llm','LLM'],['asr','ASR'],['tts','TTS'],['memory','Memory'],['embedding','Embedding']];
const S = {page:'overview',epoch:0,roles:[],releases:[],deployment:null,providers:null,kind:'llm',filters:{q:'',role_group_id:'',state:'',page:1},devices:[],selected:new Set(),auditFilters:{q:'',status:'',page:1},modalDirty:false,confirm:null,csvFile:null,roleEditing:null,providerEditing:null};
function toast(text,error=false) { const el=document.createElement('div'); el.className='toast'+(error?' error':''); el.innerHTML=icon(error?'alert':'check')+`<span>${esc(text)}</span>`; $('toast-stack').append(el); setTimeout(()=>el.remove(),4500); }
function showLogin() { $('workspace').classList.add('hidden'); $('auth').classList.remove('hidden'); $('modal').classList.add('hidden'); $('workspace').inert=false; S.modalDirty=false; }
async function api(path,options={}) {
  const headers={...options.headers}; if(options.body && !(options.body instanceof FormData)) headers['Content-Type']='application/json';
  const response=await fetch(BASE+path,{credentials:'same-origin',...options,headers});
  if(response.status===401 && path!='/api/login'){showLogin();throw new Error('会话已过期，请重新登录');}
  if(options.raw && response.ok) return response;
  const data=await response.json().catch(()=>({})); if(!response.ok) throw new Error(typeof data.detail==='string'?data.detail:data.error||`请求失败 (${response.status})`); return data;
}
const write=(path,method,data)=>api(path,{method,body:JSON.stringify(data)});
const empty=(title,text)=>`<div class="empty">${icon('devices')}<h3>${esc(title)}</h3>${esc(text)}</div>`;
const notice=(text,type='')=>`<div class="notice ${type}">${icon(type==='warning'?'alert':'info')}<span>${esc(text)}</span></div>`;
const options=(roles,selected='',blank='请选择角色')=>`<option value="">${esc(blank)}</option>`+roles.map(r=>`<option value="${esc(r.name)}"${r.name===selected?' selected':''}>${esc(r.display_name||r.name)} · ${esc(r.name)}</option>`).join('');
const field=(label,name,value='',extra='')=>`<div class="field"><label for="f-${name}">${esc(label)}</label><input id="f-${name}" name="${name}" value="${esc(value)}" ${extra}></div>`;
const textField=(label,name,value='',css='',extra='')=>`<div class="field"><label for="f-${name}">${esc(label)}</label><textarea id="f-${name}" name="${name}" class="${css}" ${extra}>${esc(value)}</textarea></div>`;
const formBottom=(text='保存配置')=>`<p class="form-error" role="alert"></p><div class="form-bottom"><button class="button" type="button" data-action="close-modal">取消</button><button class="button primary" type="submit">${esc(text)}</button></div>`;
let previousFocus;
function openModal(title,content,eyebrow='',narrow=false) {
  previousFocus=document.activeElement; $('modal-title').textContent=title; $('modal-eyebrow').textContent=eyebrow; $('modal-content').innerHTML=content;
  document.querySelector('.modal-panel').classList.toggle('narrow',narrow); $('modal').classList.remove('hidden'); $('workspace').inert=true; S.modalDirty=false; hydrateIcons($('modal'));
  setTimeout(()=>$('modal-content').querySelector('input:not([disabled]),textarea,button,select')?.focus(),30);
}
function closeModal(force=false) {
  if(S.modalDirty && !force && !window.confirm('尚有未保存内容，确认放弃吗？')) return false;
  $('modal').classList.add('hidden'); $('workspace').inert=false; S.modalDirty=false; previousFocus?.focus(); return true;
}
function confirmAction(title,text,callback) { if(S.modalDirty && !window.confirm('继续将放弃未保存内容，是否继续？')) return; S.confirm=callback; openModal(title,`<form id="confirm-form">${notice(text,'warning')}${formBottom('确认执行')}</form>`,'请确认影响范围',true); }
async function refreshRoles(){S.roles=await api('/api/role-groups');}
function updateRoutePill(){const r=S.deployment?.route; $('route-pill').className=`badge ${r==='realtime'?'success':r==='pipeline'?'neutral':'warning'}`; $('route-pill').textContent=r==='realtime'?'实时语音生产入口':r==='pipeline'?'传统语音生产入口':'语音路线待确认';}
function navigate(page){if(!pages[page]||!closeModal()) return; document.body.classList.remove('nav-open'); location.hash==='#'+page?loadPage(page):location.hash=page;}
async function loadPage(page=S.page) {
  if(!pages[page]) page='overview'; S.page=page; const epoch=++S.epoch; const [title,eyebrow,description]=pages[page];
  $('breadcrumb').textContent=title; $('page-title').textContent=title; $('page-eyebrow').textContent=eyebrow; $('page-description').textContent=description;
  document.querySelectorAll('[data-page]').forEach(el=>el.classList.toggle('active',el.dataset.page===page));
  const buttons={overview:action('refresh','刷新数据','refresh')+action('new-device','登记设备','plus',true),devices:action('export','导出','download')+action('import','导入 CSV','upload')+action('new-device','登记设备','plus',true),roles:action('new-role-template','从模板新建','copy')+action('new-role','新建角色','plus',true),releases:action('refresh','刷新','refresh'),models:action('new-provider','新建模型档案','plus',true),diagnostics:action('refresh','重新检查','refresh'),audit:action('refresh','刷新记录','refresh'),settings:action('refresh','刷新设置','refresh')};
  $('page-actions').innerHTML=buttons[page]; $('page-error').classList.add('hidden'); $('view').innerHTML='<div class="loading"><span><span class="spinner"></span>正在读取当前服务数据</span></div>';
  try {
    if(!S.deployment)S.deployment=await api('/api/console/deployment');
    let html;
    if(page==='overview'){const [data,deploy,logs]=await Promise.all([api('/api/console/overview'),api('/api/console/deployment'),api('/api/console/audit?size=4')]);S.roles=data.roles;S.deployment=deploy;html=renderOverview(data,logs);}
    else if(page==='devices'){await refreshRoles();html=await renderDevices();}
    else if(page==='roles'){await refreshRoles();html=renderRoles();}
    else if(page==='releases'){await refreshRoles();html=await renderReleases();}
    else if(page==='models'){const [p,d,m]=await Promise.all([api('/api/providers'),api('/api/console/deployment'),api('/api/providers-misc')]);S.providers=p.doc;S.deployment=d;S.misc=m;html=renderModels();}
    else if(page==='diagnostics'){const [s,d]=await Promise.all([api('/api/console/services'),api('/api/console/deployment')]);S.deployment=d;html=renderDiagnostics(s);}
    else if(page==='audit') html=await renderAudit();
    else{const [s,d]=await Promise.all([api('/api/settings'),api('/api/console/deployment'),refreshRoles()]);S.settings=s;S.deployment=d;html=renderSettings();}
    if(epoch!==S.epoch)return; $('view').innerHTML=html; updateRoutePill();hydrateIcons();$('updated-time').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'});
  }catch(e){if(epoch!==S.epoch)return;$('view').innerHTML=empty('暂时无法读取数据','请检查服务后点击刷新。');$('page-error').textContent=e.message;$('page-error').classList.remove('hidden');}
}
function deviceRows(rows,selection=false){return rows.map(d=>`<tr>${selection?`<td><input type="checkbox" aria-label="选择 ${esc(d.mac_fmt)}" data-select-device="${d.id}" ${S.selected.has(d.id)?'checked':''}></td>`:''}<td><div class="device-cell"><span class="device-symbol">${icon('devices')}</span><span><strong>${esc(d.display_name||'小智设备')}</strong><small class="mono">${esc(d.mac_fmt||d.mac)}</small></span></div></td><td>${d.role_group_name?badge(d.role_group_display||d.role_group_name):badge('未绑定','warning')}</td><td>${esc(d.batch_no||'未设置')}</td><td>${badge(d.online?'近期连接':d.last_seen_at?'未见近期连接':'从未连接',d.online?'success':'neutral')}</td><td title="${esc(d.last_seen_at||'')}">${esc(timestamp(d.last_seen_at,true))}</td><td><button class="link-button" data-action="edit-device" data-id="${d.id}">详情${icon('right')}</button></td></tr>`).join('');}
function renderOverview(data,logs){
  S.devices=data.recent_devices;const s=data.stats,d=S.deployment,total=data.registrations.reduce((n,x)=>n+x.count,0),max=Math.max(1,...data.registrations.map(x=>x.count));
  const metric=(title,n,glyph,foot)=>`<div class="panel metric"><div class="metric-top"><span>${title}</span><span class="metric-icon">${icon(glyph)}</span></div><div class="metric-number">${n}</div><div class="metric-foot">${foot}</div></div>`;
  return `<div class="metrics">${metric('设备总数',s.devices,'devices',`已绑定 ${s.bound} 台 ${badge(s.devices-s.bound?'有待绑定':'配置有序',s.devices-s.bound?'warning':'success')}`)}${metric('近期连接设备',s.online,'activity',`最近 ${Math.round(s.online_window_sec/60)} 分钟连接记录`)}${metric('角色工作室',s.role_groups,'sparkles',`启用 ${data.roles.filter(r=>r.status==='active').length} 个 · 草稿 ${data.roles.filter(r=>r.status==='draft').length} 个`)}${metric('默认陪伴角色',data.default_role?'已配置':'未配置','shield',esc(data.default_role||'请先创建角色'))}</div>
  <div class="dashboard-grid"><section class="panel"><div class="panel-head"><div><h2>设备登记趋势</h2><p>最近 7 天 · 登记时间统计，不是对话活跃度</p></div>${badge('当前数据')}</div><div class="trend-meta"><span><strong>${total}</strong>近 7 天登记</span><span>累计 ${s.devices} 台</span></div><div class="bar-chart">${data.registrations.map(x=>`<div class="bar-column"><span>${x.count}</span><div class="bar" style="--bar-height:${Math.max(2,x.count/max*118)}px" title="${x.date}：${x.count} 台"></div></div>`).join('')}</div><div class="chart-labels">${data.registrations.map(x=>`<span>${x.date.slice(5).replace('-','/')}</span>`).join('')}</div></section>
  <section class="panel"><div class="panel-head"><div><h2>当前语音路线</h2><p>来源：部署配置，不等同云端模型可用性</p></div>${badge(d.route==='pipeline'?'传统流水线':d.route==='realtime'?'实时语音':'未知',d.route==='unknown'?'warning':'success')}</div><div class="route-flow"><span class="flow-step">${icon('devices')}玩偶终端</span>${icon('arrow-right')}<span class="flow-step">${icon('route')}${d.route==='realtime'?'实时语音桥接':'小智服务端（ASR→LLM→TTS）'}</span>${icon('arrow-right')}<span class="flow-step">${icon('cloud')}云端语音</span></div><div class="route-details"><div class="kv-row"><span>生产入口</span><code class="mono">/xiaozhi/v1/</code></div><div class="kv-row"><span>语音上游</span><span>${d.upstream_port?'localhost:'+d.upstream_port:'配置源未读取'}</span></div></div></section></div>
  <div class="dashboard-grid"><section class="panel"><div class="panel-head"><div><h2>最近登记设备</h2><p>按设备登记顺序</p></div><button class="link-button" data-page="devices">查看全部 ${icon('right')}</button></div>${data.recent_devices.length?`<div class="table-wrap"><table><thead><tr><th>设备</th><th>角色</th><th>批次</th><th>连接记录</th><th>最近连接</th><th></th></tr></thead><tbody>${deviceRows(data.recent_devices)}</tbody></table></div>`:empty('还没有设备','先创建角色，再登记第一台小智设备。')}</section>
  <section class="panel"><div class="panel-head"><h2>需要留意</h2>${badge(`${data.issues.length} 项`)}</div>${data.issues.map(x=>`<div class="issue ${x.level}"><span class="issue-icon">${icon(x.level==='warning'?'alert':'info')}</span><div><strong>${esc(x.title)}</strong><p>${esc(x.detail)}</p></div><button class="link-button" data-page="${x.page}">查看</button></div>`).join('')}</section></div>
  <section class="panel"><div class="panel-head"><div><h2>最近管理操作</h2><p>记录管理变更，不记录语音内容</p></div><button class="link-button" data-page="audit">全部记录 ${icon('right')}</button></div>${auditTable(logs.items)}</section>`;
}
function pagination(data,name){const max=Math.max(1,Math.ceil(data.total/data.size));return `<div class="table-footer"><span>共 ${data.total} 条 · 每页 ${data.size} 条</span><div class="pagination"><button class="icon-button" data-action="${name}-prev" ${data.page<=1?'disabled':''} aria-label="上一页">${icon('left')}</button><span>${data.page} / ${max}</span><button class="icon-button" data-action="${name}-next" ${data.page>=max?'disabled':''} aria-label="下一页">${icon('right')}</button></div></div>`;}
async function renderDevices(){
  const query=Object.fromEntries(Object.entries({...S.filters,size:'12'}).filter(([,v])=>v!==''));
  const data=await api('/api/console/devices?'+new URLSearchParams(query));S.devices=data.items;
  return notice('连接记录基于最近一小时的 resolve 时间；未接入心跳，不能据此判断设备此刻是否在线。')+`<section class="panel"><div class="panel-head"><div><h2>设备列表</h2><p>匹配 ${data.total} 台 · 角色与批次管理</p></div>${action('bulk-bind',`批量改绑 (${S.selected.size})`,'link',false,S.selected.size?'':'disabled')}</div><div class="toolbar"><div class="filters"><div class="search-wrap">${icon('search')}<input id="device-q" placeholder="搜索名称 / MAC / 批次 / 备注" value="${esc(S.filters.q)}" aria-label="搜索设备"></div><select id="device-role" aria-label="按角色筛选"><option value="">全部角色</option>${S.roles.map(r=>`<option value="${r.id}"${String(r.id)===S.filters.role_group_id?' selected':''}>${esc(r.display_name||r.name)}</option>`).join('')}</select><select id="device-state" aria-label="按连接记录筛选">${[['','全部连接记录'],['recent','近期连接'],['inactive','未见近期连接'],['never','从未连接'],['unbound','未绑定角色']].map(([v,l])=>`<option value="${v}"${S.filters.state===v?' selected':''}>${l}</option>`).join('')}</select></div>${action('device-search','搜索','search')}</div>${data.items.length?`<div class="table-wrap"><table><thead><tr><th><input id="select-all" type="checkbox" aria-label="选择本页设备" ${data.items.every(d=>S.selected.has(d.id))?'checked':''}></th><th>设备</th><th>陪伴角色</th><th>批次</th><th>连接记录</th><th>最近连接</th><th></th></tr></thead><tbody>${deviceRows(data.items,true)}</tbody></table></div>`:empty('没有匹配设备','调整筛选条件，或登记第一台设备。')}${pagination(data,'device')}</section>`;
}
function renderRoles(){return notice('保存只会生成新版本，需到「发布中心」发布后才对设备生效。角色状态是配置分类，不是访问控制。')+(S.roles.length?`<div class="role-grid">${S.roles.map(r=>{const pending=r.latest_version&&(r.published_version||0)<r.latest_version;return `<article class="panel role-card"><div class="role-top"><span class="role-avatar">${esc((r.display_name||r.name).slice(0,1))}</span>${roleBadge(r.status)}${pending?badge('有未发布修改','warning'):''}</div><h2>${esc(r.display_name||r.name)}</h2><div class="role-id mono">${esc(r.name)}</div><p class="role-prompt">${esc(r.system_prompt||'尚未填写人格提示词。先确定陪伴风格、能力边界与安全规则。')}</p><div class="role-meta"><span>${icon('devices')}${r.device_count} 台设备</span><span>${icon('release')}${r.published_version?'线上 v'+r.published_version:'未发布'}</span>${r.canary_count?`<span>${icon('upload')}灰度 v${r.latest_version}</span>`:''}<span>${icon('mic')}${r.tts_voice?'已配置音色':'默认音色'}</span></div><div class="role-bottom">${action('edit-role','编辑角色','edit',false,`data-id="${r.id}"`)}<button class="icon-button" data-action="clone-role" data-id="${r.id}" aria-label="复制 ${esc(r.name)}">${icon('copy')}</button></div></article>`}).join('')}</div>`:empty('创建第一位陪伴伙伴','角色可以共享给多台设备。'));}
const releaseStates={draft:['草稿','warning'],canary:['灰度中','success'],active:['线上','success'],retired:['已下线','neutral']};
const releaseBadge=status=>badge(...(releaseStates[status]||['未知状态','warning']));
async function renderReleases(){
  S.releases=await api('/api/releases');
  const byRole={};S.releases.forEach(r=>{(byRole[r.role_group_id]=byRole[r.role_group_id]||[]).push(r);});
  const head=notice('设备连接时先查灰度名单，再查线上版本；角色配置保存后不会自动上线。回滚等于把历史版本重新设为线上。');
  if(!S.roles.length)return head+empty('还没有角色','先到角色工作室创建角色，再创建发布单。');
  return head+S.roles.map(role=>{
    const list=byRole[role.id]||[];
    const active=list.find(r=>r.status==='active'),canary=list.find(r=>r.status==='canary');
    const pending=role.latest_version&&(role.published_version||0)<role.latest_version;
    const rows=list.map(r=>{
      const acts=[];
      if(r.status==='draft'){acts.push(action('release-canary','设为灰度','upload',false,`data-id="${r.id}"`));acts.push(action('release-publish','全量发布','check',false,`data-id="${r.id}"`));acts.push(`<button class="icon-button" data-action="release-delete" data-id="${r.id}" aria-label="删除草稿">${icon('trash')}</button>`);}
      else if(r.status==='canary'){acts.push(action('release-publish','转全量','check',false,`data-id="${r.id}"`));acts.push(action('release-cancel','取消灰度','close',false,`data-id="${r.id}"`));}
      else if(r.status==='retired'){acts.push(action('release-rollback','回滚到此版本','refresh',false,`data-id="${r.id}"`));}
      if(active&&active.revision_id!==r.revision_id){acts.push(action('release-diff','查看差异','list',false,`data-id="${r.id}" data-role-id="${role.id}" data-from="${active.revision_id}" data-to="${r.revision_id}"`));}
      return `<tr><td><strong>v${r.version}</strong> ${r.version===(role.latest_version||0)?badge('最新','neutral'):''}</td><td>${releaseBadge(r.status)}</td><td>${esc(r.note||r.revision_reason||'—')}</td><td>${r.target_count?`${r.target_count} 台`:'—'}</td><td>${esc(r.published_at?timestamp(r.published_at):'—')}</td><td><div class="actions">${acts.join('')||'—'}</div></td></tr>`;
    }).join('');
    return `<section class="panel" style="margin-bottom:20px"><div class="panel-head"><div><h2>${esc(role.display_name||role.name)}</h2><p>${esc(role.name)} · ${role.device_count} 台设备${pending?' · 存在未发布修改':''}</p></div><div class="actions">${badge(active?`线上 v${active.version}`:'未发布',active?'success':'warning')}${canary?badge(`灰度 v${canary.version} · ${canary.target_count} 台`,'warning'):''}${action('release-new','新建发布单','plus',false,`data-role-id="${role.id}"`)}</div></div>${list.length?`<div class="table-wrap"><table><thead><tr><th>版本</th><th>状态</th><th>说明</th><th>灰度设备</th><th>发布时间</th><th>操作</th></tr></thead><tbody>${rows}</tbody></table></div>`:`<p class="hint" style="padding:0 20px 18px">该角色还没有发布单，新建后即可灰度或全量上线。</p>`}</section>`;
  }).join('');
}
function renderModels(){
  const doc=S.providers||{},pool=doc[S.kind]||{},active=(doc.active||{})[kinds.find(([k])=>k===S.kind)[1]];
  return `<section class="panel model-card"><div class="panel-head"><div><h2>语音与模型配置</h2><p>按 ASR / LLM / TTS 分类维护</p></div>${badge('密钥已脱敏','success')}</div><div class="segmented">${kinds.map(([k,l])=>`<button data-action="model-kind" data-kind="${k}" class="${S.kind===k?'active':''}">${l}</button>`).join('')}</div><div class="table-wrap"><table><thead><tr><th>档案</th><th>模型 / 资源</th><th>选择状态</th><th>操作</th></tr></thead><tbody>${Object.entries(pool).map(([n,p])=>`<tr><td><strong class="mono">${esc(n)}</strong><small>${esc(p.type||p.provider||'未指定类型')}</small></td><td class="model-summary"><strong>${esc(p.model_name||p.resource_id||p.model||p.llm||p.type||'未指定')}</strong>${esc(p.base_url||p.ws_url||'')}</td><td>${badge(n===active?'当前选择':'备用档案',n===active?'success':'neutral')}</td><td><div class="actions">${n!==active?action('activate-provider','启用','',false,`data-name="${esc(n)}"`):''}<button class="icon-button" data-action="edit-provider" data-name="${esc(n)}" aria-label="编辑 ${esc(n)}">${icon('edit')}</button><button class="icon-button" data-action="delete-provider" data-name="${esc(n)}" aria-label="删除 ${esc(n)}" ${n===active?'disabled':''}>${icon('trash')}</button></div></td></tr>`).join('')||`<tr><td colspan="4">${empty('暂无档案','点击新建模型档案。')}</td></tr>`}</tbody></table></div><p class="hint">启用后仅对新连接生效。</p></section>
  <details class="panel padded" style="margin-top:20px"><summary>高级配置 · 记忆与插件</summary><form id="misc-form" style="margin-top:20px"><div class="grid-two">${textField('OpenViking 配置','openviking',JSON.stringify(S.misc.openviking,null,2),'json-editor')}${textField('插件配置','plugins',JSON.stringify(S.misc.plugins,null,2),'json-editor')}</div><p class="hint">密钥空值或打码值保留；null 删除非密钥字段。保存前请核对范围。</p><p class="form-error"></p><button class="button primary" type="submit">保存高级配置</button></form></details>`;
}
function renderDiagnostics(services){
  const d=S.deployment,secure=!!d.tls_certificate;
  return `<div class="grid-two"><section class="panel padded"><h2>终端接入地址</h2><p class="hint">${secure?`语音入口经 Nginx TLS 提供 WSS，当前证书为自签名。`:'当前语音入口为明文 WS。'}</p><label>OTA 地址</label><div class="endpoint"><code>${esc(d.ota_url)}</code><button class="icon-button" data-action="copy" data-value="${esc(d.ota_url)}" aria-label="复制 OTA 地址">${icon('copy')}</button></div><label>WebSocket 地址</label><div class="endpoint"><code>${esc(d.websocket_url)}</code><button class="icon-button" data-action="copy" data-value="${esc(d.websocket_url)}" aria-label="复制语音地址">${icon('copy')}</button></div>
  ${notice(secure?'语音入口通过 WSS 提供，当前为自签名证书，终端需信任该证书。':'当前语音入口为明文 WS。',secure?'neutral':'warning')}
  <div class="kv-row"><span>配置源</span><code class="mono">${esc(d.source)}</code></div><div class="kv-row"><span>读取结果</span>${badge(d.source_available?'已读取实际选路':'配置源不可用',d.source_available?'success':'warning')}</div></section><section class="panel"><div class="panel-head"><div><h2>服务可达性</h2><p>检查于 ${esc(timestamp(services.checked_at))}</p></div>${badge('即时检查')}</div><div class="service-list">${services.items.map(s=>`<div class="service-row"><div><strong>${esc(s.name)}</strong><p>${esc(s.detail)}</p></div>${badge(s.status==='reachable'?'可达':'不可达',s.status==='reachable'?'success':'warning')}</div>`).join('')}</div></section></div><section class="panel padded" style="margin-top:20px"><h2>角色解析预览</h2><p class="hint">仅预览匹配结果，不会修改设备记录。</p><form id="resolve-form"><div class="filters" style="margin-top:15px"><input name="mac" required placeholder="输入设备 MAC，如 24:6F:28:AB:CD:EF" aria-label="解析设备MAC" style="width:min(100%,390px)"><button class="button primary" type="submit">只读预览</button></div><p class="form-error"></p></form><div id="resolve-result"></div></section>`;
}
function auditTable(items){if(!items.length)return empty('还没有操作记录','升级前的操作不会追溯生成；后续管理变更会记录在这里。');const verbs={POST:'执行 / 新建',PUT:'更新配置',DELETE:'删除'};return `<div class="table-wrap"><table><thead><tr><th>操作时间</th><th>管理动作</th><th>对象 / 接口</th><th>操作者</th><th>结果</th></tr></thead><tbody>${items.map(x=>`<tr><td>${esc(timestamp(x.created_at))}</td><td>${esc(verbs[x.method]||x.method)}</td><td class="mono">${esc(x.path)}</td><td>${esc(x.actor)}</td><td>${badge(x.status_code<400?'成功':`失败 ${x.status_code}`,x.status_code<400?'success':'error')}</td></tr>`).join('')}</tbody></table></div>`;}
async function renderAudit(){const data=await api('/api/console/audit?'+new URLSearchParams(S.auditFilters));return notice('当前为单管理员。只记录动作、接口、时间与结果，不保存密码、密钥或完整请求正文。')+`<section class="panel"><div class="panel-head"><h2>管理操作记录</h2>${badge(`${data.total} 条`)}</div><div class="toolbar"><div class="filters"><div class="search-wrap">${icon('search')}<input id="audit-q" placeholder="搜索接口 / POST / PUT / DELETE" value="${esc(S.auditFilters.q)}" aria-label="搜索审计记录"></div><select id="audit-status" aria-label="审计结果筛选">${[['','全部结果'],['success','成功'],['failure','失败']].map(([v,l])=>`<option value="${v}" ${S.auditFilters.status===v?'selected':''}>${l}</option>`).join('')}</select></div>${action('audit-search','搜索','search')}</div>${auditTable(data.items)}${pagination(data,'audit')}</section>`;}
function renderSettings(){const s=S.settings;return `<div class="grid-two"><section class="panel padded"><h2>默认陪伴角色</h2><p class="hint">陌生设备首次连入时，旧服务会自动登记并绑定默认角色。这不是设备鉴权。</p><form id="settings-form" style="margin-top:23px"><div class="field"><label for="default-role">默认角色</label><select id="default-role" name="default_role_group">${options(S.roles,s.default_role_group,'未显式指定 · 使用环境变量或现有回退')}</select><p class="hint">未设置时依次回退环境变量、启用中的第一条、现有第一条。</p></div><p class="form-error"></p><button type="submit" class="button primary">保存默认角色</button></form></section><section class="panel padded"><h2>安全与数据边界</h2><div class="setting-row"><h3>单管理员安全会话</h3><p>沿用现有密码，HttpOnly / SameSite Cookie。多账号权限尚未接入。</p></div><div class="setting-row"><h3>连接记录</h3><p>最近 ${Math.round(s.online_window_sec/60)} 分钟的 resolve 记录，并非实时心跳。</p></div><div class="setting-row"><h3>模型密钥保护</h3><p>查询打码，编辑保留空值或打码值。修改仍需管理员确认。</p></div></section></div><section class="panel padded" style="margin-top:20px"><h2>配置同步与部署</h2><div class="grid-two"><div><p class="hint">角色与设备变更会尝试同步降级镜像，只生成默认角色，不另建逐设备绑定。</p><div class="actions" style="margin-top:15px">${action('sync','手动同步降级镜像','refresh')}</div></div><div><div class="kv-row"><span>语音入口</span><code class="mono">${esc(S.deployment.websocket_url)}</code></div><div class="kv-row"><span>生产上游</span><code class="mono">${S.deployment.upstream_port||'未知'}</code></div><div class="kv-row"><span>管理版本</span><span>V2 · 设备 / 角色 / 审计</span></div></div></div></section>`;}
async function openDevice(id){
  if(!S.roles.length)await refreshRoles(); let d=id?S.devices.find(x=>x.id===id):null;
  if(id&&!d)d=(await api('/api/devices')).find(x=>x.id===id); S.deviceEditing=d||null;
  openModal(d?'设备详情与配置':'登记新设备',`<form id="device-form"><div class="form-section">设备身份 ${d?badge(d.online?'近期连接':'未见近期连接',d.online?'success':'neutral'):''}</div>${field('设备名称','display_name',d?.display_name||'','maxlength="120" placeholder="如 办公室的小智"')}${field('设备 MAC','mac',d?.mac_fmt||d?.mac||'',d?'disabled':'required placeholder="24:6F:28:AB:CD:EF"')}<div class="form-section">陪伴与批次</div><div class="field"><label for="f-role">绑定角色</label><select name="role_group" id="f-role" ${d?'':'required'}>${options(S.roles,d?.role_group_name,d?'解除角色绑定':'请选择陪伴角色')}</select></div>${field('设备批次','batch_no',d?.batch_no||'','maxlength="120" placeholder="如 2026-10 第一批"')}${textField('管理备注','notes',d?.notes||'','','maxlength="2000" placeholder="仅填写设备管理信息，不保存儿童隐私"')}${d?`<div class="kv-row"><span>最近连接</span><span>${esc(timestamp(d.last_seen_at))}</span></div><p class="hint">MAC 是稳定标识，不在编辑时更换。</p>`:''}${formBottom(d?'保存设备配置':'登记并绑定')}</form>${d?`<div style="margin-top:25px">${action('delete-device','删除设备登记','trash',false,`data-id="${d.id}"`)}</div>`:''}`,'DEVICE CONFIGURATION',true);
}
function lintPrompt(prompt){const items=[];if(!prompt.trim())items.push('尚未填写人格提示词，不能启用。');if(prompt.length>1200)items.push('提示词较长，建议检查重复规则和无效能力描述。');if(!/隐私|姓名|地址|学校/.test(prompt))items.push('建议明确儿童隐私边界，不主动收集姓名、学校与地址。');if(!/危险|安全|监护|家长/.test(prompt))items.push('建议明确危险请求与家长协助边界。');if(!/一句|两句|1-2|短句|字/.test(prompt))items.push('建议区分日常短句与故事长度预算。');return `<span>${prompt.length} / 12000 字 · 规则检查不是安全认证</span>`+items.map(x=>`<span>${icon('info')} ${esc(x)}</span>`).join('');}
async function openRole(id,clone=false){
  await refreshRoles();const r=id?S.roles.find(x=>x.id===id):null,editing=r&&!clone;S.roleEditing=editing?r:null;
  openModal(editing?'编辑陪伴角色':clone?'复制为新角色草稿':'创建陪伴角色',`<form id="role-form"><div class="form-section">基础信息 ${editing?roleBadge(r.status):badge('新草稿','warning')}</div><div class="form-grid">${field('角色标识 · CSV 使用此名称','name',editing?r.name:'',editing?'disabled':'required maxlength="120" placeholder="如 little-rock"')}${field('展示名称','display_name',r?.display_name||'','maxlength="120" placeholder="如 小洛克精灵"')}</div><div class="form-section">人格与表达<button type="button" class="link-button" data-action="prompt-template">使用安全短聊模板</button></div>${textField('人格提示词','system_prompt',r?.system_prompt||'','prompt-editor','maxlength="12000" placeholder="定义身份、表达风格、已启用能力与安全边界"')}<div id="prompt-checks" class="validation-list">${lintPrompt(r?.system_prompt||'')}</div><div class="form-section">传统路线 · 语音与模型</div>${notice('实时桥接尚未消费以下音色、模型与 RAG 配置；此处启用不表示能力已迁移。')}${field('问候语','greeting',r?.greeting||'','maxlength="500"')}<div class="form-grid">${field('音色 ID · 留空用默认','tts_voice',r?.tts_voice||'','maxlength="200"')}${field('LLM 模型 · 留空用默认','llm_model',r?.llm_model||'','maxlength="200"')}</div><div class="form-grid"><div class="field"><label for="role-status">配置状态</label><select name="status" id="role-status">${Object.entries(roleStates).map(([v,[l]])=>`<option value="${v}"${(editing?r.status:'draft')===v?' selected':''}>${l}</option>`).join('')}</select></div><div class="field"><label>知识检索档案</label><label class="check-label"><input type="checkbox" name="rag_enabled" ${r?.rag_enabled?'checked':''}><span>启用 RAG 配置<br><span class="hint">需对应路线实际实现，不代表资料已验收</span></span></label></div></div>${formBottom('保存角色配置')}</form>${editing?`<div class="form-section">配置版本 ${badge('可恢复')}</div><div id="revision-list">正在读取版本</div><div id="revision-preview"></div><div style="margin-top:22px">${action('delete-role','删除角色','trash',false,`data-id="${r.id}"`)}</div>`:''}`,'AGENT STUDIO');
  if(editing){const versions=await api(`/api/role-groups/${r.id}/revisions`);if(S.roleEditing?.id!==r.id||$('modal').classList.contains('hidden'))return;$('revision-list').innerHTML=versions.map(v=>`<div class="revision-row"><div><strong>v${v.version} · ${esc(v.reason)}</strong><small>${esc(timestamp(v.created_at))}</small></div><button class="link-button" data-action="view-revision" data-id="${v.id}">查看与恢复 ${icon('right')}</button></div>`).join('')||'<p class="hint">暂无版本</p>';}
}
function openProvider(name){
  const p=name?S.providers[S.kind][name]:{},defaults={llm:{type:'openai',model_name:'',base_url:'',prompt_cache:false},asr:{type:'volces_plan_asr',ws_url:'',resource_id:''},tts:{type:'volces_plan_tts',ws_url:'',resource_id:'',speaker:''},memory:{type:'mem_openviking',llm:''},embedding:{provider:'local',model:'local_tfidf'}};S.providerEditing=name||null;
  openModal(name?'编辑模型档案':'新建模型档案',`<form id="provider-form"><div class="form-grid"><div class="field"><label>档案类别</label><select name="kind" disabled>${kinds.map(([k,l])=>`<option value="${k}"${S.kind===k?' selected':''}>${l}</option>`).join('')}</select></div>${field('档案标识','name',name||'',name?'disabled':'required pattern="[A-Za-z0-9_-]+" placeholder="如 doubao-primary"')}</div>${notice('保存不自动启用。当前档案的编辑也可能被旧服务的新连接读取，请确认变更范围。','warning')}${textField('档案参数 · JSON 对象','params',JSON.stringify(name?p:defaults[S.kind],null,2),'json-editor','required')}${field('更新 API Key · 留空不修改','api_key','','type="password" autocomplete="off" placeholder="仅在更换密钥时填写"')}<p class="hint">空值和打码密钥保留，包括嵌套配置。null 可删除非密钥字段。</p>${formBottom('保存档案')}</form>`,'MODEL PROFILE');
}
function openImport(){S.csvFile=null;openModal('导入设备 CSV',`<form id="import-form"><div class="field"><label for="csv-file">选择 UTF-8 CSV 文件</label><input id="csv-file" type="file" accept=".csv,text/csv" required><p class="hint">必需 mac, role_group；可选 display_name, batch_no, notes。最多 2MB / 5000 行。</p></div><label class="check-label"><input id="auto-create" type="checkbox"><span>自动创建缺失角色为草稿<br><span class="hint">默认关闭，防止拼写错误产生角色</span></span></label><div id="csv-preview" style="margin-top:20px">${notice('选文件后只读预检，不登记或改绑设备。')}</div><p class="form-error"></p><div class="form-bottom"><button type="button" class="button" data-action="close-modal">取消</button><button type="submit" id="import-submit" class="button primary" disabled>确认导入</button></div></form>`,'IMPORT WITH PREVIEW');}
function openNewRelease(roleId){
  const role=S.roles.find(r=>r.id===roleId);if(!role)return;
  const upToDate=role.latest_version&&(role.published_version||0)>=role.latest_version;
  openModal('新建发布单',`<form id="release-form"><input type="hidden" name="role_group_id" value="${role.id}"><div class="kv-row"><span>角色</span><strong>${esc(role.display_name||role.name)}</strong></div><div class="kv-row"><span>将发布版本</span><strong>v${role.latest_version||'—'}（当前最新配置）</strong></div><div class="kv-row"><span>当前线上</span><span>${role.published_version?'v'+role.published_version:'未发布'}</span></div>${upToDate?notice('最新版本已经是线上版本，通常不需要新建；如需重新上线历史版本，请在列表中回滚。','warning'):''}${field('发布说明','note','','maxlength="500" placeholder="如 语气更简短、修复自我介绍"')}${formBottom('创建草稿')}</form>`,'NEW RELEASE',true);
}
async function openCanary(id){
  const r=S.releases.find(x=>x.id===id);if(!r)return;
  const data=await api(`/api/console/devices?role_group_id=${r.role_group_id}&size=100&page=1`);
  openModal(`设为灰度 · v${r.version}`, `<form id="canary-form"><input type="hidden" name="release_id" value="${r.id}">${notice(`只有勾选或填写的设备会拿到 v${r.version}，其余设备继续使用线上版本。`,'warning')}<div class="form-section">该角色下的设备（最多展示 100 台，共 ${data.total} 台）</div><div class="check-list">${data.items.map(d=>`<label class="check-label"><input type="checkbox" name="device" value="${d.id}"><span>${esc(d.display_name||'未命名设备')} · <span class="mono">${esc(d.mac_fmt||d.mac)}</span></span></label>`).join('')||'<p class="hint">该角色还没有绑定设备。</p>'}</div>${textField('或粘贴 MAC（每行一个；与勾选二者取其一）','macs','','','rows="3" maxlength="8000" placeholder="24:6F:28:AB:CD:EF"')}${field('灰度说明','note','','maxlength="500" placeholder="如 先让办公室两台试听"')}${formBottom('应用灰度')}</form>`,'RELEASE CANARY');
}
async function openDiff(roleId,from,to){
  const d=await api(`/api/role-groups/${roleId}/diff?from=${from}&to=${to}`);
  const blocks=d.fields.filter(f=>f.changed).map(f=>{
    if(f.lines&&f.lines.length){
      return `<div class="form-section">${esc(f.label)}</div><pre class="diff-view">${f.lines.map(l=>{const cls=l.startsWith('+++')||l.startsWith('---')?'hunk':l.startsWith('+')?'add':l.startsWith('-')?'del':l.startsWith('@@')?'hunk':'';return `<span class="diff-line ${cls}">${esc(l)}</span>`}).join('')}</pre>`;
    }
    return `<div class="form-section">${esc(f.label)}</div><div class="kv-row"><span>旧</span><code>${esc(String(f.old??'（空）'))}</code></div><div class="kv-row"><span>新</span><code>${esc(String(f.new??'（空）'))}</code></div>`;
  }).join('');
  openModal(`版本差异 v${d.from.version} → v${d.to.version}`, `${d.changed_fields?blocks:notice('两个版本内容一致')}<div class="form-bottom"><button class="button" data-action="close-modal">关闭</button></div>`,'VERSION DIFF');
}
async function publishRelease(id,title){
  const r=S.releases.find(x=>x.id===id);if(!r)return;
  const impact=await api(`/api/role-groups/${r.role_group_id}/impact`);
  confirmAction(title, `v${r.version} 将替换当前线上版本，影响 ${impact.device_count} 台已绑定设备；灰度名单内设备立即改用该版本，其余设备下次连接时生效。`, async()=>{await write(`/api/releases/${id}/publish`,'POST',{});toast(`v${r.version} 已发布到线上`);});
}
async function openTemplates(){
  const data=await api('/api/templates');
  openModal('从模板新建角色', `<form id="template-form">${notice('模板只提供人格与安全边界骨架；创建后仍需人工确认，再到发布中心上线。')}<div class="template-grid">${data.items.map((t,i)=>`<label class="panel padded template-card"><input type="radio" name="template" value="${esc(t.id)}" ${i===0?'checked':''}><span><strong>${esc(t.name)}</strong><p>${esc(t.notes)}</p><small>${esc(t.display_name)} · 提示词 ${t.prompt_length} 字</small></span></label>`).join('')}</div><div class="form-grid">${field('角色标识 · CSV 使用此名称','name','','required maxlength="120" placeholder="如 little-rock"')}${field('展示名称 · 留空用模板默认','display_name','','maxlength="120"')}</div>${formBottom('创建草稿角色')}</form>`,'TEMPLATE LIBRARY');
}
async function submitForm(form){
  const button=form.querySelector('button[type="submit"]'),text=button?.textContent;if(button?.disabled)return;if(button){button.disabled=true;button.textContent='处理中…';}form.querySelector('.form-error')?.replaceChildren();
  try{
    const v=Object.fromEntries(new FormData(form));
    if(form.id==='login-form'){await write('/api/login','POST',{password:$('password').value});$('password').value='';$('auth').classList.add('hidden');$('workspace').classList.remove('hidden');await loadPage(location.hash.slice(1)||'overview');}
    else if(form.id==='device-form'){const data={display_name:v.display_name,role_group:v.role_group,batch_no:v.batch_no,notes:v.notes};S.deviceEditing?await write('/api/devices/'+S.deviceEditing.id,'PUT',data):await write('/api/devices','POST',{...data,mac:v.mac});closeModal(true);toast('设备配置已保存');S.selected.clear();await loadPage();}
    else if(form.id==='role-form'){v.rag_enabled=form.querySelector('[name="rag_enabled"]').checked;S.roleEditing?await write('/api/role-groups/'+S.roleEditing.id,'PUT',v):await write('/api/role-groups','POST',v);closeModal(true);toast('角色已保存为新版本，发布后对设备生效');await loadPage();}
    else if(form.id==='template-form'){const r=await write('/api/role-groups/from-template','POST',{template:v.template,name:v.name,display_name:v.display_name});closeModal(true);toast(`已按模板创建草稿角色 ${r.role_group.name}`);await loadPage();}
    else if(form.id==='release-form'){const r=await write('/api/releases','POST',{role_group_id:Number(v.role_group_id),note:v.note});closeModal(true);toast(r.status==='active'?'该版本已经是线上版本':`已创建草稿 v${r.version}`);await loadPage();}
    else if(form.id==='canary-form'){const ids=[...form.querySelectorAll('input[name="device"]:checked')].map(x=>Number(x.value));const macs=(v.macs||'').split(/[\s,;]+/).map(x=>x.trim()).filter(Boolean);if(!ids.length&&!macs.length)throw new Error('请勾选设备或粘贴 MAC');const body=ids.length?{device_ids:ids,note:v.note}:{macs,note:v.note};const r=await write(`/api/releases/${v.release_id}/canary`,'POST',body);closeModal(true);toast(`v${r.version} 已进入灰度（${r.targets.length} 台）`);await loadPage();}
    else if(form.id==='provider-form'){const p=JSON.parse(v.params);if(!p||typeof p!=='object'||Array.isArray(p))throw new Error('参数必须为 JSON 对象');if(v.api_key.trim())p.api_key=v.api_key.trim();await write(`/api/providers/${S.kind}/${encodeURIComponent(S.providerEditing||v.name)}`,'PUT',p);closeModal(true);toast('档案已保存，未自动切换选择');await loadPage();}
    else if(form.id==='settings-form'){await write('/api/settings','PUT',v);toast('默认角色已保存');await loadPage();}
    else if(form.id==='misc-form'){const data={openviking:JSON.parse(v.openviking),plugins:JSON.parse(v.plugins)};if(Object.values(data).some(x=>!x||typeof x!=='object'||Array.isArray(x)))throw new Error('配置需为 JSON 对象');if(!window.confirm('确认保存记忆与插件高级配置？新连接可能受影响。'))return;await write('/api/providers-misc','PUT',data);toast('高级配置已保存');}
    else if(form.id==='resolve-form'){const r=await api('/api/console/resolve-preview?device_id='+encodeURIComponent(v.mac));$('resolve-result').innerHTML=`<div class="diagnostic-result"><div class="kv-row"><span>MAC</span><code class="mono">${esc(r.mac)}</code></div><div class="kv-row"><span>设备登记</span>${badge(r.registered?'已登记':'未登记',r.registered?'success':'neutral')}</div><div class="kv-row"><span>绑定角色</span><span>${esc(r.role_group?.display_name||r.role_group?.name||'无')}</span></div><div class="kv-row"><span>生效版本</span><span>${r.release?((r.release.status==='canary'?'灰度 v':'线上 v')+r.release.version):(r.role_group?'未发布 · 读角色当前配置':'—')}</span></div>${r.would_auto_bind?notice(`实际连入会登记并绑定 ${r.default_role}；本次未执行。`,'warning'):''}<p class="hint">${esc(r.note)}</p></div>`;}
    else if(form.id==='confirm-form'){await S.confirm();closeModal(true);await loadPage();}
    else if(form.id==='bulk-form'){const r=await write('/api/devices/bulk-bind','POST',{ids:[...S.selected],role_group:v.role_group});S.selected.clear();closeModal(true);toast(`已改绑 ${r.updated} 台设备`);await loadPage();}
    else if(form.id==='import-form'){if(!S.csvFile)throw new Error('请先选择并预检 CSV');if(!window.confirm('导入有效行；已登记 MAC 会更新角色和批次，确认执行？'))return;const data=new FormData();data.append('file',S.csvFile);data.append('auto_create_groups',$('auto-create').checked);const r=await api('/api/devices/import',{method:'POST',body:data});$('csv-preview').innerHTML=notice(`导入 ${r.imported} 行；错误 ${r.errors.length} 行；新建草稿 ${r.created_groups.length} 个。`,r.errors.length?'warning':'')+r.errors.slice(0,30).map(x=>`<p class="hint">第 ${x.line} 行 · ${esc(x.mac)} · ${esc(x.reason)}</p>`).join('');S.csvFile=null;S.modalDirty=false;toast(r.errors.length?'部分导入完成，请查看错误行':'导入完成');await loadPage();}
  }catch(e){const target=form.id==='login-form'?$('login-error'):form.querySelector('.form-error');if(target)target.textContent=e instanceof SyntaxError?'JSON 格式不正确，请检查引号和逗号':e.message;else toast(e.message,true);}
  finally{if(button?.isConnected){button.disabled=form.id==='import-form'&&!S.csvFile;button.textContent=text;}}
}

async function doAction(name, el) {
  const id=Number(el.dataset.id);
  if(name==='toggle-password'){$('password').type=$('password').type==='password'?'text':'password';el.setAttribute('aria-label',$('password').type==='password'?'显示密码':'隐藏密码');}
  else if(name==='toggle-nav')document.body.classList.toggle('nav-open');
  else if(name==='close-modal')closeModal();
  else if(name==='refresh')await loadPage();
  else if(name==='logout'){if(!closeModal())return;await write('/api/logout','POST',{});showLogin();}
  else if(name==='new-device'||name==='edit-device')await openDevice(name==='edit-device'?id:null);
  else if(name==='new-role'||name==='edit-role'||name==='clone-role')await openRole(name==='new-role'?null:id,name==='clone-role');
  else if(name==='new-role-template')await openTemplates();
  else if(name==='release-new')openNewRelease(Number(el.dataset.roleId));
  else if(name==='release-canary')await openCanary(id);
  else if(name==='release-publish')await publishRelease(id,'发布到线上');
  else if(name==='release-rollback')await publishRelease(id,'回滚到此版本');
  else if(name==='release-cancel')confirmAction('取消灰度','该发布单将退回草稿，名单内设备下次连接回到线上版本。',async()=>{await write(`/api/releases/${id}/cancel-canary`,'POST',{});toast('已取消灰度');});
  else if(name==='release-delete')confirmAction('删除草稿发布单','只删除发布单记录，不删除角色配置版本。',async()=>{await api('/api/releases/'+id,{method:'DELETE'});toast('草稿发布单已删除');});
  else if(name==='release-diff')await openDiff(Number(el.dataset.roleId),Number(el.dataset.from),Number(el.dataset.to));
  else if(name==='delete-device')confirmAction('删除设备登记','删除后，设备再次连接可能自动登记到默认角色。确认删除？',async()=>{await api('/api/devices/'+id,{method:'DELETE'});S.selected.delete(id);toast('设备登记已删除');});
  else if(name==='delete-role')confirmAction('删除角色','默认角色或已绑定设备的角色不能删除。删除将同时移除该角色的历史版本。',async()=>{await api('/api/role-groups/'+id,{method:'DELETE'});toast('角色已删除');});
  else if(name==='bulk-bind'){if(!S.selected.size)return;openModal('批量改绑设备',`<form id="bulk-form">${notice(`将更新已选 ${S.selected.size} 台设备的角色，不修改 MAC 与备注。`,'warning')}<div class="field"><label for="bulk-role">目标角色</label><select id="bulk-role" name="role_group" required>${options(S.roles)}</select></div>${formBottom('确认改绑')}</form>`,'BULK DEVICE BINDING',true);}
  else if(name==='device-search'){S.filters={q:$('device-q').value.trim(),role_group_id:$('device-role').value,state:$('device-state').value,page:1};S.selected.clear();await loadPage();}
  else if(name==='audit-search'){S.auditFilters={q:$('audit-q').value.trim(),status:$('audit-status').value,page:1};await loadPage();}
  else if(name==='device-prev'||name==='device-next'){S.filters.page+=name.endsWith('next')?1:-1;await loadPage();}
  else if(name==='audit-prev'||name==='audit-next'){S.auditFilters.page+=name.endsWith('next')?1:-1;await loadPage();}
  else if(name==='model-kind'){S.kind=el.dataset.kind;await loadPage();}
  else if(name==='new-provider'||name==='edit-provider')openProvider(el.dataset.name);
  else if(name==='activate-provider'){const n=el.dataset.name,kind=S.kind;confirmAction('启用模型档案',`将 ${n} 设为当前 ${kind} 档案，仅对新连接生效。`,async()=>{await write(`/api/providers/${kind}/${encodeURIComponent(n)}/activate`,'POST',{});toast('已切换当前档案');});}
  else if(name==='delete-provider'){const n=el.dataset.name,kind=S.kind;confirmAction('删除备用档案',`确认删除 ${n}？当前选择的档案不能删除。`,async()=>{await api(`/api/providers/${kind}/${encodeURIComponent(n)}`,{method:'DELETE'});toast('备用档案已删除');});}
  else if(name==='sync')confirmAction('同步默认角色镜像','将默认角色同步至旧服务的降级配置，不切换语音路线。',async()=>{await write('/api/sync-server-json','POST',{});toast('降级镜像同步完成');});
  else if(name==='copy'){await navigator.clipboard.writeText(el.dataset.value);toast('接入地址已复制');}
  else if(name==='prompt-template'){
    const input=document.querySelector('[name="system_prompt"]');
    if(input.value.trim()&&!window.confirm('确认替换当前提示词？'))return;
    input.value='你是温暖、活泼的 AI 陪伴玩偶。用自然中文与用户交流，不冒充真人。日常回答用一两句短句；讲故事时先给短段落，再问是否继续。不猜补用户尚未说完的话，听不清时简短询问。只描述实际已启用的能力，不声称可调用未接入的工具或知识库。不主动收集姓名、学校、地址等隐私。危险或不适合儿童的请求应简短拒绝，给出安全替代；遇到伤害、火灾、受困等情况，让用户立即远离危险并联系家长、监护人或当地紧急救助。情绪支持以倾听与安慰为主，不鼓励依赖或保密。';
    S.modalDirty=true;$('prompt-checks').innerHTML=lintPrompt(input.value);
  }
  else if(name==='view-revision'){
    const roleId=S.roleEditing?.id;if(!roleId)return;
    const revision=await api(`/api/role-groups/${roleId}/revisions/${id}`);
    if(S.roleEditing?.id!==roleId||!$('revision-preview'))return;
    $('revision-preview').innerHTML=`<div class="diagnostic-result"><h3>v${revision.version} 配置快照</h3><pre class="json-editor">${esc(JSON.stringify(revision.payload,null,2))}</pre>${action('restore-revision','恢复此版本','refresh',false,`data-id="${id}" data-role-id="${roleId}"`)}</div>`;
  }
  else if(name==='restore-revision'){const roleId=Number(el.dataset.roleId);confirmAction('恢复角色版本','恢复将覆盖当前角色配置，并新增一条版本，不删除已有历史。',async()=>{await write(`/api/role-groups/${roleId}/revisions/${id}/restore`,'POST',{});toast('角色版本已恢复');});}
  else if(name==='import')openImport();
  else if(name==='export'){const response=await api('/api/devices/export',{raw:true});const url=URL.createObjectURL(new Blob(['\ufeff',await response.text()],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='xiaozhi-devices.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);toast('设备 CSV 已导出');}
}
document.addEventListener('click',event=>{
  const el=event.target.closest('[data-action],[data-page]');if(!el||el.disabled)return;
  event.preventDefault();
  if(el.dataset.page)navigate(el.dataset.page);
  else doAction(el.dataset.action,el).catch(e=>toast(e.message,true));
});
document.addEventListener('submit',event=>{event.preventDefault();submitForm(event.target);});
document.addEventListener('input',event=>{
  if(event.target.closest('#modal-content'))S.modalDirty=true;
  if(event.target.name==='system_prompt'&&$('prompt-checks'))$('prompt-checks').innerHTML=lintPrompt(event.target.value);
});
document.addEventListener('change',async event=>{
  const el=event.target;
  if(el.closest('#modal-content'))S.modalDirty=true;
  if(el.dataset.selectDevice){const id=Number(el.dataset.selectDevice);el.checked?S.selected.add(id):S.selected.delete(id);updateSelection();}
  else if(el.id==='select-all'){S.devices.forEach(d=>el.checked?S.selected.add(d.id):S.selected.delete(d.id));document.querySelectorAll('[data-select-device]').forEach(x=>x.checked=el.checked);updateSelection();}
  else if(el.id==='device-role'||el.id==='device-state')doAction('device-search',el).catch(e=>toast(e.message,true));
  else if(el.id==='audit-status')doAction('audit-search',el).catch(e=>toast(e.message,true));
  else if(el.id==='csv-file'){
    const file=el.files[0];S.csvFile=null;const submit=$('import-submit'),preview=$('csv-preview');submit.disabled=true;
    if(!file){preview.innerHTML=notice('请选择 CSV 文件');return;}
    if(file.size>2*1024*1024){preview.innerHTML=notice('CSV 最大为 2MB','warning');return;}
    preview.innerHTML=notice('正在只读预检…');
    try{
      const data=new FormData();data.append('file',file);const r=await api('/api/console/import-preview',{method:'POST',body:data});
      if(el.files[0]!==file||!el.isConnected)return;
      preview.innerHTML=notice(`共 ${r.total} 行，格式有效 ${r.valid} 行，错误 ${r.invalid} 行，已有设备 ${r.existing} 台。`,r.invalid?'warning':'')+(r.missing_roles.length?notice('缺失角色：'+r.missing_roles.join('、')+'。未勾选自动创建时，这些行将跳过。','warning'):'')+`<div class="table-wrap"><table><thead><tr><th>行</th><th>MAC</th><th>角色</th><th>预检</th></tr></thead><tbody>${r.preview.slice(0,30).map(x=>`<tr><td>${x.line}</td><td class="mono">${esc(x.mac)}</td><td>${esc(x.role_group)}</td><td>${esc(x.reason||(x.missing_role?'角色缺失':x.existing?'更新已有设备':'新登记'))}</td></tr>`).join('')}</tbody></table></div><p class="hint">仅展示前 30 行；导入会重新校验全部行，允许部分成功。</p>`;
      S.csvFile=r.valid?file:null;submit.disabled=!S.csvFile;
    }catch(e){if(el.files[0]===file&&el.isConnected)preview.innerHTML=notice(e.message,'warning');}
  }
});
function updateSelection(){const button=document.querySelector('[data-action="bulk-bind"]');if(button){button.disabled=!S.selected.size;button.innerHTML=icon('link')+`批量改绑 (${S.selected.size})`;}if($('select-all')){$('select-all').checked=S.devices.length>0&&S.devices.every(d=>S.selected.has(d.id));$('select-all').indeterminate=S.devices.some(d=>S.selected.has(d.id))&&!$('select-all').checked;}}
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'){if(!$('modal').classList.contains('hidden'))closeModal();else document.body.classList.remove('nav-open');}
  if(event.key==='Enter'&&['device-q','audit-q'].includes(event.target.id)){event.preventDefault();doAction(event.target.id==='device-q'?'device-search':'audit-search',event.target).catch(e=>toast(e.message,true));}
  if(event.key==='Tab'&&!$('modal').classList.contains('hidden')){
    const nodes=[...$('modal').querySelectorAll('button:not([disabled]),input:not([disabled]),textarea,select:not([disabled]),a[href]')].filter(x=>x.offsetParent!==null);
    const first=nodes[0],last=nodes.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}
  }
});
window.addEventListener('beforeunload',event=>{if(S.modalDirty){event.preventDefault();event.returnValue='';}});
window.addEventListener('hashchange',()=>{if(!$('workspace').classList.contains('hidden')){if(!closeModal()){history.replaceState(null,'','#'+S.page);return;}loadPage(location.hash.slice(1));}});
async function boot(){
  hydrateIcons();
  try{const user=await api('/api/me');if(!user.authenticated){showLogin();return;}S.deployment=await api('/api/console/deployment');$('auth').classList.add('hidden');$('workspace').classList.remove('hidden');await loadPage(location.hash.slice(1)||'overview');}
  catch(e){showLogin();if(!e.message.includes('会话已过期'))$('login-error').textContent=e.message;}
}
boot();
