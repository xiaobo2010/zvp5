<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton } from 'element-plus/es/components/button/index.mjs'
import { ElDialog } from 'element-plus/es/components/dialog/index.mjs'
import { ElAutocomplete } from 'element-plus/es/components/autocomplete/index.mjs'
import api from '@/api'
import type { Activity, ActivityMember } from '@/../types/v2'
import { useUserStore } from '@/stores/user'
import {
  loadStudentIndex,
  lookupStudent,
  matchStudentRow,
  normalizePersonName,
  normalizeStudentId,
  STUDENT_INDEX_TTL_MS,
  syncStudentIndex,
  type StudentRecord
} from '@/utils/studentIndex'
import {
  parseVolunteerDelimited,
  parseVolunteerXlsx,
  type ImportedVolunteerRow
} from '@/utils/volunteerSheet'
import { resolveErrorMessage } from '@/utils/errorMessage'
import type { OcrVolunteerRow } from '@/api/volunteer'
import VolunteerOcrImport from './VolunteerOcrImport.vue'
import { registrationKey, registerValidRows, type ValidRegistration } from './volunteerBatch'
import { hasRegisterRole } from './registerAccess'

const props = defineProps<{ activity: Activity; account: string; visible: boolean }>()
const emit = defineEmits<{ close: []; registered: [] }>()
const user = useUserStore()
const { t } = useI18n()
const limit = 100
const modes = ['on-campus', 'off-campus', 'social-practice'] as const
type Mode = ActivityMember['mode']
type StudentField = 'id' | 'name'
interface InputRow extends ImportedVolunteerRow {
  number: number
}

const defaultMode = computed<Mode>(() =>
  props.activity.type === 'hybrid' ? 'on-campus' : props.activity.type
)
const draftKey = `art-batch-register:${props.account}:${props.activity._id}`
let nextRow = 1
let active = true
const rows = ref<InputRow[]>([])
const students = ref<StudentRecord[]>([])
const studentError = ref('')
const loadingStudents = ref(false)
const submitting = ref(false)
const importing = ref(false)
const ocrBusy = ref(false)
const paste = ref('')
const importNotice = ref('')
const savedCount = ref<number>()
const submissionProblems = ref(new Map<number, string>())
const fileInput = ref<HTMLInputElement>()
const locked = computed(() => submitting.value || importing.value || ocrBusy.value)

function inputRow(partial: Partial<ImportedVolunteerRow> = {}): InputRow {
  return {
    number: nextRow++,
    studentId: partial.studentId ?? '',
    name: partial.name ?? '',
    duration: partial.duration ?? '',
    mode: partial.mode || defaultMode.value
  }
}

function hasContent(row: InputRow) {
  return [row.studentId, row.name, row.duration].some((value) => value.trim())
}

function restoreRows(): InputRow[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(draftKey) ?? '[]')
    if (Array.isArray(stored)) {
      return stored
        .slice(0, limit)
        .filter(
          (row) =>
            typeof row?.studentId === 'string' &&
            typeof row.name === 'string' &&
            typeof row.duration === 'string' &&
            typeof row.mode === 'string'
        )
        .map(inputRow)
    }
  } catch {
    // Editing is still available when browser storage is unavailable.
  }
  return []
}

rows.value = restoreRows()
if (!rows.value.length) rows.value.push(inputRow())
const remaining = computed(() => limit - rows.value.filter(hasContent).length)
watch(
  rows,
  () => {
    try {
      const draft = rows.value.filter(hasContent)
      if (draft.length) localStorage.setItem(draftKey, JSON.stringify(draft))
      else localStorage.removeItem(draftKey)
    } catch {
      // In-memory editing does not depend on persistence.
    }
  },
  { deep: true, flush: 'sync' }
)

function canWrite() {
  return (
    active &&
    user.isLogin &&
    user._id === props.account &&
    hasRegisterRole(user.position) &&
    ['pending', 'effective'].includes(props.activity.status)
  )
}

