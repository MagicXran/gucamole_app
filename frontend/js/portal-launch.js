// ---- 防重复点击锁 ----
var _launchLock = {};
var _queueTickets = {};
var _queuePollers = {};
var _queueRenderTicker = 0;

function _getQueueUi() {
    return window.PortalQueueUI || null;
}

async function launchApp(appId, appName, poolId) {
    await _launchWithWindow(appId, appName, poolId, null, false);
}

function _openLaunchWindow() {
    return window.open('about:blank', '_blank');
}

function _renderLoadingWindow(win, title, text) {
    if (!win || win.closed) return;
    win.document.open();
    win.document.write(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' +
        '<title>' + title + '</title>' +
        '<style>*{margin:0;padding:0}body{display:flex;align-items:center;justify-content:center;height:100vh;font-family:-apple-system,BlinkMacSystemFont,\"Segoe UI\",\"Microsoft YaHei\",sans-serif;background:#1a1a2e;color:#fff}.spinner{width:40px;height:40px;margin:0 auto 1rem;border:4px solid rgba(255,255,255,0.2);border-top-color:#fff;border-radius:50%;animation:spin .8s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}</style></head><body>' +
        '<div style="text-align:center"><div class="spinner"></div><p>' + text + '</p></div>' +
        '</body></html>'
    );
    win.document.close();
}

function _renderQueueWindow(win, appName, status, position) {
    if (!win || win.closed) return;
    var safeName = escapeHtml(appName);
    var message = '正在排队...';
    if (status === 'ready') message = '轮到你了，正在尝试启动...';
    else if (status === 'launching') message = '正在占用资源并启动...';

    win.document.open();
    win.document.write(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' +
        '<title>' + safeName + ' - 排队中</title>' +
        '<style>*{margin:0;padding:0;box-sizing:border-box}body{display:flex;align-items:center;justify-content:center;height:100vh;font-family:-apple-system,BlinkMacSystemFont,\"Segoe UI\",\"Microsoft YaHei\",sans-serif;background:linear-gradient(135deg,#1f2a44,#314c7a);color:#fff;padding:1.5rem}.box{max-width:420px;background:rgba(255,255,255,.08);padding:1.5rem;border-radius:18px;text-align:center;backdrop-filter:blur(10px)}.pill{display:inline-block;background:rgba(255,255,255,.14);padding:.2rem .7rem;border-radius:999px;font-size:.8rem;margin-bottom:.9rem}.desc{font-size:.92rem;color:rgba(255,255,255,.84);margin-top:.5rem}</style></head><body>' +
        '<div class="box"><div class="pill">资源池排队</div><h1 style="font-size:1.15rem">' + safeName + '</h1><p style="margin-top:.9rem;font-size:1rem">' + escapeHtml(message) + '</p><p class="desc">当前位置: ' + (position > 0 ? ('#' + position) : '-') + '</p><p class="desc">保持此窗口开启，轮到时会自动继续。</p></div>' +
        '</body></html>'
    );
    win.document.close();
}

function _renderQueueTerminalWindow(win, appName, message) {
    if (!win || win.closed) return;
    var safeName = escapeHtml(appName);
    var safeMessage = escapeHtml(message || '排队状态已结束');
    win.document.open();
    win.document.write(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' +
        '<title>' + safeName + ' - 队列结束</title>' +
        '<style>*{margin:0;padding:0;box-sizing:border-box}body{display:flex;align-items:center;justify-content:center;height:100vh;font-family:-apple-system,BlinkMacSystemFont,\"Segoe UI\",\"Microsoft YaHei\",sans-serif;background:linear-gradient(135deg,#2b1f3a,#5b2f56);color:#fff;padding:1.5rem}.box{max-width:420px;background:rgba(255,255,255,.08);padding:1.5rem;border-radius:18px;text-align:center;backdrop-filter:blur(10px)}</style></head><body>' +
        '<div class="box"><h1 style="font-size:1.1rem">' + safeName + '</h1><p style="margin-top:.8rem;font-size:.95rem">' + safeMessage + '</p></div>' +
        '</body></html>'
    );
    win.document.close();
}

