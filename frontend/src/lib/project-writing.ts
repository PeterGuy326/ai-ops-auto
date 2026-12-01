import { request } from "./api"

export type WritingSettings = { audience: string; columns: string[]; instructions: string; roles: string; default_voice: string | null }
export type WritingSnapshot = { settings: WritingSettings; revision: number }
export const profileQuery = (id: number) => ({
  queryKey: ["project-writing", id], queryFn: () => request<WritingSnapshot>(`/topics/${id}/writing-settings`),
})
