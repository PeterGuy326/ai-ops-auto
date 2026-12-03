export const creatorChannels = {
  douyin: { name: "抖音", url: "https://creator.douyin.com/", entry: "抖音创作者中心", auth: "用对应的抖音账号登录创作者中心，手动上传工作台导出的素材。" },
  toutiao: { name: "今日头条", url: "https://mp.toutiao.com/", entry: "头条创作台", auth: "使用目标头条号登录并核对账号身份。" },
  xiaohongshu: { name: "小红书", url: "https://creator.xiaohongshu.com/", entry: "小红书创作服务平台", auth: "用准备发笔记的小红书账号登录，上传按顺序编号的图卡。" },
  wechat_mp: { name: "微信公众号", url: "https://mp.weixin.qq.com/", entry: "公众号后台", auth: "用有该公众号操作权限的微信扫码，选择目标公众号。" },
  zhihu: { name: "知乎", url: "https://zhuanlan.zhihu.com/write", entry: "知乎写文章", auth: "用准备发文章的知乎账号登录，按页面提示完成验证。" },
  wechat_video: { name: "微信视频号", url: "https://channels.weixin.qq.com/", entry: "视频号助手", auth: "用有该视频号操作权限的微信扫码，选择视频号并上传 MP4。" },
} as const

export function creatorChannel(platform: string) {
  return Object.hasOwn(creatorChannels, platform) ? creatorChannels[platform as keyof typeof creatorChannels] : undefined
}
