"use strict";
// Pure column-major matrix helpers, also checked by the offline HUD tests.
const HUDMath=(()=>{
  const identity=()=>new Float32Array([1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]);
  function multiply(a,b){
    const out=new Float32Array(16);
    for(let c=0;c<4;c++)for(let r=0;r<4;r++){
      for(let k=0;k<4;k++)out[c*4+r]+=a[k*4+r]*b[c*4+k];
    }
    return out;
  }
  function panel(width,location){
    const height=width*480/640;
    const out=identity();
    out[0]=width/2;out[5]=height/2;
    out[12]=location==='left'?-.36:location==='right'?.36:0;
    out[13]=-.065-height/2;out[14]=-1.25;
    return out;
  }
  function mvp(projection,eyeInverse,headWorld,width,location){
    return multiply(projection,multiply(eyeInverse,multiply(headWorld,panel(width,location))));
  }
  return {identity,multiply,panel,mvp};
})();
// END HUD MATH

const authToken=document.querySelector('meta[name="harvey-token"]').content;
let hudStatus={},lastHudStatus=0,lastServerStatus=-1,lastRtt=0,eventMessage='';
function acceptHudStatus(value){
  if((value.status_stamp||0)<lastServerStatus)return;
  lastServerStatus=value.status_stamp||0;hudStatus=value;lastHudStatus=performance.now();
  document.querySelector('#robotState').textContent=value.mode||'HOLD';
  document.querySelector('#hold').classList.toggle('latched',!!value.hold_latched);
  document.querySelector('#confirmGesture').disabled=!value.gesture||value.gesture.confirmed;
  const targets=value.vision?.targets;
  document.querySelector('#targetState').textContent=targets?.selected?
    'Selected #'+targets.selected.id+' '+targets.selected.label:targets?.target_lost?'Selected target lost':'No target selected';
}
async function doAction(action,extra={}){
  try{
    const response=await fetch('/action',{method:'POST',
      headers:{'Content-Type':'application/json','X-Harvey-Token':authToken},
      body:JSON.stringify({action,...extra}),signal:AbortSignal.timeout(1500)});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'Action failed');
    eventMessage=result.message||'';
    document.querySelector('#event').textContent=eventMessage;
    if(result.status)acceptHudStatus(result.status);
  }catch(e){eventMessage=e.message;document.querySelector('#event').textContent=e.message;}
}
async function hudStatusLoop(){
  while(true){
    const started=performance.now();
    try{
      const response=await fetch('/hud/status',{cache:'no-store',signal:AbortSignal.timeout(1200)});
      if(!response.ok)throw Error('HUD status unavailable');
      acceptHudStatus(await response.json());lastRtt=performance.now()-started;
    }catch(e){document.querySelector('#robotState').textContent='Connection interrupted â€” release triggers';}
    await new Promise(resolve=>setTimeout(resolve,500));
  }
}
document.querySelector('#hold').onclick=()=>doAction('hold');
document.querySelector('#resume').onclick=()=>doAction('resume');
document.querySelector('#nextTarget').onclick=()=>doAction('target_next');
document.querySelector('#clearTarget').onclick=()=>doAction('target_clear');
document.querySelector('#describe').onclick=()=>doAction('describe');
for(const button of document.querySelectorAll('[data-gesture]'))button.onclick=()=>doAction('prepare_gesture',{
  gesture:button.dataset.gesture,side:document.querySelector('#gestureSide').value});
document.querySelector('#confirmGesture').onclick=()=>{
  if(hudStatus.gesture)doAction('confirm_gesture',{id:hudStatus.gesture.id});
};
document.querySelector('#cancelGesture').onclick=()=>doAction('cancel_gesture');
hudStatusLoop();

