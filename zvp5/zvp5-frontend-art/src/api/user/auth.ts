import axios from '@/plugins/axios'
import { baseURL } from '@/plugins/axios'
import type { Response, LoginResult } from '@/../types'
import { ElNotification } from 'element-plus/es/components/notification/index.mjs'
import { translateKey } from '@/utils/errorMessage'
import { byteArrayToHex } from './utils'
import { encryptData, importPublicKey } from './crypto'

export async function getRSAPublicCert(): Promise<string> {
  const result = (
    await axios('/cert', {
      method: 'GET',
      params: {
        type: 'public',
        method: 'RSA'
      }
    })
  ).data as Response<string>
  if (result.status === 'error') {
    ElNotification({
      title: translateKey('common.publicKeyFetchFailed'),
      message: result.message,
      type: 'error'
    })
    return ''
  }
  return result.data
}

export async function resetPassword(
  user: string,
  password: string,
  token: string
) {
  const payload = JSON.stringify({
    password: password,
    time: Date.now()
  })
  const publicKey = await importPublicKey(await getRSAPublicCert())
  const credential = await encryptData(publicKey, payload)
  const hex = byteArrayToHex(new Uint8Array(credential))
  const result = (
    await axios(`/v1/users/${user}/password`, {
      method: 'PUT',
      data: {
        credential: hex
      },
      headers: {
        Authorization: `Bearer ${token}`
      }
    })
  ).data as Response<LoginResult>
  if (result.status === 'error') {
    ElNotification({
      title: translateKey('common.passwordResetFailed'),
      message: result.message,
      type: 'error'
    })
    return false
  }
  return result.status === 'ok'
}

export async function resetToInitial(user: string, token: string) {
  const result = (
    await axios(`/v1/users/${user}/password`, {
      method: 'DELETE',
      headers: {
        Authorization: `Bearer ${token}`
      }
    })
  ).data as Response<{ initial_password: string }>
  if (result.status === 'error') {
    ElNotification({
      title: translateKey('common.passwordResetFailed'),
      message: result.message,
      type: 'error'
    })
    return
  }
  // 一次性初始密码只在本次响应中出现，后端不写入数据库、不写日志
  return result.data.initial_password
}

/**
 * 登录请求可选项。
 *
 * `suppressErrorToast` 只压制 axios 拦截器的通用后备 toast：登录页要用
 * ZAuthAlert 自己呈现失败原因，否则同一次失败会先弹动画对话框、又冒出一条
 * 右上角提示。改密流程的二次校验（short-token.ts）不传它，保持原有提示。
 */
export interface LoginOptions {
  suppressErrorToast?: boolean
}

async function UserLogin(
  user: string,
  password: string,
  term: 'long' | 'short' = 'long',
  purpose: 'login' | 'verify' = 'login',
  options: LoginOptions = {}
) {
  const payload = JSON.stringify({
    password: password,
    time: Date.now()
  })
  const publicKey = await importPublicKey(await getRSAPublicCert())
  const credential = await encryptData(publicKey, payload)
  const hex = byteArrayToHex(new Uint8Array(credential))
  const result = (await axios<LoginResult>('/v1/users/auth', {
    method: 'POST',
    data: {
      id: user.toString(),
      credential: hex,
      mode: term,
      purpose: purpose
    },
    suppressErrorToast: options.suppressErrorToast === true
  })).data
  if (term === 'long' && purpose === 'login') {
    localStorage.setItem('token', result.token)
  }
  return result
}

export { UserLogin as useLongTermAuth }

/**
 * 退出登录：服务端轮换 session_id，让这张 token 立刻作废。
 *
 * 刻意绕开 axios 实例：登出路由失败（token 已过期/网络抖动）不该弹错误提示、
 * 也不该再走一遍 401 的「登录已过期」清理链——本地清理是调用方的事。
 */
export async function logout(): Promise<void> {
  const token = localStorage.getItem('token')
  if (!token) {
    return
  }
  try {
    await fetch(`${baseURL}/v1/users/auth/logout`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(3000)
    })
  } catch {
    return
  }
}

/**
 * 临时密码登入（异设备登录的唯一正路）。
 *
 * 挑战令牌来自 403 DEVICE_NOT_PRIMARY 响应体的 detail.challenge；挑战与临时
 * 密码都是一次一用。成功响应不套 envelope，签发的是 1 小时 tp 会话（带
 * temp_session=true）；临时密码是明文 8 位码，不走 RSA 加密链。
 */
export async function useTempPasswordAuth(
  challenge: string,
  tempPassword: string
): Promise<LoginResult> {
  const result = (await axios<LoginResult>('/v1/users/auth/device', {
    method: 'POST',
    data: {
      challenge: challenge,
      temp_password: tempPassword
    }
  })).data
  localStorage.setItem('token', result.token)
  return result
}
