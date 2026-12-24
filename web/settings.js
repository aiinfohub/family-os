'use strict';
const $=selector=>document.querySelector(selector);
async function request(url,options={}){const response=await fetch(url,{headers:{"Content-Type":"application/json"},...options});const body=await response.json();if(!response.ok)throw new Error(body.error||"Request failed");return body}
const say=text=>{$("#status").textContent=text};
function renderResources(r){
  const gib=value=>(value/1024).toFixed(1);
  $("#model-status").textContent=`${r.paused?"Paused.":r.resident?"Model loaded.":"Model not loaded."} ${r.total_mib!==undefined?`${gib(r.free_mib)} of ${gib(r.total_mib)} GB free.`:"Memory use unknown."} ${r.error||(!r.can_run&&!r.paused&&r.model?"The model waits until there is room.":"")}`;
  $("#resume-model").hidden=!r.paused;$("#release-model").hidden=!!r.paused;
}
const refreshResources=async()=>renderResources(await request("/api/model"));
async function loadState(){const data=await request("/api/state");$("#mode").textContent=data.mode;$("#limitations").textContent=data.limitations;$("#checked-status").textContent=data.last_checked?`Last check: ${new Date(data.last_checked).toLocaleString()}`:""}
async function loadSwitch(){const m=await request("/api/models");$("#talk-model").value=m.talk;
  $("#switch-note").textContent=m.talk==="cloud"?`Now using ${m.talk_model}. Only text (notes, item places, plans) goes to the cloud. Photos are always read on this computer.`:`Now using ${m.talk_model}. Everything stays on this computer.`}
$("#talk-model").addEventListener("change",async()=>{try{await request("/api/models",{method:"POST",body:JSON.stringify({talk:$("#talk-model").value})})}catch(error){say(error.message)}await loadSwitch().catch(()=>{})});
$("#release-model").addEventListener("click",async()=>{const button=$("#release-model");button.disabled=true;say("Freeing memory. A request in progress finishes first.");
  try{const result=await request("/api/model/release",{method:"POST",body:"{}"});renderResources(result.resources);say("Memory freed and model use paused. Notes still save.")}
  catch(error){say(error.message);await refreshResources().catch(()=>{})}finally{button.disabled=false}});
$("#resume-model").addEventListener("click",async()=>{const button=$("#resume-model");button.disabled=true;
  try{renderResources(await request("/api/model/resume",{method:"POST",body:"{}"}));say("Model use allowed. Waiting notes are read at the next check.")}catch(error){say(error.message)}finally{button.disabled=false}});
$("#briefing").addEventListener("click",async()=>{try{const data=await request("/api/briefing");say(`Briefing preview: ${data.pending_notes} note(s) waiting to be read. Nothing was sent.`)}catch(error){say(error.message)}});
for(const step of [refreshResources,loadState,loadSwitch])step().catch(error=>say(error.message));
