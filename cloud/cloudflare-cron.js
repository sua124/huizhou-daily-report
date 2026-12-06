/**
 * 惠州店经营日报 —— 准点触发器（Cloudflare Workers Cron）
 *
 * 背景：GitHub Actions 免费版 schedule 会排队/丢单，晚 5 分钟到 1 小时甚至整天消失，
 *       导致日报不准时。这个 Worker 用 Cloudflare 的 cron（准点）在每天固定时刻
 *       POST 到 GitHub Actions 的 dispatch 接口，触发出图推群。
 *       GitHub 只负责干活，不再负责看钟表。
 *
 * 触发时刻（cron 一律 UTC，北京 = UTC+8；Cloudflare 星期 1=周日…7=周六，无 0）：
 *   - 工作日 21:35 北京 = 13:35 UTC → cron: 35 13 * * 2-6（周一~周五）→ 目标日 = 北京今天
 *   - 周末   22:05 北京 = 14:05 UTC → cron: 5 14 * * 1,7（周六、周日）→ 目标日 = 北京今天
 *   比日报目标点晚 5 分钟，确保门店已打烊、数据已结算（时间闸也会放行）。
 *   注意：Cloudflare 不是 Linux cron 的 1-5/6,0 写法，星期从 1=周日 起算。
 *
 * 幂等：GitHub workflow 内有 .sent-日期 锁 + concurrency，重复 dispatch 只会发一次群。
 *
 * 需要的 secrets（在 Cloudflare Worker 设置里配）：
 *   GITHUB_PAT   —— 有 repo + workflow 权限的 GitHub token
 *   （可选）REPO_OWNER / REPO_NAME —— 默认 sua124 / huizhou-daily-report
 *   （可选）WEBHOOK_URL —— 触发成功/失败时往这个钉钉机器人 webhook 发一条诊断消息
 */

const REPO_OWNER = "sua124";
const REPO_NAME = "huizhou-daily-report";
const WORKFLOW = "daily_report.yml";

/** 取北京时间（UTC+8）的日期 YYYY-MM-DD 和小时（0-23） */
function beijingNow() {
  const now = new Date();
  const bj = new Date(now.getTime() + 8 * 60 * 60 * 1000);
  const y = bj.getUTCFullYear();
  const m = String(bj.getUTCMonth() + 1).padStart(2, "0");
  const d = String(bj.getUTCDate()).padStart(2, "0");
  return { date: `${y}-${m}-${d}`, hour: bj.getUTCHours(), dow: bj.getUTCDay() };
}

/** 往 GitHub dispatch 触发日报 */
async function triggerDaily(env, date) {
  const token = env.GITHUB_PAT;
  if (!token) throw new Error("缺少 GITHUB_PAT secret");

  const url = `https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/actions/workflows/${WORKFLOW}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "huizhou-daily-cron",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: "main", inputs: { date } }),
  });
  if (resp.status !== 204) {
    const txt = await resp.text().catch(() => "");
    throw new Error(`GitHub dispatch 失败 HTTP ${resp.status}: ${txt.slice(0, 200)}`);
  }
  return `已触发 ${date} 日报（dispatch 204）`;
}

/** 可选：发一条诊断消息到钉钉机器人（失败时提醒老板） */
async function notify(env, text) {
  if (!env.WEBHOOK_URL) return;
  try {
    await fetch(env.WEBHOOK_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json;charset=utf-8" },
      body: JSON.stringify({
        msgtype: "markdown",
        markdown: { title: "日报定时器", text: `### 日报定时器诊断\n\n${text}` },
      }),
    });
  } catch (e) {
    /* 诊断消息失败不影响主流程 */
  }
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil((async () => {
      try {
        const bj = beijingNow();
        const msg = await triggerDaily(env, bj.date);
        console.log(`[OK] ${new Date().toISOString()} 北京 ${bj.date} ${msg}`);
        await notify(env, `✅ ${msg}（北京时间 ${bj.date}）`);
      } catch (e) {
        const err = `触发失败：${e.message || e}`;
        console.error(`[ERR] ${new Date().toISOString()} ${err}`);
        await notify(env, `❌ ${err}\n\n请检查 GITHUB_PAT 是否有效。`);
      }
    })());
  },
};
