import { defineStore } from 'pinia'
import { ref } from 'vue'
import { sessionApi, type SessionRow } from '../api/endpoints/session'
import type { ApiError } from '../api/http'

export const useSessionStore = defineStore('session', () => {
  const items = ref<SessionRow[]>([])
  const loading = ref(false)
  const error = ref<string>('')

  async function load() {
    loading.value = true
    error.value = ''
    try {
      items.value = await sessionApi.list()
    } catch (e) {
      error.value = (e as ApiError).message ?? '加载会话失败'
    } finally {
      loading.value = false
    }
  }

  async function create(payload: {
    title?: string
    demo?: boolean
    world_id?: string | null
    cards?: string[]
  }) {
    const row = await sessionApi.create(payload)
    await load()
    return row
  }

  async function createDemo() {
    return create({ title: '酒馆的一夜', demo: true, world_id: 'demo' })
  }

  async function createBlank(title = '未命名冒险') {
    return create({ title, world_id: 'demo' })
  }

  async function remove(id: string) {
    await sessionApi.remove(id)
    await load()
  }

  return { items, loading, error, load, create, createDemo, createBlank, remove }
})
