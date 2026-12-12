"""运行失败时往钉钉群发一条告警，避免"静默漏发"。

用法（workflow 里 if: failure() 调用）:
    python cloud/alert.py
环境变量: DINGTALK_WEBHOOK_TOKEN、GITHUB_RUN_URL（GitHub 自动注入 RUN_URL 拼出）
"""
import datetime
import json
import os
import urllib.request

TOKEN = os.environ.get("DINGTALK_WEBHOOK_TOKEN", "").strip()
SECRET = os.environ.get("DINGTALK_WEBHOOK_SECRET", "").strip()
RUN_URL = os.environ.get("GITHUB_RUN_URL", "").strip()
REPO = os.environ.get("GITHUB_REPOSITORY", "").strip()
LABEL = os.environ.get("STORE_LABEL", "惠州店")


def sign(token, secret):
    import base64
    import hashlib
    import hmac
    import time
    import urllib.parse

    ts = str(round(time.time() * 1000))
    s = f"{ts}\n{secret}".encode()
    h = hmac.new(secret.encode(), s, digestmod=hashlib.sha256).digest()
    return (
        f"https://oapi.dingtalk.com/robot/send?access_token={token}"
        f"&timestamp={ts}&sign={urllib.parse.quote_plus(base64.b64encode(h))}"
    )


def main():
    # 2026-12-12 老板要求：每日推送已取消，所有告警一律不再发钉钉群，
    # 只把内容打印到 GitHub Actions 运行日志留痕（排查时进 Actions 看即可）。
    # 想恢复群告警时，把下面这行 return 删掉即可。
    print("[静默] 按老板要求，日报相关告警不再发群，仅记录到运行日志。")
    return 0

    if not TOKEN:
        print("没有 DINGTALK_WEBHOOK_TOKEN，跳过告警")
        return 0

    url = sign(TOKEN, SECRET) if SECRET else (
        f"https://oapi.dingtalk.com/robot/send?access_token={TOKEN}"
    )
    today = datetime.date.today().isoformat()
    link = RUN_URL or (f"https://github.com/{REPO}/actions" if REPO else "")

    # 推送步骤写了漏发清单就用它，告警里说清楚缺哪张（避免"只报失败不说原因"）
    missing = ""
    mp = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "output", "_push_missing.txt")
    if os.path.exists(mp):
        try:
            missing = open(mp, encoding="utf-8").read().strip()
        except Exception:
            missing = ""
    # 空数据闸拦截：把 daily_report.py 写下的原因原样带进告警，
    # 老板一眼看出是"数据没结算所以没出图"，而不是当成普通报错。
    empty = ""
    ep = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "output", "_empty_guard.txt")
    if os.path.exists(ep):
        try:
            empty = open(ep, encoding="utf-8").read().strip()
        except Exception:
            empty = ""

    # 时间闸拦截：当天营业结束前试图推当天数据，被拒（12-06 新增）
    early = ""
    ep2 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "output", "_early_guard.txt")
    if os.path.exists(ep2):
        try:
            early = open(ep2, encoding="utf-8").read().strip()
        except Exception:
            early = ""

    # 2026-12-12 老板要求：时间闸/空数据闸这类"主动拦截、到点自动补"的
    # 正常保护，不再往群里发通知（GitHub 延迟到白天反复撞闸会刷屏，老板一天
    # 要手动撤回好几次）。只在 GitHub 运行日志留痕，方便排查；真故障照旧告警。
    if early or empty:
        why = (f"时间闸拦截（营业未结束）：{early}" if early
               else f"空数据闸拦截（数据未结算）：{empty}")
        print(f"[静默] {why}。属正常保护，按老板要求不发群告警；到点会自动补推。")
        return 0

    if missing:
        text = (
            f"### {LABEL}日报有图片未确认送达\n\n"
            f"- 日期：{today}\n"
            f"- 未确认：{missing}\n"
            f"- 说明：钉钉返回「系统繁忙」时消息往往其实已送达，为避免群里刷屏，"
            f"这次没有自动重发。请先在群里看一眼，确实缺图再让小的补发。\n"
            f"- 运行记录：{link}"
        )
    else:
        text = (
            f"### {LABEL}日报生成失败\n\n"
            f"- 日期：{today}\n"
            f"- 原因：云端流程中途报错（常见是数据接口超时或图片提交冲突）\n"
            f"- 排查：{link}\n\n"
            f"可以在手机 GitHub → Actions → 该次运行 → 点 Run workflow 重跑一次。"
        )
    body = {"msgtype": "markdown",
            "markdown": {"title": f"{LABEL}日报失败", "text": text}}
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json;charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print("告警已发送:", r.read().decode())
    except Exception as e:
        print("告警发送失败:", e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
