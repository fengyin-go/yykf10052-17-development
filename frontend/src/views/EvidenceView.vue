<template>
  <section class="page" data-module="evidence">
    <header class="page-head">
      <div>
        <h2>验签证据归档</h2>
        <p class="page-desc">
          经办人选择签名结果导出验签证据包；证据包可补入已确认更正、按原交付号恢复，
          审计只受理完整已封册清册并冻结当时结论与原文件。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="reload" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="error">{{ errorMessage }}</p>
    <p v-if="notice" class="notice-text" data-testid="notice">{{ notice }}</p>

    <!-- 选择签名结果并导出 -->
    <section class="panel">
      <h3>导出验签证据归档</h3>
      <p class="hint">可选结果才进入清册；一个结果只出现一次，清册记录来源 result#id。</p>
      <div class="eligible-list">
        <label v-for="item in eligible" :key="item.id" class="eligible-item">
          <input
            v-model="selectedIds"
            type="checkbox"
            :value="item.id"
            :data-testid="`eligible-${item.id}`"
          />
          <span class="eligible-main">
            <strong>{{ item.结果编号 }}</strong>
            <small>{{ item.确认编号 }} · {{ item.验签状态 }} · {{ item.来源 }}</small>
          </span>
        </label>
        <p v-if="!eligible.length" class="empty-state">当前没有可用作确认依据的签名结果</p>
      </div>
      <div class="inline-form">
        <label>
          <span>审计编号（可选，签收时绑定）</span>
          <input v-model="exportAuditNo" data-testid="export-audit-no" placeholder="如 AUDI-0002" />
        </label>
        <button class="btn primary" data-testid="export-evidence" type="button" :disabled="busy" @click="doExport">
          导出所选结果的证据归档
        </button>
      </div>
    </section>

    <!-- 归档列表 -->
    <section class="panel">
      <h3>交付与清册</h3>
      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th>交付号</th><th>状态</th><th>清册编号</th><th>审计号</th>
            <th>条目/写入</th><th>历史清册</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in archives" :key="item.交付号" :data-testid="`archive-${item.交付号}`">
            <td>{{ item.交付号 }}</td>
            <td>{{ item.状态 }}</td>
            <td>{{ item.清册编号 }}</td>
            <td>{{ item.审计号 ?? '—' }}</td>
            <td>{{ item.条目数 }} / {{ item.写入数 }}</td>
            <td>{{ item.历史清册.length }}</td>
            <td class="row-actions">
              <button class="link" type="button" @click="select(item)">查看</button>
              <button class="link" type="button" :disabled="item.状态 !== '已封册' && item.状态 !== '已签收'" @click="downloadPkg(item.交付号)">下载</button>
              <button v-if="item.状态 === '准备失败'" class="link" type="button" @click="doRestore(item.交付号)">按原交付号恢复</button>
              <button v-if="item.状态 === '准备中'" class="link" type="button" @click="doSeal(item.交付号)">封册</button>
            </td>
          </tr>
          <tr v-if="!archives.length">
            <td colspan="7" class="empty-state">尚未导出任何验签证据</td>
          </tr>
        </tbody>
      </table></div>
    </section>

    <!-- 选中归档详情 -->
    <section v-if="active" class="panel" data-testid="archive-detail">
      <h3>{{ active.交付号 }} · {{ active.清册编号 }} <small>{{ active.状态 }}</small></h3>
      <p v-if="active.中断原因" class="error-text">{{ active.中断原因 }}</p>
      <div class="table-scroll"><table class="data-table">
        <thead><tr><th>别名</th><th>结果编号</th><th>确认编号</th><th>验签状态</th><th>来源</th><th>写入</th></tr></thead>
        <tbody>
          <tr v-for="entry in active.条目" :key="entry.结果id">
            <td>{{ entry.别名 }}</td><td>{{ entry.结果编号 }}</td><td>{{ entry.确认编号 }}</td>
            <td>{{ entry.验签状态 }}</td><td>{{ entry.来源 }}</td><td>{{ entry.写入状态 }}</td>
          </tr>
        </tbody>
      </table></div>

      <div v-if="active.实际改动.length" class="changes" data-testid="changes">
        <h4>本轮实际改动</h4>
        <p v-for="change in active.实际改动" :key="change.更正编号">
          {{ change.更正编号 }}：{{ change.别名 }} {{ change.字段 }} {{ change.原值 }} → {{ change.新值 }}
        </p>
      </div>
      <div v-if="active.后续更正.length" class="changes" data-testid="deferred">
        <h4>后续更正（本轮按合法原版出册）</h4>
        <p v-for="change in active.后续更正" :key="change.更正编号">
          {{ change.更正编号 }}：{{ change.别名 }} {{ change.字段 }} → {{ change.新值 }}，去向：后续
        </p>
      </div>

      <div v-if="active.签收" class="changes" data-testid="signed-conclusion">
        <h4>已签收结论快照（{{ active.签收.审计号 }}）</h4>
        <p v-for="entry in active.签收.结论快照" :key="entry.结果id">
          {{ entry.别名 }} {{ entry.结果编号 }}：{{ entry.验签状态 }}
        </p>
      </div>

      <!-- 更正登记 -->
      <div v-if="active.状态 !== '已签收'" class="inline-form">
        <label>
          <span>更正结果（别名）</span>
          <select v-model="correction.result_id" data-testid="correction-result">
            <option v-for="entry in active.条目" :key="entry.结果id" :value="entry.结果id">
              {{ entry.别名 }} {{ entry.结果编号 }}
            </option>
          </select>
        </label>
        <label>
          <span>字段</span>
          <input v-model="correction.field" data-testid="correction-field" placeholder="如 验签状态" />
        </label>
        <label>
          <span>更正后值</span>
          <input v-model="correction.new_value" data-testid="correction-value" />
        </label>
        <label>
          <span>去向</span>
          <select v-model="correction.disposition" data-testid="correction-disposition">
            <option value="本轮">本轮</option>
            <option value="后续">后续</option>
          </select>
        </label>
        <button class="btn" type="button" :disabled="busy" @click="doCorrect">补入已确认更正</button>
      </div>

      <!-- 签收 -->
      <div v-if="active.状态 === '已封册'" class="inline-form">
        <label>
          <span>审计编号（须已有审计登记）</span>
          <input v-model="signAuditNo" data-testid="sign-audit-no" placeholder="如 AUDI-0002" />
        </label>
        <button class="btn primary" data-testid="sign-off" type="button" :disabled="busy" @click="doSignOff">
          审计签收
        </button>
      </div>
    </section>

    <!-- 交付待办 -->
    <section class="panel">
      <h3>交付待办</h3>
      <div class="table-scroll"><table class="data-table">
        <thead><tr><th>交付号</th><th>待办</th><th>状态</th><th>清册编号</th><th>审计号</th><th>更新时间</th></tr></thead>
        <tbody>
          <tr v-for="todo in deliveries" :key="todo.交付号">
            <td>{{ todo.交付号 }}</td><td>{{ todo.待办 }}</td><td>{{ todo.状态 }}</td>
            <td>{{ todo.清册编号 }}</td><td>{{ todo.审计号 ?? '—' }}</td><td>{{ todo.更新时间 }}</td>
          </tr>
          <tr v-if="!deliveries.length"><td colspan="6" class="empty-state">暂无交付待办</td></tr>
        </tbody>
      </table></div>
    </section>

    <!-- 审计依据回查 -->
    <section class="panel">
      <h3>审计依据回查</h3>
      <div class="inline-form">
        <label>
          <span>审计编号（含旧审计号）</span>
          <input v-model="basisAuditNo" data-testid="basis-audit-no" placeholder="如 AUDI-0002" />
        </label>
        <button class="btn" data-testid="load-basis" type="button" :disabled="busy" @click="doLoadBasis">
          查办理依据
        </button>
        <button class="btn" type="button" :disabled="!basis" @click="downloadAudit">下载已签收原文件</button>
      </div>
      <div v-if="basis" class="basis" data-testid="basis-result">
        <p>本次清册编号：{{ basis.清册编号 }}；旧清册编号：{{ basis.旧清册编号 }}</p>
        <p>历次清册：{{ basis.历次清册编号.join(' / ') }}</p>
        <p v-if="basis.旧R2依据.条目.length">
          旧清册中 R2 原依据：
          {{ basis.旧R2依据.条目.map((e) => `${e.结果编号}/${e.确认编号}/${e.验签状态}`).join('；') }}
        </p>
        <p v-for="change in basis.R2依据" :key="change.更正编号">
          R2 更正依据：{{ change.更正编号 }} {{ change.字段 }} {{ change.原值 }} → {{ change.新值 }}
          （转入清册 {{ change.转入清册 ?? '—' }}）
        </p>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  addCorrection,
  downloadArchive,
  downloadAuditFile,
  exportEvidence,
  listArchives,
  listDeliveries,
  listEligible,
  loadAuditBasis,
  restoreArchive,
  sealArchive,
  signOff,
} from '@/api/evidence-service'
import type { ArchiveView, AuditBasis, DeliveryTodo, EligibleResult } from '@/api/evidence-service'

