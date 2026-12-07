"""
摩打 · 门店经营日报图片生成器（三张图）
  图 1 经营概览：核心指标 / 优惠结构 / 外卖平台 / 近14天趋势 / 近7天明细
  图 2 赠菜与折扣：赠菜明细 / 折扣明细 / 按桌台
  图 3 出品超时：统计卡 / 时长分布 / TOP10 / 高频超时菜品
输出: 竖版长图 PNG，适合钉钉群直接预览
"""
import os, json, datetime
from PIL import Image, ImageDraw, ImageFont

W = 1080
PAD = 48
BG = "#FFFFFF"
CARD = "#F7F8FA"
INK = "#1A1A1A"
INK2 = "#6B6B6B"
INK3 = "#9A9A9A"
ACCENT = "#1F4E79"
UP = "#C0392B"
DOWN = "#1E8449"
LINE = "#E5E7EB"
# 传菜时效红线（分钟）：出品完成 → 传菜完成（纯上桌环节）
LATE_MIN = 3
# 2026-11-25 老板定标：损耗占实收 >0.3% 标红、超时占比 >1% 标红
# （后台返回的 loss_rate_threshold=0.35 不再作为红线，仅作参考）
LOSS_RED = 0.30
TIMEOUT_RED = 1.0
# 实收金额高亮色
HILITE = "#C0392B"
HILITE_BG = "#FDEDEC"
HILITE_SUB = "#D98880"

