/**
 * 跨模块通用文案。
 *
 * api 层的 200-status-error 自弹过去是英文标题（Error when fetching data (400)），
 * 这里统一转换为中文，消息体仍是后端原始 detail，便于排查。
 */
export const zhCN = {
  cancel: '取消',
  clear: '清空',
  delete: '删除',
  refresh: '刷新',
  reload: '重新加载',
  retry: '重试',
  search: '搜索',
  loading: '加载中…',
  details: '明细',
  standard: '标准',
  progress: '进度',
  error: '出现错误',
  unknown: '未知',
  anonymous: '匿名',
  fields: {
    type: '类型',
    user: '用户',
    xuehaiId: '学海 ID',
    date: '日期',
    detail: '详情',
    url: 'URL'
  },
  actions: {
    expand: '展开全文',
    collapse: '收起'
  },
  pagination: {
    total: '共 {total} 条',
    perPage: '条/页',
    previous: '上一页',
    next: '下一页',
    pageSizeAria: '每页条数',
    status: '第 {page} / {total} 页',
    pageAria: '第 {page} 页',
    pageDragAria: '页码，可左右拖动快速翻页',
    goto: '前往',
    page: '页',
    gotoAria: '跳转到指定页'
  },
  fetchFailed: '获取数据失败（{code}）',
  logListFetchFailed: '日志列表加载失败（{code}）',
  userUpdateFailed: '更新用户失败（{code}）',
  publicKeyFetchFailed: '获取登录公钥失败',
  passwordResetFailed: '密码重置失败'
}
