"""
菜品分类 → 部门映射（老板 2026-12-07 定标：超时明细按部门分组）

数据源: /admin/food/getList 的 classify_name 字段，本地缓存到 food_dept.json。
三大部门（对齐老板给的参考图）：
  熟食部门 = A熟食 / 熟食 / 卤食 / 蔬菜 / 啫肉类 / 小炒
  综合部门 = 寿司 / 刺身 / 沙拉 / 盖饭 / 面食 / 甜品 / 汤物 / 啫生菜
  其他部门 = 杂项 / 饮料 / 酒水 / 小吃 / 茶位 / 外卖专用 / 团购套餐 / 其他

注意：必须按 classify_name 判断，不能按菜名编码前缀（A83 是 A 开头但属面食→综合部门）。
"""
import json, os, time

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "food_dept.json")

# 部门 → 该部门包含的 classify_name 关键词（按优先级：先匹配到的部门生效）
# 每个 classify_name 形如 "A熟食(MOTA)"、"B盖饭(MOTA)"、"杂项/伙伴优惠(MOTA)"
RULES = [
    ("熟食部门", ["熟食", "卤食", "蔬菜", "啫肉类", "小炒"]),
    ("综合部门", ["寿司", "刺身", "沙拉", "盖饭", "面食", "甜品", "汤物", "啫生菜", "啫肉", "蒸"]),
    ("其他部门", ["杂项", "饮料", "酒水", "小吃", "茶位", "外卖专用", "团购", "儿童", "伙伴", "其他"]),
]

DEPT_ORDER = ["熟食部门", "综合部门", "其他部门"]
# 参考图里部门后面的括号说明
DEPT_DESC = {
    "熟食部门": "熟食/卤食/蔬菜",
    "综合部门": "刺身/寿司/沙拉/蒸焗/煮饭",
    "其他部门": "杂项",
}

# 老板手动指定（2026-12-07）：以门店实际出品档口为准，与后台 classify_name 不一致。
# key = 菜名前缀（getList 的 name 字段），value = 应归属部门。命中即覆盖后台分类。
DEPT_OVERRIDE = {
    "B41酸爽谷饲肥牛酸辣汤乌冬面": "熟食部门",
    "B39秘制汁炭烧厚切鳗鱼黄金釜饭": "熟食部门",
    "W葱烧鸡扒拼蟹脚饭": "综合部门",
}


def classify_to_dept(classify_name):
    """按 classify_name 判定部门；无法归类时归入其他部门"""
    cn = classify_name or ""
    for dept, kws in RULES:
        for kw in kws:
            if kw in cn:
                return dept
    return "其他部门"


def food_dept_map(client, force=False):
    """返回 {food_id: {"classify_name":..., "dept":...}}，带本地缓存"""
    m = {}
    if not force and os.path.exists(CACHE):
        try:
            m = json.load(open(CACHE, encoding="utf-8"))
        except Exception:
            m = {}
    if m and not force:
        return m
    page = 1
    while True:
        r = client.post("/admin/food/getList", {"page": page, "limit": 500})
        d = r.get("data") or []
        if not d:
            break
        for f in d:
            fid = f.get("id")
            if fid is None:
                continue
            cn = f.get("classify_name") or ""
            nm = f.get("name") or ""
            dept = classify_to_dept(cn)
            # 老板手动指定优先（按菜名前缀命中）
            for prefix, od in DEPT_OVERRIDE.items():
                if nm.startswith(prefix):
                    dept = od
                    break
            m[str(fid)] = {"classify_name": cn, "name": nm[:30], "dept": dept}
        if page * 500 >= int(r.get("count") or 0):
            break
        page += 1
        time.sleep(0.03)
    try:
        json.dump(m, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    return m


if __name__ == "__main__":
    import sys
    sys.path.insert(0, BASE)
    from moda_client import ModaClient
    m = food_dept_map(ModaClient())
    from collections import Counter
    print("菜品数", len(m))
    print(Counter(v["dept"] for v in m.values()))
    for k in ["2", "1"]:
        print(k, m.get(k))