const statusEl = document.querySelector("#status");
const cameraEl = document.querySelector("#camera");
const preview = document.querySelector("#preview").getContext("2d");
const startButton = document.querySelector("#start");
const modeSelect=document.querySelector('#viewMode');
const positionSelect=document.querySelector('#hudPosition');
const xrSupport={'immersive-ar':false,'immersive-vr':false};
let pendingBitmap = null;
let lastCamera = 0;
let activeSession = null;
let activeState = null;
let harveyVoiceStartAttempted=false;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function cameraLoop() {
  while (true) {
    try {
      const response = await fetch("/frame.jpg", {
        cache: "no-store", signal: AbortSignal.timeout(1500)
      });
      if (!response.ok) throw Error("Camera unavailable");
      const bitmap = await createImageBitmap(await response.blob());
      preview.drawImage(bitmap, 0, 0, 640, 360);
      if (pendingBitmap) pendingBitmap.close();
      pendingBitmap = bitmap;
      lastCamera = performance.now();
      cameraEl.textContent = "Camera live";
    } catch (e) {
      cameraEl.textContent = "Camera unavailable â€” arm will hold";
    }
    await sleep(60);
  }
}
cameraLoop();

async function visionStatusLoop(){
  while(true){
    try{
      const response=await fetch('/vision/status', {cache:'no-store',signal:AbortSignal.timeout(1500)});
      if(!response.ok)throw Error('Status unavailable');
      const result=await response.json();
      document.querySelector('#vision').textContent='AI: '+result.status+
        (result.objects?.length?' â€” '+result.objects.join(', '):'');
    }catch(e){document.querySelector('#vision').textContent='AI status unavailable';}
    await sleep(1000);
  }
}
visionStatusLoop();

function shader(gl, type, source) {
  const s = gl.createShader(type);
  gl.shaderSource(s, source);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    throw Error(gl.getShaderInfoLog(s));
  }
  return s;
}

