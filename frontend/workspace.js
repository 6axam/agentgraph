import {escapeHTML as esc} from './api.js';
import {layoutEntities, graphEdges, fitViewport, NODE_WIDTH, NODE_HEIGHT} from './workspace-layout.js';

const $ = selector => document.querySelector(selector);
const store = {agents:[], sessions:[], tasks:[], events:[], catalog:{}, metrics:{}};
const ui = {view:'agents', session:'', selected:null, token:null, viewport:{x:30,y:30,scale:1}, positions:new Map(), dock:'logs', catalogKind:'models', console:['SIMULATION console. Commands: help, status, clear. Shell execution is disabled.'], generation:0};
let refreshPromise = null, inspectedSignature = '', inspectedEntityId = '', drag = null;
const savedPositions = {};
const gitState = {records:[],loaded:false,error:null};
let gitRefreshPromise = null;
try { Object.assign(savedPositions, JSON.parse(localStorage.getItem('agentgraph.workspace.positions') || '{}')); ui.session = localStorage.getItem('agentgraph.workspace.session') || ''; } catch { /* Browser storage is optional. */ }
const defaultConfig = () => ({runtime:'mock', model:'mock-engineer', reasoning_effort:'low', master_prompt:'You are a local simulated engineering agent.', skills:[], agents_md:'', mcp_servers:[], permissions:{network:false,shell:false,write:false}, resources:{max_parallel:1,timeout_seconds:30,memory_mb:256}, budget:{max_tokens:10000,max_cost_usd:1}});
const number = value => new Intl.NumberFormat('en-US').format(Number(value) || 0);
const money = value => `$${(Number(value) || 0).toFixed(5)}`;
const stateDot = status => `<i class="state-dot ${esc(status)}"></i>`;
const shortId = id => String(id || '').slice(0,12);
const sessionTasks = () => store.tasks.filter(task => !ui.session || task.session_id === ui.session);
function say(message, error = false) { if(store.scheduler_error && !error){message=`Scheduler stopped safely: ${store.scheduler_error}`;error=true;} $('#status-message').textContent = message; $('#status-message').classList.toggle('error', error); }
async function request(path, method='GET', body) {
  if (method !== 'GET' && !ui.token) await bootstrap();
  const response = await fetch(`/api/v1${path}`, {method, cache:'no-store', headers:{...(body !== undefined ? {'Content-Type':'application/json'} : {}), ...(ui.token ? {Authorization:`Bearer ${ui.token}`} : {})}, ...(body !== undefined ? {body:JSON.stringify(body)} : {})});
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.error === 'string' ? value.error : JSON.stringify(value.error || value));
  return value;
}
async function bootstrap() { const value = await request('/bootstrap'); ui.token = value.token; }
async function mutate(path, body={}, method='POST') {
  const value = await request(path, method, body);
  if(refreshPromise)await refreshPromise;
  await refresh(); say('Workspace updated · simulation only'); return value;
}
function guarded(action) { return async event => { try { await action(event); } catch (error) { say(error.message, true); } }; }
async function refresh() {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    try {
      const value = await request('/state');
      Object.assign(store, value);
      for (const kind of ['agents','sessions','tasks','events']) if (!Array.isArray(store[kind])) store[kind] = [];
      store.catalog ||= {}; store.metrics ||= {};
      $('#connection-status').textContent = 'Local · connected';
      render();
    } catch (error) { $('#connection-status').textContent = 'Disconnected'; say(error.message, true); }
    finally { refreshPromise = null; }
  })();
  return refreshPromise;
}
function render() {
  if (ui.session && !store.sessions.some(session => session.id === ui.session)) ui.session = '';
  const select = $('#session-select');
  select.innerHTML = '<option value="">All sessions</option>' + store.sessions.map(session => `<option value="${esc(session.id)}">${esc(session.name || shortId(session.id))} · ${esc(session.status)}</option>`).join(''); select.value = ui.session;
  const session = store.sessions.find(item => item.id === ui.session);
  $('#session-info').textContent = session ? `${session.status} · depth ${session.max_depth} · parallel ${session.max_parallel} · budget ${money(session.budget_usd)}` : 'Select a session to control execution.';
  document.querySelectorAll('[data-session-action]').forEach(button => { button.disabled = !session; });
  $('#agent-list').innerHTML = store.agents.map(agent => `<button class="entity-row ${ui.selected?.id === agent.id ? 'selected':''}" data-select-kind="agents" data-select-id="${esc(agent.id)}">${stateDot(agent.status)}<span>${esc(agent.name)}</span><small>${esc(agent.status)}</small></button>`).join('') || '<p class="hint">No agents registered.</p>';
  $('#task-list').innerHTML = sessionTasks().map(task => `<button class="entity-row ${ui.selected?.id === task.id ? 'selected':''}" data-select-kind="tasks" data-select-id="${esc(task.id)}">${stateDot(task.status)}<span>${esc(task.title)}</span></button>`).join('') || '<p class="hint">No tasks in this view.</p>';
  for (const kind of ['models','skills','mcp_servers','permission_profiles']) $(`#${kind}-count`).textContent = (store.catalog[kind] || []).length;
  renderGraph(); renderMetrics(); renderDock(); renderInspector(); renderGitProperties();
  if(store.scheduler_error)say(`Scheduler stopped safely: ${store.scheduler_error}`,true);
}
function currentEntities() { return ui.view === 'agents' ? store.agents : sessionTasks(); }
function positionKey(id) { return `${ui.view}:${id}`; }
function positionsFor(entities) {
  const automatic = layoutEntities(entities, ui.view);
  return new Map(entities.map(entity => [entity.id, savedPositions[positionKey(entity.id)] || automatic.get(entity.id)]));
}
function renderGraph() {
  if (ui.view === 'git') return;
  const entities = currentEntities(); ui.positions = positionsFor(entities);
  const signature = JSON.stringify([ui.view, entities, ui.selected?.id]);
  if ($('#graph-nodes').dataset.signature !== signature) {
    $('#graph-nodes').dataset.signature = signature;
    $('#graph-nodes').innerHTML = entities.map(entity => {
      const isAgent = ui.view === 'agents', position = ui.positions.get(entity.id);
      const model = isAgent ? entity.config?.model || 'mock' : store.agents.find(a => a.id === entity.agent_id)?.name || shortId(entity.agent_id);
      return `<article class="graph-node ${isAgent ? 'agent-node':'task-node'} ${ui.selected?.id === entity.id ? 'selected':''}" data-id="${esc(entity.id)}" data-status="${esc(entity.status)}" tabindex="0" aria-label="${esc(isAgent ? 'Agent':'Task')} ${esc(entity.name || entity.title)}" style="left:${position.x}px;top:${position.y}px"><div class="node-title">${stateDot(entity.status)}<strong>${esc(entity.name || entity.title)}</strong><span class="node-type">SIM</span></div><div class="node-body"><div><span class="muted">${isAgent ? 'MODEL':'AGENT'}</span><span>${esc(String(model).slice(0,24))}</span></div><div><span class="muted">${isAgent ? 'RUNTIME':'ATTEMPT'}</span><span>${isAgent ? 'mock · simulated' : number(entity.attempt || 1)}</span></div><div><span class="muted">STATE</span><span>${esc(entity.status)}</span></div></div><i class="node-port"></i><i class="node-port out"></i></article>`;
    }).join('');
  }
  $('#empty-canvas').hidden = entities.length > 0;
  $('#empty-canvas h1').textContent = ui.view === 'agents' ? 'Your orchestration workspace':'No tasks in this session';
  $('#empty-create-agent').textContent = ui.view === 'agents' ? 'Create first agent':'Create task';
  $('#view-summary').textContent = `${entities.length} ${ui.view === 'agents' ? 'agents':'tasks'} / ${graphEdges(entities, ui.view).length} connections`;
  renderEdges(); transform();
}
function renderEdges() {
  $('#edge-paths').innerHTML = graphEdges(currentEntities(), ui.view).map(edge => {
    const a = ui.positions.get(edge.from), b = ui.positions.get(edge.to); if (!a || !b) return '';
    const x1 = a.x + NODE_WIDTH, y1 = a.y + NODE_HEIGHT / 2, x2 = b.x, y2 = b.y + NODE_HEIGHT / 2;
    const bend = Math.max(55, Math.abs(x2-x1)/2);
    return `<path class="graph-edge ${edge.kind}" d="M ${x1} ${y1} C ${x1+bend} ${y1}, ${x2-bend} ${y2}, ${x2} ${y2}"><title>${esc(edge.kind)}</title></path>`;
  }).join('');
}
function transform() {
  const {x,y,scale} = ui.viewport;
  $('#graph-world').style.transform = `translate(${x}px,${y}px) scale(${scale})`;
  $('#graph-canvas').style.backgroundSize = `${24*scale}px ${24*scale}px`;
  $('#graph-canvas').style.backgroundPosition = `${x}px ${y}px`;
  $('#zoom-level').textContent = `${Math.round(scale*100)}%`;
  renderMinimap();
}
let mapGeometry = null;
function renderMinimap() {
  const points = [...ui.positions.values()];
  if (!points.length) { $('#minimap').innerHTML = ''; mapGeometry = null; return; }
  const canvas = $('#graph-canvas'), v = ui.viewport;
  const left = -v.x/v.scale, top = -v.y/v.scale, vw = canvas.clientWidth/v.scale, vh = canvas.clientHeight/v.scale;
  const minX = Math.min(left, ...points.map(p => p.x))-30, minY = Math.min(top,...points.map(p=>p.y))-30;
  const maxX = Math.max(left+vw,...points.map(p=>p.x+NODE_WIDTH))+30, maxY = Math.max(top+vh,...points.map(p=>p.y+NODE_HEIGHT))+30;
  const scale = Math.min(180/(maxX-minX),100/(maxY-minY));
  const offsetX = (190-(maxX-minX)*scale)/2, offsetY = (110-(maxY-minY)*scale)/2;
  mapGeometry = {minX,minY,scale,offsetX,offsetY};
  const x = value => offsetX+(value-minX)*scale, y = value=>offsetY+(value-minY)*scale;
  $('#minimap').innerHTML = points.map(p=>`<rect class="map-node ${ui.view==='tasks'?'task':''}" x="${x(p.x)}" y="${y(p.y)}" width="${NODE_WIDTH*scale}" height="${NODE_HEIGHT*scale}" rx="1"/>`).join('')+`<rect class="map-viewport" x="${x(left)}" y="${y(top)}" width="${vw*scale}" height="${vh*scale}"/>`;
}
function zoom(factor, clientX, clientY) {
  const rect = $('#graph-canvas').getBoundingClientRect();
  const px = (clientX ?? rect.left+rect.width/2)-rect.left, py = (clientY ?? rect.top+rect.height/2)-rect.top;
  const v=ui.viewport, next=Math.min(2.5,Math.max(.15,v.scale*factor));
  v.x=px-(px-v.x)*next/v.scale; v.y=py-(py-v.y)*next/v.scale; v.scale=next; transform();
}
function selectEntity(kind,id) { ui.selected={kind,id}; inspectedSignature=''; render(); if(kind==='agents')refreshGit(); }
function labelInput(label,name,value,type='text',extra='') { return `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" ${extra}></label>`; }
function checkbox(label,name,checked) { return `<label><input type="checkbox" name="${name}" disabled ${checked?'checked':''}>${label}</label>`; }
function renderInspector() {
  const entity = ui.selected && store[ui.selected.kind]?.find(item=>item.id===ui.selected.id);
  $('.inspector').classList.toggle('has-selection',Boolean(entity));
  if (!entity) { $('#inspector-content').innerHTML='<div class="inspector-empty">Select an agent or task<br>to inspect its properties.</div>'; inspectedSignature=''; return; }
  const signature=JSON.stringify([ui.selected,entity]);
  if (signature===inspectedSignature || (inspectedEntityId===entity.id && ($('#agent-config-form')?.contains(document.activeElement) || $('#task-config-form')?.contains(document.activeElement)))) return;
  inspectedSignature=signature; inspectedEntityId=entity.id;
  const common = `<div class="inspector-head"><h2>${esc(entity.name || entity.title)}</h2><span class="badge">SIMULATION</span><button id="close-inspector" aria-label="Deselect">×</button></div><div class="id-label">${esc(entity.id)}</div>`;
  const actions=kind=>`<div class="lifecycle">${['start','stop','cancel','retry'].map(action=>`<button data-${kind}-action="${action}">${{start:'▶ Start',stop:'Ⅱ Stop',cancel:'■ Cancel',retry:'↻ Retry'}[action]}</button>`).join('')}</div>`;
  if (ui.selected.kind==='tasks') {
    $('#inspector-content').innerHTML=common+actions('task')+`<dl class="property-list"><dt>Status</dt><dd>${esc(entity.status)}</dd><dt>Agent</dt><dd>${esc(store.agents.find(a=>a.id===entity.agent_id)?.name || entity.agent_id)}</dd><dt>Session</dt><dd>${esc(store.sessions.find(s=>s.id===entity.session_id)?.name || entity.session_id)}</dd><dt>Attempt</dt><dd>${number(entity.attempt)}</dd><dt>Depth</dt><dd>${number(entity.depth)}</dd><dt>Depends on</dt><dd>${esc((entity.depends_on || []).map(id=>store.tasks.find(t=>t.id===id)?.title || id).join(', ') || 'None')}</dd><dt>Parent</dt><dd>${esc(entity.parent_id || 'Root task')}</dd></dl><button id="delegate-task">↳ Delegate child task</button><h3 style="margin-top:18px">Simulated result</h3><pre class="result-box">${esc(typeof entity.result==='string' ? entity.result : JSON.stringify(entity.result || {},null,2))}</pre>${entity.error?`<p class="error">${esc(entity.error)}</p>`:''}<details style="margin-top:16px"><summary>Edit task DAG</summary><form id="task-config-form">${labelInput('Task title','title',entity.title,'text','required maxlength="200"')}<label>Dependencies (JSON array of task IDs)<textarea name="depends_on" rows="3">${esc(JSON.stringify(entity.depends_on || [],null,2))}</textarea></label><label>Mock options (JSON)<textarea name="mock" rows="5">${esc(JSON.stringify(entity.mock || {duration_ms:1200,fail:false},null,2))}</textarea></label><p class="hint">Pending and stopped tasks are editable. Cycles and cross-session dependencies are rejected.</p><button type="submit">Save task configuration</button><p id="task-config-error" class="error" role="alert"></p></form></details><h3 style="margin-top:18px">Simulated usage</h3><pre class="result-box">${esc(JSON.stringify(entity.usage || {},null,2))}</pre>`;
    return;
  }
  const config={...defaultConfig(),...entity.config}, resources={...defaultConfig().resources,...config.resources}, budget={...defaultConfig().budget,...config.budget};
  const models = [...new Set([config.model,...(store.catalog.models || []).map(item=>item.id)])];
  $('#inspector-content').innerHTML=common+actions('agent')+`<form id="agent-config-form">${labelInput('Agent name','name',entity.name,'text','required maxlength="120"')}<div class="field-grid"><label>Model<select name="model">${models.map(model=>`<option ${model===config.model?'selected':''}>${esc(model)}</option>`).join('')}</select></label><label>Reasoning effort<select name="reasoning_effort">${['none','low','medium','high'].map(value=>`<option ${value===config.reasoning_effort?'selected':''}>${value}</option>`).join('')}</select></label></div><label>Runtime<input value="mock · simulation only" disabled></label><label>Master prompt<textarea name="master_prompt" rows="4">${esc(config.master_prompt)}</textarea></label><details><summary>SKILL.md and AGENTS.md</summary><div class="field-stack"><label>Skill IDs (JSON array)<textarea name="skills" rows="4">${esc(JSON.stringify(config.skills || [],null,2))}</textarea></label><label>AGENTS.md content<textarea name="agents_md" rows="5">${esc(config.agents_md || '')}</textarea></label></div></details><details><summary>MCP servers and permissions</summary><div class="field-stack"><label>MCP server IDs (JSON array)<textarea name="mcp_servers" rows="3">${esc(JSON.stringify(config.mcp_servers || [],null,2))}</textarea></label>${checkbox('Network denied · mock isolation','network',false)}${checkbox('Shell denied · mock isolation','shell',false)}${checkbox('Writes denied · mock isolation','write',false)}<p class="hint">These capabilities are denied by the backend in mock mode. Granting them requires a future isolated adapter.</p></div></details><details open><summary>Resources and budget</summary><div class="field-grid">${labelInput('Parallel tasks','max_parallel',resources.max_parallel,'number','min="1" max="8" required')}${labelInput('Timeout, seconds','timeout_seconds',resources.timeout_seconds,'number','min="0.1" max="600" step="0.1" required')}${labelInput('Memory, MB','memory_mb',resources.memory_mb,'number','min="16" max="16384" required')}${labelInput('Token budget','max_tokens',budget.max_tokens,'number','min="1" max="10000000" required')}${labelInput('Simulated budget, USD','max_cost_usd',budget.max_cost_usd,'number','min="0" max="10000" step="any" required')}</div></details><p class="hint">Configurations apply to future runs. Running tasks keep their execution snapshot.</p><button class="primary" type="submit">Save configuration</button><p id="config-error" class="error" role="alert"></p></form><section id="git-properties" class="git-properties"></section>`;
  renderGitProperties();
}
async function refreshGit() {
  if(gitRefreshPromise)return gitRefreshPromise;
  gitRefreshPromise=(async()=>{
    try{const result=await request('/git/worktrees');gitState.records=result.worktrees || [];gitState.loaded=true;gitState.error=null;}
    catch(error){gitState.error=error.message;}
    finally{gitRefreshPromise=null;renderGitProperties();}
  })();
  return gitRefreshPromise;
}
function renderGitProperties() {
  const container=$('#git-properties');if(!container || ui.selected?.kind!=='agents')return;
  const record=gitState.records.find(item=>item.agent_id===ui.selected.id),integration=gitState.records.find(item=>item.integration);
  container.innerHTML=`<div class="section-title">MANAGED WORKTREE <span class="real-git-badge">REAL LOCAL GIT</span></div><p class="hint">These controls perform real local Git operations. Mock tasks do not write files here.</p>${gitState.error?`<p class="error">${esc(gitState.error)}</p>`:''}${record?`<dl class="property-list"><dt>Checkout</dt><dd>${esc(record.path)}</dd><dt>Branch</dt><dd>${esc(record.branch)}</dd><dt>Status</dt><dd>${record.available ? (record.dirty?'Modified':'Clean'):'Unavailable · inspect locally'}</dd><dt>HEAD</dt><dd>${esc(shortId(record.head_sha))}</dd></dl>`:`<p class="hint" style="margin:10px 0">${gitState.loaded?'No managed checkout for this agent.':'Worktree metadata not loaded.'}</p>`}${integration?`<p class="hint">Review branch: ${esc(integration.branch)}</p>`:''}<div class="lifecycle"><button type="button" id="git-refresh-worktrees">↻ Inspect</button><button type="button" id="git-create-worktree" ${record?'disabled':''}>Create checkout</button><button type="button" id="git-integrate-worktree" ${!record?.available || record?.dirty?'disabled':''}>Integrate for review</button><button type="button" id="git-remove-worktree" ${!record?.available || record?.dirty?'disabled':''}>Remove clean checkout</button></div><p class="hint">Integration targets an isolated review branch. Removal retains branch history. No push or main-branch integration.</p>`;
}
function confirmGitAction(action) {
  const agent=store.agents.find(item=>item.id===ui.selected?.id);if(!agent)return;
  const record=gitState.records.find(item=>item.agent_id===agent.id);
  const details={
    create:{title:'Create real local Git checkout',body:`Create a managed worktree and a dedicated branch from the current HEAD for ${esc(agent.name)}.`,path:'/git/worktrees',method:'POST',bodyData:{agent_id:agent.id}},
    integrate:{title:'Integrate into isolated review branch',body:`Merge committed work from ${esc(record?.branch || agent.name)} into AgentGraph’s isolated integration worktree. Review this local result before any separate main-branch integration.`,path:'/git/integrate',method:'POST',bodyData:{agent_id:agent.id}},
    remove:{title:'Remove clean local Git checkout',body:`Remove the clean managed checkout at ${esc(record?.path || '')}. Its branch and commits will be retained for recovery.`,path:`/git/worktrees/${encodeURIComponent(agent.id)}`,method:'DELETE',bodyData:{}}
  }[action];
  openDialog(details.title,`<p class="real-git-warning">REAL LOCAL GIT OPERATION</p><p class="hint">${details.body}</p><p class="hint">This action does not push changes or change the main working tree.</p>`,async()=>{
    await request(details.path,details.method,details.bodyData);await refreshGit();await refresh();say('Real local Git operation completed · inspect the managed worktree');
  },'Confirm local Git action');
}
function renderMetrics() {
  const m=store.metrics, cached=Number(m.cached_tokens)||0, input=Number(m.input_tokens)||0;
  const rate = m.cache_hit_rate == null ? (input ? cached/input : 0) : Number(m.cache_hit_rate);
  const values=[['Input tokens',number(input)],['Output tokens',number(m.output_tokens)],['Simulated cost',money(m.cost_usd)],['Cache hit rate',`${(rate*100).toFixed(1)}%`],['Running tasks',number(m.running_tasks ?? store.tasks.filter(t=>t.status==='running').length)],['Cached tokens',number(cached)]];
  $('#metrics').innerHTML=values.map(([label,value])=>`<div class="metric"><span>${label}</span><strong>${value}</strong></div>`).join('');
}
function renderDock() {
  const errors=store.tasks.filter(task=>task.error || task.status==='failed');
  const schedulerProblem=store.scheduler_error?`<div class="log-row"><span class="error">SCHEDULER</span><span>Stopped safely</span><span class="error">${esc(store.scheduler_error)}</span></div>`:'';
  $('#event-count').textContent=store.events.length; $('#error-count').textContent=errors.length+(store.scheduler_error?1:0);
  $('#console-form').hidden=ui.dock!=='terminal';
  let content='';
  if(ui.dock==='logs') content=store.events.slice(-150).reverse().map(event=>{
    const stamp=event.created_at || event.timestamp || event.time || '';
    const date=new Date(stamp); const time=Number.isNaN(date.valueOf())?String(stamp).slice(11,19):date.toLocaleTimeString('en-GB');
    const data=event.data || event.payload || event;
    return `<div class="log-row"><time>${esc(time)}</time><span class="log-type">${esc(event.type || event.kind || 'event')}</span><span>${esc(typeof data==='string'?data:JSON.stringify(data))}</span></div>`;
  }).join('') || '<p class="hint">No execution events yet. Create a session and run a simulated task.</p>';
  if(ui.dock==='errors') content=schedulerProblem+errors.map(task=>`<div class="log-row"><span class="error">${esc(task.status)}</span><span>${esc(task.title)}</span><span class="error">${esc(task.error || 'Task failed')}</span></div>`).join('') || '<p class="hint">No reported problems.</p>';
  if(ui.dock==='terminal') content=ui.console.map(line=>`<div class="console-line ${line.startsWith('>')?'command':''}">${esc(line)}</div>`).join('');
  if(ui.dock==='resources') {
    const metrics=store.metrics;
    content=`<div class="resource-row"><div><span class="hint">RUNTIME</span><strong>MockAdapter · simulation</strong><span class="hint">No external model processes</span></div><div><span class="hint">SCHEDULER</span><strong>${number(metrics.running_tasks)} running / ${number(store.tasks.filter(t=>t.status==='queued').length)} queued</strong><span class="hint">${esc(JSON.stringify(store.limits || {}))}</span></div><div><span class="hint">RESOURCE DECLARATIONS</span><strong>${number(store.agents.reduce((sum,a)=>sum+(Number(a.config?.resources?.memory_mb)||0),0))} MB configured</strong><span class="hint">Reservation metadata; no OS memory enforcement in mock mode</span></div><div><span class="hint">SIMULATED BUDGET</span><strong>${money(metrics.cost_usd)} used</strong><span class="hint">Actual API spend $0.00</span></div></div>`;
  }
  if ($('#dock-content').innerHTML!==content) $('#dock-content').innerHTML=content;
}

