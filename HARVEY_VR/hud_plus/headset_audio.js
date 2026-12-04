"use strict";
// HARVEY headset voice fix v2. Audio capture/playback stays in this browser.
const HarveyAudioCodec=(()=>{
  function wav(chunks,inputRate){
    const length=chunks.reduce((sum,chunk)=>sum+chunk.length,0);
    const data=new Float32Array(length);let position=0;
    for(const chunk of chunks){data.set(chunk,position);position+=chunk.length;}
    const ratio=inputRate/16000,count=Math.floor(length/ratio);
    const buffer=new ArrayBuffer(44+count*2),view=new DataView(buffer);
    const text=(offset,value)=>{for(let i=0;i<value.length;i++)view.setUint8(offset+i,value.charCodeAt(i));};
    text(0,'RIFF');view.setUint32(4,36+count*2,true);text(8,'WAVE');text(12,'fmt ');
    view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
    view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);
    text(36,'data');view.setUint32(40,count*2,true);
    let energy=0;
    for(let i=0;i<count;i++){
      const start=Math.floor(i*ratio),end=Math.min(length,Math.max(start+1,Math.floor((i+1)*ratio)));
      let value=0;for(let j=start;j<end;j++)value+=data[j];value/=Math.max(1,end-start);
      value=Math.max(-1,Math.min(1,value));energy+=value*value;
      view.setInt16(44+i*2,Math.round(value*(value<0?32768:32767)),true);
    }
    return {buffer,seconds:count/16000,rms:Math.sqrt(energy/Math.max(1,count))};
  }
  return {wav};
})();
// END AUDIO CODEC