async function refreshStudents(force = false) {
  loadingStudents.value = true
  studentError.value = ''
  try {
    const local = await loadStudentIndex()
    if (!active) return
    students.value = local.students
    if (force || !local.students.length || Date.now() - local.updatedAt > STUDENT_INDEX_TTL_MS) {
      const result = await syncStudentIndex()
      if (active) {
        students.value = result.students
        studentError.value = result.error ?? ''
      }
    }
  } catch (error) {
    studentError.value = resolveErrorMessage(error)
  } finally {
    loadingStudents.value = false
  }
}

onMounted(() => void refreshStudents())
onBeforeUnmount(() => {
  active = false
})

const studentLookup = computed(() => {
  const byId = new Map<string, StudentRecord>()
  const byName = new Map<string, StudentRecord[]>()
  for (const student of students.value) {
    byId.set(student.studentId, student)
    const key = personKey(student.name)
    const sameName = byName.get(key) ?? []
    sameName.push(student)
    byName.set(key, sameName)
  }
  return { byId, byName }
})

function personKey(value: string) {
  return normalizePersonName(value).toLowerCase().replace(/\s+/g, '')
}

const checks = computed(() => {
  const valid: ValidRegistration[] = []
  const errors = new Map<number, string>()
  const matches = new Map<number, StudentRecord[]>()
  const registrations = new Map<string, ValidRegistration[]>()
  for (const row of rows.value.filter(hasContent)) {
    const { byId, byName } = studentLookup.value
    const names = byName.get(personKey(row.name)) ?? []
    const idMatch = byId.get(normalizeStudentId(row.studentId))
    const candidates = idMatch ? [...new Set([idMatch, ...names])] : names
    const match = matchStudentRow(candidates, row.studentId, row.name)
    const rawDuration = row.duration.trim().replace(/\s*(?:小时|h)$/i, '')
    const duration = Number(rawDuration)
    const mode = row.mode as Mode
    if (match.status !== 'ok' || !match.record) {
      errors.set(row.number, match.message)
      if (match.candidates.length) matches.set(row.number, match.candidates)
    } else if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(rawDuration)) {
    errors.set(row.number, t('activity.batchRegister.invalidDuration'))
    } else if (!(duration > 0 && duration <= 25)) {
    errors.set(row.number, t('activity.batchRegister.durationRange'))
    } else if (
      !modes.includes(mode) ||
      (props.activity.type !== 'hybrid' && props.activity.type !== mode)
    ) {
    errors.set(row.number, t('activity.batchRegister.modeMismatch'))
    } else {
      const entry = { row: row.number, member: { member: match.record.oid, mode, duration } }
      const key = registrationKey(entry.member)
      const group = registrations.get(key) ?? []
      group.push(entry)
      registrations.set(key, group)
    }
  }
  for (const group of registrations.values()) {
    if (group.length === 1) valid.push(group[0])
    else for (const entry of group) errors.set(entry.row, t('activity.batchRegister.duplicate'))
  }
  return { valid, errors, matches }
})

function clearIssue(number: number) {
  submissionProblems.value.delete(number)
}

function fillStudent(row: InputRow, student: StudentRecord) {
  row.studentId = student.studentId
  row.name = student.name
  clearIssue(row.number)
}

function studentSuggestions(query: string, field: StudentField) {
  const { exact, candidates } = lookupStudent(students.value, query, field)
  const ordered = exact ? [exact, ...candidates] : candidates
  return ordered.slice(0, 8).map((student) => ({
    value: field === 'id' ? student.studentId : student.name,
    student
  }))
}

function fillExactStudent(row: InputRow, field: StudentField) {
  if (locked.value) return
  const query = field === 'id' ? row.studentId : row.name
  const other = field === 'id' ? row.name : row.studentId
  if (other.trim()) return
  const { exact } = lookupStudent(students.value, query, field)
  if (exact) fillStudent(row, exact)
}

function chooseStudent(row: InputRow, event: Event) {
  const oid = (event.target as HTMLSelectElement).value
  const student = checks.value.matches.get(row.number)?.find((entry) => entry.oid === oid)
  if (student) fillStudent(row, student)
}