const eligible = ref<EligibleResult[]>([])
const archives = ref<ArchiveView[]>([])
const deliveries = ref<DeliveryTodo[]>([])
const selectedIds = ref<number[]>([])
const active = ref<ArchiveView | null>(null)
const basis = ref<AuditBasis | null>(null)
const exportAuditNo = ref('')
const signAuditNo = ref('')
const basisAuditNo = ref('')
const errorMessage = ref('')
const notice = ref('')
const busy = ref(false)
const correction = reactive({ result_id: 0, field: '验签状态', new_value: '', disposition: '本轮' })

function fail(error: unknown) {
  errorMessage.value = error instanceof Error ? error.message : '操作失败'
}

async function reload() {
  errorMessage.value = ''
  try {
    const [eligibleRows, archiveRows, todoRows] = await Promise.all([
      listEligible(), listArchives(), listDeliveries(),
    ])
    eligible.value = eligibleRows
    archives.value = archiveRows
    deliveries.value = todoRows
    if (active.value) {
      active.value = archiveRows.find((item) => item.交付号 === active.value?.交付号) ?? null
      syncCorrection()
    }
  } catch (error) {
    fail(error)
  }
}

function syncCorrection() {
  if (!active.value) return
  correction.result_id = active.value.条目[0]?.结果id ?? 0
  correction.new_value = ''
}

