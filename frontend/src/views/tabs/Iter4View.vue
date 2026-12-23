<script setup lang="ts">
// 迭代四 · 标准模式 vs PTC 完整实测视图。
// 数据全部源自仓库真实产物：
//   - docs/iter4/summary.csv（8 组汇总，DeepSeek 官方 API deepseek-flash）
//   - experiments/iter4/runs/reduce_batch__ptc.json（十类降维明细）
//   - experiments/iter4/runs/cluster_batch__ptc.json（十类聚类明细）
//   - docs/iter4/report.md 附录 C（聚类专项 PTC 9 次试验）与提示词
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import PtcResultCard from '@/components/chat/PtcResultCard.vue'
import type { PtcInfo } from '@/api/types'

type MetricKey = 'total' | 'prompt' | 'completion' | 'elapsed'
type DetailTab = 'reduce' | 'cluster' | 'trials' | 'prompts'

interface ModeStats {
  n: number
  prompt: number
  completion: number
  total: number
  min: number
  max: number
  requests: number
  calls: number
  elapsed: number
}

interface TaskRow {
  key: string
  taskId: string
  label: string
  scope: string
  standard: ModeStats
  ptc: ModeStats
  savingPct: number
}

const ROWS: TaskRow[] = [
  {
    key: 'reduce_batch',
    taskId: '2.2',
    label: '降维批量',
    scope: '十类',
    standard: { n: 3, prompt: 41218, completion: 2729, total: 43921, min: 43776, max: 44419, requests: 2, calls: 10, elapsed: 31.0 },
    ptc: { n: 3, prompt: 4533, completion: 3474, total: 8006, min: 6932, max: 9376, requests: 3, calls: 10, elapsed: 60.3 },
    savingPct: 81.8,
  },
  {
    key: 'cluster_batch',
    taskId: '3.2',
    label: '聚类批量',
    scope: '十类',
    standard: { n: 3, prompt: 19909, completion: 2862, total: 22844, min: 22529, max: 23000, requests: 2, calls: 10, elapsed: 38.1 },
    ptc: { n: 3, prompt: 5177, completion: 4553, total: 9622, min: 9153, max: 9730, requests: 3, calls: 10, elapsed: 74.4 },
    savingPct: 57.9,
  },
  {
    key: 'reduce_single',
    taskId: '2.1',
    label: '降维专项',
    scope: 'Action',
    standard: { n: 3, prompt: 5280, completion: 804, total: 6089, min: 6034, max: 6150, requests: 2, calls: 1, elapsed: 6.0 },
    ptc: { n: 3, prompt: 1470, completion: 1004, total: 2474, min: 1815, max: 5648, requests: 2, calls: 1, elapsed: 9.9 },
    savingPct: 59.4,
  },
  {
    key: 'cluster_single',
    taskId: '3.1',
    label: '聚类专项',
    scope: 'Action',
    standard: { n: 3, prompt: 3138, completion: 839, total: 3977, min: 3868, max: 4105, requests: 2, calls: 1, elapsed: 6.8 },
    ptc: { n: 9, prompt: 2844, completion: 3857, total: 6604, min: 4635, max: 10476, requests: 3, calls: 1, elapsed: 19.3 },
    savingPct: -66.1,
  },
]

const REDUCE_ROWS = [
  { genre: 'Action', fit: 2906, valid: 716, test: 910, dim: 10, ratio: 0.4444, retention: 0.8171, rmse: 0.0091, fallback: 7, worstUser: 5170, worstRetained: 6, status: '通过' },
  { genre: 'Adventure', fit: 2225, valid: 549, test: 696, dim: 10, ratio: 0.4444, retention: 0.8368, rmse: 0.0075, fallback: 8, worstUser: 2551, worstRetained: 6, status: '通过' },
  { genre: 'Animation', fit: 1052, valid: 284, test: 311, dim: 10, ratio: 0.4444, retention: 0.8576, rmse: 0.0062, fallback: 7, worstUser: 696, worstRetained: 7, status: '通过' },
  { genre: 'Comedy', fit: 3332, valid: 829, test: 1039, dim: 12, ratio: 0.3333, retention: 0.8686, rmse: 0.0065, fallback: 3, worstUser: 2094, worstRetained: 5, status: '通过' },
  { genre: 'Crime', fit: 1892, valid: 476, test: 592, dim: 10, ratio: 0.4444, retention: 0.8318, rmse: 0.0079, fallback: 4, worstUser: 6020, worstRetained: 5, status: '通过' },
  { genre: 'Drama', fit: 3525, valid: 878, test: 1114, dim: 12, ratio: 0.3333, retention: 0.8674, rmse: 0.0072, fallback: 5, worstUser: 503, worstRetained: 5, status: '通过' },
  { genre: 'Horror', fit: 1200, valid: 306, test: 378, dim: 10, ratio: 0.4444, retention: 0.8852, rmse: 0.0064, fallback: 1, worstUser: 2955, worstRetained: 4, status: '通过' },
  { genre: 'Romance', fit: 2431, valid: 629, test: 748, dim: 10, ratio: 0.4444, retention: 0.8293, rmse: 0.0080, fallback: 8, worstUser: 5447, worstRetained: 5, status: '通过' },
  { genre: 'Sci-Fi', fit: 2303, valid: 561, test: 739, dim: 10, ratio: 0.4444, retention: 0.8363, rmse: 0.0075, fallback: 2, worstUser: 3104, worstRetained: 7, status: '通过' },
  { genre: 'Thriller', fit: 2834, valid: 705, test: 891, dim: 10, ratio: 0.4444, retention: 0.8164, rmse: 0.0090, fallback: 6, worstUser: 700, worstRetained: 5, status: '通过' },
]