function _renderGuacWindow(win, appName, data) {
    if (!win) {
        showError('弹窗被浏览器拦截，请允许本站弹出窗口');
        return;
    }
    var safeName = escapeHtml(appName);

    win.document.open();
    win.document.write(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>' + safeName + '</title><style>html,body{margin:0;padding:0;overflow:hidden}</style></head><body>' +
        '<iframe id="guac" src="' + escapeHtml(data.redirect_url) + '" style="width:100vw;height:100vh;border:none" allow="clipboard-read;clipboard-write" onload="this.focus()"></iframe>' +
        '<script>' +
        'var f=document.getElementById(\"guac\");' +
        'document.body.addEventListener(\"click\",function(){f.focus()});' +
        'document.addEventListener(\"keydown\",function(e){if(document.activeElement!==f){e.preventDefault();f.focus();}},true);' +
        'var wb=new Blob([\"setInterval(function(){postMessage(1)},30000)\"],{type:\"text/javascript\"});' +
        'var wkUrl=URL.createObjectURL(wb);' +
        'var wk=null;' +
        'var _hbFromWorker=false;' +
        'try{wk=new Worker(wkUrl);wk.onmessage=function(){try{f.contentWindow.postMessage(\"keepalive\",\"*\")}catch(e){}if(typeof window.__portalSendHeartbeat===\"function\"){window.__portalSendHeartbeat();}};_hbFromWorker=true;}catch(e){}' +
        'var _sid=\"' + (data.session_id || '') + '\";' +
        'var _token=\"' + getToken() + '\";' +
        'if(_sid){' +
        '  var _hbUrl=\"/api/monitor/heartbeat\";' +
        '  var _activityUrl=\"/api/monitor/activity\";' +
        '  var _endUrl=\"/api/monitor/session-end\";' +
        '  var _defaultReclaimMessage=\"该会话已被系统回收，请返回门户重新启动\";' +
        '  var _control=null;' +
        '  var _hbTimer=0;' +
        '  var _activityTimer=0;' +
        '  var _disconnectTimer=0;' +
        '  var _sawGuacConnected=false;' +
        '  var _activityHandler=null;' +
        '  var _lastActivitySentAt=0;' +
        '  var _notifySessionEnd=function(){' +
        '    try{navigator.sendBeacon(_endUrl,new Blob([JSON.stringify({session_id:_sid})],{type:\"application/json\"}))}catch(e){}' +
        '  };' +
        '  var _showClosedOverlay=function(heading,text){' +
        '    try{' +
        '      var _mask=document.createElement(\"div\");' +
        '      _mask.setAttribute(\"style\",\"position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;background:rgba(15,23,42,.88);font:15px/1.6 -apple-system,BlinkMacSystemFont,\\\"Segoe UI\\\",\\\"Microsoft YaHei\\\",sans-serif;color:#fff;padding:24px\");' +
        '      var _box=document.createElement(\"div\");' +
        '      _box.setAttribute(\"style\",\"max-width:460px;width:100%;padding:28px;border-radius:16px;background:#1e293b;border:1px solid rgba(255,255,255,.14);text-align:center\");' +
        '      var _title=document.createElement(\"div\");_title.setAttribute(\"style\",\"font-size:18px;font-weight:600;margin-bottom:10px;color:#fca5a5\");_title.textContent=heading;' +
        '      var _desc=document.createElement(\"div\");_desc.setAttribute(\"style\",\"color:#e2e8f0;margin-bottom:18px\");_desc.textContent=text;' +
        '      var _btn=document.createElement(\"button\");_btn.type=\"button\";_btn.textContent=\"关闭标签页\";_btn.setAttribute(\"style\",\"padding:9px 20px;border:none;border-radius:8px;background:#2563eb;color:#fff;font-size:14px;cursor:pointer\");_btn.addEventListener(\"click\",function(){window.close();});' +
        '      _box.appendChild(_title);_box.appendChild(_desc);_box.appendChild(_btn);_mask.appendChild(_box);document.body.appendChild(_mask);' +
        '    }catch(e){}' +
        '  };' +
        '  var _closePopupWithNotice=function(message){' +
        '    if(window.__portalReclaimClosing){return;}' +
        '    window.__portalReclaimClosing=true;' +
        '    _stopReporting();' +
        '    _notifySessionEnd();' +
        '    _showClosedOverlay(\"会话已断开\",(typeof message===\"string\"&&message)?message:_defaultReclaimMessage);' +
        '  };' +
        '  var _closePopupAfterAppExit=function(){' +
        '    if(window.__portalReclaimClosing){return;}' +
        '    window.__portalReclaimClosing=true;' +
        '    _stopReporting();' +
        '    _notifySessionEnd();' +
        '    _showClosedOverlay(\"应用已退出\",\"远程应用已关闭，正在关闭此标签页...\");' +
        '    try{window.close();}catch(e){}' +
        '  };' +
        '  var _createFallbackControl=function(){' +
        '    var _stopped=false;' +
        '    var _handled=false;' +
        '    return {' +
        '      shouldReport:function(){return !_stopped;},' +
        '      processNetworkError:function(){return {reclaimed:false,message:\"\"};},' +
        '      processResponse:function(status,payload){' +
        '        if(_stopped){return {reclaimed:true,message:_defaultReclaimMessage};}' +
        '        if(status===409&&payload&&(payload.code===\"session_reclaimed\"||payload.code===\"session_idle_reclaimed\")){' +
        '          _stopped=true;' +
        '          var _msg=(typeof payload.detail===\"string\"&&payload.detail)?payload.detail:_defaultReclaimMessage;' +
        '          if(!_handled){_handled=true;_closePopupWithNotice(_msg);}' +
        '          return {reclaimed:true,message:_msg};' +
        '        }' +
        '        return {reclaimed:false,message:\"\"};' +
        '      }' +
        '    };' +
        '  };' +
        '  var _stopReporting=function(){' +
        '    if(_hbTimer){clearInterval(_hbTimer);_hbTimer=0;}' +
        '    if(_activityTimer){clearInterval(_activityTimer);_activityTimer=0;}' +
        '    if(_disconnectTimer){clearInterval(_disconnectTimer);_disconnectTimer=0;}' +
        '    window.__portalSendHeartbeat=null;' +
        '    if(wk){try{wk.terminate();}catch(e){}wk=null;}' +
        '    if(wkUrl){try{URL.revokeObjectURL(wkUrl);}catch(e){}wkUrl=\"\";}' +
        '    if(_activityHandler){' +
        '      window.removeEventListener(\"focus\",_activityHandler);' +
        '      document.removeEventListener(\"click\",_activityHandler,true);' +
        '      document.removeEventListener(\"keydown\",_activityHandler,true);' +
        '      _activityHandler=null;' +
        '    }' +
        '  };' +
        '  var _postMonitor=function(url){' +
        '    if(!_control||!_control.shouldReport()){return;}' +
        '    fetch(url,{method:\"POST\",headers:{\"Authorization\":\"Bearer \"+_token,\"Content-Type\":\"application/json\"},body:JSON.stringify({session_id:_sid})})' +
        '      .then(function(resp){' +
        '        if(!_control||!_control.shouldReport()||resp.ok){return;}' +
        '        return resp.json().catch(function(){return null;}).then(function(payload){' +
        '          var decision=_control.processResponse(resp.status,payload);' +
        '          if(decision&&decision.reclaimed){_stopReporting();}' +
        '        });' +
        '      })' +
        '      .catch(function(err){if(_control){_control.processNetworkError(err);}});' +
        '  };' +
        '  var _bindIframeActivity=function(){' +
        '    try{' +
        '      var _doc=f.contentDocument;' +
        '      if(!_doc||_doc.__portalActivityBound){return;}' +
        '      _doc.__portalActivityBound=true;' +
        '      var _onAct=function(){if(_activityHandler){_activityHandler(false);}};' +
        '      _doc.addEventListener(\"mousedown\",_onAct,true);' +
        '      _doc.addEventListener(\"keydown\",_onAct,true);' +
        '      _doc.addEventListener(\"wheel\",_onAct,{capture:true,passive:true});' +
        '      _doc.addEventListener(\"touchstart\",_onAct,{capture:true,passive:true});' +
        '      _doc.addEventListener(\"mousemove\",_onAct,{capture:true,passive:true});' +
        '    }catch(e){}' +
        '  };' +
        '  var _showPasteToast=function(text,isErr){' +
        '    try{' +
        '      var _el=document.getElementById(\"__portal-paste-toast\");' +
        '      if(!_el){_el=document.createElement(\"div\");_el.id=\"__portal-paste-toast\";_el.setAttribute(\"style\",\"position:fixed;top:46px;right:14px;z-index:2147483646;padding:7px 12px;border-radius:10px;font:12px/1.4 -apple-system,BlinkMacSystemFont,\\\"Segoe UI\\\",\\\"Microsoft YaHei\\\",sans-serif;color:#fff;box-shadow:0 10px 28px rgba(0,0,0,.35);pointer-events:none;transition:opacity .2s ease\");document.body.appendChild(_el);}' +
        '      _el.style.background=isErr?\"rgba(185,28,28,.94)\":\"rgba(15,23,42,.9)\";_el.textContent=text;_el.style.opacity=\"1\";' +
        '      clearTimeout(window.__portalPasteToastTimer||0);window.__portalPasteToastTimer=setTimeout(function(){_el.style.opacity=\"0\";},isErr?4200:1800);' +
        '    }catch(e){}' +
        '  };' +
        '  var _bindIframePasteBridge=function(){' +
        '    try{' +
        '      var _win=f.contentWindow;var _doc=f.contentDocument;' +
        '      if(!_win||!_doc||!_doc.body||_doc.__portalPasteBound){return;}' +
        '      if(_win.isSecureContext&&_win.navigator&&_win.navigator.clipboard&&_win.navigator.clipboard.readText){return;}' +
        '      var _getManaged=function(){' +
        '        if(!_win.angular){return null;}' +
        '        var _view=_doc.querySelector(\".client-view\");if(!_view){return null;}' +
        '        var _scope=_win.angular.element(_view).scope();if(!_scope){return null;}' +
        '        var _clients=_scope.clientGroup&&Array.isArray(_scope.clientGroup.clients)?_scope.clientGroup.clients:(_scope.client?[_scope.client]:[]);' +
        '        return {scope:_scope,managed:_clients[0]||null};' +
        '      };' +
        '      var _ctx0=_getManaged();if(!_ctx0||!_ctx0.managed||!_ctx0.managed.client){return;}' +
        '      _doc.__portalPasteBound=true;' +
        '      var _physicalCtrlDown=false;var _pasteBusy=false;var _pendingFinish=null;' +
        '      var _dbg={lastEvent:\"\",lastLen:0,lastAck:null,lastError:\"\"};_win.__portalPasteDebug=_dbg;window.__portalPasteDebug=_dbg;' +
        '      var _sink=_doc.createElement(\"textarea\");_sink.id=\"__portal-paste-sink\";_sink.tabIndex=-1;_sink.setAttribute(\"autocomplete\",\"off\");' +
        '      _sink.setAttribute(\"style\",\"position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;border:0;padding:0;margin:0;resize:none;overflow:hidden;\");' +
        '      _doc.body.appendChild(_sink);' +
        '      var _isKeyV=function(e){return String(e.code||\"\")===\"KeyV\"||String(e.key||\"\").toLowerCase()===\"v\";};' +
        '      var _sendPasteKeys=function(gc,forceCtrl){var _nc=forceCtrl||!_physicalCtrlDown;if(_nc){gc.sendKeyEvent(1,0xFFE3);}gc.sendKeyEvent(1,0x0076);gc.sendKeyEvent(0,0x0076);if(_nc){gc.sendKeyEvent(0,0xFFE3);}};' +
        '      var _encB64=function(str){var _b=new TextEncoder().encode(str);var _s=\"\";for(var _i=0;_i<_b.length;_i++){_s+=String.fromCharCode(_b[_i]);}return _win.btoa(_s);};' +
        '      var _pushTextToRemote=function(gc,text,autoPaste,forceCtrl){' +
        '        _dbg.lastLen=typeof text===\"string\"?text.length:0;_dbg.lastAck=null;_dbg.lastError=\"\";' +
        '        if(typeof text!==\"string\"||!text.length){if(autoPaste){try{_sendPasteKeys(gc,forceCtrl);}catch(err){_dbg.lastError=String(err);}}_pasteBusy=false;return;}' +
        '        var _fired=false;var _fbTimer=0;' +
        '        var _trig=function(ms){if(_fired){return;}_fired=true;if(_fbTimer){_win.clearTimeout(_fbTimer);_fbTimer=0;}_win.setTimeout(function(){if(autoPaste){try{_sendPasteKeys(gc,forceCtrl);}catch(err){_dbg.lastError=String(err);}}_pasteBusy=false;},ms);};' +
        '        if(typeof gc.createClipboardStream!==\"function\"){_dbg.lastError=\"no createClipboardStream\";_trig(0);return;}' +
        '        try{' +
        '          var _st=gc.createClipboardStream(\"text/plain\");' +
        '          var _onAck=function(st){_dbg.lastAck=st?st.code:0;if(st&&st.code&&st.code!==0){_dbg.lastError=\"clipboard ack \"+st.code;_showPasteToast(\"远程会话拒绝写入剪贴板 (code=\"+st.code+\")，请检查 disable_paste 或重建会话\",true);if(_fbTimer){_win.clearTimeout(_fbTimer);_fbTimer=0;}_fired=true;_pasteBusy=false;return;}_trig(60);};' +
        '          if(_win.Guacamole&&_win.Guacamole.StringWriter){var _wr=new _win.Guacamole.StringWriter(_st);_wr.onack=_onAck;for(var _i=0;_i<text.length;_i+=4096){_wr.sendText(text.slice(_i,_i+4096));}_wr.sendEnd();}' +
        '          else{_st.onack=_onAck;for(var _j=0;_j<text.length;_j+=4096){_st.sendBlob(_encB64(text.slice(_j,_j+4096)));}_st.sendEnd();}' +
        '          _fbTimer=_win.setTimeout(function(){_trig(0);},220);' +
        '        }catch(err){_dbg.lastError=String(err);_showPasteToast(\"粘贴桥接异常: \"+_dbg.lastError,true);_trig(0);}' +
        '      };' +
        '      var _onPaste=function(pe){' +
        '        var _txt=(pe.clipboardData&&typeof pe.clipboardData.getData===\"function\")?pe.clipboardData.getData(\"text/plain\"):\"\";_dbg.lastEvent=\"paste\";' +
        '        if(_pendingFinish){pe.preventDefault();pe.stopPropagation();pe.stopImmediatePropagation();var _fn=_pendingFinish;_pendingFinish=null;_fn(_txt);return;}' +
        '        var _cur=_getManaged();if(!_cur||!_cur.managed||!_cur.managed.client){return;}' +
        '        var _state=_cur.managed.clientState?String(_cur.managed.clientState.connectionState||\"\").toUpperCase():\"\";' +
        '        if(_state!==\"CONNECTED\"||_pasteBusy){return;}' +
        '        pe.preventDefault();pe.stopPropagation();pe.stopImmediatePropagation();_pasteBusy=true;_pushTextToRemote(_cur.managed.client,_txt,true,false);' +
        '      };' +
        '      _win.addEventListener(\"paste\",_onPaste,true);' +
        '      _sink.addEventListener(\"input\",function(){if(_pendingFinish&&_sink.value){_dbg.lastEvent=\"sink-input\";var _fn=_pendingFinish;_pendingFinish=null;_fn(_sink.value);}});' +
        '      _win.addEventListener(\"keyup\",function(e){if(e.key===\"Control\"){_physicalCtrlDown=false;return;}if(_pasteBusy&&_isKeyV(e)){e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();}},true);' +
        '      _win.addEventListener(\"blur\",function(){_physicalCtrlDown=false;});' +
        '      _win.addEventListener(\"keydown\",function(e){' +
        '        if(e.key===\"Control\"){_physicalCtrlDown=true;return;}' +
        '        if(!e.ctrlKey||e.altKey||e.metaKey||!_isKeyV(e)){return;}' +
        '        var _cur=_getManaged();if(!_cur||!_cur.managed||!_cur.managed.client){return;}' +
        '        var _state=_cur.managed.clientState?String(_cur.managed.clientState.connectionState||\"\").toUpperCase():\"\";' +
        '        if(_state!==\"CONNECTED\"){return;}' +
        '        if(e.repeat||_pasteBusy){e.preventDefault();e.stopPropagation();e.stopImmediatePropagation();return;}' +
        '        _pasteBusy=true;_dbg.lastEvent=\"keydown-ctrl-v\";e.stopPropagation();e.stopImmediatePropagation();' +
        '        var _prevActive=_doc.activeElement;var _gc=_cur.managed.client;var _done=false;var _timer=0;' +
        '        var _finish=function(text){' +
        '          if(_done){return;}_done=true;_pendingFinish=null;if(_timer){_win.clearTimeout(_timer);}' +
        '          _sink.value=\"\";' +
        '          try{if(_prevActive&&_prevActive!==_sink&&_prevActive.focus){_prevActive.focus({preventScroll:true});}f.focus();}catch(err){}' +
        '          _pushTextToRemote(_gc,text,true,false);' +
        '        };' +
        '        _pendingFinish=_finish;_sink.value=\"\";' +
        '        try{_sink.focus({preventScroll:true});_sink.select();}catch(err){}' +
        '        _timer=_win.setTimeout(function(){_finish(_sink.value);},160);' +
        '      },true);' +
        '    }catch(e){window.__portalPasteDebug={lastError:String(e)};}' +
        '  };' +
        '  var _checkGuacamoleDisconnect=function(){' +
        '    if(window.__portalReclaimClosing){return;}' +
        '    _bindIframePasteBridge();' +
        '    try{' +
        '      var _win=f.contentWindow;var _doc=f.contentDocument;' +
        '      if(!_win||!_win.angular||!_doc){return;}' +
        '      var _view=_doc.querySelector(\".client-view\");if(!_view){return;}' +
        '      var _scope=_win.angular.element(_view).scope();if(!_scope){return;}' +
        '      var _clients=_scope.clientGroup&&Array.isArray(_scope.clientGroup.clients)?_scope.clientGroup.clients:(_scope.client?[_scope.client]:[]);' +
        '      var _c=_clients[0];var _state=_c&&_c.clientState?String(_c.clientState.connectionState||\"\").toUpperCase():\"\";' +
        '      if(_state===\"CONNECTED\"){_sawGuacConnected=true;return;}' +
        '      if(_sawGuacConnected&&_state===\"DISCONNECTED\"){_closePopupAfterAppExit();}' +
        '    }catch(e){}' +
        '  };' +
        '  var _startReporting=function(){' +
        '    window.__portalSendHeartbeat=function(){_postMonitor(_hbUrl);};' +
        '    if(!_hbFromWorker){_hbTimer=setInterval(function(){_postMonitor(_hbUrl);},30000);}' +
        '    _activityHandler=function(force){var _now=Date.now();if(force!==true&&_now-_lastActivitySentAt<10000){return;}_lastActivitySentAt=_now;_postMonitor(_activityUrl);};' +
        '    f.addEventListener(\"load\",function(){_bindIframeActivity();_bindIframePasteBridge();_activityHandler(true);});' +
        '    _bindIframeActivity();_bindIframePasteBridge();' +
        '    _activityTimer=setInterval(function(){_bindIframeActivity();_bindIframePasteBridge();if(_control&&_control.shouldReport()&&document.hasFocus()){_activityHandler(true);}},15000);' +
        '    _disconnectTimer=setInterval(_checkGuacamoleDisconnect,800);' +
        '    window.addEventListener(\"focus\",_activityHandler);' +
        '    document.addEventListener(\"click\",_activityHandler,true);' +
        '    document.addEventListener(\"keydown\",_activityHandler,true);' +
        '  };' +
        '  import(\"/js/portal-session-control.js\")' +
        '    .then(function(mod){_control=mod.createPortalSessionControl({onReclaimed:_closePopupWithNotice});_startReporting();})' +
        '    .catch(function(){_control=_createFallbackControl();_startReporting();});' +
        '  window.addEventListener(\"beforeunload\",function(){_stopReporting();if(window.__portalReclaimClosing){return;}if(_control&&!_control.shouldReport()){return;}_notifySessionEnd();});' +
        '}' +
        '</script></body></html>'
    );
    win.document.close();
}