function renderer(gl,state) {
  const program = gl.createProgram();
  gl.attachShader(program, shader(gl, gl.VERTEX_SHADER, `
    attribute vec2 position;
    uniform mat4 mvp;
    varying vec2 uv;
    void main(){gl_Position=mvp*vec4(position,0.0,1.0);uv=position*0.5+0.5;}
  `));
  gl.attachShader(program, shader(gl, gl.FRAGMENT_SHADER, `
    precision mediump float;
    uniform sampler2D image;
    uniform vec2 scale;
    varying vec2 uv;
    void main(){
      vec2 p=(uv-0.5)/scale+0.5;
      if(p.x<0.0||p.x>1.0||p.y<0.0||p.y>1.0) gl_FragColor=vec4(0,0,0,1);
      else if(min(min(uv.x,1.0-uv.x),min(uv.y,1.0-uv.y))<.005)
        gl_FragColor=vec4(.2,.85,1.0,1.0);
      else gl_FragColor=texture2D(image,vec2(p.x,1.0-p.y));
    }
  `));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw Error(gl.getProgramInfoLog(program));
  }
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER,
    new Float32Array([-1,-1,1,-1,-1,1,-1,1,1,-1,1,1]), gl.STATIC_DRAW);
  const position = gl.getAttribLocation(program, "position");
  const scale = gl.getUniformLocation(program, "scale");
  const matrixLocation=gl.getUniformLocation(program,'mvp');
  const imageLocation=gl.getUniformLocation(program,'image');
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,1,1,0,gl.RGBA,gl.UNSIGNED_BYTE,
                new Uint8Array([0,0,0,255]));
  const panelCanvas=document.createElement('canvas');
  panelCanvas.width=640;panelCanvas.height=480;
  const panelContext=panelCanvas.getContext('2d');
  const rawPanel=document.createElement('canvas');rawPanel.width=640;rawPanel.height=360;
  const rawPanelContext=rawPanel.getContext('2d');
  let lastUpload=0,lastLive=null,lastMirror=0,mirrorSending=false;
  return (layer, pose, live,t) => {
    gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer);
    gl.disable(gl.SCISSOR_TEST);
    gl.disable(gl.DEPTH_TEST);
    gl.disable(gl.CULL_FACE);
    gl.viewport(0,0,layer.framebufferWidth,layer.framebufferHeight);
    // Transparent outside the panel lets Quest composite physical passthrough.
    if(state.mode==='immersive-ar')gl.clearColor(0,0,0,0);
    else gl.clearColor(0.04,0.05,0.07,1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    if (!pose) return;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.enableVertexAttribArray(position);
    gl.vertexAttribPointer(position,2,gl.FLOAT,false,0,0);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D,tex);
    gl.uniform1i(imageLocation,0);
    if(pendingBitmap||t-lastUpload>200||lastLive!==live){
      if(pendingBitmap){
        if(live)rawPanelContext.drawImage(pendingBitmap,0,0,640,360);
        pendingBitmap.close();pendingBitmap=null;
      }
      if(live)panelContext.drawImage(rawPanel,0,56,640,360);
      if(!live){
        panelContext.fillStyle='#10202e';panelContext.fillRect(0,56,640,360);
        panelContext.textAlign='center';panelContext.fillStyle='#fff';
        panelContext.font='bold 30px sans-serif';panelContext.fillText('CAMERA UNAVAILABLE',320,210);
        panelContext.font='22px sans-serif';panelContext.fillText('Arms holding',320,250);
      }
      // Cyan reticle/scan decoration is confined to the ROBOT camera panel.
      panelContext.save();panelContext.beginPath();panelContext.rect(0,56,640,360);panelContext.clip();
      panelContext.strokeStyle='#56e5ff';panelContext.lineWidth=1.5;
      if(document.querySelector('#reticle').checked){
        panelContext.beginPath();panelContext.arc(320,236,14,0,Math.PI*2);
        panelContext.moveTo(293,236);panelContext.lineTo(309,236);
        panelContext.moveTo(331,236);panelContext.lineTo(347,236);
        panelContext.moveTo(320,209);panelContext.lineTo(320,225);
        panelContext.moveTo(320,247);panelContext.lineTo(320,263);panelContext.stroke();
      }
      if(document.querySelector('#scan').checked&&live&&hudStatus.vision?.fresh){
        const y=56+(t*.055)%360;
        panelContext.fillStyle='#56e5ff18';panelContext.fillRect(0,y,640,3);
      }
      panelContext.restore();
      panelContext.fillStyle='#071824';panelContext.fillRect(0,0,640,56);panelContext.fillRect(0,416,640,64);
      const held=!!hudStatus.hold_latched;
      panelContext.fillStyle=!live||held?'#ffac70':'#56e5ff';
      panelContext.beginPath();panelContext.arc(16,17,5,0,Math.PI*2);panelContext.fill();
      panelContext.textAlign='left';panelContext.font='bold 18px sans-serif';
      panelContext.fillText(held?'HARVEY // HOLD ALL LATCHED':'HARVEY // ROBOT CAMERA',30,23);
      const target=hudStatus.vision?.targets;
      panelContext.font='15px sans-serif';
      const targetText=target?.selected?'TARGET #'+target.selected.id+' '+target.selected.label.toUpperCase():
        target?.target_lost?'SELECTED TARGET LOST':'LEFT STICK: SELECT TARGET';
      panelContext.fillText(targetText,12,46);
      panelContext.textAlign='right';
      const left=live&&!held?(state.armMode?.includes('LEFT DEMO')?'DEMO':state.armMode?.includes('LEFT ACTIVE')?'ON':'HOLD'):'HOLD';
      const right=live&&!held?(state.armMode?.includes('RIGHT DEMO')?'DEMO':state.armMode?.includes('RIGHT ACTIVE')?'ON':'HOLD'):'HOLD';
      panelContext.fillText('L '+left+'   R '+right,625,46);
      const temp=hudStatus.temperature?.gpu;
      const fps=hudStatus.camera_fps;
      const linked=performance.now()-lastHudStatus<1500;
      panelContext.textAlign='left';panelContext.font='16px sans-serif';
      panelContext.fillStyle=linked?'#87dff3':'#ffac70';
      panelContext.fillText('LINK '+(linked?Math.round(lastRtt)+'ms':'LOST')+
        '   CAM '+(fps==null?'--':fps)+'fps   GPU '+(temp==null?'--':temp+'Â°C')+
        '   VOICE '+(window.HarveyHeadsetVoice?.statusLabel?.() || (hudStatus.media?.audio_state&&hudStatus.media.audio_state!=='IDLE'?hudStatus.media.audio_state:hudStatus.voice_state||'UNKNOWN')),12,436);
      let note=hudStatus.last_speech||eventMessage||hudStatus.mode||'';
      if(hudStatus.gesture){const g=hudStatus.gesture;note='DEMO '+g.name.toUpperCase()+' / '+g.side.toUpperCase()+
        (g.running?' â€” HOLD TRIGGER':g.confirmed?' â€” RELEASE BOTH, THEN HOLD SELECTED TRIGGER':' â€” CONFIRM ON PAGE');}
      const words=String(note).split(/\s+/);let line='',row=0;
      panelContext.fillStyle='#e1f8ff';panelContext.font='16px sans-serif';
      for(const word of words){
        const next=line?line+' '+word:word;
        if(panelContext.measureText(next).width>610&&line){
          panelContext.fillText(line,12,456+row*18);line=word;if(++row>1)break;
        }else line=next;
      }
      if(row<2)panelContext.fillText(line,12,456+row*18);
      gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,panelCanvas);
      lastUpload=t;lastLive=live;
      if(document.querySelector('#shareHud').checked&&activeSession&&t-lastMirror>330&&!mirrorSending){
        lastMirror=t;mirrorSending=true;
        panelCanvas.toBlob(async blob=>{
          try{
            if(blob)await fetch('/media/mirror',{method:'POST',
              headers:{'Content-Type':'image/jpeg','X-Harvey-Token':authToken,
                       'X-Harvey-Session':state.sid,'X-Harvey-Frame':String(++state.mirrorSequence)},body:blob,
              signal:AbortSignal.timeout(1000)});
          }catch(e){}finally{mirrorSending=false;}
        },'image/jpeg',.65);
      }
    }
    for (const view of pose.views) {
      const v = layer.getViewport(view);
      gl.viewport(v.x,v.y,v.width,v.height);
      const aspect=v.width/v.height;
      if(state.mode==='immersive-ar'){
        const mvp=HUDMath.mvp(view.projectionMatrix,view.transform.inverse.matrix,
                              pose.transform.matrix,state.hudWidth,state.hudPosition);
        gl.uniformMatrix4fv(matrixLocation,false,mvp);
        gl.uniform2f(scale,1,1);
      }else{
        const videoAspect=640/480;
        gl.uniformMatrix4fv(matrixLocation,false,HUDMath.identity());
        gl.uniform2f(scale,Math.min(1,videoAspect/aspect),Math.min(1,aspect/videoAspect));
      }
      gl.drawArrays(gl.TRIANGLES,0,6);
    }
  };
}