function removeRow(number: number) {
  rows.value = rows.value.filter((row) => row.number !== number)
  clearIssue(number)
  if (!rows.value.length) rows.value.push(inputRow())
}

function normalizeImportedMode(value: string) {
  const mode = value.trim().toLowerCase()
  if (mode.includes('校内') || mode === 'oncampus') return 'on-campus'
  if (mode.includes('校外') || mode === 'offcampus') return 'off-campus'
  if (mode.includes('社会实践') || mode === 'socialpractice') return 'social-practice'
  return mode
}

function append(imported: ImportedVolunteerRow[]) {
  if (!imported.length) {
    importNotice.value = t('activity.batchRegister.emptyImport')
    return
  }
  if (imported.length > remaining.value) {
    importNotice.value = `还能加入 ${remaining.value} 行。本次共有 ${imported.length} 行，请拆分后导入。`
    return
  }
  const additions = imported.map((row) =>
    inputRow({
      ...row,
      duration: row.duration.trim().replace(/\s*(?:小时|h)$/i, ''),
      mode: normalizeImportedMode(row.mode)
    })
  )
  rows.value = [...rows.value.filter(hasContent), ...additions]
  importNotice.value = `已读取 ${additions.length} 行。`
}

function applyPaste(text: string) {
  append(parseVolunteerDelimited(text))
}

function onGridPaste(event: ClipboardEvent) {
  const text = event.clipboardData?.getData('text') ?? ''
  if (locked.value || !/[\n\t]/.test(text)) return
  event.preventDefault()
  applyPaste(text)
}

function applyOcr(imported: OcrVolunteerRow[]) {
  append(
    imported.map((row) => ({
      studentId: row.studentId ?? '',
      name: row.name ?? '',
      duration: row.duration == null ? '' : String(row.duration),
      mode: row.mode ?? ''
    }))
  )
}

async function importFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || locked.value) return
  importing.value = true
  try {
    const buffer = await file.arrayBuffer()
    if (/\.xlsx?$/i.test(file.name)) {
      const data = await parseVolunteerXlsx(buffer)
      if (active)
        append(
          data.map(([studentId, name, duration, mode = '']) => ({
            studentId,
            name,
            duration,
            mode
          }))
        )
    } else {
      const utf8 = new TextDecoder().decode(buffer)
      if (active) applyPaste(utf8.includes('\ufffd') ? new TextDecoder('gbk').decode(buffer) : utf8)
    }
  } catch {
    importNotice.value = t('activity.batchRegister.readFileFailed')
  } finally {
    input.value = ''
    importing.value = false
  }
}

async function readRoster() {
  const records: ActivityMember[] = []
  const pageSize = 100
  let page = 1
  let total: number
  do {
    if (!canWrite()) throw new Error(t('activity.batchRegister.forbidden'))
    const response = await api.activity.member.reads_v3(props.activity._id, page, pageSize, '', {
      fresh: true,
      timeout: 60000
    })
    records.push(...response.members)
    total = response.total
    page++
  } while ((page - 1) * pageSize < total)
  return records
}

async function submit() {
  if (locked.value || !canWrite() || loadingStudents.value || !students.value.length) return
  submitting.value = true
  importNotice.value = ''
  savedCount.value = undefined
  submissionProblems.value = new Map()
  try {
    const valid = checks.value.valid
    const result = valid.length
      ? await registerValidRows(valid, readRoster, (members) => {
    if (!canWrite()) throw new Error(t('activity.batchRegister.forbidden'))
          return api.activity.member.insertMany(props.activity._id, members, {
            rejectExisting: true,
            timeout: 60000,
            suppressErrorToast: true
          })
        })
      : { saved: new Set<number>(), problems: new Map<number, string>() }
    submissionProblems.value = result.problems
    savedCount.value = result.saved.size
    if (result.saved.size) {
      rows.value = rows.value.filter((row) => !result.saved.has(row.number))
      if (!rows.value.length) rows.value.push(inputRow())
      if (active) emit('registered')
    }
  } finally {
    submitting.value = false
  }
}

