import { onBeforeUnmount, watch } from 'vue'

/** 弹窗打开时监听 Esc 关闭；关闭时移除监听，避免多个弹窗同时响应。 */
export function useEsc(isOpen: () => boolean, onClose: () => void) {
  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape' && isOpen()) {
      e.preventDefault()
      onClose()
    }
  }

  watch(
    isOpen,
    (open) => {
      if (typeof window === 'undefined') return
      if (open) window.addEventListener('keydown', onKey)
      else window.removeEventListener('keydown', onKey)
    },
    { immediate: true },
  )

  onBeforeUnmount(() => {
    if (typeof window !== 'undefined') window.removeEventListener('keydown', onKey)
  })
}