function _upsertQueueTicket(ticket) {
    _queueTickets[ticket.queueId] = Object.assign(_queueTickets[ticket.queueId] || {}, ticket);
    renderQueueTickets();
}

function _removeQueueTicket(queueId) {
    if (_queuePollers[queueId]) {
        clearInterval(_queuePollers[queueId]);
        delete _queuePollers[queueId];
    }
    delete _queueTickets[queueId];
    renderQueueTickets();
}

function renderQueueTickets() {
    var container = document.getElementById('queue-status');
    if (!container) return;
    var ids = Object.keys(_queueTickets);
    if (!ids.length) {
        if (_queueRenderTicker) {
            clearInterval(_queueRenderTicker);
            _queueRenderTicker = 0;
        }
        container.style.display = 'none';
        container.innerHTML = '';
        return;
    }
    if (!_queueRenderTicker) {
        _queueRenderTicker = setInterval(renderQueueTickets, 1000);
    }

    container.style.display = '';
    container.innerHTML = ids.map(function(id) {
        var ticket = _queueTickets[id];
        var queueUi = _getQueueUi();
        var described = queueUi
            ? queueUi.describeQueueTicket(ticket, Date.now())
            : {
                label: ticket.status,
                meta: '队列编号 #' + ticket.queueId + ' · 当前位置 ' + (ticket.position > 0 ? ('#' + ticket.position) : '-'),
            };
        var metaClass = (ticket.status === 'cancelled' || ticket.status === 'expired' || ticket.status === 'fulfilled')
            ? 'queue-ticket__meta queue-ticket__meta--terminal'
            : 'queue-ticket__meta';
        return '<div class="queue-ticket"><div class="queue-ticket__row"><div><div class="queue-ticket__title">' + escapeHtml(ticket.appName) + ' · ' + escapeHtml(described.label) + '</div><div class="' + metaClass + '">' + escapeHtml(described.meta) + '</div></div><div class="queue-ticket__actions">' +
            (ticket.status === 'ready' ? '<button class="queue-ticket__btn queue-ticket__btn--primary" onclick="resumeQueuedLaunch(' + ticket.queueId + ')">立即启动</button>' : '') +
            '<button class="queue-ticket__btn queue-ticket__btn--ghost" onclick="cancelQueuedLaunch(' + ticket.queueId + ')">取消</button></div></div></div>';
    }).join('');
}