function packet(state, hands, headOrientation, actions=[]) {
  return {sid:state.sid, seq:++state.seq, hands, headOrientation,actions};
}

async function send(state, hands, headOrientation,actions=[]) {
  const data = packet(state, hands, headOrientation,actions);
  const started=performance.now();
  try {
    const response = await fetch("/input", {
      method:"POST", headers:{"Content-Type":"application/json","X-Harvey-Token":authToken},
      body:JSON.stringify(data), signal:AbortSignal.timeout(400)
    });
    if (!response.ok) throw Error("Input request failed");
    const result = await response.json();
    state.armMode=result.mode;
    lastRtt=performance.now()-started;
    if(result.status)acceptHudStatus(result.status);
    statusEl.textContent = result.mode;
  } catch(e) {
    statusEl.textContent = "Connection interrupted â€” arm watchdog holds";
  }
}

startButton.onclick = async () => {
  if (activeSession) return;
  let session;
  startButton.disabled = true;
  try {
    if (!navigator.xr) throw Error("WebXR unavailable. Use HTTPS in Quest Browser.");
    if (!lastCamera||performance.now()-lastCamera>1500) throw Error("Wait for the camera preview first.");
    const mode=modeSelect.value;
    if(!xrSupport[mode])throw Error('Selected view is not supported by this browser.');
    // HARVEY HEADSET VOICE FIX V2: permission preparation is a separate click.
    // requestSession must remain directly associated with its own user gesture.
    const headsetVoice=window.HarveyHeadsetVoice;
    if(headsetVoice&&!headsetVoice.ready()&&!harveyVoiceStartAttempted){
      harveyVoiceStartAttempted=true;
      const micReady=await headsetVoice.enable();
      statusEl.textContent=micReady?
        'Microphone ready. Press Start again to enter passthrough/VR.':
        'Microphone unavailable. Enable audio and retry; Start again continues without voice.';
      startButton.disabled=false;
      return;
    }
    headsetVoice?.resumeFromGesture();
    session = await navigator.xr.requestSession(mode);
    if(mode==='immersive-ar'&&session.environmentBlendMode==='opaque'){
      throw Error('This session did not enable passthrough. Select Full VR instead.');
    }
    activeSession = session;
    const state = {sid:crypto.randomUUID(),seq:0,sending:false,last:0,ended:false,
      mode,hudWidth:Number(document.querySelector('#hudSize').value),hudPosition:positionSelect.value,thumbDown:false,armMode:'',edges:{},pendingActions:[],mirrorSequence:0};
    activeState = state;
    const gl=document.querySelector("#xr").getContext("webgl",{xrCompatible:true,alpha:true});
    if (!gl) throw Error("WebGL unavailable");
    await gl.makeXRCompatible();
    const layer=new XRWebGLLayer(session,gl,{alpha:true});
    session.updateRenderState({baseLayer:layer});
    const space=await session.requestReferenceSpace("local");
    const draw=renderer(gl,state);
    function frame(t,xrFrame) {
      if (state.ended) return;
      session.requestAnimationFrame(frame);
      const pose=xrFrame.getViewerPose(space);
      const live=performance.now()-lastCamera<1000;
      const focused=session.visibilityState==="visible";
      const hands=[];let leftControllerSeen=false;
      // Read buttons even when a controller's pose is missing.
      for (const source of session.inputSources) {
        if (!source.gamepad || !["left","right"].includes(source.handedness)) continue;
        const p=source.gripSpace ? xrFrame.getPose(source.gripSpace,space) : null;
        const b=source.gamepad.buttons;
        if(source.handedness==='left')leftControllerSeen=true;
        function edge(name,pressed){const before=!!state.edges[name];state.edges[name]=pressed;return pressed&&!before;}
        if(source.handedness==='right'){
          if(edge('hold',!!b[5]?.pressed)){
            state.pendingActions=['hold'];doAction('hold');
          }else if(edge('resume',!!b[4]?.pressed))state.pendingActions.push('resume');
        }else{
          if(edge('target',!!b[3]?.pressed))state.pendingActions.push('target_next');
          const talk=focused&&!!b[4]?.pressed;
          window.HarveyHeadsetVoice?.updateController(source,focused);
          state.edges.talkDown=talk;
          state.edges.talkWasDown=talk;
        }
        if(source.handedness==='right'){
          const thumb=!!b[3]?.pressed;
          if(state.mode==='immersive-ar'&&thumb&&!state.thumbDown){
            state.hudWidth=state.hudWidth<.7?.85:.55;
          }
          state.thumbDown=thumb;
        }
        hands.push({hand:source.handedness,tracked:!!p,
          position:p?[p.transform.position.x,p.transform.position.y,p.transform.position.z]:null,
          orientation:p?[p.transform.orientation.x,p.transform.orientation.y,
                          p.transform.orientation.z,p.transform.orientation.w]:null,
          trigger:b[0]?.value||0,grip:b[1]?.value||0});
      }
      if(!leftControllerSeen){window.HarveyHeadsetVoice?.controllerLost();state.edges.talkWasDown=false;state.edges.talkDown=false;}
      draw(layer,pose,live,t);
      if (t-state.last>=50 && !state.sending) {
        state.last=t;
        state.sending=true;
        const q=pose?.transform.orientation;
        send(state,live&&focused&&pose?hands:[],q?[q.x,q.y,q.z,q.w]:[0,0,0,1],state.pendingActions.splice(0,5))
          .finally(()=>state.sending=false);
      }
    }
    session.addEventListener("end",()=>{
      state.ended=true;
      window.HarveyHeadsetVoice?.cancel();
      activeSession=null;
      activeState=null;
      startButton.disabled=false;
      send(state,[],[0,0,0,1]);
      statusEl.textContent="VR ended â€” holding arm";
    },{once:true});
    session.addEventListener("visibilitychange",()=>{
      if (session.visibilityState!=="visible"){
        window.HarveyHeadsetVoice?.cancel();send(state,[],[0,0,0,1]);
      }
    });
    statusEl.textContent=mode==='immersive-ar'?'Passthrough HUD ready. Each front trigger enables its own arm.':'VR ready. Each front trigger enables its own arm.';
    session.requestAnimationFrame(frame);
  } catch(e) {
    statusEl.textContent=e.message;
    if(session) await session.end().catch(()=>{});
    activeSession=null;
    activeState=null;
    startButton.disabled=false;
  }
};