function select(item: ArchiveView) {
  active.value = item
  signAuditNo.value = item.审计号 ?? ''
  syncCorrection()
}

async function doExport() {
  busy.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const archive = await exportEvidence(selectedIds.value, exportAuditNo.value || undefined)
    notice.value = `已导出 ${archive.交付号}（${archive.清册编号}），状态 ${archive.状态}`
    active.value = archive
    selectedIds.value = []
    await reload()
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

async function doSeal(deliveryNo: string) {
  busy.value = true
  try { await sealArchive(deliveryNo); notice.value = `${deliveryNo} 已封册`; await reload() }
  catch (error) { fail(error) } finally { busy.value = false }
}

async function doRestore(deliveryNo: string) {
  busy.value = true
  try {
    const archive = await restoreArchive(deliveryNo)
    notice.value = `${deliveryNo} 已按原交付号恢复并封册，清单 ${archive.条目数} 条`
    active.value = archive
    await reload()
  } catch (error) { fail(error) } finally { busy.value = false }
}

async function doCorrect() {
  if (!active.value) return
  busy.value = true
  try {
    const archive = await addCorrection(active.value.交付号, { ...correction })
    notice.value = `更正已登记（${archive.清册编号}）`
    active.value = archive
    syncCorrection()
    await reload()
  } catch (error) { fail(error) } finally { busy.value = false }
}

async function doSignOff() {
  if (!active.value) return
  busy.value = true
  try {
    const result = await signOff(active.value.交付号, signAuditNo.value)
    notice.value = `${result.交付号} 已签收，审计号 ${result.审计号}，待办已回写`
    await reload()
    active.value = archives.value.find((item) => item.交付号 === result.交付号) ?? null
    if (active.value) select(active.value)
  } catch (error) { fail(error) } finally { busy.value = false }
}

async function doLoadBasis() {
  busy.value = true
  try { basis.value = await loadAuditBasis(basisAuditNo.value) }
  catch (error) { fail(error) } finally { busy.value = false }
}

async function downloadPkg(deliveryNo: string) {
  try { await downloadArchive(deliveryNo) } catch (error) { fail(error) }
}

async function downloadAudit() {
  if (!basis.value) return
  try { await downloadAuditFile(basis.value.审计号) } catch (error) { fail(error) }
}

onMounted(reload)
</script>

<style scoped>
.panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin: 16px 0; }
.panel h3 { margin: 0 0 6px; font-size: 17px; }
.hint { color: var(--muted); font-size: 12px; margin: 0 0 10px; }
.eligible-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px; margin-bottom: 12px; }
.eligible-item { display: flex; gap: 8px; align-items: center; border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; }
.eligible-main { display: flex; flex-direction: column; }
.eligible-main small { color: var(--muted); }
.inline-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-top: 10px; }
.inline-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.inline-form input, .inline-form select { padding: 7px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.changes { background: #f4f7f2; border-radius: 8px; padding: 10px 12px; margin-top: 10px; }
.changes h4 { margin: 0 0 6px; font-size: 14px; }
.changes p { margin: 2px 0; font-size: 13px; }
.basis { margin-top: 10px; font-size: 13px; }
.notice-text { color: #175849; font-weight: 600; }
.error-text { color: #b42318; }
</style>
