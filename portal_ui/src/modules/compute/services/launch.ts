import axios from 'axios'

import { PORTAL_TOKEN_KEY } from '@/constants/auth'
import {
  DEFAULT_SESSION_RECLAIMED_MESSAGE,
  buildInlineSessionControlScript,
} from '@/modules/compute/services/sessionControl'
import http from '@/services/http'

type LaunchResponse = {
  status: string
  redirect_url: string
  connection_name: string
  session_id: string
  queue_id: number
  position: number
  pool_id: number | null
}

type QueueStatusResponse = {
  queue_id: number
  pool_id: number | null
  status: string
  position: number
  ready_expires_at?: string | null
  cancel_reason?: string | null
}

type QueueTicket = {
  queueId: number
  appId: number
  appName: string
  poolId: number
  popup: Window
}

const launchLock = new Map<number, number>()
const queuePollers = new Map<number, number>()
const COMPUTE_LAUNCH_EVENT = 'portal-compute-launch'

function escapeHtml(value: string) {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

function getPopupOrThrow() {
  const popup = window.open('', '_blank')
  if (!popup) {
    throw new Error('弹窗被浏览器拦截，请允许本站弹出窗口')
  }
  return popup
}

function renderWindow(popup: Window, title: string, body: string) {
  popup.document.open()
  popup.document.write(
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' +
      `<title>${escapeHtml(title)}</title>` +
      '<style>*{margin:0;padding:0;box-sizing:border-box}body{display:flex;align-items:center;justify-content:center;min-height:100vh;font-family:"Segoe UI Variable Text","Aptos","Segoe UI","Microsoft YaHei",sans-serif;background:radial-gradient(circle at top,#1b2230 0,#0a0b0d 58%);color:#fff;padding:24px}.box{width:min(460px,100%);display:grid;gap:14px;padding:28px;border:1px solid rgba(255,255,255,.08);border-radius:28px;background:rgba(22,24,28,.92);box-shadow:0 28px 90px rgba(0,0,0,.34);text-align:left;backdrop-filter:blur(12px)}.eyebrow{font-size:12px;letter-spacing:.16em;text-transform:uppercase;color:#a8acb3}.headline{font-size:28px;line-height:1.08;font-weight:600}.meta{font-size:15px;line-height:1.65;color:#c4c9d1}.pill{display:inline-flex;align-items:center;min-height:32px;padding:4px 12px;border-radius:999px;background:rgba(0,82,255,.16);color:#8eb0ff;font-size:12px;font-weight:700;width:fit-content}.mono{font-family:Consolas,"JetBrains Mono",monospace;font-size:15px;color:#fff}.spinner{width:42px;height:42px;border:4px solid rgba(255,255,255,.14);border-top-color:#0052ff;border-radius:50%;animation:spin .8s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}.error{color:#ffb4bd}.divider{height:1px;background:rgba(255,255,255,.08);margin:2px 0 4px}</style></head><body>' +
      `<div class="box">${body}</div>` +
      '</body></html>',
  )
  popup.document.close()
}

function renderLoadingWindow(popup: Window, appName: string, message: string) {
  renderWindow(
    popup,
    `${appName} - 启动中`,
    `<div class="spinner"></div><span class="eyebrow">Remote Launch</span><h1 class="headline">${escapeHtml(appName)}</h1><p class="meta">${escapeHtml(message)}</p><div class="pill">正在接入资源池</div>`,
  )
}

function renderQueueWindow(popup: Window, appName: string, status: string, position: number) {
  let message = '正在排队...'
  if (status === 'ready') {
    message = '轮到你了，正在尝试启动...'
  } else if (status === 'launching') {
    message = '正在占用资源并启动...'
  }
  renderWindow(
    popup,
    `${appName} - 排队中`,
    `<span class="eyebrow">Queue Status</span><h1 class="headline">${escapeHtml(appName)}</h1><p class="meta">${escapeHtml(message)}</p><div class="divider"></div><span class="pill">当前位置</span><p class="mono">${position > 0 ? `#${position}` : '-'}</p>`,
  )
}

function renderTerminalQueueWindow(popup: Window, appName: string, message: string) {
  renderWindow(
    popup,
    `${appName} - 队列结束`,
    `<span class="eyebrow">Queue Result</span><h1 class="headline">${escapeHtml(appName)}</h1><p class="meta">${escapeHtml(message)}</p>`,
  )
}

function renderErrorWindow(popup: Window, appName: string, message: string) {
  renderWindow(
    popup,
    `${appName} - 启动失败`,
    `<span class="eyebrow error">Launch Failed</span><h1 class="headline error">启动失败</h1><p class="meta">${escapeHtml(message)}</p>`,
  )
}

function emitLaunchRefresh() {
  window.dispatchEvent(new CustomEvent(COMPUTE_LAUNCH_EVENT))
}

function resolveAxiosLikeResponse(error: unknown) {
  if (axios.isAxiosError(error)) {
    return error.response
  }
  if (error && typeof error === 'object' && 'response' in error) {
    return (error as { response?: { status?: number; data?: { detail?: string } } }).response
  }
  return undefined
}

function resolveLaunchErrorMessage(error: unknown) {
  const response = resolveAxiosLikeResponse(error)
  if (response) {
    const detail = typeof response.data?.detail === 'string' ? response.data.detail.trim() : ''
    if (detail) {
      return detail
    }
    if (response.status === 409) {
      return '当前启动请求与现有会话状态冲突，请稍后重试'
    }
  }
  return error instanceof Error ? error.message : '远程应用启动失败'
}

function stopQueuePolling(queueId: number) {
  const timer = queuePollers.get(queueId)
  if (timer) {
    window.clearInterval(timer)
    queuePollers.delete(queueId)
  }
}

function serializeInlineScriptJson(value: unknown): string {
  return JSON.stringify(value)
    .replaceAll('<', '\\u003c')
    .replaceAll('>', '\\u003e')
    .replaceAll('&', '\\u0026')
    .replaceAll('\u2028', '\\u2028')
    .replaceAll('\u2029', '\\u2029')
}

export function renderGuacamoleWindow(popup: Window, appName: string, redirectUrl: string, sessionId = '') {
  const token = localStorage.getItem(PORTAL_TOKEN_KEY) || ''
  const configJson = serializeInlineScriptJson({
    redirectUrl,
    sessionId,
    token,
    defaultReclaimMessage: DEFAULT_SESSION_RECLAIMED_MESSAGE,
  })

  popup.document.open()
  popup.document.write(
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' +
      `<title>${escapeHtml(appName)}</title>` +
      '<style>html,body{margin:0;padding:0;overflow:hidden;background:#0f172a}iframe{width:100vw;height:100vh;border:none}</style></head><body>' +
      `<iframe id="remote-session-frame" src="${escapeHtml(redirectUrl)}" allow="clipboard-read;clipboard-write" tabindex="-1"></iframe>` +
      '<script>' +
      `const cfg=${configJson};` +
      'const frame=document.getElementById("remote-session-frame");' +
      'const focusGuacamoleFrame=function(){try{frame.focus();if(frame.contentWindow){frame.contentWindow.focus();}}catch(e){}};' +
      'const notifySessionEnd=function(){if(!cfg.sessionId){return;}try{navigator.sendBeacon("/api/monitor/session-end",new Blob([JSON.stringify({session_id:cfg.sessionId})],{type:"application/json"}))}catch(e){}};' +
      'const stopTimers=function(){window.clearInterval(window.__portalHeartbeatTimer||0);window.clearInterval(window.__portalActivityTimer||0);window.clearInterval(window.__portalDisconnectTimer||0);if(window.__portalHeartbeatWorker){try{window.__portalHeartbeatWorker.terminate();}catch(e){}window.__portalHeartbeatWorker=null;}if(window.__portalHeartbeatWorkerUrl){try{URL.revokeObjectURL(window.__portalHeartbeatWorkerUrl);}catch(e){}window.__portalHeartbeatWorkerUrl="";}window.__portalHeartbeatTimer=0;window.__portalActivityTimer=0;window.__portalDisconnectTimer=0;};' +
      'const showClosedOverlay=function(heading,message,btnText){try{const mask=document.createElement("div");mask.setAttribute("style","position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;background:rgba(15,23,42,.88);font:15px/1.6 -apple-system,BlinkMacSystemFont,Segoe UI,Microsoft YaHei,sans-serif;color:#fff;padding:24px");const box=document.createElement("div");box.setAttribute("style","max-width:460px;width:100%;padding:28px;border-radius:16px;background:#1e293b;border:1px solid rgba(255,255,255,.14);text-align:center;box-shadow:0 24px 60px rgba(0,0,0,.45)");const title=document.createElement("div");title.setAttribute("style","font-size:18px;font-weight:600;margin-bottom:10px;color:#fca5a5");title.textContent=heading;const desc=document.createElement("div");desc.setAttribute("style","color:#e2e8f0;margin-bottom:18px");desc.textContent=message;const btn=document.createElement("button");btn.type="button";btn.textContent=btnText;btn.setAttribute("style","padding:9px 20px;border:none;border-radius:8px;background:#2563eb;color:#fff;font-size:14px;cursor:pointer");btn.addEventListener("click",function(){window.close();});box.appendChild(title);box.appendChild(desc);box.appendChild(btn);mask.appendChild(box);document.body.appendChild(mask);}catch(e){}};' +
      'const closePopupWithNotice=function(message){if(window.__portalClosing){return;}window.__portalClosing=true;stopTimers();notifySessionEnd();showClosedOverlay("会话已断开",message||cfg.defaultReclaimMessage,"关闭标签页");};' +
      'const closePopupAfterAppExit=function(){if(window.__portalClosing){return;}window.__portalClosing=true;stopTimers();notifySessionEnd();showClosedOverlay("应用已退出","远程应用已关闭，正在关闭此标签页...","关闭标签页");try{window.close();}catch(e){}};' +
      buildInlineSessionControlScript() +
      'const control=createPortalSessionControl({onReclaimed:closePopupWithNotice});' +
      'let lastActivitySentAt=0;' +
      'let sawGuacConnected=false;' +
      'const checkGuacamoleDisconnect=function(){if(window.__portalClosing){return;}try{const win=frame.contentWindow;const doc=frame.contentDocument;if(!win||!win.angular||!doc){return;}const view=doc.querySelector(".client-view");if(!view){return;}const scope=win.angular.element(view).scope();if(!scope){return;}const clients=scope.clientGroup&&Array.isArray(scope.clientGroup.clients)?scope.clientGroup.clients:(scope.client?[scope.client]:[]);const c=clients[0];const state=c&&c.clientState?String(c.clientState.connectionState||"").toUpperCase():"";if(state==="CONNECTED"){sawGuacConnected=true;return;}if(sawGuacConnected&&state==="DISCONNECTED"){closePopupAfterAppExit();}}catch(e){}};' +
      'const postMonitor=function(url){if(!cfg.sessionId||!control.shouldReport()){return;}fetch(url,{method:"POST",headers:{"Authorization":"Bearer "+cfg.token,"Content-Type":"application/json"},body:JSON.stringify({session_id:cfg.sessionId})}).then(function(resp){if(!control.shouldReport()||resp.ok){return;}return resp.json().catch(function(){return null;}).then(function(payload){const decision=control.processResponse(resp.status,payload);if(decision&&decision.reclaimed){stopTimers();}});}).catch(function(){control.processNetworkError();});};' +
      'const activity=function(force){if(window.__portalClosing||!cfg.sessionId){return;}const now=Date.now();if(!force&&now-lastActivitySentAt<10000){return;}lastActivitySentAt=now;postMonitor("/api/monitor/activity");};' +
      'const bindIframeActivity=function(){try{const doc=frame.contentDocument;if(!doc||doc.__portalActivityBound){return;}doc.__portalActivityBound=true;const onAct=function(){activity(false);};doc.addEventListener("mousedown",onAct,true);doc.addEventListener("keydown",onAct,true);doc.addEventListener("wheel",onAct,{capture:true,passive:true});doc.addEventListener("touchstart",onAct,{capture:true,passive:true});doc.addEventListener("mousemove",onAct,{capture:true,passive:true});}catch(e){}};' +
      'const showPasteToast=function(text,isErr){try{let el=document.getElementById("__portal-paste-toast");if(!el){el=document.createElement("div");el.id="__portal-paste-toast";el.setAttribute("style","position:fixed;top:46px;right:14px;z-index:2147483646;padding:7px 12px;border-radius:10px;font:12px/1.4 -apple-system,BlinkMacSystemFont,Segoe UI,Microsoft YaHei,sans-serif;color:#fff;box-shadow:0 10px 28px rgba(0,0,0,.35);pointer-events:none;transition:opacity .2s ease");document.body.appendChild(el);}el.style.background=isErr?"rgba(185,28,28,.94)":"rgba(15,23,42,.9)";el.textContent=text;el.style.opacity="1";window.clearTimeout(window.__portalPasteToastTimer||0);window.__portalPasteToastTimer=window.setTimeout(function(){el.style.opacity="0";},isErr?4200:1800);}catch(e){}};' +
      'const bindIframePasteBridge=function(){try{const win=frame.contentWindow;const doc=frame.contentDocument;if(!win||!doc||!doc.body||doc.__portalPasteBound){return;}if(win.isSecureContext&&win.navigator&&win.navigator.clipboard&&win.navigator.clipboard.readText){return;}const getManaged=function(){if(!win.angular){return null;}const view=doc.querySelector(".client-view");if(!view){return null;}const scope=win.angular.element(view).scope();if(!scope){return null;}const clients=scope.clientGroup&&Array.isArray(scope.clientGroup.clients)?scope.clientGroup.clients:(scope.client?[scope.client]:[]);return {scope:scope,managed:clients[0]||null};};const ctx0=getManaged();if(!ctx0||!ctx0.managed||!ctx0.managed.client){return;}doc.__portalPasteBound=true;let physicalCtrlDown=false;let pasteBusy=false;let pendingFinish=null;const debugState={lastEvent:"",lastLen:0,lastAck:null,lastError:""};win.__portalPasteDebug=debugState;window.__portalPasteDebug=debugState;const sink=doc.createElement("textarea");sink.id="__portal-paste-sink";sink.tabIndex=-1;sink.setAttribute("autocomplete","off");sink.setAttribute("style","position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;border:0;padding:0;margin:0;resize:none;overflow:hidden;");doc.body.appendChild(sink);const isKeyV=function(e){const code=String(e.code||"");const key=String(e.key||"").toLowerCase();return code==="KeyV"||key==="v";};const sendPasteKeys=function(guacClient,forceCtrl){const needCtrl=forceCtrl||!physicalCtrlDown;if(needCtrl){guacClient.sendKeyEvent(1,0xFFE3);}guacClient.sendKeyEvent(1,0x0076);guacClient.sendKeyEvent(0,0x0076);if(needCtrl){guacClient.sendKeyEvent(0,0xFFE3);}};const encodeUtf8Base64=function(str){const bytes=new TextEncoder().encode(str);let bin="";for(let i=0;i<bytes.length;i++){bin+=String.fromCharCode(bytes[i]);}return win.btoa(bin);};const pushTextToRemote=function(guacClient,text,autoPaste,forceCtrl){debugState.lastLen=typeof text==="string"?text.length:0;debugState.lastAck=null;debugState.lastError="";if(typeof text!=="string"||!text.length){if(autoPaste){try{sendPasteKeys(guacClient,forceCtrl);}catch(err){debugState.lastError=String(err);}}pasteBusy=false;return;}let fired=false;let fallbackSendTimer=0;const triggerPaste=function(delayMs){if(fired){return;}fired=true;if(fallbackSendTimer){win.clearTimeout(fallbackSendTimer);fallbackSendTimer=0;}win.setTimeout(function(){if(autoPaste){try{sendPasteKeys(guacClient,forceCtrl);}catch(err){debugState.lastError=String(err);}}pasteBusy=false;},delayMs);};if(typeof guacClient.createClipboardStream!=="function"){debugState.lastError="no createClipboardStream";triggerPaste(0);return;}try{const stream=guacClient.createClipboardStream("text/plain");const onAck=function(status){debugState.lastAck=status?status.code:0;if(status&&status.code&&status.code!==0){debugState.lastError="clipboard ack "+status.code;showPasteToast("远程会话拒绝写入剪贴板 (code="+status.code+")，请检查 disable_paste 或重建会话",true);if(fallbackSendTimer){win.clearTimeout(fallbackSendTimer);fallbackSendTimer=0;}fired=true;pasteBusy=false;return;}triggerPaste(60);};if(win.Guacamole&&win.Guacamole.StringWriter){const writer=new win.Guacamole.StringWriter(stream);writer.onack=onAck;for(let i=0;i<text.length;i+=4096){writer.sendText(text.slice(i,i+4096));}writer.sendEnd();}else{stream.onack=onAck;for(let i=0;i<text.length;i+=4096){stream.sendBlob(encodeUtf8Base64(text.slice(i,i+4096)));}stream.sendEnd();}fallbackSendTimer=win.setTimeout(function(){triggerPaste(0);},220);}catch(err){debugState.lastError=String(err);showPasteToast("粘贴桥接异常: "+debugState.lastError,true);triggerPaste(0);}};const handlePasteEvent=function(pe){const txt=(pe.clipboardData&&typeof pe.clipboardData.getData==="function")?pe.clipboardData.getData("text/plain"):"";debugState.lastEvent="paste";if(pendingFinish){pe.preventDefault();pe.stopPropagation();pe.stopImmediatePropagation();const fn=pendingFinish;pendingFinish=null;fn(txt);return;}const cur=getManaged();if(!cur||!cur.managed||!cur.managed.client){return;}const state=cur.managed.clientState?String(cur.managed.clientState.connectionState||"").toUpperCase():"";if(state!=="CONNECTED"||pasteBusy){return;}pe.preventDefault();pe.stopPropagation();pe.stopImmediatePropagation();pasteBusy=true;pushTextToRemote(cur.managed.client,txt,true,false);};win.addEventListener("paste",handlePasteEvent,true);sink.addEventListener("input",function(){if(pendingFinish&&sink.value){debugState.lastEvent="sink-input";const fn=pendingFinish;pendingFinish=null;fn(sink.value);}});win.addEventListener("keyup",function(e){if(e.key==="Control"){physicalCtrlDown=false;return;}if(pasteBusy&&isKeyV(e)){e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();}},true);win.addEventListener("blur",function(){physicalCtrlDown=false;});win.addEventListener("keydown",function(e){if(e.key==="Control"){physicalCtrlDown=true;return;}if(!e.ctrlKey||e.altKey||e.metaKey||!isKeyV(e)){return;}const cur=getManaged();if(!cur||!cur.managed||!cur.managed.client){return;}const state=cur.managed.clientState?String(cur.managed.clientState.connectionState||"").toUpperCase():"";if(state!=="CONNECTED"){return;}if(e.repeat||pasteBusy){e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();return;}pasteBusy=true;debugState.lastEvent="keydown-ctrl-v";e.stopPropagation();e.stopImmediatePropagation();const prevActive=doc.activeElement;const guacClient=cur.managed.client;let done=false;let fallbackTimer=0;const finish=function(text){if(done){return;}done=true;pendingFinish=null;if(fallbackTimer){win.clearTimeout(fallbackTimer);}sink.value="";try{if(prevActive&&prevActive!==sink&&prevActive.focus){prevActive.focus({preventScroll:true});}focusGuacamoleFrame();}catch(err){}pushTextToRemote(guacClient,text,true,false);};pendingFinish=finish;sink.value="";try{sink.focus({preventScroll:true});sink.select();}catch(err){}fallbackTimer=win.setTimeout(function(){finish(sink.value);},160);},true);}catch(e){window.__portalPasteDebug={lastError:String(e)};}};' +
      'frame.addEventListener("load",focusGuacamoleFrame);' +
      'frame.addEventListener("load",function(){bindIframeActivity();bindIframePasteBridge();activity(true);});' +
      'window.setTimeout(function(){focusGuacamoleFrame();bindIframeActivity();bindIframePasteBridge();},0);' +
      'window.setTimeout(function(){focusGuacamoleFrame();bindIframeActivity();bindIframePasteBridge();},300);' +
      'window.setTimeout(function(){focusGuacamoleFrame();bindIframeActivity();bindIframePasteBridge();},1000);' +
      'if(cfg.sessionId){try{const wb=new Blob(["setInterval(function(){postMessage(1)},30000)"],{type:"text/javascript"});window.__portalHeartbeatWorkerUrl=URL.createObjectURL(wb);const wk=new Worker(window.__portalHeartbeatWorkerUrl);window.__portalHeartbeatWorker=wk;wk.onmessage=function(){try{frame.contentWindow.postMessage("keepalive","*");}catch(e){}postMonitor("/api/monitor/heartbeat");};}catch(e){window.__portalHeartbeatTimer=window.setInterval(function(){postMonitor("/api/monitor/heartbeat");},30000);}}' +
      'window.__portalActivityTimer=window.setInterval(function(){bindIframeActivity();bindIframePasteBridge();if(document.hasFocus()){activity(true);}},15000);' +
      'window.__portalDisconnectTimer=window.setInterval(function(){bindIframePasteBridge();checkGuacamoleDisconnect();},800);' +
      'window.addEventListener("focus",function(){activity(false);});' +
      'window.addEventListener("focus",focusGuacamoleFrame);' +
      'document.addEventListener("click",function(){activity(false);},true);' +
      'document.addEventListener("click",focusGuacamoleFrame,true);' +
      'document.addEventListener("keydown",function(){activity(false);},true);' +
      'window.addEventListener("beforeunload",function(){if(!window.__portalClosing&&control.shouldReport()){window.__portalClosing=true;control.stop();stopTimers();notifySessionEnd();return;}window.__portalClosing=true;control.stop();stopTimers();});' +
      '</script></body></html>',
  )
  popup.document.close()
}

async function requestLaunch(appId: number, queueId?: number) {
  const response = await http.post<LaunchResponse>(`/api/remote-apps/launch/${appId}`, queueId ? { queue_id: queueId } : undefined)
  return response.data
}

async function requestQueueStatus(queueId: number) {
  const response = await http.get<QueueStatusResponse>(`/api/remote-apps/queue/${queueId}`)
  return response.data
}

function startQueuePolling(ticket: QueueTicket) {
  if (queuePollers.has(ticket.queueId)) {
    return
  }

  const timer = window.setInterval(async () => {
    try {
      const status = await requestQueueStatus(ticket.queueId)
      if (ticket.popup.closed) {
        stopQueuePolling(ticket.queueId)
        return
      }
      if (status.status === 'ready') {
        stopQueuePolling(ticket.queueId)
        await launchIntoPopup({
          appId: ticket.appId,
          appName: ticket.appName,
          poolId: ticket.poolId,
          popup: ticket.popup,
          queueId: ticket.queueId,
        })
        return
      }
      if (status.status === 'cancelled' || status.status === 'expired' || status.status === 'fulfilled') {
        stopQueuePolling(ticket.queueId)
        renderTerminalQueueWindow(ticket.popup, ticket.appName, status.cancel_reason || `排队状态：${status.status}`)
        return
      }
      renderQueueWindow(ticket.popup, ticket.appName, status.status, status.position)
    } catch (error) {
      stopQueuePolling(ticket.queueId)
      renderErrorWindow(
        ticket.popup,
        ticket.appName,
        error instanceof Error ? error.message : '排队状态查询失败',
      )
    }
  }, 5000)

  queuePollers.set(ticket.queueId, timer)
}

async function launchIntoPopup({
  appId,
  appName,
  poolId,
  popup,
  queueId,
}: {
  appId: number
  appName: string
  poolId: number
  popup: Window
  queueId?: number
}) {
  renderLoadingWindow(popup, appName, queueId ? '正在接入远程应用...' : '正在启动远程应用...')
  const payload = await requestLaunch(appId, queueId)
  if (payload.status === 'started' && payload.redirect_url) {
    if (payload.queue_id) {
      stopQueuePolling(payload.queue_id)
    }
    renderGuacamoleWindow(popup, appName, payload.redirect_url, payload.session_id)
    emitLaunchRefresh()
    return
  }
  if (payload.queue_id) {
    renderQueueWindow(popup, appName, payload.status, payload.position)
    startQueuePolling({
      queueId: payload.queue_id,
      appId,
      appName,
      poolId: payload.pool_id || poolId,
      popup,
    })
    emitLaunchRefresh()
    return
  }
  throw new Error(`未知启动状态：${payload.status}`)
}

export async function launchRemoteApp(appId: number, appName: string, poolId: number) {
  const previousLaunchAt = launchLock.get(appId) || 0
  if (Date.now() - previousLaunchAt < 3000) {
    return
  }
  launchLock.set(appId, Date.now())

  const popup = getPopupOrThrow()
  try {
    await launchIntoPopup({ appId, appName, poolId, popup })
  } catch (error) {
    const message = resolveLaunchErrorMessage(error)
    renderErrorWindow(popup, appName, message)
    throw error
  } finally {
    launchLock.delete(appId)
  }
}