function issue(row: InputRow) {
  return submissionProblems.value.get(row.number) || checks.value.errors.get(row.number)
}
</script>

<template>
  <ElDialog
    :model-value="visible"
    :title="t('activity.batchRegister.title')"
    width="min(62rem, 96vw)"
    top="5vh"
    append-to-body
    :close-on-click-modal="false"
    :close-on-press-escape="!locked"
    :show-close="!locked"
    @update:model-value="
      (value) => {
        if (!value) emit('close')
      }
    "
  >
    <div id="batch-register" class="batch-editor">
      <div class="batch-toolbar">
        <ElButton :disabled="locked || rows.length >= limit" @click="rows.push(inputRow())">
          {{ t('activity.batchRegister.addRow') }}
        </ElButton>
        <ElButton :disabled="locked || remaining <= 0" @click="fileInput?.click()">
          {{ t('activity.batchRegister.import') }}
        </ElButton>
        <VolunteerOcrImport
          :remaining="remaining"
          :disabled="locked"
          @rows="applyOcr"
          @busy="ocrBusy = $event"
        />
        <ElButton text :disabled="locked || loadingStudents" @click="refreshStudents(true)">
          {{ t('activity.batchRegister.refreshStudents') }}
        </ElButton>
        <input
          ref="fileInput"
          type="file"
          accept=".xlsx,.xls,.csv,.tsv"
          hidden
          @change="importFile"
        />
      </div>
      <p v-if="loadingStudents" role="status">{{ t('activity.batchRegister.readingStudents') }}</p>
      <p v-else-if="studentError" role="alert">{{ studentError }}</p>
      <p v-else-if="!students.length" role="alert">
        {{ t('activity.batchRegister.studentsEmpty') }}
      </p>
      <details>
        <summary>{{ t('activity.batchRegister.pasteTitle') }}</summary>
        <div class="batch-paste">
          <label for="batch-paste-input">{{ t('activity.batchRegister.pasteHint') }}</label>
          <textarea
            id="batch-paste-input"
            v-model="paste"
            class="yg-input"
            :disabled="locked"
            rows="3"
          />
          <ElButton :disabled="locked || !paste.trim()" @click="applyPaste(paste)">
            {{ t('activity.batchRegister.readList') }}
          </ElButton>
        </div>
      </details>
      <p v-if="importNotice" role="status">{{ importNotice }}</p>
      <p v-if="savedCount !== undefined" role="status">
        {{
          t('activity.batchRegister.savedSummary', {
            saved: savedCount,
            pending: rows.filter((row) => issue(row)).length
          })
        }}
      </p>
      <div class="batch-table" @paste="onGridPaste">
        <table>
          <thead>
            <tr>
              <th>{{ t('activity.batchRegister.rowNumber') }}</th>
              <th>{{ t('activity.batchRegister.studentId') }}</th>
              <th>{{ t('activity.batchRegister.name') }}</th>
              <th>{{ t('activity.batchRegister.durationHours') }}</th>
              <th>{{ t('activity.batchRegister.mode') }}</th>
              <th>{{ t('activity.batchRegister.issue') }}</th>
              <th>{{ t('activity.batchRegister.actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.number">
              <td>{{ row.number }}</td>
              <td>
                <ElAutocomplete
                  v-model="row.studentId"
                  :aria-label="t('activity.batchRegister.rowStudentAria', { row: row.number })"
                  class="student-autocomplete"
                  inputmode="numeric"
                  :disabled="locked"
                  :trigger-on-focus="false"
                  :fetch-suggestions="(query) => studentSuggestions(query, 'id')"
                  @input="clearIssue(row.number)"
                  @blur="fillExactStudent(row, 'id')"
                  @select="(item) => fillStudent(row, item.student)"
                >
                  <template #default="{ item }">
                    {{ item.student.name }} · {{ item.student.studentId }}
                    <small v-if="item.student.className">{{ item.student.className }}</small>
                  </template>
                </ElAutocomplete>
              </td>
              <td>
                <ElAutocomplete
                  v-model="row.name"
                  :aria-label="t('activity.batchRegister.rowNameAria', { row: row.number })"
                  class="student-autocomplete"
                  :disabled="locked"
                  :trigger-on-focus="false"
                  :fetch-suggestions="(query) => studentSuggestions(query, 'name')"
                  @input="clearIssue(row.number)"
                  @blur="fillExactStudent(row, 'name')"
                  @select="(item) => fillStudent(row, item.student)"
                >
                  <template #default="{ item }">
                    {{ item.student.name }} · {{ item.student.studentId }}
                    <small v-if="item.student.className">{{ item.student.className }}</small>
                  </template>
                </ElAutocomplete>
                <select
                  v-if="checks.matches.has(row.number)"
                  class="yg-input"
                  :aria-label="t('activity.batchRegister.rowMatchAria', { row: row.number })"
                  :disabled="locked"
                  @change="chooseStudent(row, $event)"
                >
                  <option value="">{{ t('activity.batchRegister.chooseStudent') }}</option>
                  <option
                    v-for="candidate in checks.matches.get(row.number)"
                    :key="candidate.oid"
                    :value="candidate.oid"
                  >
                    {{ candidate.name }}（{{ candidate.studentId }}）
                  </option>
                </select>
              </td>
              <td>
                <input
                  v-model="row.duration"
                  :aria-label="t('activity.batchRegister.rowDurationAria', { row: row.number })"
                  inputmode="decimal"
                  class="yg-input"
                  :disabled="locked"
                  @input="clearIssue(row.number)"
                />
              </td>
              <td>
                <select
                  v-if="activity.type === 'hybrid' || row.mode !== activity.type"
                  v-model="row.mode"
                  class="yg-input"
                  :aria-label="t('activity.batchRegister.rowModeAria', { row: row.number })"
                  :disabled="locked"
                  @change="clearIssue(row.number)"
                >
                  <option v-if="!modes.includes(row.mode as Mode)" :value="row.mode">
                    {{ row.mode }}
                  </option>
                  <option
                    v-for="mode in modes.filter(
                      (entry) => activity.type === 'hybrid' || activity.type === entry
                    )"
                    :key="mode"
                    :value="mode"
                  >
                    {{ t(`activity.mode.${mode}.name`) }}
                  </option>
                </select>
                <span v-else>{{ t(`activity.mode.${row.mode}.name`) }}</span>
              </td>
              <td class="batch-issue">{{ issue(row) }}</td>
              <td>
                <ElButton text type="danger" :disabled="locked" @click="removeRow(row.number)">
                  {{ t('activity.batchRegister.deleteRow') }}
                </ElButton>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <template #footer>
      <ElButton :disabled="locked" @click="emit('close')">
        {{ t('activity.batchRegister.close') }}
      </ElButton>
      <ElButton
        type="primary"
        :loading="submitting"
        :disabled="locked || loadingStudents || !students.length || !rows.some(hasContent)"
        @click="submit"
      >
        {{ t('activity.batchRegister.submit') }}
      </ElButton>
    </template>
  </ElDialog>
</template>

<style scoped>
.batch-editor,
.batch-paste {
  display: grid;
  gap: 0.65rem;
}
.batch-paste {
  margin-block: 0.65rem;
}
.batch-paste textarea {
  width: 100%;
}
.batch-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.batch-toolbar :deep(.el-button) {
  margin-left: 0;
}
.batch-table {
  overflow: auto;
  max-height: 52vh;
}
.batch-table table {
  width: 100%;
  min-width: 46rem;
  border-collapse: collapse;
}
.batch-table th {
  position: sticky;
  top: 0;
  background: var(--el-bg-color-overlay);
}
.batch-table th,
.batch-table td {
  text-align: left;
  padding: 0.35rem;
  border-bottom: 1px solid var(--yg-border-subtle);
}
.batch-table .yg-input,
.student-autocomplete {
  min-width: 6rem;
  width: 100%;
}
.batch-issue {
  min-width: 9rem;
  color: var(--el-color-danger);
}
</style>