async function cancelQueuedLaunch(queueId) {
    try {
        var resp = await fetch(API_BASE + '/queue/' + queueId, {
            method: 'DELETE',
            headers: authHeaders(),
        });
        if (resp.status === 401) { logout(); return; }
        if (!resp.ok) {
            var err = await resp.json().catch(function() { return {}; });
            showError(err.detail || '取消排队失败');
            return;
        }
        var ticket = _queueTickets[queueId];
        if (ticket && ticket.win && !ticket.win.closed) {
            ticket.win.close();
        }
        _removeQueueTicket(queueId);
    } catch (e) {
        showError('取消排队失败: ' + (e.message || ''));
    }
}

async function resumeQueuedLaunch(queueId) {
    var ticket = _queueTickets[queueId];
    if (!ticket) return;
    var win = ticket.win;
    if (!win || win.closed) {
        win = _openLaunchWindow();
        ticket.win = win;
    }
    if (!win) {
        showError('弹窗被浏览器拦截，请允许本站弹出窗口');
        return;
    }
    await _launchWithWindow(ticket.appId, ticket.appName, ticket.poolId, queueId, true);
}

function _startQueuePolling(queueId) {
    if (_queuePollers[queueId]) return;
    _queuePollers[queueId] = setInterval(function() {
        _pollQueueStatus(queueId);
    }, 5000);
}

