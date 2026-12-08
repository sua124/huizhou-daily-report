"""
菜品 → 部门映射（老板 2026-12-07 二次定标：超时明细按 4 部门分组）

  熟食部门 / 综合部门 / 外卖部门 / 传菜部门

规则（按菜名编码前缀判定，优先级从上到下）：
  1. W 开头            → 外卖部门（老板：所有 W 开头的都归外卖）
  2. 火牛寿司(S33/SS2) → 传菜部门（超 10 分钟即算超时）
  3. 老板熟食清单      → 熟食部门
  4. 其余堂食          → 综合部门

注意：必须按菜名（getList 的 name 字段）判断，不能用后台 classify_name —— 后台分类
与门店实际档口不一致（例如 B41/B39 后台是盖饭/面，老板指定为熟食）。
"""
import json, os, time

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "food_dept.json")

DEPT_ORDER = ["熟食部门", "综合部门", "外卖部门", "传菜部门"]
DEPT_DESC = {
    "熟食部门": "熟食/炸物/烤物/面饭",
    "综合部门": "寿司/刺身/沙拉/其余堂食",
    "外卖部门": "W开头·外卖专用",
    "传菜部门": "火牛寿司·>10分",
}

# 传菜产品超时红线（分钟）—— 老板 2026-12-07 指定：这两道超 10 分钟算超时
CHUANCAI_LIMIT_MIN = 10

# 熟食产品清单（老板 2026-12-07 指定，按实际菜名前缀）
# 老板简称 → 实际菜名前缀：
#   a14牛肋条 / a01土豆 / a48·a50炸鸡 / a68肥肝 / s138天妇罗寿司 / a35鸡脆骨
#   a39嫩鱼天妇罗 / a23猪颈肉 / a93薯条 / b42牛舌盖饭 / b54肥牛饭 / b88牛肉釜饭
#   b41肥牛酸辣汤乌冬面 / a83奶油乌冬 / b69豚骨汤面 / b39鳗鱼黄金釜饭
#   a43蟹柳乌冬 / b89牛肉釜饭 / a07鱼头 / s103肥肝手卷 / a06鱼骨
#   a111鱼腩鳍 / a116脆脆鳗鱼串
SHUSHI_PREFIXES = [
    "A14", "A01", "A48", "A50", "A68", "S138", "A35",
    "A39滑嫩富贵嫩鱼天妇罗",   # 精确：a39 只指嫩鱼天妇罗，另一道 A39 摩爪面归综合
    "A23", "A93", "B42", "B54", "B88",
    "B41酸爽",                 # 精确：b41 只指肥牛酸辣汤乌冬面，另一道 B41 炸鸡饭归综合
    "A83", "B69", "B39", "A43", "B89", "A07", "S103", "A06", "A111", "A116",
]

# 传菜产品（火牛寿司）—— 按完整前缀精确匹配，避免误伤 SS22/SS25/SS26 握寿司
CHUANCAI_PREFIXES = [
    "S33超极铺天盖地火牛寿司",
    "SS2超极彩虹铺天盖地雪花火牛寿司",
    "SS02超极彩虹铺天盖地雪花火牛寿司",
]


def is_chuancai(name):
    nm = name or ""
    up = nm.upper()
    return any(up.startswith(p.upper()) for p in CHUANCAI_PREFIXES)


def dept_of_name(name):
    """按菜名判定部门：外卖(W) > 传菜(火牛寿司) > 熟食(清单) > 综合(其余堂食)"""
    nm = name or ""
    up = nm.upper()
    if up.startswith("W"):
        return "外卖部门"
    if is_chuancai(nm):
        return "传菜部门"
    if any(up.startswith(p.upper()) for p in SHUSHI_PREFIXES):
        return "熟食部门"
    return "综合部门"


def food_dept_map(client, force=False):
    """返回 {food_id: {"classify_name":..., "name":..., "dept":...}}，带本地缓存。
    保留此函数兼容旧调用；dept 现在统一走 dept_of_name（按菜名）。"""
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
            m[str(fid)] = {"classify_name": cn, "name": nm[:30], "dept": dept_of_name(nm)}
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
    from collections import Counter
    m = food_dept_map(None) if os.path.exists(CACHE) else {}
    print("菜品数", len(m))
    print(Counter(v["dept"] for v in m.values()))
    for k in ["209", "794", "52", "1728", "1119"]:
        print(k, m.get(k), "->", dept_of_name((m.get(k) or {}).get("name", "")))