const CLUSTER_ROWS = [
  { genre: 'Action', fit: 2906, valid: 716, test: 910, k: 2, valSil: 0.2503, testSil: 0.2375, msd: 0.0261, check: 2, worstUser: 4595, worstSil: -0.0256 },
  { genre: 'Adventure', fit: 2225, valid: 549, test: 696, k: 2, valSil: 0.2809, testSil: 0.2562, msd: 0.0229, check: 0, worstUser: 2232, worstSil: 0.0195 },
  { genre: 'Animation', fit: 1052, valid: 284, test: 311, k: 4, valSil: 0.2514, testSil: 0.2466, msd: 0.0131, check: 4, worstUser: 890, worstSil: -0.0990 },
  { genre: 'Comedy', fit: 3332, valid: 829, test: 1039, k: 3, valSil: 0.2378, testSil: 0.2389, msd: 0.0247, check: 1, worstUser: 6032, worstSil: -0.0331 },
  { genre: 'Crime', fit: 1892, valid: 476, test: 592, k: 2, valSil: 0.2554, testSil: 0.2481, msd: 0.0222, check: 1, worstUser: 2818, worstSil: -0.0027 },
  { genre: 'Drama', fit: 3525, valid: 878, test: 1114, k: 2, valSil: 0.2181, testSil: 0.2213, msd: 0.0325, check: 1, worstUser: 3724, worstSil: -0.0493 },
  { genre: 'Horror', fit: 1200, valid: 306, test: 378, k: 2, valSil: 0.2906, testSil: 0.2710, msd: 0.0221, check: 2, worstUser: 1370, worstSil: -0.0811 },
  { genre: 'Romance', fit: 2431, valid: 629, test: 748, k: 3, valSil: 0.2444, testSil: 0.2482, msd: 0.0223, check: 3, worstUser: 428, worstSil: -0.0308 },
  { genre: 'Sci-Fi', fit: 2303, valid: 561, test: 739, k: 2, valSil: 0.2821, testSil: 0.2640, msd: 0.0227, check: 3, worstUser: 2103, worstSil: -0.0271 },
  { genre: 'Thriller', fit: 2834, valid: 705, test: 891, k: 2, valSil: 0.2652, testSil: 0.2400, msd: 0.0271, check: 3, worstUser: 2529, worstSil: -0.0371 },
]

const CLUSTER_TRIALS = [
  { id: 1, source: '主表', repairs: 0, requests: 2, chars: 4959, tokens: 6302, elapsed: 16.8 },
  { id: 2, source: '重跑', repairs: 1, requests: 3, chars: 1528, tokens: 5105, elapsed: 19.3 },
  { id: 3, source: '重跑', repairs: 1, requests: 3, chars: 1017, tokens: 6604, elapsed: 24.3 },
  { id: 4, source: '补充', repairs: 0, requests: 2, chars: 6872, tokens: 8474, elapsed: 20.0 },
  { id: 5, source: '补充', repairs: 0, requests: 2, chars: 3677, tokens: 7552, elapsed: 19.0 },
  { id: 6, source: '补充', repairs: 0, requests: 2, chars: 2310, tokens: 7355, elapsed: 19.1 },
  { id: 7, source: '补充', repairs: 1, requests: 3, chars: 1598, tokens: 5038, elapsed: 21.2 },
  { id: 8, source: '补充', repairs: 1, requests: 3, chars: 5631, tokens: 10476, elapsed: 33.8 },
  { id: 9, source: '补充', repairs: 1, requests: 3, chars: 1703, tokens: 4635, elapsed: 17.8 },
]

