let activeSuggestion=null;
let saving=false;
const $=selector=>document.querySelector(selector);
const esc=value=>String(value).replace(/[&<>"']/g,char=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));

async function request(url,options={}){const response=await fetch(url,{headers:{"Content-Type":"application/json"},...options});const body=await response.json();if(!response.ok)throw new Error(body.error||"Request failed");return body}
const cap=text=>String(text).charAt(0).toUpperCase()+String(text).slice(1);
function displayDate(value){const date=new Date(value);return Number.isNaN(date.getTime())?value:date.toLocaleDateString(undefined,{month:"short",day:"numeric",weekday:"short"})}
function describe(o){
  const subject=cap(o.subject);
  if(o.predicate==="pending_interpretation")return "Saved. Waiting to be read by the model.";
  if(o.predicate==="scheduled_for"&&o.next_occurrence)return `${subject}: ${o.value}. Next: ${displayDate(o.next_occurrence+"T12:00:00")}.`;
  if(o.predicate==="last_known_location")return `Last known place of ${o.subject}: ${o.value}.`;
  if(o.predicate==="scheduled_for")return `${subject}: ${/^\d{4}-\d{2}-\d{2}$/.test(o.value)?displayDate(o.value+"T12:00:00"):o.value}.`;
  if(o.predicate==="location_unknown")return `Where ${o.subject} is isn't known.`;
  if(o.predicate==="needed"&&o.value==="true")return `${subject} is needed.`;
  if(o.predicate==="load_state")return `${subject} was reported as ${o.value}.`;
  if(o.predicate==="preparation_status")return `${subject}: ${o.value}.`;
  if(o.predicate==="status")return `${subject}: ${{uncertain:"still needs checking",pending:"still to do",complete:"done",considering:"being considered",needed:"needed"}[o.value]||o.value}.`;
  if(o.predicate==="raw_observation")return "Saved as a note.";
  return `${subject}: ${o.value}.`;
}
function renderSuggestion(s){activeSuggestion=s||null;$("#attention").classList.toggle("hidden",!s);$("#no-suggestion").hidden=!!s;if(!s)return;$("#suggestion-message").textContent=s.message;$("#suggestion-reason").textContent=s.reason;$("#suggestion-sources").innerHTML=(s.evidence||[]).map(e=>`<p>${esc(new Date(e.observed_at).toLocaleString())}: “${esc(e.text)}”</p>`).join("")}
function renderObservations(items){
  const groups=new Map();
  for(const item of items){const key=JSON.stringify([item.raw_text,item.observed_at]);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(item)}
  $("#empty").hidden=groups.size>0;
  $("#note-count").textContent=`${groups.size} note${groups.size===1?"":"s"}`;
  $("#observations").innerHTML=[...groups.values()].map(group=>{
    const first=group[0],kinds=new Set(group.map(o=>o.kind)),category=kinds.size>1?"Note":({event:"Plan",object:"Where things are",commitment:"To do",need:"Needed",consideration:"To check",completion:"Update",state:"Update"}[first.kind]||"Note");
    const freshnessLabel=o=>({expired:" (past)",stale:" (may be out of date)",not_due:" (not due yet)",completed_occurrence:" (done for this time)"}[o.freshness]||"");
    const lines=group.filter(o=>o.predicate!=="raw_observation").map(o=>`<p class="remembered-line">${esc(describe(o))}${freshnessLabel(o)}</p>`).join("");
    const details=group.map(o=>`<div class="fact-row"><strong>${esc(describe(o))}</strong><p>${esc(o.freshness)}, ${Math.round(o.confidence*100)}% sure</p><div class="fact-controls"><button data-action="correct" data-id="${o.id}">Edit</button><button data-action="complete" data-id="${o.id}">Mark done</button><button data-action="delete" data-id="${o.id}">Delete</button></div></div>`).join("");
    return `<article class="note-entry"><div class="note-top"><span class="note-category">${esc(category)}</span><time class="note-date">${esc(displayDate(first.observed_at))}</time></div><p class="note-text">${esc(first.raw_text)}</p>${lines}<details class="note-details"><summary>Edit or remove</summary>${details}</details></article>`;
  }).join("");
}
function renderState(data){renderObservations(data.observations);renderSuggestion(data.suggestion)}
async function load(){if(saving)return;const data=await request("/api/state");if(!saving)renderState(data)}
$("#note-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(saving)return;
  const form=$("#note-form"),input=$("#note"),button=form.querySelector('button[type="submit"]'),text=input.value.trim();
  if(!text){$("#status").textContent="Write a note first.";return}
  saving=true;
  button.disabled=true;
  button.textContent="Saving…";
  input.readOnly=true;
  form.setAttribute("aria-busy","true");
  $("#status").textContent="Saving. The first note can take about a minute while the model loads (a few seconds in cloud mode).";
  try{
    const data=await request("/api/notes",{method:"POST",body:JSON.stringify({text})});
    renderState(data.state);
    const count=data.observations.length;
    if(count){
      input.value="";
      const waiting=data.observations.some(item=>item.predicate==="pending_interpretation");
      const structured=data.observations.filter(item=>!["raw_observation","pending_interpretation"].includes(item.predicate)).length;
      $("#status").textContent=waiting?`Saved. It will be read once the model is free. ${data.state.resource_message||""}`:structured?`Saved, with ${structured} detail${structured===1?"":"s"} picked up.`:"Saved.";
    }
    else{$("#status").textContent="Nothing could be picked up from this note, so it wasn't saved. Your text is still here."}
  }catch(error){$("#status").textContent=`Couldn't confirm the save: ${error.message}. Your text is still here; check Notes before trying again.`}
  finally{saving=false;button.disabled=false;button.textContent="Save note";input.readOnly=false;form.removeAttribute("aria-busy")}
});
$("#observations").addEventListener("click",async event=>{const button=event.target.closest("button");if(!button)return;const action=button.dataset.action,id=button.dataset.id;let text;if(action==="correct"){text=prompt("What should Family OS remember instead?");if(!text)return}try{await request(`/api/observations/${id}`,{method:"POST",body:JSON.stringify({action,text})});await load()}catch(error){$("#status").textContent=error.message}});
$("#feedback").addEventListener("click",async event=>{const button=event.target.closest("button");if(!button||!activeSuggestion?.id)return;await request(`/api/suggestions/${activeSuggestion.id}`,{method:"POST",body:JSON.stringify({rating:button.dataset.rating})});renderSuggestion(null);$("#status").textContent="Thanks, feedback saved."});
$("#refresh").addEventListener("click",async()=>{
  const button=$("#refresh");
  if(saving||button.disabled)return;
  button.disabled=true;button.textContent="Checking…";
  try{const data=await request("/api/check",{method:"POST",body:"{}"});renderState(data);if(data.resource_message)$("#status").textContent=data.resource_message}
  catch(error){$("#status").textContent=error.message}
  finally{button.disabled=false;button.textContent="Check now"}
});
load().catch(error=>$("#status").textContent=error.message);
setInterval(()=>load().catch(error=>$("#status").textContent=error.message),60000);
document.addEventListener('family-voice',()=>load().catch(()=>{}));  // a spoken note shows up under Notes