async function _pollQueueStatus(queueId) {
    var ticket = _queueTickets[queueId];
    if (!ticket) return;
    try {
        var resp = await fetch(API_BASE + '/queue/' + queueId, { headers: authHeaders() });
        if (resp.status === 401) { logout(); return; }
        if (resp.status === 404) {
            _removeQueueTicket(queueId);
            return;
        }
        if (!resp.ok) return;
        var data = await resp.json();
        ticket.status = data.status;
        ticket.position = data.position || 0;
        ticket.readyExpiresAt = data.ready_expires_at || '';
        ticket.cancelReason = data.cancel_reason || '';
        if (ticket.status === 'cancelled' || ticket.status === 'expired' || ticket.status === 'fulfilled') {
            if (ticket.win && !ticket.win.closed) {
                var queueUi = _getQueueUi();
                var terminalInfo = queueUi
                    ? queueUi.describeQueueTicket(ticket, Date.now())
                    : { meta: '排队状态已结束' };
                _renderQueueTerminalWindow(ticket.win, ticket.appName, terminalInfo.meta);
                setTimeout(function(winRef) {
                    if (winRef && !winRef.closed) winRef.close();
                }, 2000, ticket.win);
            }
            _removeQueueTicket(queueId);
            return;
        }
        _upsertQueueTicket(ticket);
        if (ticket.win && !ticket.win.closed) {
            _renderQueueWindow(ticket.win, ticket.appName, ticket.status, ticket.position);
        }
        if (ticket.status === 'ready' && ticket.win && !ticket.win.closed) {
            await resumeQueuedLaunch(queueId);
        }
    } catch (e) {}
}