const PROMPTS = [
  {
    id: '2.1',
    title: '降维专项 (Action)',
    text: '请对 Action 类型的偏好用户执行专项降维评估（任务 2.1）。调用 iter4_reduce_genre，genre=Action，读取完整报告，并用中文总结：拟合/验证/测试三组人数、六个候选维数的解释方差与验证保留率、推荐维数与压缩比例、测试保留率与重构 RMSE、验收状态、回退候选数、抽查人数、最差用户及其保留数。',
  },
  {
    id: '2.2',
    title: '降维批量 (十类)',
    text: '请对以下十种电影类型依次执行降维评估（任务 2.2）：Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、Sci-Fi、Thriller。每种类型调用一次 iter4_reduce_genre，共十次；最后汇总成一张每类一行的表，列出三组人数、推荐维数、压缩比例、测试保留率、重构 RMSE、验收状态、回退候选数、抽查人数、最差用户与保留数，并给出十类的平均保留率与总体结论。',
  },
  {
    id: '3.1',
    title: '聚类专项 (Action)',
    text: '请对 Action 类型的偏好用户执行专项聚类评估（任务 3.1）。调用 iter4_cluster_genre，genre=Action，读取完整报告，并用中文总结：拟合/验证/测试三组人数、K=2..6 的验证轮廓系数、选定 K、验证与测试平均轮廓系数、平均平方簇心距离、各簇人数与占比、各簇偏好前三个类型、需核查人数、抽查人数、最差抽查用户及其轮廓系数。',
  },
  {
    id: '3.2',
    title: '聚类批量 (十类)',
    text: '请对以下十种电影类型依次执行聚类评估（任务 3.2）：Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、Sci-Fi、Thriller。每种类型调用一次 iter4_cluster_genre，共十次；最后汇总成一张每类一行的表，列出三组人数、选定 K、验证与测试平均轮廓系数、测试平均平方簇心距离、需核查人数、抽查人数、最差抽查用户及其轮廓系数，并给出总体结论。',
  },
]

const METRICS: Array<{ key: MetricKey; label: string }> = [
  { key: 'total', label: '总 Token' },
  { key: 'prompt', label: '输入' },
  { key: 'completion', label: '输出' },
  { key: 'elapsed', label: '耗时' },
]

const DETAIL_TABS: Array<{ key: DetailTab; label: string }> = [
  { key: 'reduce', label: '十类降维 (10)' },
  { key: 'cluster', label: '十类聚类 (10)' },
  { key: 'trials', label: '聚类专项重跑 (9)' },
  { key: 'prompts', label: 'Prompt (4)' },
]

const SAMPLE_PTC: PtcInfo = {
  code: [
    'import json, statistics',
    'genres = ["Action", "Adventure", "Animation", "Comedy", "Crime",',
    '          "Drama", "Horror", "Romance", "Sci-Fi", "Thriller"]',
    'rows, retentions = [], []',
    'for genre in genres:',
    '    try:',
    '        report = call_tool("iter4_reduce_genre", {"genre": genre})',
    '        c = compact_report(report)',
    '        rows.append(c)',
    '        retentions.append(float(c["test_retention"]))',
    '    except Exception as e:',
    '        rows.append({"genre": genre, "error": f"{type(e).__name__}: {e}"})',
    'print(json.dumps({',
    '    "rows": rows,',
    '    "average_test_retention": round(statistics.mean(retentions), 6),',
    '}, ensure_ascii=False))',
  ].join('\n'),
  summary: {
    task: '2.2 十类电影类型降维评估',
    success_count: 10,
    failure_count: 0,
    status_distribution: { 通过: 10 },
    average_test_retention: 0.844639,
    average_test_rmse: 0.007524,
    rows: REDUCE_ROWS.map((r) => ({
      genre: r.genre,
      selected_dim: r.dim,
      test_retention: r.retention,
      status: r.status,
    })),
  },
  tool_calls: [
    { name: 'iter4_reduce_genre', args: { genre: 'Action' }, ok: true, elapsed_sec: 2.76, result_bytes: 7854 },
    { name: 'iter4_reduce_genre', args: { genre: 'Adventure' }, ok: true, elapsed_sec: 1.88, result_bytes: 7839 },
    { name: 'iter4_reduce_genre', args: { genre: 'Animation' }, ok: true, elapsed_sec: 1.14, result_bytes: 7858 },
    { name: 'iter4_reduce_genre', args: { genre: 'Comedy' }, ok: true, elapsed_sec: 3.18, result_bytes: 7854 },
    { name: 'iter4_reduce_genre', args: { genre: 'Crime' }, ok: true, elapsed_sec: 1.88, result_bytes: 7854 },
    { name: 'iter4_reduce_genre', args: { genre: 'Drama' }, ok: true, elapsed_sec: 3.55, result_bytes: 7849 },
    { name: 'iter4_reduce_genre', args: { genre: 'Horror' }, ok: true, elapsed_sec: 1.37, result_bytes: 7868 },
    { name: 'iter4_reduce_genre', args: { genre: 'Romance' }, ok: true, elapsed_sec: 2.31, result_bytes: 7874 },
    { name: 'iter4_reduce_genre', args: { genre: 'Sci-Fi' }, ok: true, elapsed_sec: 2.60, result_bytes: 7879 },
    { name: 'iter4_reduce_genre', args: { genre: 'Thriller' }, ok: true, elapsed_sec: 2.79, result_bytes: 7869 },
  ],
  usage: { prompt_tokens: 4533, completion_tokens: 3473, total_tokens: 8006 },
  model_requests: 3,
  repairs: 1,
}

