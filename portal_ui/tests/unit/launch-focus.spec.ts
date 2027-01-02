import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/http', () => ({
  default: {
    post: vi.fn(),
    get: vi.fn(),
  },
}))

const http = (await import('@/services/http')).default

describe('launchRemoteApp popup focus handling', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('renders the Guacamole iframe with Chromium-safe focus handoff', async () => {
    vi.mocked(http.post).mockResolvedValue({
      data: {
        status: 'started',
        redirect_url: 'http://127.0.0.1:8880/remote-session/#/client/app-token',
        connection_name: 'app_1',
        session_id: 'session-1',
        queue_id: 0,
        position: 0,
        pool_id: 1,
      },
      headers: {},
    } as never)

    let html = ''
    const popup = {
      closed: false,
      document: {
        open: vi.fn(),
        write: vi.fn((value: string) => {
          html += value
        }),
        close: vi.fn(),
      },
    } as unknown as Window
    vi.spyOn(window, 'open').mockReturnValue(popup)

    const { launchRemoteApp } = await import('@/modules/compute/services/launch')
    await launchRemoteApp(1, '记事本', 1)

    expect(html).toContain('id="remote-session-frame"')
    expect(html).toContain('tabindex="-1"')
    expect(html).toContain('focusGuacamoleFrame')
    expect(html).toContain('contentWindow.focus')
    expect(html).toContain('frame.addEventListener("load",focusGuacamoleFrame)')
    expect(html).toContain('window.addEventListener("focus",focusGuacamoleFrame)')
    expect(html).toContain('document.addEventListener("click",focusGuacamoleFrame,true)')
    expect(html).toContain('bindIframePasteBridge')
    expect(html).toContain('createClipboardStream("text/plain")')
    expect(html).toContain('win.addEventListener("keydown"')
    expect(html).toContain('stopImmediatePropagation()')
    expect(html).toContain('writer.onack=onAck')
    expect(html).toContain('code==="KeyV"')
    expect(html).toContain('new Worker(window.__portalHeartbeatWorkerUrl)')
    expect(html).toContain('postMonitor("/api/monitor/heartbeat")')
    expect(html).toContain('window.__portalHeartbeatWorker.terminate()')
    expect(html).not.toContain('__portal-paste-helper')
    expect(html).toContain('createPortalSessionControl')
    expect(html).not.toContain('/js/portal-session-control.js')
  })

  it('detects reclaim codes once and ignores transient network errors', async () => {
    const {
      DEFAULT_SESSION_RECLAIMED_MESSAGE,
      createPortalSessionControl,
      detectSessionReclaimed,
    } = await import('@/modules/compute/services/sessionControl')

    expect(detectSessionReclaimed(503, { code: 'service_unavailable' })).toEqual({
      reclaimed: false,
      message: '',
    })
    const notices: string[] = []
    const control = createPortalSessionControl({
      onReclaimed(message) {
        notices.push(message)
      },
    })
    expect(control.processNetworkError()).toEqual({ reclaimed: false, message: '' })
    expect(control.shouldReport()).toBe(true)
    expect(control.processResponse(409, { code: 'session_idle_reclaimed' })).toEqual({
      reclaimed: true,
      message: DEFAULT_SESSION_RECLAIMED_MESSAGE,
    })
    control.processResponse(409, { code: 'session_reclaimed', detail: 'ignored duplicate' })
    expect(control.isStopped()).toBe(true)
    expect(control.shouldReport()).toBe(false)
    expect(notices).toEqual([DEFAULT_SESSION_RECLAIMED_MESSAGE])
  })

  it('surfaces server detail instead of generic 409 text', async () => {
    vi.mocked(http.post).mockRejectedValue(
      Object.assign(new Error('Request failed with status code 409'), {
        response: {
          status: 409,
          data: {
            detail: '同一用户最多同时打开 1 个“记事本”实例，请先关闭现有窗口',
          },
        },
      }) as never,
    )

    let html = ''
    const popup = {
      closed: false,
      document: {
        open: vi.fn(),
        write: vi.fn((value: string) => {
          html += value
        }),
        close: vi.fn(),
      },
    } as unknown as Window
    vi.spyOn(window, 'open').mockReturnValue(popup)

    const { launchRemoteApp } = await import('@/modules/compute/services/launch')

    await expect(launchRemoteApp(1, '记事本', 1)).rejects.toThrow('Request failed with status code 409')
    expect(html).toContain('同一用户最多同时打开 1 个“记事本”实例，请先关闭现有窗口')
    expect(html).not.toContain('Request failed with status code 409')
  })

  it('keeps popup address bar isolated via iframe shell and skips monitor calls without sessionId', async () => {
    let html = ''
    const popup = {
      closed: false,
      document: {
        open: vi.fn(),
        write: vi.fn((value: string) => {
          html += value
        }),
        close: vi.fn(),
      },
    } as unknown as Window

    const { renderGuacamoleWindow } = await import('@/modules/compute/services/launch')
    renderGuacamoleWindow(popup, '材料淬透性', 'http://10.0.9.93:8880/remote-session/#/client/userapp_31?token=abc')

    expect(html).toContain('<iframe id="remote-session-frame"')
    expect(html).toContain('"sessionId":""')
    expect(html).toContain('if(!cfg.sessionId){return;}')
    expect(html).toContain('if(!cfg.sessionId||!control.shouldReport()){return;}')
    expect(html).toContain('if(cfg.sessionId){try{const wb=new Blob(')
    expect(html).toContain('bindIframePasteBridge')
    expect(html).toContain('checkGuacamoleDisconnect')
  })

  it('escapes script-breaking characters in inline config JSON and guards beforeunload', async () => {
    let html = ''
    const popup = {
      closed: false,
      document: {
        open: vi.fn(),
        write: vi.fn((value: string) => {
          html += value
        }),
        close: vi.fn(),
      },
    } as unknown as Window

    const { renderGuacamoleWindow } = await import('@/modules/compute/services/launch')
    renderGuacamoleWindow(
      popup,
      '测试</script>',
      'http://10.0.9.93:8880/remote-session/#/client/x?token=</script><script>alert(1)</script>',
      'session-42',
    )

    expect(html).not.toContain('?token=</script><script>')
    expect(html).toContain('\\u003c/script\\u003e')
    expect(html).toContain('window.__portalClosing=true;control.stop();stopTimers();notifySessionEnd()')
    expect(html).toContain('if(window.__portalClosing||!cfg.sessionId){return;}')
  })
})
