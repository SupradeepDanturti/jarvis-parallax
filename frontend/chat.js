let chatEpoch=0,chatTimer=null,chatNavigation=null;
function chatVisible(){
  return state.paired&&document.body.dataset.view==='chat'&&!document.hidden;
}
function resetChat(){
  chatEpoch++;
  clearTimeout(chatTimer);
  chatNavigation=null;
  document.querySelector('#workspace-surface').hidden=true;
  document.querySelector('#workspace-frame')?.remove();
  const status=document.querySelector('#chat-status');
  status.textContent='Opening workspace…';
  status.hidden=false;
}
function chatNavigate(status){const nav=status.turn?.navigation;if(!nav||restState?.rest||state.stale||state.socket?.readyState!==WebSocket.OPEN||document.querySelector('dialog[open]'))return;if(!Number.isFinite(nav.expiresAt)||!Number.isFinite(status.serverTime)||nav.expiresAt<=status.serverTime||nav.expiresAt-status.serverTime>10000)return;let target=nav.screen;if(!Object.hasOwn(pages,target)&&!['weather','f1','focus'].includes(target))return;if(nav.scene!==undefined&&(target!=='ambient'||!Object.hasOwn(ambientScenes,nav.scene)))return;if(nav.artifact!==undefined){if(target!=='artifacts'||!(/^[0-9a-f]{24}$/.test(nav.artifact)))return;artifactSelection=nav.artifact}setPresentation(false);if(target==='ambient'&&nav.scene!==undefined){screenPreferences.scene=nav.scene;saveScreenPreferences()}if(['weather','f1'].includes(target)){if(!widgetPreferences[target]||(target==='weather'&&!widgetPreferences.location)){goPage('system');return}widgetPreferences.view=target;saveWidgetPreferences();target='widgets'}if(target==='focus'){focusView=true;target='clock'}else if(target==='clock')focusView=false;goPage(target)}
async function pollChat(epoch){
  const surface=document.querySelector('#workspace-surface');
  const statusLine=document.querySelector('#chat-status');
  let frame=document.querySelector('#workspace-frame');
  if(epoch!==chatEpoch||!state.paired||(!chatVisible()&&!frame))return;
  try{
    const status=await api('/api/chat/status');
    if(epoch!==chatEpoch)return;
    if(!status.ready||status.locked||!status.enabled){
      frame?.remove();
      statusLine.hidden=false;
      statusLine.textContent=status.locked?'Unlock the PC to continue.':!status.enabled?'Enable the personal assistant on the PC.':'Connect the personal harness on the PC to start chatting.';
    }else if(chatVisible()){
      if(!frame){
        frame=document.createElement('iframe');
        frame.id='workspace-frame';
        frame.title='Personal assistant workspace';
        frame.src='/harness/';
        frame.allow='clipboard-write';
        statusLine.after(frame);
      }
      statusLine.hidden=true;
      frame.hidden=false;
      const id=status.turn?.navigation?.id;
      if(id&&id!==chatNavigation){chatNavigation=id;chatNavigate(status)}
    }
  }catch(error){
    if(epoch!==chatEpoch)return;
    if(frame)frame.hidden=true;
    statusLine.hidden=false;
    statusLine.textContent=error.message;
  }
  if(epoch!==chatEpoch)return;
  surface.hidden=!chatVisible();
  if(chatVisible()||document.querySelector('#workspace-frame')){
    chatTimer=setTimeout(()=>pollChat(epoch),1500);
  }
}
function mountChat(){
  if(!state.paired){resetChat();return}
  clearTimeout(chatTimer);
  const surface=document.querySelector('#workspace-surface');
  if(!chatVisible())surface.hidden=true;
  pollChat(++chatEpoch);
}
document.addEventListener('visibilitychange',mountChat);