modeSelect.addEventListener('change',()=>{
  startButton.textContent=modeSelect.value==='immersive-ar'?'Start passthrough HUD':'Start full VR';
});
async function detectXR(){
  startButton.disabled=true;
  if(!navigator.xr){statusEl.textContent='Use HTTPS in Quest Browser to enter the HUD.';return;}
  try{
    const support=await Promise.all([
      navigator.xr.isSessionSupported('immersive-ar'),
      navigator.xr.isSessionSupported('immersive-vr')
    ]);
    xrSupport['immersive-ar']=support[0];xrSupport['immersive-vr']=support[1];
    for(const option of modeSelect.options)option.disabled=!xrSupport[option.value];
    if(support[0]){
      modeSelect.value='immersive-ar';
      statusEl.textContent='Passthrough HUD supported. Wait for the robot camera, then start.';
    }else if(support[1]){
      modeSelect.value='immersive-vr';
      statusEl.textContent='Passthrough HUD unavailable in this browser. Full VR is available.';
    }else{statusEl.textContent='Immersive WebXR is unavailable here.';return;}
    startButton.disabled=false;
    startButton.textContent=modeSelect.value==='immersive-ar'?'Start passthrough HUD':'Start full VR';
  }catch(e){statusEl.textContent='Unable to check headset support: '+e.message;}
}
detectXR();

document.querySelector('#shareHud').addEventListener('change',()=>{
  if(!document.querySelector('#shareHud').checked)fetch('/media/state',{method:'POST',
    headers:{'Content-Type':'application/json','X-Harvey-Token':authToken},body:JSON.stringify({sharing:false})}).catch(()=>{});
});
window.addEventListener('pagehide',()=>{
  window.HarveyHeadsetVoice?.disable();
  if(activeState)fetch('/input',{method:'POST',keepalive:true,
    headers:{'Content-Type':'application/json','X-Harvey-Token':authToken},
    body:JSON.stringify(packet(activeState,[],[0,0,0,1]))}).catch(()=>{});
});
