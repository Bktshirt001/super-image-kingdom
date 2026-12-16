/** 会话 WebSocket：接收流式生成中的 draft 事件（以及 turn_start 等），掉线自动重连。 */

export type SessionEvent = Record<string, unknown>

export function connectSessionSocket(
  sessionId: string,
  onEvent: (event: SessionEvent) => void,
): () => void {
  let ws: WebSocket | null = null
  let closed = false
  let attempt = 0
  let reconnectTimer: number | undefined
  let pingTimer: number | undefined

  function stopTimers() {
    if (reconnectTimer !== undefined) {
      window.clearTimeout(reconnectTimer)
      reconnectTimer = undefined
    }
    if (pingTimer !== undefined) {
      window.clearInterval(pingTimer)
      pingTimer = undefined
    }
  }

  function scheduleReconnect() {
    if (closed) return
    attempt = Math.min(attempt + 1, 6)
    const delay = Math.min(1000 * 2 ** (attempt - 1), 16000)
    reconnectTimer = window.setTimeout(open, delay)
  }

  function open() {
    if (closed) return
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const url = `${proto}://${window.location.host}/ws?session_id=${encodeURIComponent(sessionId)}`
    try {
      ws = new WebSocket(url)
    } catch {
      scheduleReconnect()
      return
    }
    ws.onopen = () => {
      attempt = 0
      pingTimer = window.setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) ws.send('ping')
      }, 20000)
    }
    ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(String(ev.data)) as SessionEvent
        if (data.type === 'pong' || data.type === 'hello') return
        onEvent(data)
      } catch {
        // 忽略非 JSON 的消息
      }
    }
    ws.onclose = () => {
      stopTimers()
      scheduleReconnect()
    }
    ws.onerror = () => {
      ws?.close()
    }
  }

  open()

  return () => {
    closed = true
    stopTimers()
    if (ws) {
      ws.onclose = null
      ws.onmessage = null
      ws.onerror = null
      ws.close()
      ws = null
    }
  }
}
