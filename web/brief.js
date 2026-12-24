'use strict';
const el=id=>document.getElementById(id);
const status=text=>{el('brief-status').textContent=text;};
async function request(path,body){const res=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await res.json();if(!res.ok)throw Error(data.error||'Request failed');return data;}
function node(tag,text){const n=document.createElement(tag);n.textContent=text;return n;}
function render(brief){
  el('say').replaceChildren(...brief.say.map(line=>node('p',line)));
  el('week').replaceChildren(...brief.week.map(day=>{
    const box=document.createElement('div');box.className='day'+(day.heavy?' heavy':'');box.append(node('h3',new Date(day.date+'T12:00:00').toLocaleDateString(undefined,{weekday:'long',month:'short',day:'numeric'})));
    if(!day.events.length){box.append(node('p','Nothing planned.'));return box;}
    const list=document.createElement('ul');
    for(const event of day.events){
      const li=node('li',`${event.start?event.start.slice(11,16)+' ':''}${event.title}${event.weekly?' (weekly)':''}${event.bring.length?' · needs '+event.bring.map(b=>b.item).join(', '):''}`);
      const remove=node('button','Remove');remove.type='button';
      remove.onclick=async()=>{try{await request(`/api/observations/${event.id}`,{action:'delete'});await load();}catch(error){status(error.message);}};
      li.append(remove);list.append(li);
    }
    box.append(list);return box;
  }));
}
async function load(){render(await request('/api/brief'));}
el('event-form').onsubmit=async event=>{event.preventDefault();try{render(await request('/api/calendar',{title:el('event-title').value,date:el('event-date').value,time:el('event-time').value,weekly:el('event-weekly').checked}));event.target.reset();status('Added to the calendar.');}catch(error){status(error.message);}};
// Ask, Talk and speak() live in voice.js, loaded before this file.
el('speak').onclick=async()=>{status('Preparing the voice…');status(await speak([...el('say').children].map(p=>p.textContent).join(' '))?'':'This browser cannot read aloud.');};
document.addEventListener('family-voice',()=>load().catch(()=>{}));
load().catch(error=>status(error.message));
