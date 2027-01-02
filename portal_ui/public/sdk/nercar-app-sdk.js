/* Nercar Simulation App SDK (Browser postMessage Bridge v1.0.0) */
(function (global) {
  'use strict'

  const CHANNEL = 'nercar-app-sdk-v1'
  const SDK_MARKER = 'NERCAR_SDK_V1_MARKER'
  let reqCounter = 1
  const pending = new Map()
  const cancelListeners = new Set()
  let hostOrigin = '*'

  function send(action, payload) {
    return new Promise((resolve, reject) => {
      if (!global.parent || global.parent === global) {
        reject(new Error('未在门户宿主 iframe 中运行'))
        return
      }
      const id = `req_${reqCounter++}`
      pending.set(id, { resolve, reject })
      global.parent.postMessage({ channel: CHANNEL, type: 'request', id, action, payload: payload || {} }, hostOrigin)
    })
  }

  global.addEventListener('message', (event) => {
    const msg = event.data
    if (!msg || msg.channel !== CHANNEL) return
    if (msg.type === 'response' && pending.has(msg.id)) {
      const waiter = pending.get(msg.id)
      pending.delete(msg.id)
      if (msg.ok) waiter.resolve(msg.data)
      else waiter.reject(new Error(msg.error || '宿主调用失败'))
      return
    }
    if (msg.type === 'event' && msg.action === 'nercar:task:cancel') {
      cancelListeners.forEach((fn) => {
        try {
          fn(msg.payload || {})
        } catch (_) {
          // ignore listener error
        }
      })
    }
  })

  global.NercarAppSDK = {
    version: '1.0.0',
    marker: SDK_MARKER,
    init(options) {
      if (options && options.hostOrigin) hostOrigin = options.hostOrigin
      return send('init', {})
    },
    createTask(payload) {
      return send('task.create', payload)
    },
    reportProgress(taskId, progressPercent, stageLabel, status) {
      return send('task.progress', {
        task_id: taskId,
        progress_percent: progressPercent,
        stage_label: stageLabel || '',
        status: status || 'running',
      })
    },
    appendLogs(taskId, items) {
      return send('task.logs', { task_id: taskId, items: items || [] })
    },
    registerArtifact(taskId, artifact) {
      return send('task.artifact', { task_id: taskId, ...artifact })
    },
    completeTask(taskId, resultSummary) {
      return send('task.complete', { task_id: taskId, result_summary: resultSummary || {} })
    },
    failTask(taskId, errorMessage) {
      return send('task.fail', { task_id: taskId, error_message: errorMessage || '执行失败' })
    },
    listWorkspace(path) {
      return send('workspace.list', { path: path || '' })
    },
    onCancel(listener) {
      if (typeof listener === 'function') cancelListeners.add(listener)
      return () => cancelListeners.delete(listener)
    },
  }
})(window)
