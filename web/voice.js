'use strict';
// Ask and Talk, shared by the main page and the evening brief. Needs #ask-form, #ask-question, #talk, #ask-heard, #ask-answer.
// Exposes window.speak; fires a 'family-voice' event after a spoken note or question so the page can refresh.
(()=>{
const el=id=>document.getElementById(id);
async function request(path,body){const res=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await res.json();if(!res.ok)throw Error(data.error||'Request failed');return data;}
// The voice built into this device's browser: the fallback when the speech model is off or the page may not play its audio.
function browserSpeak(text){if(!('speechSynthesis' in window))return false;speechSynthesis.cancel();const talk=new SpeechSynthesisUtterance(text);const local=speechSynthesis.getVoices().find(v=>v.localService&&v.lang.startsWith('en'));if(local)talk.voice=local;speechSynthesis.speak(talk);return true;}
let playing=null;
function play(audio){if(playing)playing.pause();if('speechSynthesis' in window)speechSynthesis.cancel();playing=new Audio('data:audio/wav;base64,'+audio);return playing.play();}
// Speaks in the home computer's speech model voice when it is running, else in the browser's.
async function speak(text){try{await play((await request('/api/say',{text})).audio);return true;}catch(error){return browserSpeak(text);}}
window.speak=speak;
if(!el('ask-form'))return;  // pages without the Ask box only use speak()
// The mic button keeps its icon; its state shows in colour, its label and the hint line.
function setTalk(on){const b=el('talk');b.classList.toggle('recording',on);b.setAttribute('aria-label',on?'Stop and send':'Talk');const hint=el('talk-hint');if(hint)hint.textContent=on?'Listening… tap again to send.':'Ask a question or add a note. Type it, or tap the microphone and say it.';}
// The answer is spoken straight after the Ask tap, which counts as the user gesture browsers require for speech.
el('ask-form').onsubmit=async event=>{event.preventDefault();try{const {answer}=await request('/api/ask',{question:el('ask-question').value});el('ask-heard').textContent='';el('ask-answer').textContent=answer;speak(answer);event.target.reset();document.dispatchEvent(new Event('family-voice'));}catch(error){el('ask-answer').textContent=error.message;}};
// Talk: record, convert to 16 kHz mono WAV in the browser, send to the speech model on the home computer.
// A phone only allows the microphone on an https page; see docs/RUN_AND_TRY.md.
function wav(samples,rate){const view=new DataView(new ArrayBuffer(44+samples.length*2));const text=(at,s)=>[...s].forEach((c,i)=>view.setUint8(at+i,c.charCodeAt(0)));text(0,'RIFF');view.setUint32(4,36+samples.length*2,true);text(8,'WAVEfmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);view.setUint32(24,rate,true);view.setUint32(28,rate*2,true);view.setUint16(32,2,true);view.setUint16(34,16,true);text(36,'data');view.setUint32(40,samples.length*2,true);samples.forEach((s,i)=>view.setInt16(44+i*2,Math.max(-1,Math.min(1,s))*32767,true));return view.buffer;}
async function toWav(blob){const decoded=await new AudioContext().decodeAudioData(await blob.arrayBuffer());const rate=16000,offline=new OfflineAudioContext(1,Math.ceil(decoded.duration*rate),rate),source=offline.createBufferSource();source.buffer=decoded;source.connect(offline.destination);source.start();return wav((await offline.startRendering()).getChannelData(0),rate);}
function base64(buffer){let binary='';const bytes=new Uint8Array(buffer);for(let i=0;i<bytes.length;i+=0x8000)binary+=String.fromCharCode(...bytes.subarray(i,i+0x8000));return btoa(binary);}
let recorder=null;
async function sendVoice(blob){
  el('ask-answer').textContent='Listening to that…';
  try{
    const reply=await request('/api/voice',{audio:base64(await toWav(blob))});
    el('ask-heard').textContent=reply.heard||'';el('ask-answer').textContent=reply.answer;
    // Fall back to the browser voice when the page may not play the model's audio (some phones block it).
    if(reply.audio)play(reply.audio).catch(()=>browserSpeak(reply.answer));else browserSpeak(reply.answer);
    document.dispatchEvent(new Event('family-voice'));
  }catch(error){el('ask-answer').textContent=error.message;}
}
el('talk').onclick=async()=>{
  if(recorder){recorder.stop();return;}
  try{
    const stream=await navigator.mediaDevices.getUserMedia({audio:true}),chunks=[];
    recorder=new MediaRecorder(stream);
    recorder.ondataavailable=event=>chunks.push(event.data);
    recorder.onstop=()=>{stream.getTracks().forEach(track=>track.stop());recorder=null;setTalk(false);sendVoice(new Blob(chunks,{type:chunks[0]?.type}));};
    recorder.start();setTalk(true);
  }catch(error){el('ask-answer').textContent='The microphone is not available here. On a phone this page must be opened over https.';}
};
// The Talk button appears only when the speech model is running and this page is allowed a microphone.
if(navigator.mediaDevices&&window.MediaRecorder)request('/api/voice').then(v=>{el('talk').hidden=!v.available;}).catch(()=>{});
})();
