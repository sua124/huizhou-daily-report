"""
拉取指定日期门店完整数据，生成三张日报图（部署包版：门店参数从 config.json 读取）
用法: python daily_report.py [YYYY-MM-DD]  (默认今天)
"""
import json, sys, os, datetime, time, threading
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from moda_client import ModaClient
from render_report import build_all
from order_split import split_orders
from channel_stats import channel_stats
from send_detail import pull_send_detail
from discount_detail import pull_discount_detail
from timeout_top import timeout_stats
from fire_sushi import fire_sushi_top
from delivery_late import delivery_stats
from sale_operate import pull_sale_operate
from loss import pull_loss, loss_top5
from member_stats import member_report
from evaluate_stats import evaluate_report, dm_report

_CFG = {}
_FULL_CFG = {}
_cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
if os.path.exists(_cfg_path):
    _FULL_CFG = json.load(open(_cfg_path, encoding="utf-8"))
    _CFG = _FULL_CFG.get("store", {})

STORE_ID = _CFG.get("store_id", 16)
# 门店实际营业桌数（用于翻台率），按门店口径修改
TABLE_COUNT = _CFG.get("table_count", 43)
STORE_LABEL = _CFG.get("store_label", "正佳广场店")

# 营业目标：工作日 / 周五 / 周末 三档 + 月度目标
TARGETS = _FULL_CFG.get("targets", {})


def target_for(ds, targets=None):
    """按星期几取当天营业目标：周五单独一档，周六周日一档，其余工作日一档"""
    t = TARGETS if targets is None else targets
    wd = datetime.date.fromisoformat(ds).weekday()  # 0=周一
    if wd == 4:
        return float(t.get("friday", 0) or 0)
    if wd >= 5:
        return float(t.get("weekend", 0) or 0)
    return float(t.get("weekday", 0) or 0)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
OUT = os.path.join(BASE, "output")
os.makedirs(DATA, exist_ok=True)
os.makedirs(OUT, exist_ok=True)

# 每个线程一个客户端：urllib 的 opener / cookie jar 不保证线程安全，
# 而且 token 存在 token.json 里，多线程不会重复登录。
_tlocal = threading.local()


def _client():
    c = getattr(_tlocal, "c", None)
    if c is None:
        c = ModaClient()
        _tlocal.c = c
    return c