let dialogSubmit = null;
function openDialog(title,fields,submit,submitLabel='Save') { $('#entity-form button[type=submit]').textContent=submitLabel; $('#dialog-title').textContent=title; $('#dialog-fields').innerHTML=fields; $('#dialog-error').textContent=''; dialogSubmit=submit; $('#entity-dialog').showModal(); }
function openAgent() {
  openDialog('Register agent · simulation',labelInput('Agent name','name','Engineer','text','required maxlength="120"')+`<label>Parent agent<select name="parent_id"><option value="">Root agent</option>${store.agents.map(a=>`<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('')}</select></label><p class="hint">The agent starts with MockAdapter. Edit prompts, skills, permissions and budgets in its inspector.</p>`,async data=>{
    const value=await mutate('/agents',{name:data.get('name'),config:defaultConfig(),...(data.get('parent_id')?{parent_id:data.get('parent_id')}:{})});
    const agent=value.agent || value; if(agent.id) selectEntity('agents',agent.id);
  });
}
function openSession() {
  openDialog('Create orchestration session',labelInput('Session name','name','Engineering session','text','required maxlength="120"')+`<div class="field-grid">${labelInput('Maximum delegation depth','max_depth',3,'number','min="0" max="8" required')}${labelInput('Parallel tasks','max_parallel',2,'number','min="1" max="8" required')}${labelInput('Simulated budget, USD','budget_usd',1,'number','min="0" max="10000" step="any" required')}</div><p class="hint">Sessions start stopped. Run explicitly when the task DAG is ready.</p>`,async data=>{
    const value=await mutate('/sessions',{name:data.get('name'),max_depth:Number(data.get('max_depth')),max_parallel:Number(data.get('max_parallel')),budget_usd:Number(data.get('budget_usd'))});
    const session=value.session || value;if(session.id){ui.session=session.id;rememberSession();render();}
  });
}
function openTask(parent=null) {
  if(!store.agents.length) { say('Register an agent before creating a task.',true); return; }
  if(!store.sessions.length) { say('Create a session before adding tasks.',true); return; }
  const sessionId=parent?.session_id || ui.session || store.sessions[0].id;
  const fields=labelInput('Task title','title',parent?'Delegated task':'Engineering task','text','required maxlength="200"')+`<label>Session<select name="session_id" ${parent?'disabled':''}>${store.sessions.map(s=>`<option value="${esc(s.id)}" ${s.id===sessionId?'selected':''}>${esc(s.name)}</option>`).join('')}</select></label><label>Assigned agent<select name="agent_id">${store.agents.map(a=>`<option value="${esc(a.id)}" ${a.id===parent?.agent_id?'selected':''}>${esc(a.name)}</option>`).join('')}</select></label><label>Dependencies (Ctrl / ⌘ to select multiple)<select name="depends_on" multiple>${store.tasks.filter(t=>t.session_id===sessionId && t.id!==parent?.id).map(t=>`<option value="${esc(t.id)}">${esc(t.title)} · ${esc(t.status)}</option>`).join('')}</select></label><div class="field-grid">${labelInput('Simulated duration, ms','duration_ms',1200,'number','min="10" max="30000" required')}<label>Simulate failure<select name="fail"><option value="">No</option><option value="yes">Yes</option></select></label></div>${parent?`<p class="hint">Delegated from ${esc(parent.title)}. Session depth and concurrency limits still apply.</p>`:''}`;
  openDialog(parent?'Delegate child task · simulation':'Create task · simulation',fields,async data=>{
    const body={agent_id:data.get('agent_id'),title:data.get('title'),depends_on:data.getAll('depends_on'),mock:{duration_ms:Number(data.get('duration_ms')),fail:data.get('fail')==='yes'}};
    const value=await mutate(parent?`/tasks/${encodeURIComponent(parent.id)}/delegate`:'/tasks',parent?body:{...body,session_id:data.get('session_id')});
    const task=value.task || value; ui.session=parent?.session_id || data.get('session_id');rememberSession();if(task.id)selectEntity('tasks',task.id); setView('tasks');
  });
  const sessionSelect=$('#entity-dialog [name=session_id]');
  sessionSelect.addEventListener('change',()=>{ const dependencies=$('#entity-dialog [name=depends_on]');dependencies.innerHTML=store.tasks.filter(t=>t.session_id===sessionSelect.value).map(t=>`<option value="${esc(t.id)}">${esc(t.title)}</option>`).join(''); });
}
function rememberSession() { try{localStorage.setItem('agentgraph.workspace.session',ui.session);}catch{/* optional */} }
function setView(view) {
  ui.view=view;
  document.querySelectorAll('[data-view]').forEach(button=>{const active=button.dataset.view===view;button.classList.toggle('active',active);button.setAttribute('aria-pressed',String(active));});
  $('#git-frame').hidden=view!=='git'; $('#graph-canvas').hidden=view==='git'; $('.graph-toolbar').hidden=view==='git';
  if(view==='git' && !$('#git-frame').hasAttribute('src')) {
    // Initialize the preserved renderer only after its viewport has dimensions.
    requestAnimationFrame(()=>{if(ui.view==='git')$('#git-frame').src=$('#git-frame').dataset.src;});
  }
  $('#graph-label').textContent=view==='agents'?'AGENT HIERARCHY':'TASK DEPENDENCIES';
  if(view!=='git'){ui.viewport={x:30,y:30,scale:1};renderGraph();}else $('#view-summary').textContent='Real Git history / live SSE';
}
function openCatalog(kind) {
  ui.catalogKind=kind;$('#catalog-title').textContent={models:'Model registry',skills:'Skills / SKILL.md',mcp_servers:'MCP server configurations',permission_profiles:'Permission profiles'}[kind];
  $('#catalog-error').textContent='';renderCatalog();$('#catalog-dialog').showModal();
}
function renderCatalog() {
  $('#catalog-items').innerHTML=(store.catalog[ui.catalogKind] || []).map(item=>`<div class="catalog-item"><button type="button" data-edit-catalog="${esc(item.id)}">Edit</button><strong>${esc(item.name || item.id)}</strong><pre>${esc(JSON.stringify(item,null,2))}</pre></div>`).join('') || '<p class="hint">No records configured.</p>';
}
async function buildExample() {
  $('#simulation-example').disabled=true;
  try {
    say('Building a local simulation DAG…');
    const rawSession=await request('/sessions','POST',{name:'SIMULATION · Engineering pipeline',max_depth:3,max_parallel:2,budget_usd:1});const session=rawSession.session || rawSession;
    const rawLead=await request('/agents','POST',{name:'SIMULATION · Coordinator',config:defaultConfig()});const lead=rawLead.agent || rawLead;
    const rawEngineer=await request('/agents','POST',{name:'SIMULATION · Engineer',parent_id:lead.id,config:defaultConfig()});const engineer=rawEngineer.agent || rawEngineer;
    const rawReview=await request('/agents','POST',{name:'SIMULATION · Reviewer',parent_id:lead.id,config:defaultConfig()});const reviewer=rawReview.agent || rawReview;
    const rawPlan=await request('/tasks','POST',{session_id:session.id,agent_id:lead.id,title:'SIMULATION · Plan interfaces',mock:{duration_ms:1200}});const plan=rawPlan.task || rawPlan;
    const rawImplement=await request('/tasks','POST',{session_id:session.id,agent_id:engineer.id,title:'SIMULATION · Implement module',depends_on:[plan.id],mock:{duration_ms:2000}});const implement=rawImplement.task || rawImplement;
    await request('/tasks','POST',{session_id:session.id,agent_id:reviewer.id,title:'SIMULATION · Review result',depends_on:[implement.id],mock:{duration_ms:1600}});
    ui.session=session.id;rememberSession();await refresh();setView('tasks');$('#fit-view').click();say('Simulation example ready. Press Run to execute the mock DAG.');
  } finally { $('#simulation-example').disabled=false; }
}

$('#new-agent').addEventListener('click',openAgent);$('#new-session').addEventListener('click',openSession);$('#new-task').addEventListener('click',()=>openTask());
$('#empty-create-agent').addEventListener('click',()=>ui.view==='agents'?openAgent():openTask());
$('#close-dialog').addEventListener('click',()=>$('#entity-dialog').close());$('#cancel-dialog').addEventListener('click',()=>$('#entity-dialog').close());
$('#entity-form').addEventListener('submit',async event=>{
  event.preventDefault();const button=event.submitter;button.disabled=true;$('#dialog-error').textContent='';
  try{await dialogSubmit(new FormData(event.currentTarget));$('#entity-dialog').close();}catch(error){$('#dialog-error').textContent=error.message;say(error.message,true);}finally{button.disabled=false;}
});
$('#session-select').addEventListener('change',event=>{ui.session=event.target.value;rememberSession();render();});
$('#refresh-state').addEventListener('click',()=>refresh());$('#simulation-example').addEventListener('click',guarded(buildExample));
for(const button of document.querySelectorAll('[data-session-action]'))button.addEventListener('click',guarded(async()=>{if(ui.session)await mutate(`/sessions/${encodeURIComponent(ui.session)}/${button.dataset.sessionAction}`);}));
for(const button of document.querySelectorAll('[data-view]'))button.addEventListener('click',()=>setView(button.dataset.view));
for(const button of document.querySelectorAll('[data-catalog]'))button.addEventListener('click',()=>openCatalog(button.dataset.catalog));
for(const button of document.querySelectorAll('[data-dock]'))button.addEventListener('click',()=>{ui.dock=button.dataset.dock;document.querySelectorAll('[data-dock]').forEach(item=>{item.classList.toggle('active',item===button);item.setAttribute('aria-selected',String(item===button));});renderDock();});
document.addEventListener('click',guarded(async event=>{
  if(event.target.closest('#git-refresh-worktrees')){await refreshGit();return;}
  if(event.target.closest('#git-create-worktree')){confirmGitAction('create');return;}
  if(event.target.closest('#git-integrate-worktree')){confirmGitAction('integrate');return;}
  if(event.target.closest('#git-remove-worktree')){confirmGitAction('remove');return;}
  const row=event.target.closest('[data-select-id]');if(row){selectEntity(row.dataset.selectKind,row.dataset.selectId);return;}
  const action=event.target.closest('[data-agent-action], [data-task-action]');if(action&&ui.selected){await mutate(`/${ui.selected.kind}/${encodeURIComponent(ui.selected.id)}/${action.dataset.agentAction || action.dataset.taskAction}`);return;}
  if(event.target.closest('#delegate-task')){openTask(store.tasks.find(task=>task.id===ui.selected?.id));return;}
  if(event.target.closest('#close-inspector')){ui.selected=null;render();}
}));
$('#inspector-content').addEventListener('submit',async event=>{
  if(event.target.id==='task-config-form'){event.preventDefault();const data=new FormData(event.target);try{await mutate(`/tasks/${encodeURIComponent(ui.selected.id)}`,{title:data.get('title'),depends_on:JSON.parse(data.get('depends_on')),mock:JSON.parse(data.get('mock'))},'PATCH');document.activeElement?.blur();inspectedSignature='';renderInspector();}catch(error){$('#task-config-error').textContent=error.message;say(error.message,true);}return;}
  if(event.target.id!=='agent-config-form')return;event.preventDefault();const form=event.target,data=new FormData(form);$('#config-error').textContent='';
  try {
    const current=store.agents.find(a=>a.id===ui.selected.id);const config={...current.config,runtime:'mock',model:data.get('model'),reasoning_effort:data.get('reasoning_effort'),master_prompt:data.get('master_prompt'),agents_md:data.get('agents_md'),skills:JSON.parse(data.get('skills')),mcp_servers:JSON.parse(data.get('mcp_servers')),permissions:{network:false,shell:false,write:false},resources:{max_parallel:Number(data.get('max_parallel')),timeout_seconds:Number(data.get('timeout_seconds')),memory_mb:Number(data.get('memory_mb'))},budget:{max_tokens:Number(data.get('max_tokens')),max_cost_usd:Number(data.get('max_cost_usd'))}};
    if(!Array.isArray(config.skills)||!Array.isArray(config.mcp_servers))throw new Error('Skills and MCP servers must be JSON arrays.');
    await mutate(`/agents/${encodeURIComponent(current.id)}`,{name:data.get('name'),config},'PATCH');inspectedSignature='';document.activeElement?.blur();renderInspector();say('Agent configuration saved. Mock execution only.');
  }catch(error){$('#config-error').textContent=error.message;say(error.message,true);}
});
$('#close-catalog').addEventListener('click',()=>$('#catalog-dialog').close());
$('#catalog-items').addEventListener('click',event=>{const button=event.target.closest('[data-edit-catalog]');if(!button)return;const item=(store.catalog[ui.catalogKind] || []).find(record=>record.id===button.dataset.editCatalog);$('#catalog-form [name=id]').value=item.id;$('#catalog-form [name=record]').value=JSON.stringify(item,null,2);});
$('#catalog-form').addEventListener('submit',async event=>{event.preventDefault();$('#catalog-error').textContent='';try{const data=new FormData(event.target),record=JSON.parse(data.get('record'));if(!record||typeof record!=='object'||Array.isArray(record))throw new Error('Record must be a JSON object.');await mutate('/catalog',{kind:ui.catalogKind,item:{...record,id:data.get('id')}});renderCatalog();}catch(error){$('#catalog-error').textContent=error.message;}});
$('#console-form').addEventListener('submit',event=>{event.preventDefault();const input=$('#console-input'),command=input.value.trim();input.value='';if(!command)return;ui.console.push(`> ${command}`);if(command==='clear')ui.console=[];else if(command==='help')ui.console.push('help — commands; status — local state; clear — clear output. No shell or model execution.');else if(command==='status')ui.console.push(`SIMULATION: ${store.agents.length} agents, ${store.sessions.length} sessions, ${store.tasks.length} tasks. Actual API spend $0.00.`);else ui.console.push('Unknown simulation command. Enter help.');renderDock();$('#dock-content').scrollTop=$('#dock-content').scrollHeight;});
$('#zoom-in').addEventListener('click',()=>zoom(1.2));$('#zoom-out').addEventListener('click',()=>zoom(1/1.2));$('#zoom-level').addEventListener('click',()=>{ui.viewport={x:30,y:30,scale:1};transform();});
$('#fit-view').addEventListener('click',()=>{ui.viewport=fitViewport(ui.positions,$('#graph-canvas').clientWidth,$('#graph-canvas').clientHeight);transform();});
$('#auto-layout').addEventListener('click',()=>{for(const entity of currentEntities())delete savedPositions[positionKey(entity.id)];savePositions();$('#graph-nodes').dataset.signature='';renderGraph();$('#fit-view').click();});
function savePositions(){try{localStorage.setItem('agentgraph.workspace.positions',JSON.stringify(savedPositions));}catch{/* optional */}}
const canvas=$('#graph-canvas');
canvas.addEventListener('wheel',event=>{event.preventDefault();zoom(event.deltaY<0?1.1:1/1.1,event.clientX,event.clientY);},{passive:false});
canvas.addEventListener('pointerdown',event=>{if(event.button!==0)return;const node=event.target.closest('.graph-node');if(event.target.closest('.minimap')||event.target.closest('#empty-canvas'))return;drag={pointerId:event.pointerId,id:node?.dataset.id,clientX:event.clientX,clientY:event.clientY,origin:node?{...ui.positions.get(node.dataset.id)}:{x:ui.viewport.x,y:ui.viewport.y},moved:false};canvas.setPointerCapture(event.pointerId);if(!node)canvas.classList.add('panning');});
canvas.addEventListener('pointermove',event=>{if(!drag)return;const dx=event.clientX-drag.clientX,dy=event.clientY-drag.clientY;if(Math.hypot(dx,dy)>3)drag.moved=true;if(drag.id){const position={x:drag.origin.x+dx/ui.viewport.scale,y:drag.origin.y+dy/ui.viewport.scale};ui.positions.set(drag.id,position);savedPositions[positionKey(drag.id)]=position;const node=[...$('#graph-nodes').children].find(node=>node.dataset.id===drag.id);if(node){node.style.left=`${position.x}px`;node.style.top=`${position.y}px`;}renderEdges();renderMinimap();}else{ui.viewport.x=drag.origin.x+dx;ui.viewport.y=drag.origin.y+dy;transform();}});
function finishDrag(event){if(!drag)return;const finished=drag;drag=null;canvas.classList.remove('panning');if(canvas.hasPointerCapture(finished.pointerId))canvas.releasePointerCapture(finished.pointerId);if(finished.id){if(!finished.moved&&event.type!=='pointercancel')selectEntity(ui.view,finished.id);savePositions();}}
canvas.addEventListener('pointerup',finishDrag);canvas.addEventListener('pointercancel',finishDrag);
canvas.addEventListener('keydown',event=>{if(event.key==='Enter'){const node=event.target.closest('.graph-node');if(node)selectEntity(ui.view,node.dataset.id);}if(event.key==='f'||event.key==='Home')$('#fit-view').click();if(event.key==='+')zoom(1.2);if(event.key==='-')zoom(1/1.2);});
$('#minimap').addEventListener('pointerdown',event=>{event.stopPropagation();if(!mapGeometry)return;const rect=event.currentTarget.getBoundingClientRect(),g=mapGeometry;const wx=((event.clientX-rect.left)*190/rect.width-g.offsetX)/g.scale+g.minX,wy=((event.clientY-rect.top)*110/rect.height-g.offsetY)/g.scale+g.minY;ui.viewport.x=canvas.clientWidth/2-wx*ui.viewport.scale;ui.viewport.y=canvas.clientHeight/2-wy*ui.viewport.scale;transform();});
window.addEventListener('resize',()=>transform());
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('dialog[open]')){ui.selected=null;render();}});
let stream;
async function start(){await bootstrap();await refresh();say('Local orchestration workspace ready · mock runtime');stream=new EventSource('/api/v1/events/stream');stream.addEventListener('state',()=>refresh());stream.onmessage=()=>refresh();stream.onopen=()=>{$('#connection-status').textContent='Local · live';};stream.onerror=()=>{$('#connection-status').textContent='Reconnecting…';};}
start().catch(error=>say(error.message,true));
setInterval(refresh,5000);
window.addEventListener('pagehide',()=>stream?.close());
