'use strict';
const field=id=>document.getElementById(id);
const today=new Date();today.setMinutes(today.getMinutes()-today.getTimezoneOffset());field('day').value=today.toISOString().slice(0,10);
function render(data){
 const s=data.summary;field('trial-summary').textContent=`${s.days_recorded} day(s) recorded · ${s.effort_minutes} minutes of effort · Changed an action: ${s.changed_action_counts.yes} yes, ${s.changed_action_counts.no} no, ${s.changed_action_counts.unsure} unsure.`;
 field('trial-entries').replaceChildren();
 for(const entry of data.entries){const article=document.createElement('article');article.className='note-row';const title=document.createElement('h3');title.textContent=entry.day;article.append(title);for(const text of [`Effort: ${entry.effort_minutes} minutes. Changed an action: ${entry.changed_action}.`,`Problems: ${entry.problems||'None recorded.'}`,`Missed help: ${entry.missed_opportunities||'None recorded.'}`]){const p=document.createElement('p');p.textContent=text;article.append(p);}const edit=document.createElement('button');edit.type='button';edit.textContent='Edit this day';edit.onclick=()=>{field('day').value=entry.day;field('effort').value=entry.effort_minutes;field('changed').value=entry.changed_action;field('problems').value=entry.problems;field('missed').value=entry.missed_opportunities;field('trial-status').textContent='Editing '+entry.day;};article.append(edit);field('trial-entries').append(article);}
}
async function request(body){const response=await fetch('/api/trial',body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});const data=await response.json();if(!response.ok)throw Error(data.error||'Could not save check-in.');return data;}
field('trial-form').onsubmit=async event=>{event.preventDefault();const button=event.submitter;button.disabled=true;field('trial-status').textContent='Saving…';try{render(await request({day:field('day').value,effort_minutes:Number(field('effort').value),changed_action:field('changed').value,problems:field('problems').value,missed_opportunities:field('missed').value}));field('trial-status').textContent='Check-in saved.';}catch(error){field('trial-status').textContent=error.message;}finally{button.disabled=false;}};
request().then(render).catch(error=>{field('trial-status').textContent=error.message;});

// Morning outcomes: what actually happened, kept as history for later pattern counting.
field('morning-day').value=today.toISOString().slice(0,10);
async function outcomes(body){const response=await fetch('/api/outcomes',body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});const data=await response.json();if(!response.ok)throw Error(data.error||'Could not save this morning.');return data;}
function renderMornings(data){
 const select=field('morning-suggestion'),chosen=select.value;select.replaceChildren(new Option('No particular suggestion',''));
 for(const s of data.recent_suggestions)select.append(new Option(`${new Date(s.created_at).toLocaleDateString()}: ${s.message.slice(0,70)}`,s.id));
 select.value=chosen;
 field('morning-entries').replaceChildren();
 for(const entry of data.entries){const p=document.createElement('p');p.textContent=`${entry.day}: ${entry.result==='smooth'?'smooth':'scrambled'+(entry.item?' for '+entry.item:'')+(entry.minutes===null?'':', about '+entry.minutes+' min')}${entry.plans.length?' · plans: '+entry.plans.join(', '):''}`;field('morning-entries').append(p);}
}
field('morning-form').onsubmit=async event=>{event.preventDefault();const button=event.submitter;button.disabled=true;field('morning-status').textContent='Saving…';try{const minutes=field('morning-minutes').value,suggestion=field('morning-suggestion').value;renderMornings(await outcomes({day:field('morning-day').value,result:button.value,item:field('morning-item').value,minutes:minutes===''?null:Number(minutes),suggestion_id:suggestion===''?null:Number(suggestion)}));field('morning-status').textContent='Morning saved.';}catch(error){field('morning-status').textContent=error.message;}finally{button.disabled=false;}};
outcomes().then(renderMornings).catch(error=>{field('morning-status').textContent=error.message;});
