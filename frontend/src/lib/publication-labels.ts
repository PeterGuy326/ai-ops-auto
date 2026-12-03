export const planLabels: Record<string,string> = { draft:"待送审",approval_pending:"待审核",approved:"待排程",scheduled:"已排程",cancelled:"已失效",rejected:"已退回",expired:"已过期" }
export const localTime = (s:string) => new Date(/Z$|[+-]\d\d:\d\d$/i.test(s) ? s : s+"Z")

export const evidenceLabels: Record<string, string> = { draft: "平台草稿", submitted: "平台已接收", in_review: "平台审核中", public: "已公开",
  rejected: "平台拒绝", unconfirmed: "待核对", missing: "尚无任务", queued: "待采集", claimed: "采集中", succeeded: "已采集", failed: "采集失败" }
