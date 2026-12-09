/**
 * 惠州店经营日报 —— 准点触发器（Cloudflare Workers Cron）· 增强验证版
 *
 * 背景：GitHub Actions 免费版 schedule 会排队/丢单，晚 5 分钟到几小时甚至整天消失，
 *       导致日报不准时。这个 Worker 用 Cloudflare 的 cron（准点）在每天固定时刻
 *       POST 到 GitHub Actions 的 dispatch 接口，触发出图推群。
 *       GitHub 只负责干活，不再负责看钟表。
 *
 * 2026-12-09 增强：
 *   1. 新增 fetch 处理器 —— 浏览器直接打开 Worker 网址（或加 ?run=1）即可手动触发一次，
 *      立刻看到"通道通不通"的结果，不必等到晚上 21:35。这是排查"到底有没有在触发"的利器。
 *   2. 日志更详细：打印 PAT 是否配置、dispatch 返回码、北京日期。
 *   3. 日期一律按北京时间算，避免跨零点算错日。
 *
 * 触发时刻（cron 一律 UTC，北京 = UTC+8；Cloudflare 星期 1=周日…7=周六，无 0）：
 *   - 工作日 21:35 北京 = 13:35 UTC → cron: 35 13 * * 2-6（周一到周五）→ 目标日 = 北京今天
 *   - 周末   22:05 北京 = 14:05 UTC → cron: 5 14 * * 1,7（周日、周六）→ 目标日 = 北京今天
 *   ⚠️ Cloudflare 的星期：1=周日、2=周一…7=周六，没有 0！
 *      工作日 mon-fri 要写 2-6；周末（周日+周六）要写 1,7。
 *      千万别填 Linux/GitHub 那套 1-5/6,0 —— 会整天错位、看着像"没触发"。
 *
 * 幂等：GitHub workflow 内有 .sent-日期 锁 + concurrency，重复 dispatch 只会发一次群。
 *
 * 需要的 secrets（在 Cloudflare Worker 设置里配）：
 *   GITHUB_PAT   —— 有 repo + workflow 权限的 GitHub token（必填）
 *   （可选）REPO_OWNER / REPO_NAME —— 默认 sua124 / huizhou-daily-report
 *   （可选）WEBHOOK_URL —— 触发成功/失败时往这个钉钉机器人 webhook 发一条诊断消息
 */

const REPO_OWNER = "sua124";
const REPO_NAME = "huizhou-daily-report";
const WORKFLOW = "daily_report.yml";

/** 取北京时间（UTC+8）的日期 YYYY-MM-DD */
function beijingDate() {
  const now = new Date();
  const bj = new Date(now.getTime() + 8 * 60 * 60 * 1000);
  const y = bj.getUTCFullYear();
  const m = String(bj.getUTCMonth() + 1).padStart(2, "0");
  const d = String(bj.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/** 往 GitHub dispatch 触发日报，返回结果文字（成功/失败原因） */
async function runOnce(env, source) {
  const token = env.GITHUB_PAT;
  const date = beijingDate();
  const ts = new Date().toISOString();
  if (!token) {
    const msg = "❌ 缺少 GITHUB_PAT secret（请在 Worker 设置 → 变量里添加）";
    console.error(`[ERR] ${ts} ${msg}`);
    return msg;
  }
  const url = `https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/actions/workflows/${WORKFLOW}/dispatches`;
  try {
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
      const msg = `❌ GitHub dispatch 失败 HTTP ${resp.status}: ${txt.slice(0, 200)}`;
      console.error(`[ERR] ${ts} [${source}] ${msg}`);
      await notify(env, msg);
      return msg;
    }
    const okMsg = `✅ 已触发 ${date} 日报（dispatch 204，来源：${source}，北京时间 ${ts}）`;
    console.log(`[OK] ${ts} [${source}] ${okMsg}`);
    if (source === "cron") await notify(env, okMsg);
    return okMsg;
  } catch (e) {
    const msg = `❌ 触发异常：${e.message || e}`;
    console.error(`[ERR] ${ts} [${source}] ${msg}`);
    await notify(env, msg);
    return msg;
  }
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
  // Cloudflare 定时触发
  async scheduled(event, env, ctx) {
    ctx.waitUntil(runOnce(env, "cron"));
  },

  // 浏览器访问即可手动测试：打开 Worker 网址 + ?run=1 触发一次并直接看到结果
  async fetch(request, env) {
    const url = new URL(request.url);
    const wantRun = url.searchParams.get("run") === "1" || request.method === "POST";
    if (wantRun) {
      const result = await runOnce(env, "manual");
      return new Response(result + "\n", {
        status: 200,
        headers: { "content-type": "text/plain; charset=utf-8" },
      });
    }
    const info =
      "惠州店日报准点触发器 · 已在线\n\n" +
      "• 定时：工作日 21:35（周六周日 22:05）自动触发 GitHub 出图推群\n" +
      "• 手动测试：在本网址后加 ?run=1 立即触发一次，例如：\n" +
      `  ${url.origin}/?run=1\n\n` +
      "触发成功会返回「✅ 已触发 YYYY-MM-DD 日报（dispatch 204）」。\n";
    return new Response(info, {
      status: 200,
      headers: { "content-type": "text/plain; charset=utf-8" },
    });
  },
};
