'use strict';
(() => {
const D=window.PopSeqExplorerData, S=D.studies, L=D.locs, N=D.nodes, root=D.root;
const $=s=>document.getElementById(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const normalize=s=>String(s??'').normalize('NFKC').toLocaleLowerCase().trim();
const words=s=>normalize(s).split(/\s+/).filter(Boolean), num=v=>Number(v).toLocaleString('en-US');
const current=document.querySelector('.atlas-explorer').dataset.view;
const lang=document.documentElement.lang.startsWith('zh')?'zh':'en';
const routes={map:'sampling.html',tree:'species-tree.html'};
const tr=(en,zh)=>lang==='en'?en:zh, title=s=>lang==='en'?s.t:s.z, common=s=>lang==='en'?s.c:s.cz, unit=s=>lang==='en'?s.u:s.uz;
const studyUrl=s=>'studies/'+encodeURIComponent(s.id)+'.html';
const link=(url,label)=>url?'<a '+(url.startsWith('studies/')?'':'target="_blank" rel="noopener noreferrer" ')+'href="'+esc(url)+'">'+esc(label)+'</a>':'';
const options=(id,list,selected)=>{$(id).innerHTML=list.map(([v,n])=>`<option value="${esc(v)}">${esc(n)}</option>`).join('');$(id).value=selected};
const stat=(n,label)=>`<div><b>${num(n)}</b><small>${esc(label)}</small></div>`;
const groupText=new Map(S.map(s=>[s.g,s.gz])),studyTerms=S.map(s=>normalize([s.id,s.t,s.z,s.c,s.cz,s.sp,s.g,s.gz,...s.doi].join(' ')));
const geoTerms=L.map(([si,src,p])=>normalize([p,studyTerms[si],D.sources[src][1]].join(' ')));
const coord=r=>r[3]!==null&&r[4]!==null, coordKey=r=>r[3]+','+r[4];
const fmtLL=(a,o)=>[Math.abs(a).toLocaleString('en-US',{maximumFractionDigits:5})+'°'+(a<0?'S':a>0?'N':''),Math.abs(o).toLocaleString('en-US',{maximumFractionDigits:5})+'°'+(o<0?'W':o>0?'E':'')].join(' · ');
const locality=r=>r[2]||tr('Coordinates only','仅有坐标');
const state={q:'',grp:'',status:'',study:null,branch:null,page:0,sel:L.findIndex(r=>S[r[0]].id==='PRJNA597660'&&coord(r)),z:1,x:0,y:0,coast:true};
let filtered=[],groups=[],screenPoints=[],pixel=null,frame=0,selectedLinks=[];
const path=new Path2D();
for(const ring of D.land){for(let i=0;i<ring.length;i++){const [x,y]=ring[i];if(i)path.lineTo(x,-y);else path.moveTo(x,-y)}path.closePath()}
function download(name,body,type='text/plain;charset=utf-8'){
 const u=URL.createObjectURL(new Blob([body],{type})),a=document.createElement('a');a.href=u;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),2000)
}
function tsvCell(v){if(v==null)return '';let s=String(v);if(typeof v==='string'&&/^[=+@-]/.test(s))s="'"+s;return /[\t\r\n"]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s}
function filterGeo(){
 const tokens=words(state.q);
 filtered=L.map((r,i)=>i).filter(i=>{
  const r=L[i],s=S[r[0]];
  return (state.study===null||state.study===r[0])&&(!state.branch||state.branch.ids.has(r[0]))&&(!state.grp||s.g===state.grp)&&(!state.status||(state.status==='point'&&coord(r))||(state.status==='local'&&!coord(r)))&&tokens.every(q=>geoTerms[i].includes(q))
 });
 if(!filtered.includes(state.sel))state.sel=filtered.find(i=>coord(L[i]))??filtered[0]??-1;
 const at=new Map();
 for(const i of filtered){const r=L[i];if(!coord(r))continue;const k=coordKey(r);if(!at.has(k))at.set(k,{a:r[3],o:r[4],key:k,ids:[],pop:false,ped:false});const p=at.get(k);p.ids.push(i);p.ped||=S[r[0]].ped;p.pop||=S[r[0]].pop}
 groups=[...at.values()];state.page=Math.min(state.page,Math.max(0,Math.ceil(filtered.length/8)-1));
 $('mapStats').innerHTML=stat(new Set(filtered.map(i=>L[i][0])).size,tr('Cohorts','队列'))+stat(groups.length,tr('Coordinate sites','坐标位置'))+stat(filtered.length,tr('Source rows','来源行'));
 const chips=[];
 if(state.study!==null)chips.push([S[state.study].id,'study']);if(state.branch)chips.push([tr('Cohorts linked to ','关联队列：')+state.branch.label,'branch']);
 $('geoScope').innerHTML=chips.map(([n,k])=>`<span class="scope">${esc(n)} <button type="button" data-clear="${k}" aria-label="${tr('Clear filter','移除筛选')}">×</button></span>`).join('');
 if(state.branch)$('geoScope').insertAdjacentHTML('beforeend','<p class="small-note">'+tr('Locations below belong to the selected cohorts. A multispecies cohort may not specify the species at each site.','以下为关联队列的采样地。多物种队列可能未指明各地点对应的具体物种。')+'</p>');
 $('emptyMap').hidden=groups.length>0;$('emptyMap').textContent=tr('No reported coordinates in this selection. See the locality list below.','当前筛选没有可绘制的坐标，可查看下方地名列表。');
 renderRecords();renderSite();drawSoon()
}
function renderRecords(){
 const start=state.page*8,limited=filtered.slice(start,start+8);
 $('geoCount').textContent=tr('One row per reported locality and source in a cohort.','按队列和来源列出已登记地点。');
 $('geoTable').innerHTML=limited.map(i=>{const r=L[i],s=S[r[0]],source=D.sources[r[1]];return `<tr class="${state.sel===i?'selected':''}" data-row="${i}"><td><button class="pickrow" type="button" data-record="${i}">${esc(locality(r))}</button></td><td>${coord(r)?esc(fmtLL(r[3],r[4])):tr('Locality only','仅地名')}</td><td>${esc(common(s))}<small class="subtext">${link(studyUrl(s),s.id)}</small></td><td>${num(r[5])}</td><td>${link(source[0],source[1].startsWith('ENA')?'ENA':tr('Author table','作者表格'))}</td></tr>`}).join('')||`<tr><td colspan="5" class="empty">${tr('No matching records. Change or reset the filters.','没有匹配记录，可以更改或重置筛选条件。')}</td></tr>`;
 $('geoPages').textContent=limited.length?`${num(start+1)}–${num(start+limited.length)} / ${num(filtered.length)}`:'0 / 0';
 $('geoPrev').disabled=state.page===0;$('geoNext').disabled=start+8>=filtered.length;$('saveGeo').disabled=!filtered.length
}
function renderSite(){
 const i=state.sel,box=$('siteDetail');
 if(i<0){box.innerHTML=`<h2>${tr('Site details','地点详情')}</h2><p class="small-note">${tr('No record selected.','当前没有选中记录。')}</p>`;return}
 const r=L[i],s=S[r[0]],source=D.sources[r[1]];
 selectedLinks=coord(r)?(groups.find(g=>g.key===coordKey(r))?.ids||[i]):[i];
 const opt=selectedLinks.length>1?`<label class="small-note">${tr('Records at these coordinates','该坐标的来源记录')} (${selectedLinks.length})<select class="site-select" id="siteRecord">${selectedLinks.map(k=>`<option value="${k}" ${k===i?'selected':''}>${esc(S[L[k][0]].id)} · ${esc(locality(L[k]))} · ${esc(D.sources[L[k][1]][1])}</option>`).join('')}</select></label>`:'';
 box.innerHTML=`<p class="section-label">${tr('Selected record','当前记录')}</p><h2>${esc(locality(r))}</h2><p class="coords">${coord(r)?esc(fmtLL(r[3],r[4])):tr('No coordinate pair reported','来源未给出完整经纬度')}</p>${opt}<p class="site-study-title">${esc(title(s))}</p><dl class="mini-facts"><dt>${tr('Cohort','队列')}</dt><dd>${link(studyUrl(s),s.id)}</dd><dt>${tr('Study taxa','队列类群')}</dt><dd><i>${esc(s.sp)}</i></dd><dt>${tr('Cohort size','队列规模')}</dt><dd>${num(s.n)} ${esc(unit(s))}</dd><dt>${tr('Source count','本行计数')}</dt><dd>${num(r[5])}</dd><dt>${tr('Evidence','依据')}</dt><dd>${link(source[0],source[1])}</dd></dl><div class="site-lists"><button type="button" class="plain" data-site="list">${tr('Show in locality list','在地理列表中查看')}</button>${coord(r)?'<button type="button" class="plain" data-site="locate">'+tr('Zoom to site','定位到样点')+'</button>':''}</div><div class="detail-actions"><button type="button" class="primary" data-site="cohort">${tr('Filter to cohort','只看该队列')}</button><button type="button" data-site="tree">${tr('Find in tree','在树中查找')}</button></div>`;
}
function selectRow(i,center=false,jump=true){
 if(!filtered.includes(i))return;state.sel=i;
 if(jump)state.page=Math.floor(filtered.indexOf(i)/8);
 const r=L[i];
 if(center&&coord(r)&&state.z>1){state.x=r[4];state.y=r[3];clampView()}
 renderRecords();renderSite();drawSoon()
}
function resetGeo(){
 Object.assign(state,{q:'',grp:'',status:'',study:null,branch:null,page:0,z:1,x:0,y:0});
 $('geoQuery').value='';$('geoGroup').value='';$('geoStatus').value='';filterGeo()
}
function clampView(){
 state.z=Math.max(1,Math.min(24,state.z));
 const clamp=(v,m)=>Math.min(m,Math.max(-m,v));
 state.x=clamp(state.x,180-180/state.z);state.y=clamp(state.y,90-90/state.z)
}
function drawSoon(){if(frame)return;frame=requestAnimationFrame(()=>{frame=0;drawMap()})}
function drawMap(){
 if(current!=='map')return;
 const cv=$('globe'),bb=cv.getBoundingClientRect(),w=bb.width,h=bb.height;if(w<5||h<5)return;
 const dpr=Math.min(2,window.devicePixelRatio||1);
 if(cv.width!==Math.round(w*dpr)||cv.height!==Math.round(h*dpr)){cv.width=Math.round(w*dpr);cv.height=Math.round(h*dpr)}
 const ctx=cv.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);
 const bg=ctx.createLinearGradient(0,0,w,h);bg.addColorStop(0,'#204b50');bg.addColorStop(.62,'#133b43');bg.addColorStop(1,'#102f39');ctx.fillStyle=bg;ctx.fillRect(0,0,w,h);
 const sx=w*state.z/360,sy=h*state.z/180,ox=w/2-state.x*sx,oy=h/2+state.y*sy;
 pixel={w,h,sx,sy,ox,oy};
 if(state.coast){ctx.save();ctx.translate(ox,oy);ctx.scale(sx,sy);ctx.fillStyle='#547773';ctx.fill(path,'evenodd');ctx.restore()}
 const step=state.z<2?30:state.z<5?15:state.z<10?5:2;
 ctx.strokeStyle='rgba(203,231,215,.17)';ctx.lineWidth=.65;ctx.beginPath();
 for(let v=-180;v<=180;v+=step){let x=ox+v*sx;if(x>0&&x<w){ctx.moveTo(x,0);ctx.lineTo(x,h)}}
 for(let v=-90;v<=90;v+=step){let y=oy-v*sy;if(y>0&&y<h){ctx.moveTo(0,y);ctx.lineTo(w,y)}}ctx.stroke();
 ctx.font='10px Arial, sans-serif';ctx.fillStyle='#c1d4cc';
 for(let v=-180;v<=180;v+=step*(step*sx<44?2:1)){let x=ox+v*sx;if(x>12&&x<w-38){ctx.fillText(Math.abs(v)+'°'+(v<0?'W':v>0?'E':''),x+2,h-5)}}
 for(let v=-90;v<=90;v+=step){let y=oy-v*sy;if(y>12&&y<h-21)ctx.fillText(Math.abs(v)+'°'+(v<0?'S':v>0?'N':''),4,y-3)}
 screenPoints=[];const active=state.sel>=0&&coord(L[state.sel])?coordKey(L[state.sel]):'';
 let focus;
 for(const s of groups){const x=ox+s.o*sx,y=oy-s.a*sy;if(x<0||x>w||y<0||y>h)continue;screenPoints.push([x,y,s]);
    if(s.key===active)focus=[x,y];
    const radius=state.z<2?2.15:state.z<5?3.1:4;
    ctx.beginPath();ctx.fillStyle=s.pop&&s.ped?'#cadbff':s.ped?'#ffa58d':'#f5cc72';
    if(s.ped&&!s.pop){ctx.moveTo(x,y-radius*1.45);ctx.lineTo(x+radius*1.45,y);ctx.lineTo(x,y+radius*1.45);ctx.lineTo(x-radius*1.45,y);ctx.closePath()}else ctx.arc(x,y,radius,0,2*Math.PI);
    ctx.fill();ctx.lineWidth=.48;ctx.strokeStyle='#3d514e';ctx.stroke()
 }
 if(focus){let [x,y]=focus;ctx.beginPath();ctx.arc(x,y,8,0,2*Math.PI);ctx.strokeStyle='#fff';ctx.lineWidth=1.5;ctx.stroke();ctx.fillStyle='#fff';ctx.beginPath();ctx.arc(x,y,2.5,0,2*Math.PI);ctx.fill()}
 $('zoomIn').disabled=state.z>=24;$('zoomOut').disabled=state.z<=1
}
function zoom(f,px,py){
 if(!pixel)return;const {w,h,ox,oy,sx,sy}=pixel;
 px=px??w/2;py=py??h/2;
 const lon=(px-ox)/sx,lat=(oy-py)/sy,z=Math.max(1,Math.min(24,state.z*f));
 state.x=lon-(px-w/2)/(w*z/360);state.y=lat+(py-h/2)/(h*z/180);state.z=z;clampView();drawSoon()
}
function nearest(x,y){let best=null,m=100;for(const [cx,cy,g] of screenPoints){const d=(cx-x)**2+(cy-y)**2;if(d<m){m=d;best=g}}return best}
let drag=null;const map=$('globe'),hint=$('mapHint');
map.addEventListener('pointerdown',ev=>{if(!pixel)return;drag={px:ev.clientX,py:ev.clientY,x:state.x,y:state.y,moved:false};map.setPointerCapture(ev.pointerId);hint.style.display='none'});
map.addEventListener('pointermove',ev=>{
 if(!pixel)return;const bb=map.getBoundingClientRect(),x=ev.clientX-bb.left,y=ev.clientY-bb.top;
 if(drag){const dx=ev.clientX-drag.px,dy=ev.clientY-drag.py;if(Math.hypot(dx,dy)>3)drag.moved=true;if(drag.moved){state.x=drag.x-dx/pixel.sx;state.y=drag.y+dy/pixel.sy;clampView();drawSoon()}return}
 const g=nearest(x,y);map.style.cursor=g?'pointer':state.z>1?'grab':'crosshair';
 if(!g){hint.style.display='none';return}
 hint.textContent=locality(L[g.ids[0]])+' · '+fmtLL(g.a,g.o);hint.style.display='block';hint.style.left=Math.max(4,Math.min(pixel.w-hint.offsetWidth-4,x+10))+'px';hint.style.top=(y<34?y+12:y-31)+'px'
});
map.addEventListener('pointerup',ev=>{if(!drag)return;const moved=drag.moved;drag=null;if(moved)return;const b=map.getBoundingClientRect(),p=nearest(ev.clientX-b.left,ev.clientY-b.top);if(p){selectRow(p.ids[0]);if(innerWidth<731)$('siteDetail').scrollIntoView({block:'nearest'})}});
map.addEventListener('pointercancel',()=>{drag=null});map.addEventListener('pointerleave',()=>{hint.style.display='none'});
map.addEventListener('wheel',ev=>{if(!ev.ctrlKey)return;ev.preventDefault();const b=map.getBoundingClientRect();zoom(ev.deltaY<0?1.4:1/1.4,ev.clientX-b.left,ev.clientY-b.top)},{passive:false});
map.addEventListener('keydown',ev=>{if(ev.key==='+'||ev.key==='=')zoom(1.5);else if(ev.key==='-')zoom(1/1.5);else if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(ev.key)){ev.preventDefault();state.x+=(ev.key==='ArrowRight'?1:ev.key==='ArrowLeft'?-1:0)*25/state.z;state.y+=(ev.key==='ArrowUp'?1:ev.key==='ArrowDown'?-1:0)*18/state.z;clampView();drawSoon()}});
$('zoomIn').onclick=()=>zoom(1.7);
$('zoomOut').onclick=()=>zoom(1/1.7);$('world').onclick=()=>{state.x=state.y=0;state.z=1;drawSoon()};$('coasts').onchange=e=>{state.coast=e.target.checked;drawSoon()};
new ResizeObserver(drawSoon).observe($('mapStage'));
$('geoQuery').oninput=e=>{state.q=e.target.value;state.page=0;filterGeo()};$('geoGroup').onchange=e=>{state.grp=e.target.value;state.page=0;filterGeo()};$('geoStatus').onchange=e=>{state.status=e.target.value;state.page=0;filterGeo()};$('geoReset').onclick=resetGeo;
$('geoPrev').onclick=()=>{if(state.page)state.page--;renderRecords()};$('geoNext').onclick=()=>{if((state.page+1)*8<filtered.length)state.page++;renderRecords()};
$('geoTable').onclick=e=>{const b=e.target.closest('[data-record]');if(b){selectRow(+b.dataset.record,true);if(innerWidth<731)$('siteDetail').scrollIntoView({block:'start'})}};
$('geoScope').onclick=e=>{const b=e.target.closest('[data-clear]');if(!b)return;state[b.dataset.clear]=null;state.page=0;filterGeo()};
$('siteDetail').onchange=e=>{if(e.target.id==='siteRecord')selectRow(+e.target.value)};
$('siteDetail').onclick=e=>{const b=e.target.closest('[data-site]');if(!b||state.sel<0)return;const si=L[state.sel][0];if(b.dataset.site==='tree')openStudyInTree(si);else if(b.dataset.site==='list'){selectRow(state.sel);$('locationList').scrollIntoView({block:'start'});$('geoTable').querySelector('.selected button')?.focus({preventScroll:true})}else if(b.dataset.site==='locate'&&coord(L[state.sel])){state.z=6;state.x=L[state.sel][4];state.y=L[state.sel][3];clampView();drawSoon()}else{state.study=si;state.page=0;filterGeo()}};
$('saveGeo').onclick=()=>{const rows=[['dataset','study_taxa','reported_locality','latitude','longitude','source_count','source_table','source_url'],...filtered.map(i=>{let [si,src,p,a,o,n]=L[i];return [S[si].id,S[si].sp,p,a,o,n,D.sources[src][1],D.sources[src][0]]})];download('popseq-sampling-localities.tsv','\ufeff'+rows.map(row=>row.map(tsvCell).join('\t')).join('\r\n')+'\r\n','text/tab-separated-values;charset=utf-8')};
const parents={},namesZh={Eukaryota:'真核生物',Metazoa:'动物',Chloroplastida:'绿色植物',Viridiplantae:'绿色植物',Bilateria:'两侧对称动物',Spermatophyta:'种子植物',Mesangiospermae:'核心被子植物',Protostomia:'原口动物',Deuterostomia:'后口动物',Chordata:'脊索动物',Vertebrata:'脊椎动物',Mammalia:'哺乳类',Aves:'鸟类',Insecta:'昆虫',Rodentia:'啮齿目',Primates:'灵长目',Carnivora:'食肉目',Poaceae:'禾本科',Fabaceae:'豆科',Rosaceae:'蔷薇科',Pinaceae:'松科',Brassicaceae:'十字花科',Fagaceae:'壳斗科',Solanaceae:'茄科',Actinopterygii:'辐鳍鱼类',Tetrapoda:'四足类',Arthropoda:'节肢动物',Asteraceae:'菊科',Cucurbitaceae:'葫芦科'};
const namesEn={Eukaryota:'Eukaryotes',Metazoa:'Animals',Chloroplastida:'Green plants',Spermatophyta:'Seed plants',Bilateria:'Bilaterians',Mesangiospermae:'Core angiosperms',Deuterostomia:'Deuterostomes',Protostomia:'Protostomes',Mammalia:'Mammals',Aves:'Birds',Insecta:'Insects',Primates:'Primates'};
const rankZh={'class':'纲','order':'目','genus':'属','species':'种','family':'科','kingdom':'界','subkingdom':'亚界','superclass':'总纲','superorder':'总目','suborder':'亚目','subfamily':'亚科','subclass':'亚纲','superfamily':'总科','subphylum':'亚门','infraclass':'下纲','phylum':'门','division':'门','domain':'域','tribe':'族','subtribe':'亚族','subgenus':'亚属','clade':'演化支','no rank':'演化支','series':'系','section':'组','cohort':'群'};
const labelNode=id=>{const n=N[id];return (lang==='zh'?namesZh[n.name]:namesEn[n.name])||n.name};
const rankText=n=>lang==='zh'?(rankZh[n.rank]||n.rank):(n.rank==='no rank'?'clade':n.rank);
for(const [id,n] of Object.entries(N))for(const c of n.kids)parents[c]=id;
const studyAnchors=S.map(()=>[]);
for(const [id,n] of Object.entries(N))for(const [idx,role] of Object.entries(n.a))studyAnchors[+idx].push([id,role]);
const T={scope:'study',sel:root,open:new Set(),q:'',page:0,qPage:0,pendingOpen:false}, descendants={},descSpecies={}, nodeTerms={};
function seedOpen(){
 T.open=new Set([root]);
 for(const c of N[root].kids){T.open.add(c);for(const k of N[c].kids)T.open.add(k)}
}
function setInclude(map,si,role){if(!map.has(si)||role<map.get(si))map.set(si,role)}
function allowed(role){return role===1||T.scope==='both'}
function crawl(id){
 const n=N[id],m=new Map();let count=0;
 for(const [s,role] of Object.entries(n.a))if(allowed(role))setInclude(m,+s,role);
 if(n.rank==='species'&&m.size)count++;
 for(const c of n.kids){const child=crawl(c);for(const [s,role] of child)setInclude(m,s,role);count+=descSpecies[c]}
 descendants[id]=m;descSpecies[id]=count;return m
}
function rebuildSearch(){
 for(const [id,n] of Object.entries(N)){
  let extra=[];
  for(const [si,role] of Object.entries(n.a)){
   if(role===1&&studyAnchors[+si].filter(e=>e[1]===1&&N[e[0]].rank==='species').length===1)extra.push(S[+si].c,S[+si].cz)
  }
  nodeTerms[id]=normalize([n.name,namesZh[n.name]||'',namesEn[n.name]||'',...(n.aliases||[]),...extra].join(' '))
 }
}
function lineage(id){const a=[];while(id&&N[id]){a.unshift(id);id=parents[id]}return a}
const pendingRef=i=>'u'+i;
function pmapping(a){return new Map(Object.entries(a).filter(([,r])=>allowed(r)).map(([k,v])=>[+k,v]))}
function outside(){
 const m=new Map();
 for(const n of D.pending)for(const [si,role] of pmapping(n.a))setInclude(m,si,role);
 for(let i=0;i<S.length;i++)if(!descendants[root].has(i))setInclude(m,i,3);
 return m
}
function selectionSet(id){
 if(id==='outside')return outside();if(id.startsWith('u'))return pmapping(D.pending[+id.slice(1)].a);
 if(id.startsWith('s'))return new Map([[+id.slice(1),3]]);return descendants[id]
}
function selectedLabel(id){
 if(id==='outside')return tr('Unplaced records','未定位记录');if(id.startsWith('u'))return D.pending[+id.slice(1)].name;
 if(id.startsWith('s'))return S[+id.slice(1)].id;return labelNode(id)
}
function chooseNode(id,expand=true){
 T.sel=id;T.page=0;T.q='';T.qPage=0;$('taxQuery').value='';
 if(N[id]){
  for(const a of lineage(id).slice(0,-1))T.open.add(a);
  if(expand&&N[id].kids.length)T.open.add(id);
  T.pendingOpen=false;
 }else if(id.startsWith('u')||id==='outside'){T.pendingOpen=true}
 paintTree();
 if(innerWidth<731)$('cladeDetail').scrollIntoView({block:'start'});
 if(N[id])requestAnimationFrame(()=>{const li=$('branches').querySelector('[data-row-id="'+id+'"]'),box=$('branches');if(!li)return;const a=li.getBoundingClientRect(),b=box.getBoundingClientRect();if(a.top<b.top||a.bottom>b.bottom){box.scrollTop+=a.top-b.top-30}})
}
function treeRows(id){
 const n=N[id],children=n.kids.filter(c=>descendants[c].size);if(!descendants[id].size)return '';
 const open=T.open.has(id),active=T.sel===id;
 const nm=labelNode(id),latin=nm!==n.name?' <small class="rank">'+esc(n.name)+'</small>':'';
 const label=n.rank==='species'||n.rank==='genus'?'<em>'+esc(nm)+'</em>':esc(nm);
 let twist=children.length?`<button type="button" class="twist" aria-label="${esc((open?tr('Collapse ','收起 '):tr('Expand ','展开 '))+nm)}" aria-expanded="${open}" data-expand="${id}">${open?'−':'+'}</button>`:'<span aria-hidden="true" class="leafdot">•</span>';
 return `<li><div data-row-id="${id}" class="branchrow${active?' active':''}">${twist}<button class="nodename" data-node="${id}" type="button" aria-pressed="${active}">${label}${latin}</button><span class="rank">${esc(rankText(n))}</span><span class="node-count" title="${tr('Unique cohorts','去重队列')}">${num(descendants[id].size)}</span></div>${children.length&&open?'<ul>'+children.map(treeRows).join('')+'</ul>':''}</li>`
}
function pendingItems(){
 return D.pending.map((n,i)=>[pendingRef(i),n.name,pmapping(n.a).size,n.reason==='unplaced'?tr('Unplaced in synthesis','综合树未定位'):tr('Name unresolved','名称待核实')]).filter(r=>r[2]>0)
}
function searchItems(q){
 let need=words(q),hits=[];
 const test=s=>need.every(w=>s.includes(w));
 for(const [id,n] of Object.entries(N))if(descendants[id].size&&test(nodeTerms[id]))hits.push([id,n.name,descendants[id].size,rankText(n)]);
 for(const row of pendingItems())if(test(normalize(row[1])))hits.push(row);
 hits.sort((a,b)=>Number(normalize(b[1])===normalize(q))-Number(normalize(a[1])===normalize(q))||a[1].localeCompare(b[1]));
 S.forEach((s,i)=>{if(test(studyTerms[i]))hits.push(['s'+i,s.id+' · '+common(s),1,tr('Cohort','队列')])});
 return hits
}
function resultList(entries){
 const size=24;T.qPage=Math.max(0,Math.min(T.qPage,Math.ceil(entries.length/size)-1));
 const slice=entries.slice(T.qPage*size,(T.qPage+1)*size);
 return (slice.length?'<div class="match-list">'+slice.map(([id,name,count,detail])=>`<button type="button" data-node="${id}"><span class="result-name">${esc(name)} <small class="rank">${esc(detail)}</small></span><span class="node-count">${count}</span></button>`).join('')+'</div>':'<p class="empty">'+tr('No matching names or cohorts.','没有匹配的名称或队列。')+'</p>')+
 (entries.length>size?`<div class="explorer-pager"><small>${T.qPage+1} / ${Math.ceil(entries.length/size)}</small><div><button data-query-page="-1" ${T.qPage===0?'disabled':''}>${tr('Previous','上一页')}</button><button data-query-page="1" ${(T.qPage+1)*size>=entries.length?'disabled':''}>${tr('Next','下一页')}</button></div></div>`:'')
}
function paintBranches(){
 const searching=!!T.q.trim();
 $('treeHead').textContent=searching?tr('Search results','搜索结果'):T.pendingOpen?tr('Unplaced records','未定位记录'):tr('Explore clades','浏览演化支');
 if(searching){$('branches').innerHTML=resultList(searchItems(T.q))}
 else if(T.pendingOpen){
   let un=pendingItems().sort((a,b)=>a[1].localeCompare(b[1]));
   let named=new Set();for(const n of D.pending)for(const [si] of pmapping(n.a))named.add(si);
   for(let i=0;i<S.length;i++)if(!descendants[root].has(i)&&!named.has(i))un.push(['s'+i,S[i].id+' · '+common(S[i]),1,tr('Unplaced cohort','未定位队列')]);
   $('branches').innerHTML='<p class="small-note">'+tr('These names or cohorts could not be placed unambiguously in this reference tree. Select one to inspect its source.','这些名称或队列无法可靠放入这棵参考树。点选后可查看原始研究。')+'</p>'+resultList(un)
 }else $('branches').innerHTML='<ul class="branch-tree">'+treeRows(root)+'</ul>';
 $('pendingTools').innerHTML=`<div class="tree-bottom"><button class="secondary" data-tree-mode="tree">${tr('Tree root','回到树根')}</button><button class="secondary" data-tree-mode="pending">${tr('Unplaced records','未定位记录')}</button><small class="rank">${tr('Right-hand counts are unique cohorts.','节点右侧数字为去重队列数。')}</small></div>`
}
function renderStudies(){
 const id=T.sel,n=N[id],isCohort=id.startsWith('s'),selected=selectionSet(id);
 const dose=new Set(),ordered=[...selected].sort(([a,ra],[b,rb])=>ra-rb||S[a].id.localeCompare(S[b].id));
 for(const [si] of ordered)for(const d of S[si].doi)dose.add(d);
 const path=n?lineage(id):[];
 let crumbs=path.slice(0,-1).map(x=>`<button type="button" data-node="${x}">${esc(labelNode(x))}</button>`).join(' / ');
 if(!crumbs)crumbs=esc(n?tr('Open Tree of Life','Open Tree of Life 参考树'):tr('Catalogue index','目录索引'));
 const notes=n?(id===root?tr('Studies are counted once within the selected branch.','同一队列在所选分支范围内仅计一次。'):tr('Includes cohorts linked to this node or its descendants.','包括直接关联此节点或其后代节点的队列。')):id==='outside'?tr('These cohorts have an unresolved name or no placement at the current evidence setting.','这些队列含有未定位的名称，或在当前依据设置下没有树上归属。'):isCohort?tr('Original cohort and associated publications.','原始队列与关联论文。'):tr('Names are listed outside the tree when placement is uncertain.','未能确定树上位置的名称在树外列示。');
 const geoIndices=new Set(L.map(r=>r[0])),geoN=ordered.filter(([i])=>geoIndices.has(i)).length;
 let anchors='';
 if(isCohort){
   const si=+id.slice(1),aa=studyAnchors[si].filter(([,r])=>allowed(r));
   anchors=aa.length?'<div class="crumbs" style="margin:.65rem 0 0">'+aa.slice(0,12).map(([x])=>`<button data-node="${x}">${esc(N[x].name)}</button>`).join(' · ')+(aa.length>12?' …':'')+'</div>':''
 }
 $('cladeDetail').innerHTML=`<div class="clade-header"><div class="crumbs">${crumbs}</div><h2>${esc(selectedLabel(id))}</h2><p><b>${num(ordered.length)}</b> ${tr('cohorts','个队列')} · <b>${num(dose.size)}</b> ${tr('publication DOIs','个论文 DOI')}${n?' · '+esc(rankText(n)):''}</p><p>${notes}</p>${anchors}<div class="detail-actions"><button type="button" class="mobile-return plain" data-return-tree>${tr('Back to branches','回到树上')}</button>${geoN?`<button type="button" class="secondary" data-tree-map> ${tr('Linked sampling cohorts','查看关联队列采样地')} (${geoN})</button>`:''}${n?link('https://tree.opentreeoflife.org/opentree/argus/'+encodeURIComponent(D.version)+'@ott'+id,tr('Reference node','参考树节点')):''}</div></div>`;
 const start=T.page*5;
 $('studyList').innerHTML=ordered.slice(start,start+5).map(([si,role])=>{
   let s=S[si];let evidence=role===2?tr('Archive-listed taxon','归档列名'):role===1?tr('Study-listed taxon','研究列名'):tr('Catalogue record','目录记录');
   return `<article class="studyitem"><div class="meta">${esc(s.id)} · ${evidence}</div><h3>${esc(title(s))}</h3><div class="meta"><i>${esc(s.sp)}</i> · ${num(s.n)} ${esc(unit(s))} ${tr('(cohort)','（队列规模）')}</div>${s.depth?'<div class="subtext">'+tr('Depth · ','深度 · ')+esc(lang==='en'?s.depth:s.depthZh)+'</div>':''}${s.reference?'<div class="subtext">'+tr('Reference · ','参考组装 · ')+esc(lang==='en'?s.reference:s.refZh)+'</div>':''}<div class="links">${link(studyUrl(s),tr('Study record','研究详情'))} ${link(s.url,tr('Data archive','数据归档'))}</div>${s.doi.length?`<details><summary>${tr('Publications','论文')} (${s.doi.length})</summary>${s.doi.map(d=>link('https://doi.org/'+d,D.articles[d]||d)).join('')}</details>`:''}</article>`
 }).join('')||'<p class="empty">'+tr('No associated cohorts at this evidence level.','当前证据层级无关联队列。')+'</p>';
 $('studyPages').textContent=ordered.length?`${start+1}–${Math.min(start+5,ordered.length)} / ${num(ordered.length)}`:'0 / 0';
 $('studyPrev').disabled=!T.page;$('studyNext').disabled=start+5>=ordered.length;
}
function paintTree(){if(current!=='tree')return;
 $('treeStats').innerHTML=stat(descSpecies[root],tr('Placed species','树上物种'))+stat(descendants[root].size,tr('Linked cohorts','关联队列'));
 paintBranches();renderStudies()
}
function resetTree(){
 T.sel=root;T.q='';T.page=T.qPage=0;T.pendingOpen=false;seedOpen();$('taxQuery').value='';paintTree()
}
function openStudyInTree(si){
 navigate('tree', {cohort:S[si].id, scope:T.scope==='both'?'both':''});
}
$('taxQuery').oninput=e=>{T.q=e.target.value;T.qPage=0;paintBranches();$('branches').scrollTop=0};
$('taxScope').onchange=e=>{T.scope=e.target.value;crawl(root);if(N[T.sel]&&!descendants[T.sel].size)T.sel=root;T.page=T.qPage=0;paintTree()};
$('treeReset').onclick=()=>{T.scope='study';$('taxScope').value=T.scope;crawl(root);resetTree()};
$('branches').onclick=e=>{const x=e.target.closest('button');if(!x)return;
 if(x.dataset.expand){const id=x.dataset.expand;if(T.open.has(id))T.open.delete(id);else T.open.add(id);paintBranches()}
 else if(x.dataset.node)chooseNode(x.dataset.node);
 else if(x.dataset.queryPage){T.qPage+=+x.dataset.queryPage;paintBranches();$('branches').scrollTop=0}
};
$('pendingTools').onclick=e=>{const b=e.target.closest('[data-tree-mode]');if(!b)return;if(b.dataset.treeMode==='tree')resetTree();else{T.q='';$('taxQuery').value='';T.qPage=0;chooseNode('outside')}};
$('cladeDetail').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.hasAttribute('data-return-tree')){$('branches').scrollIntoView({block:'start'});$('branches').querySelector('.active button')?.focus({preventScroll:true})}else if(b.dataset.node)chooseNode(b.dataset.node);else if(b.hasAttribute('data-tree-map')){
 navigate('map', branchParams(T.sel,T.scope));

}};
$('studyPrev').onclick=()=>{if(T.page)T.page--;renderStudies()};$('studyNext').onclick=()=>{if((T.page+1)*5<selectionSet(T.sel).size)T.page++;renderStudies()};
$('saveTree').onclick=()=>download('popseq-'+D.version+'-induced-tree.nwk',D.newick+'\n');
function navigate(view, values){
 const params=new URLSearchParams();
 for(const [k,v] of Object.entries(values)) if(v!==''&&v!=null) params.set(k,v);
 const query=params.toString();
 location.assign(routes[view]+(query?'?'+query:''));
}
function branchParams(id,scope){
 const params={scope:scope==='both'?'both':''};
 if(id.startsWith('s'))params.cohort=S[+id.slice(1)].id;
 else if(id.startsWith('u')){
    const p=D.pending[+id.slice(1)];params.unplaced=p.name;params.reason=p.reason;
 }else params.branch=id;
 return params
}
function readBranch(params) {
 if(params.has('unplaced')){
    const ix=D.pending.findIndex(n=>n.name===params.get('unplaced')&&(!params.has('reason')||n.reason===params.get('reason')));
    return ix<0?null:'u'+ix
 }
 const id=params.get('branch');
 return id==='outside'||Object.hasOwn(N,id)?id:null
}
function bounded(value,fallback,min,max) {
 if(value===null||value==='')return fallback;
 const n=Number(value); return Number.isFinite(n)?Math.max(min,Math.min(max,n)):fallback
}
function readRoute(){
 const p=new URLSearchParams(location.search);
 const si=S.findIndex(s=>s.id===p.get('cohort'));
 T.scope=p.get('scope')==='both'?'both':'study';seedOpen();rebuildSearch();crawl(root);
 const id=readBranch(p);
 if(current==='map'){
    state.study=si<0?null:si;
    if(id&&selectionSet(id).size)state.branch={key:id,scope:T.scope,ids:new Set(selectionSet(id).keys()),label:selectedLabel(id)};
    state.q=(p.get('q')||'').slice(0,800);
    state.grp=groupText.has(p.get('group'))?p.get('group'):'';
    state.status=['local','point'].includes(p.get('status'))?p.get('status'):'';
    state.coast=p.get('land')!=='0';
    state.x=bounded(p.get('lon'),0,-180,180);state.y=bounded(p.get('lat'),0,-90,90);
    state.z=bounded(p.get('zoom'),1,1,24);clampView();
    state.page=Math.floor(bounded(p.get('page'),1,1,L.length+1))-1;
    state.sel=Math.floor(bounded(p.get('row'),state.sel,0,L.length-1));
    $('geoQuery').value=state.q;$('coasts').checked=state.coast
 }else{
    T.q=(p.get('q')||'').slice(0,800);$('taxQuery').value=T.q;
    if(si>=0){
      const links=studyAnchors[si].filter(([,r])=>allowed(r));
      T.sel=links.length===1?links[0][0]:'s'+si;
      if(p.get('record')==='1')T.sel='s'+si
    }else if(id&&selectionSet(id).size)T.sel=id;
    if(N[T.sel])for(const ancestor of lineage(T.sel))T.open.add(ancestor);
    if(p.has('open'))T.open=new Set((p.get('open')||'').split(',').filter(n=>Object.hasOwn(N,n)));
    T.pendingOpen=T.sel==='outside'||T.sel.startsWith('u');
    const pages=Math.max(1,Math.ceil(selectionSet(T.sel).size/5));
    T.page=Math.floor(bounded(p.get('page'),1,1,pages))-1;
    T.qPage=Math.floor(bounded(p.get('resultPage'),1,1,5000))-1
 }
}
function pageParams(){
 const p=new URLSearchParams();
 function add(k,v){if(v!==null&&v!==undefined&&v!=='')p.set(k,String(v))}
 if(current==='map'){
    if(state.study!==null)add('cohort',S[state.study].id);
    if(state.branch)for(const [k,v] of Object.entries(branchParams(state.branch.key,state.branch.scope)))add(k,v);
    add('q',state.q);add('group',state.grp);add('status',state.status);
    if(!state.coast)add('land',0);
    if(state.z!==1){add('zoom',+state.z.toFixed(3));add('lon',+state.x.toFixed(5));add('lat',+state.y.toFixed(5))}
    if(state.sel>=0)add('row',state.sel);if(state.page)add('page',state.page+1);
 }else{
    if(T.sel!==root){for(const [k,v] of Object.entries(branchParams(T.sel,T.scope)))add(k,v);if(T.sel.startsWith('s'))add('record',1)}
    else if(T.scope==='both')add('scope','both');
    add('q',T.q);if(T.page)add('page',T.page+1);if(T.qPage)add('resultPage',T.qPage+1);
    p.set('open',[...T.open].join(','))
 }
 return p.toString()
}
function language(){
 const next=lang;
 for(const el of document.querySelectorAll('.atlas-explorer [data-en][data-zh]'))el.textContent=el.dataset[next];
 const ph=tr('Search locality, species or accession','检索地名、物种或项目编号'),taxPh=tr('Search a species, clade or study','检索物种、演化支或研究');
 $('geoQuery').placeholder=ph;$('geoQuery').setAttribute('aria-label',ph);$('taxQuery').placeholder=taxPh;$('taxQuery').setAttribute('aria-label',taxPh);
 $('geoGroup').setAttribute('aria-label',tr('Taxonomic group','分类组'));$('geoStatus').setAttribute('aria-label',tr('Coordinate availability','坐标可用性'));$('taxScope').setAttribute('aria-label',tr('Taxon evidence','物种依据'));
 $('globe').setAttribute('aria-label',tr('Reported coordinates. Use plus and minus to zoom, arrow keys to pan, or select a record in the table.','来源报告的坐标。可用加减号缩放、方向键平移，也可从地理列表选择。'));
 for(const [id,a,b] of [['zoomIn','Zoom in','放大'],['zoomOut','Zoom out','缩小'],['world','World extent','显示全球']]){$(id).setAttribute('aria-label',tr(a,b));$(id).title=tr(a,b)}
 options('geoGroup',[['',tr('All taxonomic groups','全部分类组')],...[...groupText].sort((a,b)=>a[0].localeCompare(b[0])).map(([v,z])=>[v,next==='en'?v:z])],state.grp);
 options('geoStatus',[['',tr('All location records','全部地理记录')],['point',tr('With coordinates','有坐标')],['local',tr('Locality only','仅地名')]],state.status);
 options('taxScope',[['study',tr('Study-listed names','仅研究列名')],['both',tr('Study + archive names','研究与归档列名')]],T.scope);
 $('methodsText').innerHTML='<p>'+tr('The map uses physical land and ocean from Natural Earth (1:110m, public domain). No political boundary layer is included. Turn off “Show land” for a coordinate-only view. The table keeps the original geographic precision and source count.','地图仅采用 Natural Earth 1:1.1 亿自然陆地图层，使用公共领域数据。关闭“显示陆地”可仅查看经纬网与样点。列表保留来源的地名、坐标与计数。')+' '+link('https://www.naturalearthdata.com/downloads/110m-physical-vectors/110m-land/',tr('Land dataset','陆地数据'))+'</p><p>'+tr('The tree is an induced cladogram from Open Tree of Life '+D.version+' (OTT '+D.ott+'). Exact species or genus names and unambiguous synonyms are linked to the catalogue. Subspecies roll up to the species level; unnamed and some single-child branches are condensed. Branch length does not encode time or genetic distance. Archive-only associations may extend beyond the paper’s analysis.','树来自 Open Tree of Life '+D.version+'（OTT '+D.ott+'）的诱导分支图。精确匹配种名、属名和唯一同物异名，亚种归到种级。界面折叠未命名和部分单子节点分支，枝长不表示时间或遗传距离。仅归档列名可能超出论文分析范围。')+' '+link('https://tree.opentreeoflife.org/about/synthesis-release',tr('Synthesis source','参考树来源'))+'</p><p>'+tr('Study records open in this catalogue. Archive and publication links open the original sources.','研究详情在本目录内打开；数据归档与论文链接指向原始来源。')+'</p>';
 $('mapView').hidden=current!=='map';$('treeView').hidden=current!=='tree';
 if(current==='map')filterGeo();else paintTree()
}
const languageLink=document.querySelector('header .lang-link');
const alternate=languageLink.getAttribute('href');
function updateLanguageLink(){
 const params=pageParams();
 languageLink.setAttribute('href',alternate+(params?'?'+params:''))
}
for(const event of ['pointerenter','focus','click','contextmenu'])languageLink.addEventListener(event,updateLanguageLink);
readRoute();language();updateLanguageLink();
})();
