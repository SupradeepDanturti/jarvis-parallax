let chatEpoch=0,chatTimer=null,chatNavigation=null;
function resetChat(){
  chatEpoch++;
  clearTimeout(chatTimer);
  document.querySelector('#workspace-frame')?.remove();
}
function chatScreen(){
  return '<section class="workspace-surface"><p id="chat-status" role="status">Opening workspace…</p></section>';
}
function chatNavigate(status){const nav=status.turn?.navigation;if(!nav||restState?.rest||state.stale||state.socket?.readyState!==WebSocket.OPEN||document.querySelector('dialog[open]'))return;if(!Number.isFinite(nav.expiresAt)||!Number.isFinite(status.serverTime)||nav.expiresAt<=status.serverTime||nav.expiresAt-status.serverTime>10000)return;let target=nav.screen;if(!Object.hasOwn(pages,target)&&!['weather','f1','focus'].includes(target))return;if(nav.scene!==undefined&&(target!=='ambient'||!Object.hasOwn(ambientScenes,nav.scene)))return;if(nav.artifact!==undefined){if(target!=='artifacts'||!(/^[0-9a-f]{24}$/.test(nav.artifact)))return;artifactSelection=nav.artifact}setPresentation(false);if(target==='ambient'&&nav.scene!==undefined){screenPreferences.scene=nav.scene;saveScreenPreferences()}if(['weather','f1'].includes(target)){if(!widgetPreferences[target]||(target==='weather'&&!widgetPreferences.location)){goPage('system');return}widgetPreferences.view=target;saveWidgetPreferences();target='widgets'}if(target==='focus'){focusView=true;target='clock'}else if(target==='clock')focusView=false;goPage(target)}
async function pollChat(epoch){
  const statusLine=document.querySelector('#chat-status');
  if(epoch!==chatEpoch||!statusLine||!state.paired)return;
  try{
    const status=await api('/api/chat/status');
    if(epoch!==chatEpoch)return;
    if(!status.ready){
      document.querySelector('#workspace-frame')?.remove();
      statusLine.hidden=false;
      statusLine.textContent=status.locked?'Unlock the PC to continue.':!status.enabled?'Enable the personal assistant on the PC.':'Connect the personal harness on the PC to start chatting.';
    }else{
      if(!document.querySelector('#workspace-frame')){
        const frame=document.createElement('iframe');
        frame.id='workspace-frame';
        frame.title='Personal assistant workspace';
        frame.src='/harness/';
        frame.allow='clipboard-write';
        statusLine.hidden=true;
        statusLine.after(frame);
      }
      const id=status.turn?.navigation?.id;
      if(id&&id!==chatNavigation){chatNavigation=id;chatNavigate(status)}
    }
  }catch(error){
    if(epoch!==chatEpoch)return;
    document.querySelector('#workspace-frame')?.remove();
    statusLine.hidden=false;
    statusLine.textContent=error.message;
  }
  if(epoch===chatEpoch)chatTimer=setTimeout(()=>pollChat(epoch),1500);
}
function mountChat(){
  resetChat();
  if(state.page==='chat'&&state.paired&&document.visibilityState==='visible')pollChat(chatEpoch);
}
document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState!=='visible')resetChat();
  else if(state.page==='chat'&&state.paired)mountChat();
});