def pull(target_date=None, lookback=14):
    """
    注意：后台 storeBusinessPool 在【跨日区间查询】时，会把"当天"的流水重复计算
    （单日查 64,589，跨日查询却给 129,179）。因此：
      - 历史日期：用区间查询
      - 目标日/当天：单独单日查询，避免翻倍
    """
    c = ModaClient()
    tgt = datetime.date.fromisoformat(target_date) if target_date else datetime.date.today()
    start = tgt - datetime.timedelta(days=lookback)

    # 时间闸（2026-12-06 老板铁律）：当天营业结束前，绝不推送当天数据。
    # 无论 schedule 还是手动 dispatch 触发，只要目标日==今天（北京）且未到打烊点，
    # 立即拒绝出图，避免拿早市半天数据冒充全天日报。晨报复核昨天、补历史日期不受影响。
    # 退出码 79 = 未到营业结束时间，云端识别后不重试、立即告警。
    _now_bj = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
    _end_h, _end_m = (21, 30) if _now_bj.weekday() < 5 else (22, 0)
    _close_at = _now_bj.replace(hour=_end_h, minute=_end_m, second=0, microsecond=0)
    _early_guard = os.path.join(OUT, "_early_guard.txt")
    if tgt.isoformat() == _now_bj.date().isoformat() and _now_bj < _close_at:
        _why = (f"目标日 {tgt.isoformat()} 是今天，北京时间才 {_now_bj:%H:%M}，"
                f"营业要到 {_end_h:02d}:{_end_m:02d} 才结束；按规矩当天数据打烊前不推送")
        print(f"[严重] {_why}，拒绝出图", file=sys.stderr)
        try:
            os.makedirs(OUT, exist_ok=True)
            with open(_early_guard, "w", encoding="utf-8") as f:
                f.write(_why)
        except Exception:
            pass
        raise SystemExit(79)
    # 已过打烊点（或复核历史日期）则清掉上次残留的标记，避免误报
    if os.path.exists(_early_guard):
        try:
            os.remove(_early_guard)
        except Exception:
            pass
    prev_day = tgt - datetime.timedelta(days=1)

    base_rows = {}

    def fetch_pool(s, e):
        r = c.post("/admin/food_analysis/storeBusinessPool", {
            "date_arr": [s, e], "store_ids": [STORE_ID],
            "order": "store_date", "row_show": "store_date",
        })
        out = {}
        for row in r.get("data", {}).get("list", []):
            d = row.get("date")
            if not d or row.get("store_id") != STORE_ID:
                continue
            if str(row.get("store_name", "")).strip() == "合计":
                continue
            out[d] = row
        return out

    # 历史区间（不含目标日）
    if start <= prev_day:
        base_rows.update(fetch_pool(start.isoformat(), prev_day.isoformat()))
    # 目标日单独查
    base_rows.update(fetch_pool(tgt.isoformat(), tgt.isoformat()))

    # 月累计实收/开台数：只查「月初 → 昨天」这段历史区间（区间含今天会把今天算两遍）
    month_key = tgt.strftime("%Y-%m")
    month_start = tgt.replace(day=1)
    month_pay = 0.0
    month_open = 0.0
    if month_start <= prev_day:
        for _d, _r in fetch_pool(month_start.isoformat(), prev_day.isoformat()).items():
            if _d.startswith(month_key):
                month_pay += float(_r.get("pay_price") or 0)
                month_open += float(_r.get("table_open") or 0)

    # 去年同期开台数（去年同月 1 日 ~ 同日；惠州店 2025-11 起有数据）
    last_year_open = 0.0
    try:
        ly = tgt.year - 1
        r_ly = c.post("/admin/food_analysis/storeBusinessPool", {
            "date_arr": [f"{ly}-{tgt.month:02d}-01", f"{ly}-{tgt.month:02d}-{tgt.day:02d}"],
            "store_ids": [STORE_ID], "order": "store_date", "row_show": "store_date",
        })
        for row in (r_ly.get("data") or {}).get("list", []):
            if row.get("store_id") == STORE_ID and str(row.get("store_name", "")).strip() != "合计":
                last_year_open += float(row.get("table_open") or 0)
    except Exception:
        pass
    last_year_open = round(last_year_open)

    rows = []

    def build_row(ds):
        """
        抓一天的完整数据行。

        性能约定（2026-11-05 加，云端曾因请求过多卡死 14 分钟）：
        - 「今天」→ 全量：含时段切片（24 次）、传菜统计、停开售
        - 「昨天」→ 明细类（堂食/外卖拆分、赠菜、折扣、出品超时），因为图 1 要同比
        - 更早的历史日 → 只拉 7 日表真正用到的两个接口（营业统计 + 损耗）
        原来每天都跑 8 个接口 + 24 次时段切片，15 天要发 500 多个请求，
        云端（美国机器连国内后台）每个请求都慢，链路一堵就整份日报出不来。
        """
        c = _client()
        b = base_rows[ds]
        is_tgt = ds == tgt.isoformat()
        is_prev = ds == prev_day.isoformat()
        rich = is_tgt or is_prev

        rr = c.post("/admin/food_analysis/businessStatistics", {
            "date_arr": [ds, ds], "store_ids": [STORE_ID],
            "type": "index", "category_type": 1,
        })
        lst = rr.get("data", {}).get("list", [])
        x = lst[0] if lst else {}

        # 订单类型拆解（只算已结账）
        sp = {"dine_in": 0, "takeout": 0, "takeout_detail": {}}
        if rich:
            try:
                sp = split_orders(ds, STORE_ID)
            except Exception:
                pass
        # 三大外卖平台明细
        channels, dinein = [], {"revenue": 0, "orders": 0}
        if rich:
            try:
                channels, _, dinein = channel_stats(ds, STORE_ID)
            except Exception:
                channels, dinein = [], {"revenue": 0, "orders": 0}
        # 赠菜明细
        sd = {"items": [], "total": 0, "count": 0, "qty": 0, "by_reason": {}}
        if rich:
            try:
                sd = pull_send_detail(ds, STORE_ID)
            except Exception:
                pass
        # 折扣明细
        dd = {"items": [], "total": 0, "count": 0, "qty": 0,
              "by_reason": {}, "by_table": []}
        if rich:
            try:
                dd = pull_discount_detail(ds, STORE_ID)
            except Exception:
                pass
        # 出品超时：只有今天/昨天需要（图 1 用今天+同比），且时段切片只今天要
        ts = {"total": 0, "timeout": 0, "rate": 0, "top": [], "by_name": []}
        if rich:
            try:
                ts = timeout_stats(ds, STORE_ID, with_hour=is_tgt, client=c)
            except Exception:
                pass
        # 菜品停/开售记录（只有今天的图 2 展示，历史日不用拉）
        kd = {"served": 0, "recall": 0, "total": 0, "recalls": []}
        if is_tgt:
            try:
                kd = pull_sale_operate(c, ds, STORE_ID)
            except Exception:
                pass
        # 火牛寿司传菜出品超时 TOP5（老板 2026-12-08：12.5 传菜记录，超 10 分钟，仅目标日拉）
        fs = {"total": 0, "over": 0, "limit": 10, "top": []}
        if is_tgt:
            try:
                fs = fire_sushi_top(ds, STORE_ID, client=c)
            except Exception:
                pass
        # 传菜超时（出品→上桌>3分，按菜品列 3 分钟以上数量；与后台传菜统计同口径，仅目标日拉）
        dv = {"total": 0, "late": 0, "rate": 0, "by_name": []}
        if is_tgt:
            try:
                dv = delivery_stats(ds, STORE_ID)
            except Exception:
                pass
        # 会员复购（当日 + 本月累计 + 近 3 月趋势，共 5 次请求；仅目标日拉）
        mb = None
        if is_tgt:
            try:
                mb = member_report(c, ds, STORE_ID)
            except Exception:
                mb = None
        # 损耗（报损单）
        lo = {"loss": 0, "base": 0, "detail": {}, "threshold": 0.35}
        try:
            lo = pull_loss(c, ds, STORE_ID)
        except Exception:
            pass
        # 损耗前5（品名+金额含税，按当天报损单聚合；仅目标日，~10 次请求）
        lt5 = {"top5": [], "total": 0, "orders": 0}
        if is_tgt:
            try:
                lt5 = loss_top5(c, ds, STORE_ID)
            except Exception:
                pass
        # 餐后评价 + 私信老板（仅目标日，~5 次请求）
        ev = None
        dm = None
        if is_tgt:
            try:
                ev = evaluate_report(c, ds, STORE_ID)
            except Exception:
                ev = None
            try:
                dm = dm_report(c, ds, STORE_ID)
            except Exception:
                dm = None
        # 堂食 / 外卖实收拆分（后台直接给堂食口径，外卖=总额减堂食）
        _pay = float(b.get("pay_price") or 0)
        _dine_pay = float(b.get("in_pay_price") or 0)
        _take_pay = round(_pay - _dine_pay, 2)
        _dine_ord = sp.get("dine_in", 0) or 0
        _take_ord = sp.get("takeout", 0) or 0
        return {
            "date": ds,
            "weekday": "一二三四五六日"[datetime.date.fromisoformat(ds).weekday()],
            "revenue": b.get("total_price", 0),
            "send": x.get("send_price", 0),
            "discount": x.get("discount_price", 0),
            "coupon": x.get("coupon_price", 0),
            "meituan_discount": x.get("meituan_discount_price", 0),
            "meituan_service": x.get("meituan_service_price", 0),
            "favourable": b.get("favourable_price", 0),
            "pay": b.get("pay_price", 0),
            "orders": b.get("order_num", 0),
            "dine_in": sp.get("dine_in", 0),
            "takeout": sp.get("takeout", 0),
            "takeout_detail": sp.get("takeout_detail", {}),
            "channels": channels,
            "dinein_revenue": dinein.get("revenue", 0),
            "dinein_avg": round(dinein["revenue"] / dinein["orders"], 2)
                          if dinein.get("orders") else 0,
            "send_detail": sd,
            "discount_detail": dd,
            "send_qty": sd.get("qty", 0),
            "discount_count": dd.get("count", 0),
            "discount_qty": dd.get("qty", 0),
            "discount_tables": len(dd.get("by_table") or []),
            "timeout": ts,
            "fire_sushi": fs,
            "delivery": dv,
            "member": mb,
            "sale": kd,
            "loss": lo.get("loss", 0),
            "loss_base": lo.get("base", 0),
            "loss_threshold": lo.get("threshold", 0.35),
            "loss_top5": lt5.get("top5", []),
            "loss_top5_total": lt5.get("total", 0),
            "loss_top5_orders": lt5.get("orders", 0),
            "evaluate": ev,
            "dm": dm,
            "target": target_for(ds),
            "dine_pay": _dine_pay,
            "takeout_pay": _take_pay,
            "dinein_orders": _dine_ord,
            "takeout_orders": _take_ord,
            "dinein_avg": round(_dine_pay / _dine_ord, 2) if _dine_ord else 0,
            "takeout_avg": round(_take_pay / _take_ord, 2) if _take_ord else 0,
            "people": b.get("people_num", 0),
            "order_avg": b.get("order_total_vag", 0),
            "people_avg": b.get("people_total_vag", 0),
            "table_open": b.get("table_open") or 0,
            "table_num_sys": b.get("table_num") or 0,
            "table_seat": b.get("table_seat_num") or 0,
            "table_count": TABLE_COUNT,
            "turnover": round((b.get("table_open") or 0) / TABLE_COUNT, 2),
            "table_avg": b.get("table_total_vag", 0),
        }

    # 多天并行：云端单请求延迟高，串行 15 天会把流水线拖死
    days = sorted(base_rows)
    workers = int(os.environ.get("REPORT_WORKERS", "5"))
    if workers <= 1:
        rows = [build_row(d) for d in days]
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            rows = list(ex.map(build_row, days))

    # 月累计：月初→昨天（上面单独查）+ 当天实收
    if rows:
        rows[-1]["month_pay"] = round(month_pay + float(rows[-1].get("pay") or 0), 2)
        rows[-1]["month_target"] = float(TARGETS.get("month") or 0)
        rows[-1]["month_table_open"] = round(month_open + float(rows[-1].get("table_open") or 0))
        rows[-1]["last_year_open"] = last_year_open

    # 目标日缺数据 = 日报会静默变成前一天的图（2026-11-28 晨报漏发根因：
    # 目标日接口偶发返回空，rows[-1] 变成前一天，推送找不到对应图名又假成功退出）。
    # 这里 fail fast：直接报错退出，交给 workflow 的 30 秒重试 / 失败告警处理。
    if not rows or rows[-1]["date"] != tgt.isoformat():
        got = rows[-1]["date"] if rows else "无任何数据"
        raise SystemExit(
            f"[严重] 目标日 {tgt.isoformat()} 无营业数据（实际最后一天 {got}），"
            f"拒绝生成日报，避免拿旧日期的图冒充推送")

    # 空数据闸（2026-12-05）：目标日"有行"但营业额和订单数都是 0 —— 典型是营业
    # 尚未结束、或后台还没日结，接口只回了骨架（12-05 早上误跑就出了实收 0 的空图）。
    # 直接拒绝出图；退出码 78 = 数据未就绪，云端识别后不重试、立即告警。
    # 老板口径：营收或订单数为 0 即拒（任一为 0 就拦），避免空日报混进群。
    _last = rows[-1]
    _rev = float(_last.get("revenue") or 0)
    _ord = float(_last.get("orders") or 0)
    _guard = os.path.join(OUT, "_empty_guard.txt")
    if _rev <= 0 or _ord <= 0:
        _why = (f"目标日 {tgt.isoformat()} 拉到空数据：营业额 {_rev:,.2f} 元、"
                f"订单 {_ord:g} 单（多为营业未结束或后台尚未日结）")
        print(f"[严重] {_why}，拒绝出图", file=sys.stderr)
        try:
            os.makedirs(OUT, exist_ok=True)
            with open(_guard, "w", encoding="utf-8") as f:
                f.write(_why)
        except Exception:
            pass
        raise SystemExit(78)
    # 数据正常则清掉上次残留的拦截标记（本地 output 会复用，云端每次全新）
    if os.path.exists(_guard):
        try:
            os.remove(_guard)
        except Exception:
            pass

    path = os.path.join(DATA, f"report_{tgt.isoformat()}.json")
    json.dump(rows, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return path, rows


if __name__ == "__main__":
    td = sys.argv[1] if len(sys.argv) > 1 else None
    path, rows = pull(td)
    last = rows[-1]
    print(f"日期 {last['date']}  营业额 {last['revenue']:,.2f}  赠菜 {last['send']:.2f}  "
          f"折扣 {last['discount']:.2f}  实收 {last['pay']:,.2f}  订单 {last['orders']}  客流 {last['people']}")
    pngs = build_all(path, OUT, STORE_LABEL)
    for p in pngs:
        print("saved:", p)