window.HarveyHeadsetVoice=(()=>{
  let context=null,stream=null,node=null,source=null,gain=null,playback=null;
  let recording=false,busy=false,requested=false,chunks=[],samples=0;
  let phase='OFF',detail='',enabling=null,buttonDown=false,controllerSeen=false;
  let inputFocused=true,pressedButtons='',generation=0,captureAttempt=0,requestAbort=null,captureTimer=null;
  const info=document.querySelector('#headsetVoiceStatus');
  const enabledButton=document.querySelector('#enableHeadsetAudio');
  const talkButton=document.querySelector('#talkHeadset');
  function say(text){if(info)info.textContent=text;}
  function state(value,text){phase=value;detail=text||'';if(text)say(text);}
  function fail(error){state('ERROR',error?.message||String(error));console.error('HARVEY HEADSET:',detail);}
  function token(){
    const value=document.querySelector('meta[name="harvey-token"]')?.content;
    if(!value)throw Error('HUD token missing. Reload the main HARVEY page.');
    return value;
  }
  function ready(){
    return !!(context&&context.state!=='closed'&&stream&&node&&
      stream.getAudioTracks().some(track=>track.readyState==='live'));
  }
  function clearCaptureTimer(){if(captureTimer!==null){clearTimeout(captureTimer);captureTimer=null;}}
  async function resumeAudio(ctx){
    let timer;
    try{
      await Promise.race([ctx.resume(),new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(Error('Audio stayed suspended. Exit XR and enable headset audio again.')),2500);
      })]);
      if(ctx.state!=='running')throw Error('Headset audio is not running. Exit XR and enable audio again.');
    }finally{clearTimeout(timer);}
  }
  function resumeFromGesture(){
    // Called synchronously from Start's click, before requestSession; do not
    // await a permission prompt and consume XR's separate activation window.
    if(ready())resumeAudio(context).catch(fail);
  }
  async function report(value){
    try{await fetch('/media/state',{method:'POST',headers:{'Content-Type':'application/json','X-Harvey-Token':token()},
      body:JSON.stringify({audio_state:value}),signal:AbortSignal.timeout(1200)});}catch(e){}
  }
  async function enable(){
    if(enabling)return enabling;
    if(ready()){
      try{await resumeAudio(context);if(!recording&&!busy)state('READY','Headset audio ready. Hold left X to talk.');return true;}
      catch(e){fail(e);return false;}
    }
    const epoch=generation;
    enabling=(async()=>{
      if(enabledButton)enabledButton.disabled=true;
      state('ENABLING','Allow microphone access before entering passthrough/VR.');
      try{
        if(!navigator.mediaDevices?.getUserMedia)throw Error('Microphone API unavailable. Use HTTPS in Quest Browser.');
        const AudioCtor=window.AudioContext||window.webkitAudioContext;
        if(!AudioCtor||typeof AudioWorkletNode==='undefined')throw Error('AudioWorklet unavailable in this browser.');
        context=new AudioCtor();await resumeAudio(context);
        const incoming=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,
          noiseSuppression:true,autoGainControl:true},video:false});
        if(epoch!==generation){for(const track of incoming.getTracks())track.stop();return false;}
        stream=incoming;
        await context.audioWorklet.addModule('/pcm-worklet.js');
        if(epoch!==generation)return false;
        source=context.createMediaStreamSource(stream);node=new AudioWorkletNode(context,'harvey-pcm');
        gain=context.createGain();gain.gain.value=0;
        source.connect(node);node.connect(gain);gain.connect(context.destination);
        node.port.onmessage=event=>{
          if(!recording)return;
          clearCaptureTimer();chunks.push(event.data);samples+=event.data.length;
          say('Recording headset microphone: '+(samples/context.sampleRate).toFixed(1)+'s â€” release X to send');
          if(samples>=context.sampleRate*8)void finish();
        };
        if(talkButton)talkButton.disabled=false;
        if(enabledButton)enabledButton.textContent='Headset audio enabled';
        state('READY','Microphone ready. Enter passthrough/VR, hold left X, speak, then release.');
        return true;
      }catch(e){if(epoch===generation){await disable();fail(e);}return false;}
      finally{if(enabledButton)enabledButton.disabled=false;enabling=null;}
    })();
    return enabling;
  }
  async function begin(){
    if(recording||requested)return;
    if(busy){say('Still processing or playing a reply. Please wait.');return;}
    if(!ready()){state('ERROR','MIC OFF: exit XR and enable headset microphone + audio on this HUD page.');return;}
    requested=true;const epoch=generation,ctx=context,attempt=++captureAttempt;
    state('STARTING','Starting headset microphoneâ€¦');
    try{
      await resumeAudio(ctx);
      if(attempt!==captureAttempt||!requested||epoch!==generation||ctx!==context)return;
      if(typeof doAction!=='function')throw Error('HUD HOLD hook unavailable. Reload the main HUD page.');
      if(typeof activeState!=='undefined'&&activeState)activeState.pendingActions=['hold'];
      doAction('hold');
      recording=true;chunks=[];samples=0;
      state('RECORDING','Recording â€” release left X to send. HOLD ALL requested.');void report('LISTENING');
      clearCaptureTimer();captureTimer=setTimeout(()=>{
        if(recording&&samples===0){cancel();fail(Error('No microphone samples in XR. Exit XR and enable audio again.'));}
      },1500);
    }catch(e){if(attempt===captureAttempt&&epoch===generation){requested=false;recording=false;clearCaptureTimer();fail(e);void report('IDLE');}}
  }
  async function finish(){
    ++captureAttempt;
    requested=false;
    if(!recording)return;
    recording=false;clearCaptureTimer();void report('IDLE');
    const epoch=generation,ctx=context;
    try{
      if(!ctx)throw Error('Headset audio was disabled.');
      const encoded=HarveyAudioCodec.wav(chunks,ctx.sampleRate);chunks=[];
      if(encoded.seconds<.25)throw Error('Recording too short or stalled. Hold X while speaking.');
      if(encoded.rms<.0001)throw Error('Microphone is silent. Check headset mute.');
      busy=true;state('THINKING','HARVEY is thinkingâ€¦ HOLD ALL remains requested.');
      const abort=new AbortController();requestAbort=abort;
      const timer=setTimeout(()=>abort.abort(),245000);
      let response;
      try{response=await fetch('/audio/ask',{method:'POST',headers:{'Content-Type':'audio/wav','X-Harvey-Token':token()},
        body:encoded.buffer,signal:abort.signal});}finally{clearTimeout(timer);}
      const result=await response.json();
      if(epoch!==generation||ctx!==context)return;
      if(!response.ok)throw Error(result.error||'Headset voice request failed');
      const transcript=document.querySelector('#headsetTranscript'),reply=document.querySelector('#headsetReply');
      if(transcript)transcript.textContent='YOU: '+result.transcript;
      if(reply)reply.textContent='HARVEY: '+result.reply;
      const bytes=Uint8Array.from(atob(result.audio),char=>char.charCodeAt(0));
      const audio=await ctx.decodeAudioData(bytes.buffer);
      if(epoch!==generation||ctx!==context)return;
      await resumeAudio(ctx);
      if(epoch!==generation||ctx!==context)return;
      playback=ctx.createBufferSource();playback.buffer=audio;playback.connect(ctx.destination);
      playback.onended=()=>{
        if(epoch!==generation)return;
        playback=null;busy=false;state('READY','Reply finished. Release both front triggers and press A to request arm resume.');void report('IDLE');
      };
      playback.start();state('SPEAKING','HARVEY is replying through the Quest audio output.');void report('SPEAKING');
    }catch(e){if(epoch===generation){busy=false;fail(e);void report('IDLE');}}
    finally{if(epoch===generation)requestAbort=null;}
  }
  function cancel(){
    ++captureAttempt;
    requested=false;recording=false;buttonDown=false;chunks=[];samples=0;clearCaptureTimer();
    if(!busy){void report('IDLE');if(context)state('READY','Recording cancelled. Microphone remains enabled.');}
  }
  async function disable(){
    ++generation;requestAbort?.abort();requestAbort=null;cancel();
    if(playback){try{playback.stop();}catch(e){}playback=null;}
    if(stream)for(const track of stream.getTracks())track.stop();
    for(const object of [source,node,gain])try{object?.disconnect();}catch(e){}
    const old=context;context=stream=node=source=gain=null;
    if(old)try{await old.close();}catch(e){}
    busy=false;if(talkButton)talkButton.disabled=true;
    if(enabledButton)enabledButton.textContent='Enable headset microphone + audio';
    state('OFF','Headset microphone off.');
  }
  function updateController(inputSource,focused=true){
    controllerSeen=true;inputFocused=focused;
    const buttons=inputSource.gamepad?.buttons||[];
    pressedButtons=Array.from(buttons,(button,i)=>button.pressed?i:null).filter(i=>i!==null).join(',');
    if(!focused){if(buttonDown||requested||recording)cancel();return;}
    const pressed=!!buttons[4]?.pressed,previous=buttonDown;buttonDown=pressed;
    if(pressed&&!previous)void begin();
    else if(!pressed&&previous)void finish();
  }
  function controllerLost(){
    controllerSeen=false;pressedButtons='';
    if(buttonDown||requested||recording)cancel();
  }
  function statusLabel(){
    if(phase==='ERROR')return ('ERROR: '+detail).slice(0,72);
    if(recording)return 'RECORDING '+(samples/(context?.sampleRate||48000)).toFixed(1)+'s - release X';
    if(busy)return phase==='SPEAKING'?'SPEAKING IN HEADSET':'THINKING';
    if(requested)return 'MIC STARTING';
    if(!ready())return phase==='ENABLING'?'ALLOW MICROPHONE ON PAGE':'MIC OFF - enable audio before XR';
    if(!inputFocused)return 'MIC READY - XR NOT FOCUSED';
    if(!controllerSeen)return 'MIC READY - NO LEFT CONTROLLER';
    return 'MIC READY - hold X'+(pressedButtons?' / LEFT BUTTONS '+pressedButtons:'');
  }
  if(enabledButton)enabledButton.onclick=()=>void enable();
  const disableButton=document.querySelector('#disableHeadsetAudio');if(disableButton)disableButton.onclick=()=>void disable();
  if(talkButton){
    talkButton.onpointerdown=event=>{event.preventDefault();talkButton.setPointerCapture(event.pointerId);void begin();};
    talkButton.onpointerup=()=>void finish();talkButton.onpointercancel=cancel;
  }
  return {enable,begin,finish,cancel,disable,ready,resumeFromGesture,updateController,controllerLost,statusLabel};
})();
