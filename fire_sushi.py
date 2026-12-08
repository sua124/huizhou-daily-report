"""
两款火牛寿司（S33 / SS2·SS02）传菜出品超时 TOP5

数据源：POST /admin/food_analysis/deliverRecord —— 后台「12.5 传菜记录」

⚠️ 两个坑（改之前务必看）：
1. 过滤参数必须用 **store_ids（复数数组）**。传 store_id 单数不生效，
   会返回全部门店 13000+ 条（2026-12-08 实测 385 vs 13252）。
2. 这两道菜**不走 KDS**：dish_up_at 为空，kdsStatis（6.8.23 出品统计）里 0 条记录。
   所以火牛寿司的超时只能从传菜记录取，别再往出品统计里找
   （老板 2026-12-08 指定「在这里找」）。

口径（老板 2026-12-08 指定）：
    时长 = 下单 created_at → 传菜完成 deliver_at，单位分钟，保留 1 位
    超 10 分钟即算超时（严格 > 10.0）
    每天列 TOP5（按时长降序，按「份」逐条列，与后台页面一致）
    每行带超时时间：下单 HH:MM → 传菜 HH:MM
    菜名判定复用 food_dept.is_chuancai（S33 / SS2 / SS02 三前缀，避开其他握寿司）
"""
import os, sys, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from moda_client import ModaClient
from food_dept import is_chuancai

LIMIT_MIN = 10.0
TOP_N = 5


def _mins(a, b):
    if not a or not b:
        return None
    try:
        t0 = datetime.datetime.strptime(a[:19], "%Y-%m-%d %H:%M:%S")
        t1 = datetime.datetime.strptime(b[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None
    return round((t1 - t0).total_seconds() / 60, 1)


def fire_sushi_top(ds, store_id=42, client=None):
    """返回 {"total": 火牛总份数, "over": 超10分份数, "limit": 10, "top": [...5条...]}"""
    c = client or ModaClient()
    allx, page = [], 1
    while True:
        r = c.post("/admin/food_analysis/deliverRecord", {
            "date_arr": [ds, ds], "store_ids": [store_id],
            "page": page, "limit": 500,
        })
        d = r.get("data") or []
        allx += d
        if page * 500 >= int(r.get("count") or 0) or not d:
            break
        page += 1

    rows = []
    for x in allx:
        nm = (x.get("name") or "").strip()
        if not is_chuancai(nm):
            continue
        mins = _mins(x.get("created_at"), x.get("deliver_at"))
        if mins is None:
            continue
        fo = x.get("food_order") or {}
        ca = (x.get("created_at") or "")[:19]
        de = (x.get("deliver_at") or "")[:19]
        rows.append({
            "name": nm,
            "mins": mins,
            "order_sn": str(fo.get("order_sn") or x.get("order_id") or ""),
            "ordered": ca[11:16] if len(ca) >= 16 else "",
            "delivered": de[11:16] if len(de) >= 16 else "",
            "admin": x.get("deliver_admin_name") or "",
            "over": mins > LIMIT_MIN,
        })
    over = sorted((z for z in rows if z["over"]), key=lambda z: -z["mins"])
    return {
        "total": len(rows),
        "over": len(over),
        "limit": LIMIT_MIN,
        "top": over[:TOP_N],
    }


if __name__ == "__main__":
    ds = sys.argv[1] if len(sys.argv) > 1 else "2026-12-08"
    s = fire_sushi_top(ds)
    print(f"{ds} 火牛寿司 {s['total']} 份，超 {s['limit']:.0f} 分的 {s['over']} 份，TOP{TOP_N}:")
    for i, z in enumerate(s["top"], 1):
        print(f"  {i}. {z['mins']:>5.1f}分  {z['name']}  "
              f"单号 {z['order_sn'][-8:]}  {z['ordered']} → {z['delivered']}  {z['admin']}")
