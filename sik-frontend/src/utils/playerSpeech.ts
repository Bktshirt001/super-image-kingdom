/**
 * 把玩家敲进去的文字拆成「动作 + 台词」，和后端 player_segment.py 保持同一套规则：
 *   * 有引号（「」『』“”""）→ 引号内是台词，引号前是动作；
 *   * 有冒号且冒号前不超过 40 字 → 冒号前是动作，冒号后是台词；
 *   * 都没有 → 整句当台词。
 *
 * 前端这份是为了「发送后立刻把自己的气泡显示出来」，最终落库仍以后端为准。
 */

export interface PlayerSpeech {
  action: string | null
  text: string
}

const PLAYER_TEXT_MAX = 400
const PLAYER_ACTION_MAX = 200
const COLON_SPLIT_MAX = 40

const QUOTE_RE = /[「『“"]([^」』”"]{1,400})[」』”"]/
const COLON_RE = /\s*[：:]\s*/
const TRAILING = ' \t　，,、；;：:'

function squash(text: string): string {
  return (text ?? '').split(/\s+/).filter(Boolean).join(' ')
}

function trimAction(text: string): string | null {
  const head = text.trim().replace(/^[ \t　，,、；;：:]+|[ \t　，,、；;：:]+$/g, '')
  if (!head) return null
  return head.slice(0, PLAYER_ACTION_MAX)
}

export function buildPlayerSpeech(input: string): PlayerSpeech | null {
  const raw = squash(input)
  if (!raw) return null

  let action: string | null = null
  let text = raw

  const quoted = QUOTE_RE.exec(raw)
  if (quoted) {
    const inner = squash(quoted[1] ?? '')
    if (inner) {
      text = inner
      action = trimAction(raw.slice(0, quoted.index))
    }
  } else if (COLON_RE.test(raw)) {
    const match = COLON_RE.exec(raw)
    if (match && match.index !== undefined) {
      const head = raw.slice(0, match.index)
      const tail = squash(raw.slice(match.index + match[0].length))
      if (tail && head.length <= COLON_SPLIT_MAX) {
        text = tail
        action = trimAction(head)
      }
    }
  }

  text = text.slice(0, PLAYER_TEXT_MAX).trim()
  if (!text) return null
  return { action, text }
}