async function _launchWithWindow(appId, appName, poolId, queueId, skipLock) {
    if (!skipLock) {
        if (_launchLock[appId] && Date.now() - _launchLock[appId] < 3000) return;
        _launchLock[appId] = Date.now();
    }

    var win = queueId ? (_queueTickets[queueId] && _queueTickets[queueId].win) : null;
    if (!win || win.closed) {
        win = _openLaunchWindow();
    }
    if (!win) {
        showError('弹窗被浏览器拦截，请允许本站弹出窗口');
        if (!skipLock) delete _launchLock[appId];
        return;
    }

    var safeName = escapeHtml(appName);
    _renderLoadingWindow(win, safeName + ' - 加载中...', queueId ? ('正在接入 ' + safeName + ' ...') : ('正在启动 ' + safeName + '...'));

    try {
        var headers = authHeaders();
        var body = null;
        if (queueId) {
            headers = {
                'Authorization': headers.Authorization,
                'Content-Type': 'application/json',
            };
            body = JSON.stringify({ queue_id: queueId });
        }
        var resp = await fetch(API_BASE + '/launch/' + appId, {
            method: 'POST',
            headers: headers,
            body: body,
        });
        if (resp.status === 401) { win.close(); logout(); return; }
        if (!resp.ok) {
            var err = await resp.json().catch(function() { return {}; });
            throw new Error(err.detail || 'HTTP ' + resp.status);
        }
        var data = await resp.json();
        if (data.status === 'queued' || data.status === 'ready' || data.status === 'launching') {
            _upsertQueueTicket({
                queueId: data.queue_id,
                appId: appId,
                appName: appName,
                poolId: data.pool_id || poolId || 0,
                position: data.position || 0,
                status: data.status,
                win: win,
            });
            _renderQueueWindow(win, appName, data.status, data.position || 0);
            _startQueuePolling(data.queue_id);
            return;
        }
        if (queueId) {
            _removeQueueTicket(queueId);
        } else if (data.queue_id) {
            _removeQueueTicket(data.queue_id);
        }
        _renderGuacWindow(win, appName, data);
    } catch (e) {
        var safeMsg = escapeHtml(e.message || '未知错误');
        win.document.open();
        win.document.write(
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>\u542F\u52A8\u5931\u8D25</title><style>*{margin:0;padding:0}body{display:flex;align-items:center;justify-content:center;height:100vh;font-family:-apple-system,BlinkMacSystemFont,\"Segoe UI\",\"Microsoft YaHei\",sans-serif;background:#1a1a2e;color:#e74c3c}</style></head><body><div style="text-align:center"><p style="font-size:1.2rem">\u542F\u52A8\u5931\u8D25</p><p style="margin-top:.5rem;color:#aaa">' + safeMsg + '</p></div></body></html>'
        );
        win.document.close();
    } finally {
        if (!skipLock) {
            delete _launchLock[appId];
        }
    }
}

function renderCards(apps) {
    var grid = document.getElementById('app-grid');
    grid.innerHTML = '';

    apps.forEach(function(app) {
        var card = document.createElement('div');
        card.className = 'app-card' + ((!app.has_capacity || app.queued_count > 0) ? ' app-card--busy' : '');
        card.onclick = function() { launchApp(app.id, app.name, app.pool_id || 0); };

        var icon = ICON_MAP[app.icon] || ICON_MAP['desktop'];
        var appLabel = app.launch_target_label || (app.pool_id ? '容量池' : '独立运行');

        var iconSpan = document.createElement('span');
        iconSpan.className = 'app-card__icon';
        iconSpan.textContent = icon;

        var nameDiv = document.createElement('div');
        nameDiv.className = 'app-card__name';
        nameDiv.textContent = app.name;

        var protoDiv = document.createElement('div');
        protoDiv.className = 'app-card__protocol';
        protoDiv.textContent = app.protocol.toUpperCase() + ' \u00B7 ' + appLabel;

        var statsDiv = document.createElement('div');
        statsDiv.className = 'app-card__stats';

        var activePill = document.createElement('span');
        activePill.className = 'app-card__pill';
        activePill.textContent = '运行 ' + (app.active_count || 0) + '/' + (app.max_concurrent || 1);

        var queuePill = document.createElement('span');
        queuePill.className = 'app-card__pill';
        queuePill.textContent = '排队 ' + (app.queued_count || 0);

        statsDiv.appendChild(activePill);
        statsDiv.appendChild(queuePill);

        card.appendChild(iconSpan);
        card.appendChild(nameDiv);
        card.appendChild(protoDiv);
        card.appendChild(statsDiv);
        grid.appendChild(card);
    });
}
