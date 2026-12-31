export const DEFAULT_SESSION_RECLAIMED_MESSAGE = '该会话已被系统回收，请返回门户重新启动'

const SESSION_RECLAIMED_STATUS = 409
const SESSION_RECLAIMED_CODES = new Set(['session_reclaimed', 'session_idle_reclaimed'])

export type SessionReclaimDecision = {
  reclaimed: boolean
  message: string
}

type ReclaimPayload = {
  code?: unknown
  detail?: unknown
  message?: unknown
} | null | undefined

function pickReadableMessage(payload: ReclaimPayload): string {
  if (!payload || typeof payload !== 'object') {
    return ''
  }
  if (typeof payload.detail === 'string' && payload.detail.trim()) {
    return payload.detail.trim()
  }
  if (typeof payload.message === 'string' && payload.message.trim()) {
    return payload.message.trim()
  }
  return ''
}

export function detectSessionReclaimed(
  status: number,
  payload: ReclaimPayload,
  defaultMessage = DEFAULT_SESSION_RECLAIMED_MESSAGE,
): SessionReclaimDecision {
  if (status !== SESSION_RECLAIMED_STATUS || !payload || typeof payload !== 'object') {
    return { reclaimed: false, message: '' }
  }
  if (typeof payload.code !== 'string' || !SESSION_RECLAIMED_CODES.has(payload.code)) {
    return { reclaimed: false, message: '' }
  }
  return {
    reclaimed: true,
    message: pickReadableMessage(payload) || defaultMessage,
  }
}

export function createPortalSessionControl(options?: {
  onReclaimed?: (message: string) => void
  defaultMessage?: string
}) {
  const onReclaimed = typeof options?.onReclaimed === 'function' ? options.onReclaimed : null
  const defaultMessage = options?.defaultMessage || DEFAULT_SESSION_RECLAIMED_MESSAGE
  let stopped = false
  let reclaimHandled = false

  function stop() {
    if (stopped) {
      return false
    }
    stopped = true
    return true
  }

  function processResponse(status: number, payload: ReclaimPayload): SessionReclaimDecision {
    const decision = detectSessionReclaimed(status, payload, defaultMessage)
    if (!decision.reclaimed) {
      return decision
    }
    stop()
    if (!reclaimHandled && onReclaimed) {
      reclaimHandled = true
      onReclaimed(decision.message)
    }
    return decision
  }

  function processNetworkError(): SessionReclaimDecision {
    return { reclaimed: false, message: '' }
  }

  return {
    isStopped: () => stopped,
    shouldReport: () => !stopped,
    stop,
    processResponse,
    processNetworkError,
  }
}

export function buildInlineSessionControlScript(): string {
  return (
    'const createPortalSessionControl=function(options){' +
    'const onReclaimed=options&&typeof options.onReclaimed==="function"?options.onReclaimed:null;' +
    'const defaultMessage=(options&&options.defaultMessage)||cfg.defaultReclaimMessage;' +
    'let stopped=false;let reclaimHandled=false;' +
    'const stop=function(){if(stopped){return false;}stopped=true;return true;};' +
    'const pickMsg=function(p){if(!p||typeof p!=="object"){return "";}if(typeof p.detail==="string"&&p.detail.trim()){return p.detail.trim();}if(typeof p.message==="string"&&p.message.trim()){return p.message.trim();}return "";};' +
    'return{' +
    'isStopped:function(){return stopped;},' +
    'shouldReport:function(){return !stopped;},' +
    'stop:stop,' +
    'processNetworkError:function(){return {reclaimed:false,message:""};},' +
    'processResponse:function(status,payload){' +
    'if(status!==409||!payload||typeof payload!=="object"||(payload.code!=="session_reclaimed"&&payload.code!=="session_idle_reclaimed")){return {reclaimed:false,message:""};}' +
    'const msg=pickMsg(payload)||defaultMessage;' +
    'stop();' +
    'if(!reclaimHandled&&onReclaimed){reclaimHandled=true;onReclaimed(msg);}' +
    'return {reclaimed:true,message:msg};' +
    '}};};'
  )
}
