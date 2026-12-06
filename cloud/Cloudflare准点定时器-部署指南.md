# 日报准点定时器部署指南（Cloudflare 免费）

> 解决 GitHub 定时任务"丢单/延迟"导致日报不准时的问题。
> 全程免费，配一次管一年，不依赖电脑开不开机。
> 预计 5~10 分钟。老板用电脑操作最顺手，手机也能点。

## 原理一句话
让 Cloudflare（准时钟表）每天到点去叫 GitHub 出图推群；GitHub 只干活、不看表。
就算 GitHub 自己那几次触发又丢了，Cloudflare 这次照样准点把它叫起来。

---

## 第一步：注册 Cloudflare（约 2 分钟）

1. 打开 https://dash.cloudflare.com/sign-up
2. 用邮箱注册，设密码（免费版，不用绑银行卡）
3. 进去后左侧菜单找到 **Workers 和 Pages**（英文界面是 Workers & Pages）

## 第二步：创建 Worker（约 3 分钟）

1. 点 **创建 Worker / Create Worker**
2. 名字随便填，比如 `huizhou-daily-cron`（只能用小写字母、数字、横线）
3. 点 **部署 / Deploy**（会先给一段示例代码，无所谓）
4. 部署好后，点 **编辑代码 / Edit code**
5. 把里面代码**全选删掉**，把本目录 `cloudflare-cron.js` 文件的全部内容粘贴进去
6. 点右上角 **部署 / Deploy**

## 第三步：配置密钥 GITHUB_PAT（约 2 分钟）

1. 在这个 Worker 页面，点 **设置 / Settings** → **变量 / Variables**
2. 找到 **Secret**（机密变量），点 **添加 / Add**
   - 变量名：`GITHUB_PAT`
   - 变量值：就是之前 GitHub 那个 PAT（在 `cloud/.creds.json` 的 `pat` 字段，找小的拿）
3. 保存

> 这个 PAT 是机密，别发到群里或截图。存进 Cloudflare 后外人看不到。

## 第四步：设置定时触发（约 2 分钟）

1. 回到 Worker 页面，点 **触发器 / Triggers** → **Cron 触发器 / Cron Triggers**
2. 点 **添加 / Add** → 选 **Cron expression** 标签，加两条（UTC 时间）：
   - `35 13 * * 2-6`　（工作日 21:35 北京 = UTC 13:35；周一~周五）
   - `5 14 * * 1,7`　　（周末 22:05 北京 = UTC 14:05；周六、周日）
   - ⚠️ Cloudflare cron 星期：1=周日、2=周一…7=周六（没有 0！）；时间一律 UTC。
     别照搬 Linux/GitHub 的 `1-5`/`6,0` 写法，会报错或触发日期错位。
3. 保存

## 第五步：验证（可选，但建议做）

1. 在 Worker 页面点 **日志 / Logs** → 开始实时日志
2. 等到当天触发点（或临时加一条"两分钟后"的 cron 测试），看有没有 `[OK] 已触发` 日志
3. 群里收到日报就成了

---

## 常见问题

- **问：会不会和 GitHub 自己的触发重复发群？**
  不会。GitHub 那边有"今日已推送"锁 + 并发排队，重复触发只会发一次。

- **问：PAT 过期了怎么办？**
  PAT 之前设的是永不过期。万一失效，在 Secret 里更新 `GITHUB_PAT` 即可。

- **问：想改推送时间？**
  改第四步的 cron 即可（注意填的是 UTC，北京 = UTC+8）。

- **问：免费额度够吗？**
  完全够。Cloudflare Workers 免费版每天 10 万次请求，我们一天就触发 2 次。