const DSH_ROWS = [
  { metric: '界面显示完成用时', standard: '3 分 23 秒', ptc: '50 秒', note: '约少 75%' },
  { metric: '轮数 / 步数', standard: '1 / 20', ptc: '1 / 13', note: '少 7 步' },
  { metric: 'Token（界面底部显示）', standard: '907K', ptc: '541K', note: '约少 40%' },
  { metric: '缓存命中率', standard: '95%', ptc: '91%', note: '' },
  { metric: 'result.md 十类数值', standard: '全部一致', ptc: '全部一致', note: '无偏差' },
]

interface DshShot {
  src: string
  tag: string
  title: string
}

const DSH_SHOTS: DshShot[] = [
  { src: '/iter4/fig_dsh_standard_result.jpg', tag: '标准', title: '标准模式结果 · 3分23秒 / 20步 / 907K' },
  { src: '/iter4/fig_dsh_standard_trace.jpg', tag: '标准', title: '标准模式轨迹 · 多轮直接调工具' },
  { src: '/iter4/fig_dsh_ptc_code.jpg', tag: 'PTC', title: 'PTC 轨迹起始 · run_code 程序内调工具' },
  { src: '/iter4/fig_dsh_ptc_trace.jpg', tag: 'PTC', title: 'PTC 执行轨迹 · 程序内写文件与校验' },
  { src: '/iter4/fig_dsh_ptc_result.jpg', tag: 'PTC', title: 'PTC 模式结果 · 50秒 / 13步 / 541K' },
  { src: '/iter4/fig_dsh_settings.jpg', tag: '设置', title: 'DSH 通用设置 · 开启显示代码工作视图' },
]

const activeMetric = ref<MetricKey>('total')
const activeDetail = ref<DetailTab>('reduce')
const lightboxShot = ref<DshShot | null>(null)

function onLightboxKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && lightboxShot.value) lightboxShot.value = null
}

onMounted(() => document.addEventListener('keydown', onLightboxKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onLightboxKeydown))

const currentMetric = computed(
  () => METRICS.find((m) => m.key === activeMetric.value) ?? METRICS[0],
)

const headingText = computed(() =>
  currentMetric.value.key === 'total' ? '总 Token 对比' : `${currentMetric.value.label}对比`,
)

const maxValue = computed(() => {
  const key = activeMetric.value
  let peak = 1
  for (const row of ROWS) {
    peak = Math.max(peak, row.standard[key], row.ptc[key])
  }
  return peak
})

function barWidth(value: number): string {
  return `${Math.max(2, (value / maxValue.value) * 100).toFixed(1)}%`
}

function fmt(value: number, metric: MetricKey = activeMetric.value): string {
  if (metric === 'elapsed') return `${value.toFixed(1)}s`
  return Math.round(value).toLocaleString('en-US')
}

function fmtDelta(pct: number): string {
  return pct >= 0 ? `−${pct.toFixed(1)}%` : `+${Math.abs(pct).toFixed(1)}%`
}
</script>