FONT_CANDIDATES = [
    # 云端 GitHub Actions：workflow 下载到 ~/.fonts 的 Noto Sans SC（首选，与 runner 镜像解耦；
    # 本地 Windows 无 ~/.fonts，自动落空走下面的系统字体）
    (os.path.expanduser("~/.fonts/NotoSansSC-Bold.otf"),
     os.path.expanduser("~/.fonts/NotoSansSC-Regular.otf")),
    # Windows（本地）
    (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"),
    (r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simhei.ttf"),
    # Linux（云端 GitHub Actions 预装 fonts-noto-cjk）
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
     "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
     "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf"),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
     "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    # macOS
    ("/System/Library/Fonts/PingFang.ttc",
     "/System/Library/Fonts/PingFang.ttc"),
]

_HERE = os.path.dirname(os.path.abspath(__file__))


def _scan_system_cjk():
    """兜底：在 Linux 字体目录里找第一个中文字体"""
    for root in ("/usr/share/fonts", "/usr/local/share/fonts",
                 os.path.expanduser("~/.fonts")):
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                low = f.lower()
                if not low.endswith((".ttf", ".otf", ".ttc")):
                    continue
                if "emoji" in low:
                    # NotoColorEmoji 等位图字体加载任意字号都会报
                    # OSError: invalid pixel size（2026-11-26 云端 dry_run 踩坑）
                    continue
                if any(k in f for k in ("CJK", "NotoSansCJK", "NotoSansSC",
                                        "WenQuanYi", "wqy",
                                        "Droid Sans Fallback")):
                    p = os.path.join(dirpath, f)
                    return p, p
    return None, None


def fonts():
    """返回 (粗体路径, 常规路径)。优先级：随仓库字体 > 系统字体 > 全盘扫描"""
    local_bold = os.path.join(_HERE, "fonts", "Bold.ttf")
    local_reg = os.path.join(_HERE, "fonts", "Regular.ttf")
    if os.path.exists(local_bold) and os.path.exists(local_reg):
        return local_bold, local_reg
    for bold, reg in FONT_CANDIDATES:
        if os.path.exists(bold) and os.path.exists(reg):
            return bold, reg
    return _scan_system_cjk()


BOLD_PATH, REG_PATH = fonts()


def F(size, bold=False):
    path = BOLD_PATH if bold else REG_PATH
    if not path or not os.path.exists(path):
        raise RuntimeError(
            "找不到中文字体。Windows 需 msyh.ttc；Linux 请先执行 "
            "`apt-get install -y fonts-noto-cjk`，或把字体放到 fonts/Bold.ttf 与 "
            "fonts/Regular.ttf。fonts() 返回: %r / %r" % (BOLD_PATH, REG_PATH))
    return ImageFont.truetype(path, size)


def money(v, unit=False):
    if v is None:
        return "-"
    if abs(v) >= 10000:
        return f"{v/10000:.2f}万" if unit else f"{v:,.0f}"
    return f"{v:,.0f}"


def pct(a, b):
    if not b:
        return "-"
    return f"{a/b*100:.2f}%"


class Canvas:
    """带通用组件的画布包装，三张图共用"""

    def __init__(self, last, store_label, page_no, page_title, total=3):
        self.last = last
        # 图 2 合并了赠菜折扣 + 停开售，内容较长，画布预留充足
        self.H = 8000
        self.total = total
        self.img = Image.new("RGB", (W, self.H), BG)
        self.dr = ImageDraw.Draw(self.img)
        self.y = 226
        self._header(store_label, page_no, page_title)

    def _header(self, store_label, page_no, page_title):
        dr, last = self.dr, self.last
        dr.rectangle([0, 0, W, 190], fill=ACCENT)
        dr.text((PAD, 52), "摩打食堂", font=F(30, True), fill="#FFFFFF")
        dr.text((PAD, 100), f"{store_label} 经营日报", font=F(46, True), fill="#FFFFFF")
        dt = datetime.date.fromisoformat(last["date"])
        wk = "一二三四五六日"[dt.weekday()]
        dr.text((PAD, 158), f"{last['date']}  周{wk}", font=F(26), fill="#C7D8E8")
        dr.text((W - PAD, 158), f"{page_title}　{page_no}/{self.total}", font=F(24),
                fill="#C7D8E8", anchor="ra")

    def section(self, title, gap=0):
        self.y += gap
        self.dr.rectangle([PAD, self.y + 6, PAD + 6, self.y + 32], fill=ACCENT)
        self.dr.text((PAD + 20, self.y + 6), title, font=F(30, True), fill=INK)
        self.y += 58
        return self.y

    def kpi_row(self, cards, big=True):
        dr, y = self.dr, self.y
        gap = 16
        n = len(cards)
        cw = (W - PAD * 2 - gap * (n - 1)) // n
        ch = 150 if big else 130
        for i, card in enumerate(cards):
            label, value, sub, color = card[:4]
            hl = card[4] if len(card) > 4 else False
            extra = card[5] if len(card) > 5 else None
            x = PAD + i * (cw + gap)
            if hl:
                dr.rounded_rectangle([x, y, x + cw, y + ch], 12,
                                     fill=HILITE_BG, outline=HILITE, width=2)
                dr.text((x + 20, y + 22), label, font=F(22, True), fill=HILITE)
                dr.text((x + 20, y + 58), value, font=F(42 if big else 36, True), fill=HILITE)
                if sub:
                    dr.text((x + 20, y + ch - 36), sub, font=F(19), fill=HILITE_SUB)
                if extra:
                    dr.text((x + cw - 20, y + ch - 36), extra, font=F(19, True),
                            fill=HILITE, anchor="ra")
            else:
                dr.rounded_rectangle([x, y, x + cw, y + ch], 12, fill=CARD)
                dr.text((x + 20, y + 22), label, font=F(22), fill=INK2)
                dr.text((x + 20, y + 58), value, font=F(42 if big else 36, True), fill=color or INK)
                if sub:
                    dr.text((x + 20, y + ch - 36), sub, font=F(19), fill=INK3)
                if extra:
                    dr.text((x + cw - 20, y + ch - 36), extra, font=F(19, True),
                            fill=ACCENT, anchor="ra")
        self.y = y + ch + 18
        return self.y

    def note(self, text, color=None, size=18):
        self.dr.text((PAD, self.y), text, font=F(size), fill=color or INK3)
        self.y += 28

    def footer(self, lines):
        self.y += 18
        for i, ln in enumerate(lines):
            self.dr.text((PAD, self.y + i * 30), ln, font=F(19), fill=INK3)
        self.y += len(lines) * 30 + 20

    def save(self, path):
        out = self.img.crop((0, 0, W, min(self.y, self.H)))
        out.save(path, "PNG", quality=95)
        return path


def _delta(cur, base):
    if base is None or not base:
        return "环比 -", INK3
    ch = (cur - base) / base * 100
    arrow = "▲" if ch >= 0 else "▼"
    return f"环比 {arrow}{abs(ch):.1f}%", UP if ch >= 0 else DOWN


# ============ 图 1：经营概览 ============
def build_overview(rows, out_path, store_label="13店（正佳广场店）"):
    last = rows[-1]
    prev = rows[-2] if len(rows) > 1 else None
    c = Canvas(last, store_label, 1, "经营概览")
    dr = c.dr

    # ===== 核心指标 =====
    c.section("核心指标")
    s1, _ = _delta(last["revenue"], prev["revenue"] if prev else None)
    s2, _ = _delta(last["send"], prev["send"] if prev else None)
    s3, _ = _delta(last["discount"], prev["discount"] if prev else None)

    c.kpi_row([
        ("营业额（元）", money(last["revenue"]), s1, ACCENT, False,
         f"优惠 {money(last['favourable'])}"),
        ("赠菜金额（元）", money(last["send"]), s2,
         UP if float(last.get("send") or 0) > 0 else INK, False,
         f"{last.get('send_qty', 0)} 份"),
        ("折扣金额（元）", money(last["discount"]), s3, INK, False,
         f"{last.get('discount_count', 0)} 单 · {last.get('discount_qty', 0)} 份"),
    ])

    s4, _ = _delta(last["pay"], prev["pay"] if prev else None)
    c.kpi_row([
        ("实收营业额（元）", money(last["pay"]), s4, HILITE, True),
        ("堂食订单", f"{last.get('dine_in', 0):,}",
         f"占 {pct(last.get('dine_in', 0), last['orders'])}", INK),
        ("外卖订单", f"{last.get('takeout', 0):,}",
         f"占 {pct(last.get('takeout', 0), last['orders'])}", INK),
    ], big=False)

    td = last.get("takeout_detail") or {}
    if td and sum(td.values()) > 0:
        parts = " · ".join(f"{k} {v}" for k, v in td.items() if v)
        c.note(f"外卖渠道：{parts}")
        c.y -= 2

    tno = last.get("turnover") or 0
    p_tno = (prev.get("turnover") or 0) if prev else 0
    if p_tno:
        tch = (tno - p_tno) / p_tno * 100
        tsub = f"环比 {'▲' if tch >= 0 else '▼'}{abs(tch):.1f}%"
    else:
        tsub = f"开台 {last.get('table_open', 0)} 次"
    c.kpi_row([
        ("订单合计", f"{last['orders']:,}",
         f"环比 {last['orders']-(prev['orders'] if prev else 0):+d}", INK),
        ("客流（人）", f"{last['people']:,}", f"客单 {last['order_avg']:.0f} 元", INK),
        ("人均消费", f"{last['people_avg']:.0f} 元",
         f"堂食单均 {last.get('dinein_avg', 0):.0f} 元", INK),
        ("翻台率（次/桌）", f"{tno:.2f}", tsub, ACCENT),
    ], big=False)
    c.note(f"翻台率 = 开台次数 {last.get('table_open', 0)} ÷ 门店桌数 {last.get('table_count', 43)}")

    # 出品时间分析
    ts = last.get("timeout") or {}
    if ts.get("total"):
        c.section("出品时间分析", gap=14)
        # 三段横向对比条：≤10 / 11-20 / >20
        bk = ts.get("buckets") or {}
        fast = bk.get("≤10", 0)
        mid = bk.get("11-20", 0)
        slow = ts.get("timeout", 0)
        tot = fast + mid + slow or 1
        segs = [("10 分钟内", fast, "#5B8DB8"),
                ("11-20 分钟", mid, "#9FBFD9"),
                ("超 20 分钟", slow, "#C0392B")]
        bx, by, bw, bh = PAD, c.y + 6, W - PAD * 2, 40
        cx = bx
        for name, v, color in segs:
            seg = int(bw * v / tot)
            if seg > 0:
                dr.rectangle([cx, by, cx + seg, by + bh], fill=color)
                cx += seg
        ly = by + bh + 20
        colw = (W - PAD * 2) // 3
        for i, (name, v, color) in enumerate(segs):
            lx = PAD + i * colw
            dr.rounded_rectangle([lx, ly + 5, lx + 14, ly + 19], 3, fill=color)
            dr.text((lx + 24, ly), name, font=F(19), fill=INK2)
            dr.text((lx + 24, ly + 26), f"{v:,} 道", font=F(24, True), fill=INK)
            dr.text((lx + 24, ly + 60), f"占 {v/tot*100:.1f}%", font=F(17), fill=INK3)
        c.y = ly + 92

        # 关键结论
        good = (fast + mid) / tot * 100
        c.note(f"20 分钟内出餐 {good:.1f}%　|　中位 {ts.get('median', 0)} 分钟　|　"
               f"平均 {ts.get('avg', 0):.0f} 分钟　|　最长 {ts.get('max', 0)} 分钟",
               color=ACCENT, size=20)
        c.y += 6

    # 外卖平台
    channels = last.get("channels") or []
    if channels and any(ch.get("orders") for ch in channels):
        c.section("外卖平台", gap=10)
        head_y = c.y
        dr.rectangle([PAD, head_y, W - PAD, head_y + 46], fill=CARD)
        cxs = [PAD + 16, PAD + 160, PAD + 300, PAD + 560, PAD + 820]
        for label, cx in zip(["平台", "单数", "营收（应收）", "实收", "毛利率"], cxs):
            dr.text((cx, head_y + 12), label, font=F(20, True), fill=INK2)
        c.y = head_y + 46
        for ch in channels:
            dr.text((cxs[0], c.y + 14), ch["name"], font=F(23, True), fill=INK)
            dr.text((cxs[1], c.y + 14), f"{ch['orders']} 单", font=F(22), fill=INK)
            dr.text((cxs[2], c.y + 14), f"{ch['revenue']:,.0f}", font=F(22), fill=INK)
            dr.text((cxs[3], c.y + 14), f"{ch['pay']:,.0f}", font=F(22), fill=INK)
            gp = (ch["pay"] / ch["revenue"] * 100) if ch["revenue"] else 0
            dr.text((cxs[4], c.y + 14), f"{gp:.1f}%", font=F(22),
                    fill=ACCENT if gp >= 60 else (UP if gp < 50 else INK))
            dr.line([PAD, c.y + 48, W - PAD, c.y + 48], fill=LINE, width=1)
            c.y += 48
        t_ord = sum(ch["orders"] for ch in channels)
        t_rev = sum(ch["revenue"] for ch in channels)
        t_pay = sum(ch["pay"] for ch in channels)
        dr.text((cxs[0], c.y + 14), "外卖合计", font=F(23, True), fill=ACCENT)
        dr.text((cxs[1], c.y + 14), f"{t_ord} 单", font=F(22, True), fill=INK)
        dr.text((cxs[2], c.y + 14), f"{t_rev:,.0f}", font=F(22, True), fill=INK)
        dr.text((cxs[3], c.y + 14), f"{t_pay:,.0f}", font=F(22, True), fill=INK)
        dr.text((cxs[4], c.y + 14), f"{t_pay/t_rev*100:.1f}%" if t_rev else "-",
                font=F(22, True), fill=ACCENT)
        c.y += 58
        c.note("毛利率 = 实收 ÷ 应收，反映平台扣费与优惠后的实际留存", size=18)
        c.y += 6

    # 近14天趋势
    c.section("近 14 天营业额趋势", gap=10)
    chart_x, chart_y = PAD + 8, c.y + 20
    chart_w, chart_h = W - PAD * 2 - 16, 240
    recent = rows[-14:]
    mx = max(r["revenue"] for r in recent) or 1
    mn = min(r["revenue"] for r in recent)
    base_line = chart_y + chart_h
    for g in range(4):
        gy = chart_y + chart_h - chart_h * g / 3
        dr.line([chart_x, gy, chart_x + chart_w, gy], fill=LINE, width=1)
        dr.text((chart_x - 10, gy - 12), f"{mx*g/3/10000:.0f}万",
                font=F(18), fill=INK3, anchor="ra")
    n = len(recent)
    bwid = chart_w / n
    for i, r in enumerate(recent):
        h = chart_h * (r["revenue"] - mn * 0.72) / (mx - mn * 0.72)
        x = chart_x + i * bwid + bwid * 0.18
        w = bwid * 0.64
        is_last = i == n - 1
        color = ACCENT if is_last else "#A9C4DC"
        dr.rounded_rectangle([x, base_line - h, x + w, base_line], 3, fill=color)
        if i % 2 == 0 or is_last:
            lbl = r["date"][5:].replace("-", "/")
            dr.text((x + w / 2, base_line + 10), lbl, font=F(17),
                    fill=INK if is_last else INK3, anchor="ma")
    c.y = base_line + 46

    # 近7天明细（实收紧随营业额）
    c.section("近 7 天明细", gap=10)
    cols = [("日期", 0), ("营业额", 165), ("实收营业额", 285), ("赠菜", 420),
            ("折扣", 530), ("订单", 645), ("翻台", 760)]
    dr.rectangle([PAD, c.y, W - PAD, c.y + 48], fill=CARD)
    for name, off in cols:
        dr.text((PAD + off + 12, c.y + 13), name, font=F(20, True), fill=INK2)
    c.y += 48
    for r in rows[-7:]:
        dt2 = datetime.date.fromisoformat(r["date"])
        dr.text((PAD + 12, c.y + 12), f"{r['date'][5:]}  周{'一二三四五六日'[dt2.weekday()]}",
                font=F(20), fill=INK2)
        vals = [money(r["revenue"]), money(r["pay"]), money(r["send"]),
                money(r["discount"]), f"{r['orders']:,}", f"{r.get('turnover', 0):.2f}"]
        offs = [165, 285, 420, 530, 645, 760]
        for i, (v, o) in enumerate(zip(vals, offs)):
            # 实收列用高亮红，与核心指标呼应
            dr.text((PAD + o + 12, c.y + 12), v, font=F(21, True if i == 1 else False),
                    fill=HILITE if i == 1 else (ACCENT if i == 5 else INK))
        dr.line([PAD, c.y + 46, W - PAD, c.y + 46], fill=LINE, width=1)
        c.y += 46

    c.footer([
        "数据源：摩打后台 · 数据中心　|　口径：营业额=应收，实收=扣除优惠后",
        f"翻台率按门店实际桌数 {last.get('table_count', 43)} 张计算",
        f"生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}",
    ])
    return c.save(out_path)


# ============ 图 2：赠菜与折扣 ============
def build_discount(rows, out_path, store_label="13店（正佳广场店）"):
    last = rows[-1]
    c = Canvas(last, store_label, 2, "赠菜·折扣·停开售", total=4)
    dr = c.dr

    sd = last.get("send_detail") or {}
    dd = last.get("discount_detail") or {}

    # 概览卡（2026-11-26 加损耗金额/占比，共 5 卡）
    c.section("当日汇总")
    fav = last["favourable"]
    loss_amt = float(last.get("loss") or 0)
    loss_pay = float(last.get("pay") or last.get("revenue") or 0)
    loss_rate_v = loss_amt / loss_pay * 100 if loss_pay else 0
    c.kpi_row([
        # 2026-11-25 老板定：赠菜金额只要非 0 就标红
        ("赠菜金额（元）", f"{sd.get('total', 0):,.2f}",
         f"{sd.get('count', 0)} 条 · {sd.get('qty', 0)} 份",
         UP if float(sd.get("total") or 0) > 0 else INK),
        ("折扣金额（元）", f"{dd.get('total', 0):,.2f}",
         f"{dd.get('count', 0)} 单 · {dd.get('qty', 0)} 份", INK),
        ("合计占营业额", pct(sd.get("total", 0) + dd.get("total", 0), last["revenue"]),
         f"共 {sd.get('total', 0) + dd.get('total', 0):,.2f} 元", ACCENT),
        ("损耗金额（元）", f"{loss_amt:,.2f}",
         f"{last.get('loss_top5_orders', 0) or 0} 单报损", INK),
        ("损耗占实收", f"{loss_rate_v:.2f}%",
         "超红线 0.3%" if loss_rate_v > LOSS_RED else "按实收计算",
         UP if loss_rate_v > LOSS_RED else INK,
         loss_rate_v > LOSS_RED),
    ], big=False)

    # ---- 赠菜明细 ----
    sd_items = sd.get("items") or []
    if sd_items:
        c.section("赠菜明细", gap=12)
        c.note(f"共 {sd.get('count', 0)} 条 · 合计 {sd.get('total', 0):,.2f} 元", size=20)
        # 表头
        dr.rectangle([PAD, c.y, W - PAD, c.y + 42], fill=CARD)
        sx = [PAD + 14, PAD + 120, PAD + 330, PAD + 560, PAD + 810]
        for lbl, cx in zip(["桌号", "菜品", "数量", "赠菜原因", "金额"], sx):
            anchor = "ra" if lbl == "金额" else "la"
            px = W - PAD - 14 if lbl == "金额" else cx
            dr.text((px, c.y + 11), lbl, font=F(19, True), fill=INK2, anchor=anchor)
        c.y += 42
        for it in sd_items[:20]:
            tb = it.get("table") or "-"
            dr.rounded_rectangle([PAD + 10, c.y + 7, PAD + 104, c.y + 37], 6, fill="#EAF0F6")
            dr.text((PAD + 57, c.y + 22), tb if len(tb) <= 7 else tb[:6] + "…",
                    font=F(17, True), fill=ACCENT, anchor="mm")
            nm = it["name"]
            if len(nm) > 14:
                nm = nm[:13] + "…"
            dr.text((sx[1], c.y + 11), nm, font=F(19), fill=INK)
            dr.text((sx[2], c.y + 11), f"{it.get('num', 1)}{it.get('unit', '')}",
                    font=F(18), fill=INK2)
            rsn = it["reason"] or it["remark"] or "未标注"
            if len(rsn) > 16:
                rsn = rsn[:15] + "…"
            dr.text((sx[3], c.y + 11), rsn, font=F(18), fill=INK2)
            dr.text((W - PAD - 14, c.y + 10), f"{it['amount']:,.2f}", font=F(21, True),
                    fill=ACCENT, anchor="ra")
            # 副行：时间 + 操作人
            dr.text((sx[1], c.y + 38),
                    f"{it['time']}　{it['admin']}", font=F(16), fill=INK3)
            dr.line([PAD, c.y + 62, W - PAD, c.y + 62], fill=LINE, width=1)
            c.y += 64
        c.y += 4

    # ---- 折扣明细（按折扣率归类）----
    by_disc = dd.get("by_discount") or []
    dd_by_reason = dd.get("by_reason") or {}
    if by_disc:
        c.section("折扣明细 · 按折扣率", gap=12)
        c.note(f"共 {dd.get('count', 0)} 单 · 合计 {dd.get('total', 0):,.2f} 元", size=20)
        dr.rectangle([PAD, c.y, W - PAD, c.y + 42], fill=CARD)
        dx = [PAD + 14, PAD + 120, PAD + 290, PAD + 420, PAD + 540]
        for lbl, cx in zip(["折扣率", "折扣额", "占原价", "桌数", "主要折扣原因"], dx):
            dr.text((cx, c.y + 11), lbl, font=F(19, True), fill=INK2)
        c.y += 42
        for b in by_disc:
            d = b["discount"]
            dcol = UP if d <= 69 else (INK if d >= 90 else ACCENT)
            dr.rounded_rectangle([PAD + 10, c.y + 8, PAD + 104, c.y + 38], 6,
                                 fill="#EAF0F6")
            dr.text((PAD + 57, c.y + 23), b["label"], font=F(18, True),
                    fill=dcol, anchor="mm")
            dr.text((dx[1], c.y + 11), f"{b['amt']:,.0f}", font=F(21, True), fill=INK)
            dr.text((dx[2], c.y + 13), f"{b['rate']:.1f}%", font=F(19), fill=INK2)
            dr.text((dx[3], c.y + 13), f"{b['tables']} 张", font=F(19), fill=INK3)
            rs = "、".join(b["reasons"][:3]) if b["reasons"] else "未标注"
            if len(rs) > 12:
                rs = rs[:11] + "…"
            dr.text((dx[4], c.y + 13), rs, font=F(17), fill=INK2)
            dr.line([PAD, c.y + 46, W - PAD, c.y + 46], fill=LINE, width=1)
            c.y += 48
        c.y += 4

        # 折扣原因细分（原按类型聚合）
        if dd_by_reason:
            c.section("折扣原因细分", gap=10)
            col_w = (W - PAD * 2) // 2
            reasons = list(dd_by_reason.items())
            for idx, (reason, agg) in enumerate(reasons):
                col, row_i = idx % 2, idx // 2
                rx = PAD + col * col_w
                ry = c.y + row_i * 40
                txt = reason if len(reason) <= 10 else reason[:9] + "…"
                dr.text((rx, ry), txt, font=F(20), fill=INK2)
                dr.text((rx + col_w - 120, ry), f"{agg['amt']:,.0f} 元",
                        font=F(20, True), fill=INK, anchor="ra")
                dr.text((rx + col_w - 10, ry), f"{agg['cnt']} 条", font=F(18), fill=INK3,
                        anchor="ra")
            c.y += ((len(reasons) + 1) // 2) * 40 + 16

    # ---- 折扣按桌台 ----
    by_table = dd.get("by_table") or []
    if by_table:
        c.section("折扣明细 · 按桌台", gap=12)
        c.note(f"有折扣的桌台共 {len(by_table)} 张 · 按折扣率从高到低排序", size=19)
        dr.rectangle([PAD, c.y, W - PAD, c.y + 42], fill=CARD)
        tx = [PAD + 14, PAD + 140, PAD + 480]
        for lbl, cx in zip(["桌号", "折扣率", "折扣原因"], tx):
            dr.text((cx, c.y + 11), lbl, font=F(19, True), fill=INK2)
        c.y += 42
        for t in by_table:
            tb = t["table"]
            dr.rounded_rectangle([PAD + 10, c.y + 8, PAD + 110, c.y + 38], 6, fill="#EAF0F6")
            dr.text((PAD + 60, c.y + 23), tb if len(tb) <= 7 else tb[:6] + "…",
                    font=F(17, True), fill=ACCENT, anchor="mm")
            # 折扣率：后台 discount 字段为折扣力度（90=9折 / 80=8折 / 69=6.9折）
            ds = t.get("discounts") or []
            if len(ds) == 1:
                rt = f"{ds[0]/10:g} 折"
                ccol = UP if ds[0] <= 69 else (INK if ds[0] >= 90 else ACCENT)
            elif ds:
                rt = "/".join(f"{d/10:g}" for d in sorted(ds)) + " 折"
                ccol = ACCENT
            else:
                rt = "-"
                ccol = INK3
            dr.text((tx[1], c.y + 11), rt, font=F(22, True), fill=ccol)
            rs = "、".join(t["reasons"]) if t["reasons"] else "未标注"
            if len(rs) > 18:
                rs = rs[:17] + "…"
            dr.text((tx[2], c.y + 13), rs, font=F(18), fill=INK2)
            dr.line([PAD, c.y + 46, W - PAD, c.y + 46], fill=LINE, width=1)
            c.y += 48
        c.note("折扣率取自点单时的折扣设置（9 折 / 8 折 / 6.9 折）；一桌多档时并列显示", size=17)

    # 菜品停/开售记录（与赠菜折扣合并为同一张图）
    sale_section(c, dr, last.get("sale") or {})

    # 损耗前5（2026-11-25 老板新增：品名 + 金额含税）
    lt5 = last.get("loss_top5") or []
    c.section("当日损耗前5（品名 + 金额，含税）", gap=14)
    if lt5:
        hx = [PAD + 14, W - PAD - 220, W - PAD - 14]
        dr.rectangle([PAD, c.y, W - PAD, c.y + 42], fill=CARD)
        dr.text((hx[0], c.y + 10), "品名", font=F(19, True), fill=INK2)
        dr.text((hx[1], c.y + 10), "金额（含税）", font=F(19, True), fill=INK2, anchor="ra")
        dr.text((hx[2], c.y + 10), "占比", font=F(19, True), fill=INK2, anchor="ra")
        c.y += 42
        tot = float(last.get("loss_top5_total") or 0) or 1
        for k, it in enumerate(lt5):
            nm = it.get("name", "-")
            if len(nm) > 24:
                nm = nm[:23] + "…"
            band = "#FDEDEC" if k == 0 else ("#FFFFFF" if k % 2 else CARD)
            dr.rectangle([PAD, c.y, W - PAD, c.y + 46], fill=band)
            prefix = f"{k + 1}. {nm}"
            dr.text((hx[0], c.y + 11), prefix, font=F(19),
                    fill=UP if k == 0 else INK)
            # 报损原因（2026-11-26 老板新增）：品名后灰色小字，如 蟹柳（供货异常报损）
            reason = it.get("reason") or ""
            if reason:
                pw = dr.textlength(prefix, font=F(19))
                tag_full = f"（{reason}）"
                tw = dr.textlength(tag_full, font=F(16))
                # 与金额列（右界 hx[1]，最宽约 100px）保持间距，放得下就显示全称
                if hx[0] + pw + 6 + tw <= hx[1] - 100:
                    tag = tag_full
                else:
                    tag = f"（{reason[:4]}…）" if len(reason) > 5 else tag_full
                    if hx[0] + pw + 6 + dr.textlength(tag, font=F(16)) > hx[1] - 100:
                        tag = ""          # 连缩写都放不下则不画，保住金额列
                if tag:
                    dr.text((hx[0] + pw + 6, c.y + 14), tag, font=F(16), fill=INK3)
            dr.text((hx[1], c.y + 11), f"{float(it.get('amount') or 0):,.2f} 元",
                    font=F(20, True), fill=UP if k == 0 else INK, anchor="ra")
            dr.text((hx[2], c.y + 12),
                    f"{float(it.get('amount') or 0) / tot * 100:.1f}%",
                    font=F(18), fill=INK3, anchor="ra")
            dr.line([PAD, c.y + 46, W - PAD, c.y + 46], fill=LINE, width=1)
            c.y += 46
        c.note(f"当日报损 {last.get('loss_top5_orders', 0)} 单 · 含税合计 "
               f"{float(last.get('loss_top5_total') or 0):,.2f} 元；"
               "口径：按报损单创建日期（与图1红线损耗的库存口径略有差异）", size=17)
    else:
        # Canvas.note() 无 gap 参数（2026-11-26 修复：无报损分支曾致晨报崩溃）
        c.note("当日无报损记录", size=20)
    c.y += 6

    c.footer([
        "数据源：摩打后台 · 数据中心　|　赠菜、折扣均为门店自担优惠",
        "停售口径：操作记录时间；「当日估清」多为系统次日自动恢复",
        f"生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}",
    ])
    return c.save(out_path)


# ============ 菜品停/开售记录（作为图 2 的一段）============
def sale_section(c, dr, sd):
    """把「菜品停/开售记录」追加到当前画布末尾"""
    items = sd.get("items") or []
    c.section("菜品停/开售记录", gap=16)
    if not items:
        c.note("当日无停售 / 估清操作记录", color=ACCENT, size=22)
        c.y += 6
        return c
    avg = sd.get("avg_mins")
    c.kpi_row([
        ("停售操作", f"{sd.get('total', 0)}",
         f"涉及 {sd.get('dishes', 0)} 个菜品", INK),
        ("已恢复开售", f"{sd.get('reopened', 0)}",
         f"平均停售 {avg} 分钟" if avg is not None else "—", ACCENT),
        ("尚未恢复", f"{sd.get('closed', 0)}", "需人工确认是否漏恢复",
         UP if sd.get("closed") else INK),
    ], big=False)

    bf = {k: v for k, v in (sd.get("by_field") or {}).items() if v}
    if bf:
        parts = " · ".join(f"{k} {v} 次" for k, v in bf.items())
        c.note(f"操作类型：{parts}", size=19)
        c.y += 4

    # 明细表：时间 / 菜品 / 类型 / 停售人 / 恢复
    c.section("停售明细", gap=10)
    dr.rectangle([PAD, c.y, W - PAD, c.y + 44], fill=CARD)
    cx_time, cx_name = PAD + 14, PAD + 110
    cx_type, cx_admin = PAD + 570, PAD + 720
    for lbl, cx in zip(["停售时间", "菜品", "类型", "停售人"],
                       [cx_time, cx_name, cx_type, cx_admin]):
        dr.text((cx, c.y + 12), lbl, font=F(19, True), fill=INK2)
    dr.text((W - PAD - 14, c.y + 12), "恢复开售", font=F(19, True),
            fill=INK2, anchor="ra")
    c.y += 44

    for it in items[:24]:
        nm = it["name"]
        if len(nm) > 20:
            nm = nm[:19] + "…"
        dr.text((cx_time, c.y + 12), it["close_time"], font=F(20, True), fill=UP)
        dr.text((cx_name, c.y + 12), nm, font=F(19), fill=INK)
        dr.text((cx_type, c.y + 13), it["field_name"], font=F(18), fill=INK2)
        adm = it.get("close_admin") or "-"
        if len(adm) > 8:
            adm = adm[:7] + "…"
        dr.text((cx_admin, c.y + 13), adm, font=F(18), fill=INK2)
        if it["reopened"]:
            rt = f"{it['open_time']} {it['open_admin']}".strip()
            col = ACCENT
        else:
            rt = "未恢复"
            col = UP
        if len(rt) > 14:
            rt = rt[:13] + "…"
        dr.text((W - PAD - 14, c.y + 12), rt, font=F(19, True), fill=col, anchor="ra")
        # 副行：停售时长
        sub = ""
        if it.get("mins") is not None:
            m = it["mins"]
            sub = f"停售 {m//60} 小时 {m%60} 分" if m >= 60 else f"停售 {m} 分钟"
        dr.text((cx_name, c.y + 38), sub, font=F(16), fill=INK3)
        dr.line([PAD, c.y + 62, W - PAD, c.y + 62], fill=LINE, width=1)
        c.y += 62

    if len(items) > 24:
        c.note(f"仅展示前 24 条，其余 {len(items) - 24} 条见后台", size=17)
    c.y += 6
    return c


# ============ 图 4：出品超时 ============
def build_timeout(rows, out_path, store_label="13店（正佳广场店）"):
    last = rows[-1]
    c = Canvas(last, store_label, 3, "出品超时", total=4)
    dr = c.dr
    ts = last.get("timeout") or {}

    if not ts.get("total"):
        c.section("出品超时")
        c.note("当日无出品记录", size=22)
        c.footer([
            "数据源：摩打后台 · 出品统计",
            f"生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}",
        ])
        return c.save(out_path)

    thr_dine = ts.get("thr_dine", 20)
    thr_take = ts.get("thr_take", 15)
    dn = ts.get("dine") or {}
    tk = ts.get("take") or {}

    c.section(f"出品超时（堂食 >{thr_dine} 分 / 外卖 >{thr_take} 分）")
    c.kpi_row([
        ("出品总道数", f"{ts['total']:,}",
         f"堂食 {dn.get('total', 0)} · 外卖 {tk.get('total', 0)}", INK),
        ("超时道数", f"{ts['timeout']:,}",
         f"堂食 {dn.get('timeout', 0)} 道 · 外卖 {tk.get('timeout', 0)} 道",
         UP if ts["timeout"] else INK),
        ("超时率", f"{ts['rate']:.2f}%",
         f"堂食 {dn.get('rate', 0):.2f}% · 外卖 {tk.get('rate', 0):.2f}%",
         UP if ts["rate"] > TIMEOUT_RED else ACCENT),
        ("平均出品时长", f"{ts['avg']:.1f} 分",
         f"中位 {ts.get('median', 0):.1f} 分 · 最长 {ts.get('max', 0)} 分", INK),
    ], big=False)

    # 堂食 / 外卖 出品效率对比（KDS 无订单号，按渠道拆开看更有意义）
    if dn.get("total") or tk.get("total"):
        c.section("堂食 / 外卖 出品效率", gap=8)
        cw = W - PAD * 2
        x_dine, x_take = PAD + cw * 0.56, PAD + cw * 0.82
        dr.text((x_dine, c.y), "堂食", font=F(18, True), fill=INK3, anchor="ra")
        dr.text((x_take, c.y), "外卖", font=F(18, True), fill=INK3, anchor="ra")
        c.y += 32
        cmps = [
            ("出品道数", f"{dn.get('total', 0)}", f"{tk.get('total', 0)}"),
            ("平均出品", f"{dn.get('avg', 0):.1f} 分", f"{tk.get('avg', 0):.1f} 分"),
            ("中位出品", f"{dn.get('median', 0):.1f} 分", f"{tk.get('median', 0):.1f} 分"),
            ("最长出品", f"{dn.get('max', 0)} 分", f"{tk.get('max', 0)} 分"),
            ("超时道数", f"{dn.get('timeout', 0)}", f"{tk.get('timeout', 0)}"),
            ("超时率", f"{dn.get('rate', 0):.2f}%", f"{tk.get('rate', 0):.2f}%"),
        ]
        for label, a, b in cmps:
            dr.text((PAD, c.y + 5), label, font=F(19), fill=INK2)
            dr.text((x_dine, c.y), a, font=F(20, True), fill=INK, anchor="ra")
            dr.text((x_take, c.y), b, font=F(20, True), fill=INK, anchor="ra")
            dr.line([PAD, c.y + 34, W - PAD, c.y + 34], fill=LINE, width=1)
            c.y += 38
        c.y += 12

    # 时长分布
    bk = ts.get("buckets") or {}
    segs = [("≤5 分", bk.get("≤5", 0), "#9FBFD9"),
            ("6-10 分", bk.get("6-10", 0), "#5B8DB8"),
            ("11-15 分", bk.get("11-15", 0), "#7FA8C9"),
            ("16-20 分", bk.get("16-20", 0), "#E8A87C"),
            (">20 分", bk.get(">20", 0), "#C0392B")]
    tot_all = sum(v for _, v, _ in segs) or 1
    bx, by, bw, bh = PAD, c.y + 6, W - PAD * 2, 40
    dr.rounded_rectangle([bx, by, bx + bw, by + bh], 6, fill=CARD)
    cx = bx
    for name, v, color in segs:
        seg = int(bw * v / tot_all)
        if seg > 0:
            dr.rectangle([cx, by, cx + seg, by + bh], fill=color)
            cx += seg
    ly = by + bh + 18
    for i, (name, v, color) in enumerate(segs):
        lx = PAD + i * ((W - PAD * 2) // 5)
        dr.rounded_rectangle([lx, ly + 5, lx + 13, ly + 18], 2, fill=color)
        dr.text((lx + 21, ly), f"{name}", font=F(17), fill=INK3)
        dr.text((lx + 21, ly + 22), f"{v}", font=F(20, True), fill=INK)
        dr.text((lx + 21, ly + 48), pct(v, tot_all), font=F(16), fill=INK3)
    c.y = ly + 76

    # TOP10
    tops = ts.get("top") or []
    if tops:
        c.section("超时最久 TOP 10", gap=10)
        c.note("出单时刻 = KDS 出餐确认时间，精确到分（按出单时间定位，非下单时间）", size=18)
        for i, t in enumerate(tops[:10]):
            nm = t["name"]
            if len(nm) > 18:
                nm = nm[:17] + "…"
            mins = t.get("exact", t["mins"])
            over_by = mins - (t.get("limit") or thr_dine)
            badge_c = "#C0392B" if over_by >= 10 else ("#E8A87C" if over_by >= 5 else "#9FBFD9")
            dr.ellipse([PAD + 4, c.y + 3, PAD + 30, c.y + 29], fill=badge_c)
            dr.text((PAD + 17, c.y + 16), str(i + 1), font=F(16, True),
                    fill="#FFFFFF", anchor="mm")
            dr.text((PAD + 42, c.y + 4), nm, font=F(21), fill=INK)
            dr.text((W - PAD - 8, c.y + 4), f"{mins:.1f} 分", font=F(22, True),
                    fill=UP, anchor="ra")
            serve = t.get("serve")
            ordered = t.get("ordered")
            if serve and ordered:
                when = f"下单 {ordered} → 出单 {serve}"
            elif serve:
                when = f"出单 {serve}"
            else:
                hr = t.get("hour")
                when = f"{hr:02d}:00 时段" if isinstance(hr, (int, float)) else "出单时刻未知"
            dr.text((PAD + 42, c.y + 32),
                    f"{t.get('kind_name', '堂食')} · {when} · 红线 {t.get('limit', thr_dine)} 分",
                    font=F(17), fill=INK3)
            dr.line([PAD, c.y + 58, W - PAD, c.y + 58], fill=LINE, width=1)
            c.y += 60
        c.y += 8

    # 超时菜品明细（按部门）——2026-12-07 老板定标
    # 参考样式：部门分组 + 每单具体出单时刻 + 连续2日超时标记
    bn = ts.get("by_name") or []
    if bn:
        from food_dept import DEPT_ORDER, DEPT_DESC
        # 前一日的超时菜品名集合（用于"连续2日超时"标记）；rows 按日期升序，
        # last 是目标日，取倒数第二条。
        prev_names = set()
        if len(rows) >= 2:
            prev_ts = (rows[-2].get("timeout") or {})
            prev_names = {b.get("name") for b in (prev_ts.get("by_name") or [])}

        c.section("超时菜品明细（按部门）", gap=10)
        total_over = sum(int(b.get("cnt", 0)) for b in bn) or 1
        # 列位置：菜名起 PAD；单数/最长/出品时间靠右三段
        x_cnt = W - PAD - 250
        x_max = W - PAD - 150
        x_serve = W - PAD - 8

        for dept in DEPT_ORDER:
            items = [b for b in bn if b.get("dept") == dept]
            if not items:
                continue
            d_cnt = sum(int(b.get("cnt", 0)) for b in items)
            share = d_cnt / total_over * 100
            # 部门标题栏（浅底）
            dr.rounded_rectangle([PAD, c.y, W - PAD, c.y + 40], 6, fill="#EEF2F6")
            dr.text((PAD + 12, c.y + 7), dept, font=F(22, True), fill=ACCENT)
            nx = PAD + 12 + dr.textlength(dept, font=F(22, True)) + 10
            dr.text((nx, c.y + 10), f"（{DEPT_DESC.get(dept, '')}）", font=F(17), fill=INK3)
            dr.text((W - PAD - 12, c.y + 8),
                    f"— {d_cnt} 单 · 占 {share:.0f}%", font=F(19, True),
                    fill=INK2, anchor="ra")
            c.y += 48

            # 表头
            dr.text((PAD + 6, c.y), "菜品", font=F(17, True), fill=INK3)
            dr.text((x_cnt, c.y), "超时单数", font=F(17, True), fill=INK3, anchor="ra")
            dr.text((x_max, c.y), "最长用时", font=F(17, True), fill=INK3, anchor="ra")
            dr.text((x_serve, c.y), "出品时间", font=F(17, True), fill=INK3, anchor="ra")
            c.y += 30

            for b in items:
                nm = b["name"]
                # 连续2日超时标记
                twice = nm in prev_names
                # 菜名可用宽度（给红标留位置）
                name_max = 250 if twice else 400
                if len(nm) > 18:
                    nm_show = nm[:17] + "…"
                else:
                    nm_show = nm
                dr.text((PAD + 6, c.y + 1), nm_show, font=F(19), fill=INK)
                if twice:
                    bx = PAD + 6 + dr.textlength(nm_show, font=F(19)) + 10
                    dr.rounded_rectangle([bx, c.y + 2, bx + 108, c.y + 26], 6,
                                         fill="#FDEDEC")
                    dr.text((bx + 54, c.y + 4), "连续2日超时", font=F(15, True),
                            fill=UP, anchor="mt")
                dr.text((x_cnt, c.y + 1), f"{b['cnt']}", font=F(20, True),
                        fill=INK2, anchor="ra")
                dr.text((x_max, c.y + 1), f"{b['max']:.0f}分", font=F(19, True),
                        fill=UP, anchor="ra")
                # 出品时间列表（逐单，HH:MM / HH:MM）
                serves = b.get("serves") or []
                serve_txt = " / ".join(serves) if serves else "—"
                if len(serve_txt) > 22:
                    serve_txt = serve_txt[:21] + "…"
                dr.text((x_serve, c.y + 1), serve_txt, font=F(17),
                        fill=INK2, anchor="ra")
                dr.line([PAD, c.y + 32, W - PAD, c.y + 32], fill=LINE, width=1)
                c.y += 38
            c.y += 12

    # 出品时段分布（按出单时间分桶，全部出品道数，超时部分标红）
    peak = ts.get("peak") or []
    over_map = dict(ts.get("peak_over") or [])
    if peak:
        c.section("出品时段分布", gap=10)
        c.note("柱高 = 该时段出品道数（按出单时间），红色段为其中超时的道数", size=18)
        pmax = max(v for _, v in peak) or 1
        base = c.y + 20
        slot = (W - PAD * 2) / max(len(peak), 1)
        bar_w = min(slot * 0.62, 46)
        for i, (h, v) in enumerate(peak):
            cx = PAD + i * slot + slot / 2
            hbar = max(int(130 * v / pmax), 3)
            top = base + 150 - hbar
            dr.rounded_rectangle([cx - bar_w / 2, top, cx + bar_w / 2, base + 150],
                                 3, fill="#A9C4DC")
            ov = over_map.get(h, 0)
            if ov:
                oh = max(int(130 * ov / pmax), 6)
                dr.rounded_rectangle([cx - bar_w / 2, base + 150 - oh,
                                      cx + bar_w / 2, base + 150], 3, fill=UP)
            dr.text((cx, top - 22), str(v), font=F(16, True), fill=INK, anchor="ma")
            dr.text((cx, base + 158), f"{h}时", font=F(15), fill=INK3, anchor="ma")
        c.y = base + 196

    # 传菜超时（老板指定：与后台「传菜统计」同口径，只列 3 分钟以上传菜数量）
    dv = last.get("delivery") or {}
    if dv.get("total"):
        c.section(f"传菜超时（出品完成 → 上桌 >{LATE_MIN} 分，按菜品）", gap=18)
        c.note(f"共 {dv.get('late', 0)} / {dv['total']:,} 道超 {LATE_MIN} 分钟才上桌"
               f"（{dv.get('rate', 0):.1f}%）· 与后台「传菜统计」同口径", size=18)
        # 表头
        hy = c.y + 4
        dr.text((PAD + 42, hy), "菜品", font=F(18, True), fill=INK3)
        dr.text((W - PAD - 150, hy), "3分钟以上", font=F(18, True), fill=INK3, anchor="ra")
        dr.text((W - PAD - 8, hy), "超时占比", font=F(18, True), fill=INK3, anchor="ra")
        c.y += 40
        for i, b in enumerate((dv.get("by_name") or [])[:12]):
            nm = b["name"]
            if len(nm) > 15:
                nm = nm[:14] + "…"
            badge_c = "#C0392B" if b["ratio"] >= 60 else ("#E8A87C" if b["ratio"] >= 40 else "#9FBFD9")
            dr.ellipse([PAD + 4, c.y + 2, PAD + 28, c.y + 26], fill=badge_c)
            dr.text((PAD + 16, c.y + 14), str(i + 1), font=F(14, True),
                    fill="#FFFFFF", anchor="mm")
            dr.text((PAD + 42, c.y), nm, font=F(20), fill=INK)
            dr.text((W - PAD - 150, c.y), f"{b['late']} 道", font=F(21, True),
                    fill=UP, anchor="ra")
            dr.text((W - PAD - 8, c.y + 1), f"{b['ratio']:.1f}%",
                    font=F(19), fill=INK2, anchor="ra")
            dr.line([PAD, c.y + 36, W - PAD, c.y + 36], fill=LINE, width=1)
            c.y += 40
        c.y += 8

    # 口径
    c.footer([
        f"口径：下单 → 菜品出品完成（KDS 出品记录），堂食超 {thr_dine} 分、"
        f"外卖超 {thr_take} 分计为超时；按菜品道数计数",
        (f"已剔除 {' / '.join(ts.get('excluded_names') or [])} 共 {ts.get('excluded', 0)} 道"
         f"（制作工艺特殊，计入会失真）") if ts.get("excluded") else "",
        f"传菜口径：出品完成 → 上桌，超 {LATE_MIN} 分钟计为超时，按菜品列 3 分钟以上传菜数量"
        "（与后台「传菜统计」一致）",
        "数据源：摩打后台 · 出品统计（kdsStatis）/ 传菜统计（deliverStatistics）",
        f"生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}",
    ])
    return c.save(out_path)


# ============ 图 4：会员复购 ============
def build_member(rows, out_path, store_label="13店（正佳广场店）"):
    last = rows[-1]
    mb = last.get("member") or {}
    c = Canvas(last, store_label, 4, "会员复购", total=4)
    dr = c.dr
    today = mb.get("today") or {}
    month = mb.get("month") or {}
    trend = mb.get("trend") or []

    if not today.get("total"):
        c.section("会员复购")
        c.note("当日无会员消费记录", size=22)
        c.footer([
            "口径：期内消费 ≥2 次记为复购（与后台「复购率汇总」一致）",
            "数据源：摩打后台 · 复购率汇总（repurchase）",
            f"生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}",
        ])
        return c.save(out_path)

    nm = mb.get("new_members") or {}
    c.section("当日会员消费")
    c.kpi_row([
        ("会员消费人次", f"{today['total']:,}", "当日会员到店消费人次", INK),
        ("首次消费人次", f"{today['first']:,}", "期内首次到店", INK),
        ("复购人数", f"{today['repeat']:,}",
         "期内来过 ≥2 次", UP if today["repeat"] else INK),
        ("复购率", f"{today['rate']:.2f}%",
         f"本月累计 {month.get('rate', 0):.2f}%", ACCENT),
        ("新增会员", f"{nm.get('today', 0):,}",
         f"本月累计 {nm.get('month', 0):,} 人", INK),
    ], big=False)

    if month.get("total"):
        c.section(f"本月累计（{last['date'][:8]}01 → {last['date']}）", gap=8)
        c.kpi_row([
            ("会员消费人次", f"{month['total']:,}",
             f"日均 {month['total'] / max(int(last['date'][8:]), 1):,.0f} 人次", INK),
            ("首次消费人次", f"{month['first']:,}",
             f"占 {pct(month['first'], month['total'])}", INK),
            ("复购人数", f"{month['repeat']:,}",
             f"占 {pct(month['repeat'], month['total'])}", INK),
            ("复购率", f"{month['rate']:.2f}%",
             "月初至今累计口径", ACCENT),
        ], big=False)

    # 月度趋势（近 3 个完整月 + 当前月）
    if trend:
        c.section("月度复购率趋势", gap=10)
        pmax = max((t["rate"] for t in trend), default=0) or 1
        base = c.y + 20
        slot = (W - PAD * 2) / len(trend)
        bar_w = min(slot * 0.4, 90)
        for i, t in enumerate(trend):
            cx = PAD + i * slot + slot / 2
            hbar = max(int(140 * t["rate"] / pmax), 4)
            cur = i == len(trend) - 1
            color = ACCENT if cur else "#A9C4DC"
            dr.rounded_rectangle([cx - bar_w / 2, base + 150 - hbar,
                                  cx + bar_w / 2, base + 150], 3, fill=color)
            dr.text((cx, base + 150 - hbar - 26), f"{t['rate']:.2f}%",
                    font=F(20, True), fill=ACCENT if cur else INK, anchor="ma")
            dr.text((cx, base + 158), t["label"], font=F(18),
                    fill=INK if cur else INK3, anchor="ma")
            dr.text((cx, base + 186), f"{t['repeat']} / {t['total']:,} 人次",
                    font=F(15), fill=INK3, anchor="ma")
        c.y = base + 224

    # 每日新增会员（近 14 天，注册日口径）
    nd = nm.get("daily") or []
    if nd:
        c.section(f"每日新增会员（近 {len(nd)} 天）", gap=12)
        c.note(f"当日新增 {nm.get('today', 0)} 人 · 本月累计 {nm.get('month', 0):,} 人 · "
               f"近 {len(nd)} 日合计 {nm.get('total', 0):,} 人"
               f"（日均 {nm.get('total', 0) / len(nd):.0f} 人）", size=18)
        nmax = max((x["count"] for x in nd), default=0) or 1
        navg = sum(x["count"] for x in nd) / len(nd)
        base = c.y + 34
        slot = (W - PAD * 2) / len(nd)
        bar_w = min(slot * 0.52, 40)
        avg_y = base + 140 - int(140 * navg / nmax)
        dr.line([PAD, avg_y, W - PAD, avg_y], fill="#C9CFD6", width=1)
        dr.text((W - PAD, avg_y - 22), f"日均 {navg:.0f} 人", font=F(15), fill=INK3,
                anchor="ra")
        for i, x in enumerate(nd):
            cx = PAD + i * slot + slot / 2
            hbar = max(int(140 * x["count"] / nmax), 3)
            cur = i == len(nd) - 1
            dr.rounded_rectangle([cx - bar_w / 2, base + 140 - hbar,
                                  cx + bar_w / 2, base + 140], 3,
                                 fill="#2E7D5B" if cur else "#A8C8B8")
            dr.text((cx, base + 140 - hbar - 18), str(x["count"]),
                    font=F(13, True), fill="#1E6B4A" if cur else INK2, anchor="ma")
            dr.text((cx, base + 148), x["label"], font=F(13),
                    fill=INK if cur else INK3, anchor="ma")
        c.y = base + 178

    # 日复购率（近 14 天，滚动 7 天口径）
    daily = mb.get("daily") or []
    if daily:
        win = mb.get("daily_window", 7)
        c.section(f"近 {len(daily)} 日复购率（滚动 {win} 天口径）", gap=12)
        c.note(f"每根柱 = 该日往前 {win} 天累计的复购率；"
               "单日「当天来两趟」几乎恒为 0，故用滚动窗口看趋势", size=18)
        dmax = max((x["rate"] for x in daily), default=0) or 1
        avg = sum(x["rate"] for x in daily) / len(daily)
        base = c.y + 34
        slot = (W - PAD * 2) / len(daily)
        bar_w = min(slot * 0.52, 40)
        # 均值基准线
        avg_y = base + 140 - int(140 * avg / dmax)
        dr.line([PAD, avg_y, W - PAD, avg_y], fill="#C9CFD6", width=1)
        dr.text((W - PAD, avg_y - 22), f"均值 {avg:.2f}%", font=F(15), fill=INK3,
                anchor="ra")
        for i, x in enumerate(daily):
            cx = PAD + i * slot + slot / 2
            hbar = max(int(140 * x["rate"] / dmax), 3)
            cur = i == len(daily) - 1
            dr.rounded_rectangle([cx - bar_w / 2, base + 140 - hbar,
                                  cx + bar_w / 2, base + 140], 3,
                                 fill=ACCENT if cur else "#A9C4DC")
            dr.text((cx, base + 140 - hbar - 18), f"{x['rate']:.1f}",
                    font=F(13, True), fill=ACCENT if cur else INK2, anchor="ma")
            dr.text((cx, base + 148), x["label"], font=F(13),
                    fill=INK if cur else INK3, anchor="ma")
        c.y = base + 178


    # 会员等级复购阶梯（本月累计，结构性因素）
    tiers = month.get("tiers") or []
    if tiers:
        c.section("会员等级复购阶梯（本月）", gap=10)
        c.note("条长 = 该等级复购率；等级越高复购越高，等级沉淀是复购主力", size=18)
        bw_full = W - PAD * 2
        label_w, right_w = 130, 230
        bar_max = bw_full - label_w - right_w - 20
        for t in tiers:
            nm = t["name"]
            dr.text((PAD, c.y + 6), nm, font=F(21, True), fill=INK)
            # 比例条（以 40% 复购率画满）
            fill_w = int(bar_max * min(t["rate"], 40) / 40)
            bar_y = c.y + 14
            dr.rounded_rectangle([PAD + label_w, bar_y,
                                  PAD + label_w + bar_max, bar_y + 20], 8, fill=CARD)
            if fill_w > 2:
                dr.rounded_rectangle([PAD + label_w, bar_y,
                                      PAD + label_w + fill_w, bar_y + 20], 8,
                                     fill="#5B8DB8" if t["rate"] < 10 else
                                     ("#E8A87C" if t["rate"] < 25 else "#C0392B"))
            dr.text((W - PAD, c.y), f"复购率 {t['rate']:.2f}%",
                    font=F(20, True), fill=UP if t["rate"] >= 20 else INK,
                    anchor="ra")
            dr.text((W - PAD, c.y + 28),
                    f"{t['repeat']} 人复购 / {t['total']:,} 人次 · 首次占 {t['first_rate']:.0f}%",
                    font=F(16), fill=INK3, anchor="ra")
            dr.line([PAD, c.y + 58, W - PAD, c.y + 58], fill=LINE, width=1)
            c.y += 62
        c.y += 6

    # 餐后评价 + 私信老板（2026-11-25 老板新增）
    ev = last.get("evaluate")
    if ev:
        c.section(f"当日餐后评价（{last['date']}）", gap=14)
        bad_col = UP if ev.get("bad", 0) else INK
        c.kpi_row([
            ("评价总数", f"{ev.get('total', 0)}", "扫码评价", INK),
            ("差评条数", f"{ev.get('bad', 0)}", "1~2 星", bad_col),
            ("好评条数", f"{ev.get('good', 0)}", "4~5 星",
             DOWN if ev.get("good", 0) else INK),
            ("差评率", f"{ev.get('bad_rate', 0):.1f}%",
             f"差评 {ev.get('bad', 0)} 条 / 评价 {ev.get('total', 0)} 条",
             UP if ev.get("bad_rate", 0) > 0 else INK),
        ], big=False)
        c.kpi_row([
            ("全月评价总数", f"{ev.get('m_total', 0)}", "本月累计", INK),
            ("全月差评条数", f"{ev.get('m_bad', 0)}", "本月累计", bad_col if ev.get("m_bad") else INK),
            ("全月好评条数", f"{ev.get('m_good', 0)}", "本月累计",
             DOWN if ev.get("m_good") else INK),
            ("全月差评率", f"{ev.get('m_bad_rate', 0):.1f}%", "差评 ÷ 评价总数",
             UP if ev.get("m_bad_rate", 0) > 0 else INK),
        ], big=False)
        if not ev.get("total"):
            c.note("当日无评价记录", size=18)

    dm = last.get("dm")
    if dm:
        c.section(f"当日私信老板（{last['date']}）", gap=14)
        c.kpi_row([
            ("私信总数", f"{dm.get('total', 0)}", "扫码私信", INK),
            ("投诉批评", f"{dm.get('complaint', 0)}", "需要当天跟进处理",
             UP if dm.get("complaint", 0) else INK),
            ("表扬认同", f"{dm.get('praise', 0)}", "值得表扬的好人好事",
             DOWN if dm.get("praise", 0) else INK),
            ("其他反馈", f"{dm.get('other', 0)}", "发票、失物等", INK),
        ], big=False)
        if not dm.get("total"):
            c.note("当日无私信老板记录", size=18)

    c.footer([
        "口径：期内消费 ≥2 次记为复购（与后台「复购率汇总」一致）；"
        "首次消费人次 = 期内首次到店",
        "月度趋势为自然月累计；当前月为月初至今",
        "日复购率 = 该日往前 7 天窗口累计口径（单日当天复购几乎恒为 0，不具观察价值）",
        "新增会员 = 注册日口径（后台会员列表 created_at）",
        "数据源：摩打后台 · 复购率汇总（repurchase）/ 会员列表（user）",
        f"生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}",
    ])
    return c.save(out_path)


def _stitch(top_path, bot_path, out_path, gap=40, crop_bot=0):
    """两张图竖向拼成一张长图，中间加浅色分隔带（2026-11-26 老板要求合并为 2 张长图）。
    crop_bot：裁掉下段顶部 N 像素——用于去掉第二段的页头（190px），只保留最上面的页头"""
    from PIL import Image
    a, b = Image.open(top_path), Image.open(bot_path)
    if crop_bot:
        b = b.crop((0, crop_bot, b.width, b.height))
    w = max(a.width, b.width)
    canvas = Image.new("RGB", (w, a.height + gap + b.height), (245, 246, 248))
    canvas.paste(a, (0, 0))
    canvas.paste(b, (0, a.height + gap))
    # 分隔带中间画一条淡线，视觉上区分两段
    from PIL import ImageDraw
    dr = ImageDraw.Draw(canvas)
    mid = a.height + gap // 2
    dr.line([(PAD, mid), (w - PAD, mid)], fill=LINE, width=2)
    canvas.save(out_path)
    return out_path


def build_all(data_path, out_dir, store_label="13店（正佳广场店）"):
    """生成两张长图：01=经营概览+会员复购，02=赠菜折扣停开售+出品超时
    （2026-11-26 老板要求合并；内部仍先按 4 段渲染再竖向拼接）"""
    rows = json.load(open(data_path, encoding="utf-8"))
    date = rows[-1]["date"]
    os.makedirs(out_dir, exist_ok=True)
    # 先清掉该日期遗留的旧图：早期版本图 2 叫「赠菜与折扣」，改名后会与
    # 新图并存，推送时会被当成两张一起发出去。
    _pre = f"report_{date}_"
    for _old in os.listdir(out_dir):
        if _old.startswith(_pre) and _old.lower().endswith(".png"):
            try:
                os.remove(os.path.join(out_dir, _old))
            except OSError:
                pass
    # 图 1 用 4 店式单页版式（含目标达成/损耗/近 7 日两张表）。
    # 延迟导入：render_v4 反过来要 import 本模块的字体与配色，避免循环引用。
    from render_v4 import build_page
    tmp = os.path.join(out_dir, "_seg")
    os.makedirs(tmp, exist_ok=True)
    singles = []
    for fn, name in [(build_page, "01_经营概览"),
                     (build_discount, "02_赠菜折扣与停开售"),
                     (build_timeout, "03_出品超时"),
                     (build_member, "04_会员复购")]:
        p = os.path.join(tmp, f"{name}.png")
        fn(rows, p, store_label)
        singles.append(p)
    # 拼接为两张长图（下段页头 190px 裁掉，只保留最上面那个页头）
    merges = [("01_经营概览与会员复购", singles[0], singles[3]),
              ("02_赠菜折扣停开售与出品超时", singles[1], singles[2])]
    paths = []
    for name, top, bot in merges:
        p = os.path.join(out_dir, f"report_{date}_{name}.png")
        _stitch(top, bot, p, crop_bot=190)
        paths.append(p)
    # 清掉中间产物
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return paths


# 兼容旧调用
def build(data_path, out_path, store_label="13店（正佳广场店）"):
    return build_overview(json.load(open(data_path, encoding="utf-8")), out_path, store_label)


if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(base, "data", "zhengjia_2026-10-30.json")
    for p in build_all(src, os.path.join(base, "output")):
        print("saved:", p, os.path.getsize(p), "bytes")