<template>
  <div class="iter4" data-testid="view-iter4">
    <div class="iter4__inner">
      <header class="iter4__head">
        <div>
          <h2 class="iter4__title">PTC 实验</h2>
          <p class="iter4__sub">deepseek-flash（DeepSeek 官方 API）· ml1m-clean-v1 · 温度 0 · 第 47 组</p>
        </div>
      </header>

      <section class="iter4__kpis" aria-label="核心节省率">
        <article
          v-for="row in ROWS"
          :key="row.key"
          class="kpi glass"
          :class="{ 'kpi--neg': row.savingPct < 0 }"
        >
          <div class="kpi__label">
            <span>{{ row.label }}</span>
            <small>{{ row.scope }}</small>
          </div>
          <div class="kpi__value">{{ fmtDelta(row.savingPct) }}</div>
          <div class="kpi__sub">
            {{ row.standard.total.toLocaleString('en-US') }} → {{ row.ptc.total.toLocaleString('en-US') }}
            <span v-if="row.ptc.n > 3">· n={{ row.ptc.n }}</span>
          </div>
        </article>
      </section>

      <section class="glass block">
        <div class="block__head">
          <h3>{{ headingText }}</h3>
          <div class="metric-seg" role="tablist" aria-label="对比指标">
            <button
              v-for="metric in METRICS"
              :key="metric.key"
              type="button"
              role="tab"
              :aria-selected="activeMetric === metric.key"
              :class="{ active: activeMetric === metric.key }"
              :data-testid="`iter4-metric-${metric.key}`"
              @click="activeMetric = metric.key"
            >
              {{ metric.label }}
            </button>
          </div>
        </div>

        <div class="bars">
          <div v-for="row in ROWS" :key="row.key" class="bar-group">
            <div class="bar-group__label">
              <b>{{ row.label }}</b>
              <span>{{ row.scope }}</span>
            </div>
            <div class="bar-group__tracks">
              <div
                class="track"
                :title="`标准：${fmt(row.standard[activeMetric])}（${row.standard.min.toLocaleString('en-US')}–${row.standard.max.toLocaleString('en-US')}）`"
              >
                <span class="track__name">标准</span>
                <span class="track__rail">
                  <i class="track__fill track__fill--std" :style="{ width: barWidth(row.standard[activeMetric]) }" />
                </span>
                <span class="track__val">{{ fmt(row.standard[activeMetric]) }}</span>
              </div>
              <div
                class="track"
                :title="`PTC：${fmt(row.ptc[activeMetric])}（${row.ptc.min.toLocaleString('en-US')}–${row.ptc.max.toLocaleString('en-US')}）`"
              >
                <span class="track__name">PTC</span>
                <span class="track__rail">
                  <i
                    class="track__fill"
                    :class="row.savingPct < 0 && activeMetric === 'total' ? 'track__fill--neg' : 'track__fill--ptc'"
                    :style="{ width: barWidth(row.ptc[activeMetric]) }"
                  />
                </span>
                <span class="track__val">{{ fmt(row.ptc[activeMetric]) }}</span>
              </div>
            </div>
          </div>
        </div>

        <p class="takeaway">
          批量任务只回传摘要，Token 节省 <b>57.9%–81.8%</b>；单类小报告时写程序开销可能超过收益。
        </p>
      </section>

      <section class="glass block">
        <div class="block__head">
          <h3>8 组汇总</h3>
          <span class="block__note">中位数 · 括号外范围来自全部独立重复</span>
        </div>
        <div class="table-wrap">
          <table class="iter4-table">
            <thead>
              <tr>
                <th>任务</th>
                <th class="num">标准</th>
                <th class="num">PTC</th>
                <th class="num">PTC 范围</th>
                <th class="num">节省</th>
                <th class="num">请求（标/P）</th>
                <th class="num">调用</th>
                <th class="num">耗时（标/P）</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in ROWS" :key="row.key">
                <td>
                  <b>{{ row.label }}</b>
                  <span class="muted"> · {{ row.scope }}</span>
                </td>
                <td class="num">{{ row.standard.total.toLocaleString('en-US') }}</td>
                <td class="num">{{ row.ptc.total.toLocaleString('en-US') }}</td>
                <td class="num muted">{{ row.ptc.min.toLocaleString('en-US') }}–{{ row.ptc.max.toLocaleString('en-US') }}</td>
                <td class="num">
                  <span class="delta-pill" :class="{ neg: row.savingPct < 0 }">
                    {{ fmtDelta(row.savingPct) }}
                  </span>
                </td>
                <td class="num">{{ row.standard.requests }} / {{ row.ptc.requests }}</td>
                <td class="num">{{ row.ptc.calls }}</td>
                <td class="num">{{ row.standard.elapsed.toFixed(1) }}s / {{ row.ptc.elapsed.toFixed(1) }}s</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="glass block">
        <div class="block__head">
          <h3>完整实验记录</h3>
          <div class="metric-seg" role="tablist" aria-label="实验明细切换">
            <button
              v-for="tab in DETAIL_TABS"
              :key="tab.key"
              type="button"
              role="tab"
              :aria-selected="activeDetail === tab.key"
              :class="{ active: activeDetail === tab.key }"
              :data-testid="`iter4-detail-${tab.key}`"
              @click="activeDetail = tab.key"
            >
              {{ tab.label }}
            </button>
          </div>
        </div>

        <div v-if="activeDetail === 'reduce'" class="table-wrap">
          <table class="iter4-table">
            <thead>
              <tr>
                <th>类型</th>
                <th class="num">拟合 / 验证 / 测试</th>
                <th class="num">维数</th>
                <th class="num">压缩比</th>
                <th class="num">测试保留率</th>
                <th class="num">RMSE</th>
                <th class="num">回退</th>
                <th class="num">最差用户</th>
                <th class="num">状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in REDUCE_ROWS" :key="r.genre">
                <td><b>{{ r.genre }}</b></td>
                <td class="num muted">{{ r.fit }} / {{ r.valid }} / {{ r.test }}</td>
                <td class="num">{{ r.dim }}</td>
                <td class="num">{{ (r.ratio * 100).toFixed(1) }}%</td>
                <td class="num">{{ (r.retention * 100).toFixed(2) }}%</td>
                <td class="num">{{ r.rmse.toFixed(4) }}</td>
                <td class="num">{{ r.fallback }}</td>
                <td class="num muted">#{{ r.worstUser }} ({{ r.worstRetained }}/10)</td>
                <td class="num"><span class="ok-pill">{{ r.status }}</span></td>
              </tr>
            </tbody>
          </table>
          <p class="block__foot">10/10 全部通过 · 平均测试保留率 84.46% · 平均重构 RMSE 0.0075</p>
        </div>

        <div v-else-if="activeDetail === 'cluster'" class="table-wrap">
          <table class="iter4-table">
            <thead>
              <tr>
                <th>类型</th>
                <th class="num">拟合 / 验证 / 测试</th>
                <th class="num">选定 K</th>
                <th class="num">验证轮廓</th>
                <th class="num">测试轮廓</th>
                <th class="num">簇心距²</th>
                <th class="num">需核查</th>
                <th class="num">最差抽查</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in CLUSTER_ROWS" :key="c.genre">
                <td><b>{{ c.genre }}</b></td>
                <td class="num muted">{{ c.fit }} / {{ c.valid }} / {{ c.test }}</td>
                <td class="num">{{ c.k }}</td>
                <td class="num">{{ c.valSil.toFixed(4) }}</td>
                <td class="num">{{ c.testSil.toFixed(4) }}</td>
                <td class="num">{{ c.msd.toFixed(4) }}</td>
                <td class="num">{{ c.check }}</td>
                <td class="num muted">#{{ c.worstUser }} ({{ c.worstSil.toFixed(4) }})</td>
              </tr>
            </tbody>
          </table>
          <p class="block__foot">10/10 全部完成 · 平均验证轮廓 0.2576 · 平均测试轮廓 0.2472</p>
        </div>

        <div v-else-if="activeDetail === 'trials'" class="table-wrap">
          <table class="iter4-table">
            <thead>
              <tr>
                <th>#</th>
                <th>来源</th>
                <th class="num">修复</th>
                <th class="num">请求</th>
                <th class="num">首版字符</th>
                <th class="num">总 Token</th>
                <th class="num">耗时</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="t in CLUSTER_TRIALS" :key="t.id">
                <td class="muted">{{ t.id }}</td>
                <td>{{ t.source }}</td>
                <td class="num">{{ t.repairs }}</td>
                <td class="num">{{ t.requests }}</td>
                <td class="num">{{ t.chars.toLocaleString('en-US') }}</td>
                <td class="num"><b>{{ t.tokens.toLocaleString('en-US') }}</b></td>
                <td class="num">{{ t.elapsed.toFixed(1) }}s</td>
              </tr>
            </tbody>
          </table>
          <p class="block__foot">无修复 4/9 次（6,302–8,474，中位数 7,453）；有修复 5/9 次（4,635–10,476）</p>
        </div>

        <div v-else class="prompts">
          <article v-for="p in PROMPTS" :key="p.id" class="prompt-item">
            <header>
              <span class="prompt-id">{{ p.id }}</span>
              <b>{{ p.title }}</b>
            </header>
            <p>{{ p.text }}</p>
          </article>
        </div>
      </section>

      <section class="sample">
        <div class="sample__head">实测示例 · 降维批量（10 次调用 → 3 次请求 · 8,006 Token）</div>
        <PtcResultCard :ptc="SAMPLE_PTC" />
      </section>

      <section class="glass block" data-testid="iter4-dsh">
        <div class="block__head">
          <h3>DSH 附加探索</h3>
          <span class="block__note">DeepSeek Harness 桌面端 · 10 份聚类 JSON · 1214 DeepSeek-V4.1-Flash</span>
        </div>

        <div class="table-wrap">
          <table class="iter4-table">
            <thead>
              <tr>
                <th>指标</th>
                <th class="num">标准模式</th>
                <th class="num">PTC 模式</th>
                <th class="num">差异</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in DSH_ROWS" :key="item.metric">
                <td><b>{{ item.metric }}</b></td>
                <td class="num muted">{{ item.standard }}</td>
                <td class="num"><b>{{ item.ptc }}</b></td>
                <td class="num">
                  <span v-if="item.note === '无偏差'" class="ok-pill">{{ item.note }}</span>
                  <span v-else-if="item.note" class="delta-pill">{{ item.note }}</span>
                  <span v-else class="muted">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <p class="takeaway">
          结论方向与主实验一致（批量汇总 PTC 更省、用时更短）；但工具集与按 K 统计口径不同，绝对值<b>仅作 DSH 内部对比</b>，不纳入主实验 8 组中位数。
        </p>

        <div class="dsh-grid">
          <button
            v-for="shot in DSH_SHOTS"
            :key="shot.src"
            type="button"
            class="dsh-card"
            :data-testid="`dsh-shot-${shot.tag}`"
            @click="lightboxShot = shot"
          >
            <img :src="shot.src" :alt="shot.title" loading="lazy" />
            <div class="dsh-card__meta">
              <span class="dsh-tag" :class="`dsh-tag--${shot.tag === 'PTC' ? 'ptc' : shot.tag === '标准' ? 'std' : 'cfg'}`">
                {{ shot.tag }}
              </span>
              <span class="dsh-card__title">{{ shot.title }}</span>
            </div>
          </button>
        </div>
      </section>
    </div>

    <div
      v-if="lightboxShot"
      class="dsh-lightbox"
      role="dialog"
      aria-modal="true"
      :aria-label="lightboxShot.title"
      data-testid="dsh-lightbox"
      @click.self="lightboxShot = null"
    >
      <div class="dsh-lightbox__box">
        <div class="dsh-lightbox__head">
          <span>{{ lightboxShot.title }}</span>
          <button type="button" class="dsh-lightbox__close" @click="lightboxShot = null">关闭</button>
        </div>
        <img :src="lightboxShot.src" :alt="lightboxShot.title" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.iter4 {
  height: 100%;
  overflow: auto;
  background: transparent;
}
.iter4__inner {
  max-width: 960px;
  margin: 0 auto;
  padding: 28px 28px 52px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.iter4__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
}
.iter4__title {
  margin: 0;
  font-size: 28px;
  font-weight: 650;
  letter-spacing: -0.03em;
  color: var(--text, #111318);
}
.iter4__sub {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--text-3, #6d7485);
  font-family: var(--mono, monospace);
}
.glass {
  background: #FFFFFF;
  border: 1px solid var(--border, rgba(15, 23, 42, 0.075));
  border-radius: 22px;
  box-shadow: var(--shadow-card);
}
.iter4__kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.kpi {
  padding: 18px 20px;
}
.kpi__label {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  font-size: 13.5px;
  color: var(--text-2, #4a5060);
}
.kpi__label small {
  font-size: 12px;
  color: var(--text-4, #949baa);
}
.kpi__value {
  margin: 10px 0 4px;
  font-size: 30px;
  font-weight: 650;
  line-height: 1.05;
  letter-spacing: -0.035em;
  font-variant-numeric: tabular-nums;
  color: var(--text, #111318);
}
.kpi--neg .kpi__value {
  color: #be123c;
}
.kpi__sub {
  font-size: 12.5px;
  color: var(--text-3, #6d7485);
  font-variant-numeric: tabular-nums;
}
.block {
  padding: 22px 24px;
}
.block__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 16px;
}
.block__head h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--text, #111318);
}
.block__note {
  font-size: 12.5px;
  color: var(--text-4, #949baa);
}
.block__foot {
  margin: 12px 0 0;
  font-size: 12.5px;
  color: var(--text-3, #6d7485);
}
.metric-seg {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px;
  padding: 3px;
  border-radius: 999px;
  background: var(--surface-2, rgba(15, 23, 42, 0.045));
}
.metric-seg button {
  border: 0;
  background: transparent;
  color: var(--text-2, #4a5060);
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12.5px;
  white-space: nowrap;
  cursor: pointer;
  transition: all 0.16s ease;
}
.metric-seg button.active {
  background: #fff;
  color: var(--text, #111318);
  font-weight: 600;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.09);
}
.bars {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.bar-group {
  display: grid;
  grid-template-columns: 108px minmax(0, 1fr);
  align-items: center;
  gap: 14px;
}
.bar-group__label {
  display: flex;
  flex-direction: column;
  font-size: 13.5px;
}
.bar-group__label span {
  font-size: 12px;
  color: var(--text-4, #949baa);
}
.bar-group__tracks {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.track {
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr) 62px;
  align-items: center;
  gap: 10px;
}
.track__name {
  font-size: 12px;
  color: var(--text-3, #6d7485);
}
.track__rail {
  height: 10px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.055);
  overflow: hidden;
}
.track__fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.3s cubic-bezier(0.22, 1, 0.36, 1);
}
.track__fill--std {
  background: rgba(148, 163, 184, 0.65);
}
.track__fill--ptc {
  background: linear-gradient(90deg, #0a84ff 0%, #5e5ce6 100%);
}
.track__fill--neg {
  background: #e11d48;
}
.track__val {
  text-align: right;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  color: var(--text, #111318);
}
.takeaway {
  margin: 18px 0 0;
  font-size: 13.5px;
  color: var(--text-2, #4a5060);
  padding-left: 12px;
  border-left: 2px solid #0a84ff;
}
.table-wrap {
  overflow-x: auto;
}
.iter4-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.iter4-table th,
.iter4-table td {
  padding: 10px 8px;
  border-bottom: 1px solid var(--border, rgba(15, 23, 42, 0.07));
  text-align: left;
  white-space: nowrap;
}
.iter4-table th {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-3, #6d7485);
}
.iter4-table tr:last-child td {
  border-bottom: 0;
}
.iter4-table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.muted {
  color: var(--text-4, #949baa);
}
.delta-pill {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(10, 132, 255, 0.1);
  color: #0071e3;
  font-weight: 600;
  font-size: 12px;
}
.delta-pill.neg {
  background: rgba(209, 44, 62, 0.09);
  color: #be123c;
}
.ok-pill {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  background: rgba(31, 157, 104, 0.11);
  color: #1f9d68;
  font-size: 12px;
  font-weight: 600;
}
.prompts {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.prompt-item {
  padding: 12px 14px;
  border-radius: 14px;
  background: rgba(15, 23, 42, 0.025);
}
.prompt-item header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 13.5px;
}
.prompt-id {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(10, 132, 255, 0.1);
  color: #0071e3;
  font-family: var(--mono, monospace);
  font-size: 12px;
  font-weight: 600;
}
.prompt-item p {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-2, #4a5060);
}
.sample__head {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-2, #4a5060);
  margin-bottom: 4px;
  padding-left: 4px;
}
.dsh-grid {
  margin-top: 18px;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.dsh-card {
  border: 1px solid var(--border, rgba(15, 23, 42, 0.08));
  border-radius: 14px;
  padding: 0;
  background: #fff;
  overflow: hidden;
  text-align: left;
  cursor: pointer;
  transition: transform 0.16s ease, box-shadow 0.16s ease;
}
.dsh-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.09);
}
.dsh-card img {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 10;
  object-fit: cover;
  background: #f5f7fb;
}
.dsh-card__meta {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 9px 10px;
}
.dsh-tag {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}
.dsh-tag--ptc {
  background: rgba(10, 132, 255, 0.12);
  color: #0071e3;
}
.dsh-tag--std {
  background: rgba(15, 23, 42, 0.07);
  color: #4a5060;
}
.dsh-tag--cfg {
  background: rgba(31, 157, 104, 0.12);
  color: #1f9d68;
}
.dsh-card__title {
  font-size: 12px;
  color: var(--text-2, #4a5060);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dsh-lightbox {
  position: fixed;
  inset: 0;
  z-index: 2000;
  background: rgba(15, 23, 42, 0.56);
  backdrop-filter: blur(8px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}
.dsh-lightbox__box {
  max-width: min(1120px, 94vw);
  max-height: 90vh;
  background: #fff;
  border-radius: 18px;
  overflow: hidden;
  box-shadow: 0 24px 64px rgba(15, 23, 42, 0.35);
  display: flex;
  flex-direction: column;
}
.dsh-lightbox__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 16px;
  border-bottom: 1px solid rgba(15, 23, 42, 0.08);
  font-size: 13.5px;
  font-weight: 600;
  color: #111318;
}
.dsh-lightbox__close {
  border: 0;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.06);
  color: #111318;
  padding: 4px 12px;
  font-size: 12.5px;
  cursor: pointer;
}
.dsh-lightbox__box img {
  display: block;
  max-width: 100%;
  max-height: calc(90vh - 50px);
  object-fit: contain;
  background: #0f172a;
}
@media (max-width: 900px) {
  .iter4__kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .dsh-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .iter4__inner {
    padding: 18px 14px 36px;
  }
  .bar-group {
    grid-template-columns: minmax(0, 1fr);
    gap: 6px;
  }
}
</style>
