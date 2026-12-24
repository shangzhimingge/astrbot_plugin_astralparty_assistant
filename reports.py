"""Locally rendered command guides and structured game reports."""
from dataclasses import dataclass, field
from math import ceil, cos, pi, sin
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from .poster import (ASSET_ROOT, GRAY, INK, LINE, PAPER, PINK, ROSE, WHITE,
                     Sheet, find_font, export_png)
from .query_models import METRICS, time_label
from .library import now_cst


@dataclass
class Report:
    kind: str
    title: str
    subtitle: str
    items: list
    fallback: list
    footnote: str = ""
    channel: str = ""
    role: str | None = None
    photos: dict = field(default_factory=dict, repr=False)
    cards: dict = field(default_factory=dict, repr=False)
    profile_actor: str = field(default="", repr=False)


QUICK = [
    ("无需登录", "抽取与组队", [
        ("/星趴随机 2辅2c", "合作地图 + 四人阵容"),
        ("/星趴角色  ·  /星趴地图", "单独抽取"),
        ("/星趴队伍 1辅3c", "指定定位组队"),
        ("/趴等车", "加入本群队伍，满四人自动发车"),
        ("/趴等车 列表", "只看名单，不加入"),
        ("/趴跑路  ·  /趴发车", "退出队伍或提前发车"),
        ("/趴等车帮助", "查看清理时间和广播设置")]),
    ("绑定后默认查本人", "玩家查询", [
        ("/UID 1234567  ·  /UID", "绑定账号或查看当前资料卡"),
        ("/uid?1234567", "仅查看，不更改绑定"),
        ("/星趴数据 [UID/@群友]", "查看等级、状态和胜率"),
        ("/星趴查公会 名称或ID", "查询公会资料"),
        ("/星趴战绩  ·  /星趴历史战绩", "最近十局与归档"),
        ("/星趴评分", "最近结束的一局，有回放则补查"),
        ("/星趴评分 1", "查战绩图中编号 1（0–9）"),
        ("/星趴手牌", "查看进行中的合作对局")]),
    ("群聊或私聊", "个人登录", [
        ("/星趴登录", "扫码或链接授权，建议私聊"),
        ("/星趴登录 链接", "只发登录链接，群内全员可见"),
        ("/星趴登录 确认", "如无反应，在原会话手动确认"),
        ("/星趴场次", "查看场次和注册时间"),
        ("/星趴好友  ·  /星趴我的公会", "好友可在群内查，公会限私聊"),
        ("/星趴小镇 3", "私聊确认后执行三次")]),
    ("群内互动", "排行与关注", [
        ("/星趴排行", "本群全角色排行 · 各前三名"),
        ("/星趴战报 [本周/上周]", "本群已绑定玩家的归档战绩"),
        ("/星趴总排行", "本机器人总场次排行"),
        ("/星趴关注  ·  /星趴群关注", "查看状态"),
        ("/趴管理", "群主或管理员查看本群开关")]),
]
DETAIL = [
    ("01", "地图与阵容", [
        ("/星趴角色  ·  /星趴地图 [模式]", "合作 / 对战 / 限时 / 全部"),
        ("/星趴队伍 [组合]", "例如 2辅2C、1辅3任"),
        ("/星趴随机 [模式] [组合]", "默认合作，四人不重复"),
        ("/星趴图鉴状态", "查看图鉴来源和数量")]),
    ("02", "资料与战绩", [
        ("/UID [游戏UID]  ·  /UID 解绑", "查看、保存或解除绑定"),
        ("/uid?1234567", "仅查询，不保存绑定"),
        ("/UID 诊断", "私聊检查点赞数字段"),
        ("/星趴数据 [目标]  ·  /星趴手牌 [目标]", "手牌仅限公开合作局"),
        ("/星趴战绩 [目标] [0–9]", "附序号查看单局详情"),
        ("/星趴历史战绩 [目标] 页 2", "每页十局，按本地归档"),
        ("/星趴评分 [目标]", "最近结束的一局，有回放则补查"),
        ("/星趴评分 [目标] 1", "查战绩图中编号 1（0–9）"),
        ("评分缺失时按队内贡献估算", "统计不足显示 —，不算作 0"),
        ("/星趴评分 诊断 [0–9/实时]", "私聊检查统计与回放状态")]),
    ("03", "个人登录与账号功能", [
        ("/星趴登录 [链接/退出]", "默认发二维码和链接，可只发链接"),
        ("/星趴登录 确认", "自动检测无反应时在原会话确认"),
        ("/星趴其他端登录 [渠道]", "以授权页实际选项为准"),
        ("/星趴场次", "登录后查注册时间和角色场次"),
        ("/星趴小镇 [1–10/确认]", "私聊，默认十次，需确认"),
        ("/星趴好友 [页码]  ·  /星趴我的公会", "好友群聊可查，公会限私聊"),
        ("/星趴好友 诊断", "私聊检查下线时间异常及字段格式")]),
    ("04", "社交与排行", [
        ("/星趴查公会 名称或ID", "搜索公会或按 ID 查询"),
        ("/趴等车  ·  /趴等车 列表", "加入队伍或只看本群名单"),
        ("/趴等车 退出  ·  /趴等车 发车", "简写：/趴跑路、/趴发车"),
        ("/趴等车帮助", "查看当前设置与管理指令"),
        ("/星趴战报 [本周/上周]", "同 /星趴群战报 · 周一至周日"),
        ("/星趴排行 [角色名/总场次]", "默认各角色前三，指定角色前 20"),
        ("/星趴总排行 [角色名/全角色]", "默认本机器人总场次前 20 名"),
        ("/星趴关注 [UID/-UID/页 N]", "添加、移除或分页查看关注"),
        ("/星趴群关注 [页 N]", "本群近期活跃用户")]),
    ("05", "管理指令", [
        ("/趴管理 [启用/关闭 指令或全部]", "群主或管理员设置本群开关"),
        ("/星趴Bot登录 [确认]", "管理员私聊授权查询账号"),
        ("/星趴更新", "管理员立即同步图鉴")]),
]


class Canvas(Sheet):
    def stars(self, x, y, count):
        if count > 3:
            self.text(x,y,f"{count} 星",21,"#976100",64)
            return
        for i in range(count):
            points = []
            for j in range(10):
                angle = j*pi/5 - pi/2
                r = 10 if j % 2 == 0 else 5
                points.append((x+10+i*21+r*cos(angle),y+r*sin(angle)))
            self.pen.polygon(points,fill="#FFCF46",outline="#85520B")

    def portrait(self, report, uid, name, cx, cy, radius):
        image = report.photos.get(uid)
        if image is None:
            self.pen.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), fill="#FCEAF1")
            self.text(cx, cy, name[:1] or "?", radius, ROSE, radius*2, "mm", True)
            return
        size = radius * 2
        tile = ImageOps.fit(image, (size, size), method=Image.Resampling.LANCZOS)
        mask = Image.new("L", tile.size)
        ImageDraw.Draw(mask).ellipse((0, 0, size-1, size-1), fill=255)
        self.image.paste(tile, (cx-radius, cy-radius), mask)

    def avatar(self, key, cx, cy, radius, ring="#FFCCD9"):
        for r, color in [(radius+5, ring), (radius+2, WHITE), (radius, PAPER)]:
            self.pen.ellipse((cx-r, cy-r, cx+r, cy+r), fill=color)
        try:
            if not str(key).isdecimal():
                raise ValueError
            with Image.open(ASSET_ROOT / f"{key}.png") as raw:
                photo = ImageOps.fit(raw.convert("RGBA"), (radius*2,)*2, centering=(.5,.15))
        except (OSError, ValueError):
            self.text(cx, cy, "?", radius, GRAY, anchor="mm")
            return
        mask = Image.new("L", photo.size)
        ImageDraw.Draw(mask).ellipse((0,0,radius*2-1,radius*2-1), fill=255)
        tile = Image.new("RGB", photo.size, PAPER)
        tile.paste(photo, mask=photo)
        self.image.paste(tile, (cx-radius, cy-radius), mask)


def guide(detailed=False):
    groups = DETAIL if detailed else QUICK
    rows = [(title, "\n".join(f"{key}　{desc}" for key, desc in entries))
            for _, title, entries in groups]
    return Report("guide", "星趴详细帮助" if detailed else "星趴帮助",
                  "目标填 UID 或 @群友，留空查本人；方括号内为可选参数" if detailed else "发送 /星趴详细帮助 查看完整用法",
                  groups, rows)


def draw_guide(font, report):
    page = Canvas(font, 1120, 270 + sum(120+60*len(g[2]) for g in report.items),
                  report.title, report.subtitle)
    for i, key in enumerate(("101", "102", "122")):
        page.avatar(key, 856+88*i, 83, 35)
    y = 202
    for tag, title, entries in report.items:
        page.box(28, y, 1064, 100+60*len(entries))
        page.text(60, y+47, title, 34, bold=True)
        page.text(1054, y+47, tag, 25, ROSE, anchor="rm")
        page.pen.line((60,y+85,1056,y+85), fill="#FFCBDA", width=3)
        for i, (command, description) in enumerate(entries):
            line = y+121+i*60
            page.text(60, line, command, 29, ROSE, 590)
            page.text(1056, line, description, 26, GRAY, 399, "rm")
        y += 120+60*len(entries)
    return page


def level_label(level, breakthrough):
    if level is None:
        return "等级待确认"
    return f"Lv.{level}" + ("★" if breakthrough else "")


def draw_waiting(font, report):
    count = len(report.items)
    y = 202 + max(1, count) * 148
    page = Canvas(font, 960, y+240, report.title, report.subtitle)
    if not count:
        page.box(28, 202, 904, 132)
        page.text(480, 268, "还没有人等车，发送 /趴等车 加入", 30, GRAY, 840, "mm")
    for i, (actor, name, stamp, status, game, rate) in enumerate(report.items):
        top = 202 + i*148
        page.box(28, top, 904, 132)
        page.portrait(report, actor, name, 102, top+66, 45)
        page.text(172, top+40, name, 31, INK, 530, bold=True)
        page.text(900, top+40, f"{stamp} 入队", 23, GRAY, 180, "rm")
        color = "#097450" if status in ("在线", "忙碌") or status.startswith("在房间") else GRAY
        page.pen.ellipse((173, top+84, 187, top+98), fill=color)
        page.text(200, top+90, status, 23, color, 156)
        if game != "—":
            page.text(370, top+90, game, 24, ROSE, 372)
        page.text(900, top+90, "胜率 " + rate, 23, GRAY, 150, "rm")
    for i, command in enumerate(("/趴等车", "/趴跑路", "/趴发车")):
        x = 28+i*306
        page.box(x, y, 292, 74, "#FFF5F8", "#FFC2D4")
        page.text(x+146, y+37, command, 26, ROSE, 270, "mm", True)
    page.text(480, y+126, "查看名单  /趴等车 列表     ·     /趴等车帮助     ·     /星趴帮助",
              24, GRAY, 900, "mm")
    return page


def draw_profile(font, report):
    page = Canvas(font, 960, 740, report.title, report.subtitle, with_portrait=True)
    page.pen.ellipse((53, 53, 153, 153), outline="#FFCCD9", width=3)
    page.portrait(report, report.profile_actor, report.title, 103, 103, 45)
    page.box(28, 202, 904, 132, "#FFF7FA", "#FFD5E1")
    if report.role:
        page.avatar(report.role, 103, 268, 44)
    x = 174 if report.role else 60
    page.text(x, 241, "常用角色", 23, GRAY, 240)
    page.text(x, 291, report.items[0][1], 32, INK, 400, bold=True)
    page.text(902, 268, report.footnote, 22, ROSE, 320, "rm")
    for i, (key, value) in enumerate(report.items[1:]):
        x, y = 28 + i%3*306, 352 + i//3*150
        page.box(x, y, 292, 136)
        page.text(x+146, y+38, key, 24, GRAY, 260, "mm")
        page.text(x+146, y+91, value, 36, ROSE if i < 3 else INK, 266, "mm", True)
    return page


def draw_counts(font, report):
    page = Canvas(font, 1180, 326+ceil(len(report.items)/5)*236, report.title, report.subtitle)
    page.text(58, 220, report.footnote, 25, GRAY, 1060)
    for i, (key, name, count, level, stars, breakthrough) in enumerate(report.items):
        x, y = 28+(i%5)*227, 262+(i//5)*236
        page.box(x,y,216,224)
        cx = x+108
        page.avatar(key,cx,y+60,43,"#F8C54E" if breakthrough else "#FFD1DD")
        page.text(cx,y+128,name,24,INK,196,"mm",True)
        badge = " · ".join(filter(None,[level_label(level, breakthrough), f"{stars} 星" if stars else ""]))
        if badge:
            page.text(cx,y+160,badge,21,GRAY,190,"mm")
        page.text(cx,y+194,f"{count} 场",27,ROSE,190,"mm",True)
    return page


def draw_matches(font, report):
    page = Canvas(font, 1600, 258+ceil(len(report.items)/2)*392, report.title, report.subtitle)
    for i, (index, rec, uid) in enumerate(report.items):
        x,y = 28+(i%2)*782, 202+(i//2)*392
        result = rec["rank"]
        bg, edge, color = {"胜利": ("#F6FCF9","#AADCC4","#127052"),
                           "失败": ("#FFF8F9","#F8C2C8","#BB304B")}.get(result,(WHITE,LINE,INK))
        page.box(x,y,762,372,bg,edge)
        page.text(x+24,y+42,f"{index}   {result}",31,color,228,bold=True)
        page.text(x+260,y+42,rec["map"],26,INK,295)
        page.text(x+738,y+42,time_label(rec["time"]),24,GRAY,180,"rm")
        page.pen.line((x+24,y+78,x+738,y+78), fill=edge,width=2)
        players = rec.get("players") or []
        if not players:
            page.text(x+26,y+152,rec["hero"],31)
            page.text(x+26,y+220,"该局未返回队员明细",25,GRAY)
        for j, p in enumerate(players[:4]):
            line = y+113+j*55
            selected = str(p.get("uid")) == uid
            if selected:
                page.pen.rounded_rectangle((x+12,line-25,x+750,line+25),10,fill="#FFE4ED")
            page.text(x+24,line,p["name"],25,INK,213,bold=selected)
            page.text(x+251,line,p.get("uid") or "—",21,GRAY,125)
            page.text(x+390,line,p["hero"] or "—",23,INK,174)
            stars = p.get("stars")
            if stars:
                page.stars(x+570,line,stars)
            if p.get("level") is not None:
                page.text(x+735,line,f"Lv.{p['level']}",22,GRAY,93,"rm")
        page.text(x+24,y+335,"回放号  "+(rec.get("replay") or "—"),22,GRAY,710)
    return page


def _rank_line(page, report, x, cy, width, position, row, peak):
    uid, name, games = row
    wide = width > 500
    radius = 40 if wide else 31
    color = ("#EC274F", "#247FCB", "#008B72")[position] if position < 3 else GRAY
    if position < 3:
        medal = ("#FFCD49", "#D4DFEF", "#F8AE7C")[position]
        for sign in (-1, 1):
            page.pen.polygon([(x+40, cy+4), (x+40+sign*19, cy-21),
                              (x+40+sign*6, cy-21), (x+40-sign*7, cy+4)], fill=color)
        page.pen.ellipse((x+25, cy-9, x+55, cy+21), fill=medal, outline=INK, width=2)
        page.text(x+40, cy+6, position+1, 17, INK, 28, "mm", True)
    else:
        page.text(x+40, cy, position+1, 23, GRAY, 50, "mm", True)
    page.portrait(report, uid, name, x+78+radius, cy, radius)
    left = x+94+2*radius
    right = x+width-22
    value = f"{games}场"
    size = 32 if wide else 20
    value_width = max(148 if wide else 96, int(page.face(size).getlength(value))+4)
    bar = right-value_width-14
    available = bar-left-(190 if wide else 14)
    card = report.cards.get(uid)
    step = 29 if wide else 21
    top = cy-step if card else cy-step//2
    page.text(left, top, name, 29 if wide else 21, INK, available, "lm", True)
    page.text(left, top+step, uid, 22 if wide else 17, GRAY, available)
    if card:
        page.text(left, top+step*2, "@"+card, 21 if wide else 16, GRAY, available)
    if wide:
        page.pen.rounded_rectangle((bar-166, cy-7, bar, cy+7), 7, fill="#FDECF2")
        if games:
            page.pen.rounded_rectangle((bar-166, cy-7, bar-166+max(14, int(166*games/peak)), cy+7),
                                       7, fill=color)
    else:
        page.pen.rounded_rectangle((bar, cy-13, bar+10, cy+13), 5, fill=color)
    page.text(right, cy, value, size, color, value_width, "rm", True)


def draw_ranks(font, report):
    page = Canvas(font, 1440, 256+ceil(len(report.items)/3)*360, report.title, report.subtitle)
    for i, (key, hero, rows) in enumerate(report.items):
        x, y = 28+(i%3)*466, 202+(i//3)*360
        page.box(x, y, 452, 344)
        page.avatar(key, x+47, y+43, 23)
        page.text(x+88, y+43, hero, 29, INK, 340, bold=True)
        page.pen.line((x+22, y+83, x+430, y+83), fill="#FFD1DE", width=2)
        for j, row in enumerate(rows):
            _rank_line(page, report, x, y+129+j*82, 452, j, row, rows[0][2])
        if not rows:
            page.text(x+226, y+203, "暂无场次", 24, GRAY, 300, "mm")
    return page


def draw_ranking(font, report):
    page = Canvas(font, 1040, 288+len(report.items)*116, report.title, report.subtitle)
    if report.role:
        page.avatar(report.role, 922, 103, 52)
    page.box(28, 202, 984, 24+len(report.items)*116)
    for j, row in enumerate(report.items):
        cy = 272+j*116
        if j:
            page.pen.line((56, cy-58, 984, cy-58), fill="#FCE0E9", width=2)
        _rank_line(page, report, 28, cy, 984, j, row, max(1, report.items[0][2]))
    return page


def draw_scores(font, report):
    page = Canvas(font, 1080, 300 + len(report.items) * 254, report.title, report.subtitle)
    for i, row in enumerate(report.items):
        player = row["player"]
        y = 202 + i * 254
        mvp = row["mvp"]
        edge = "#E9B449" if mvp else ("#FFC4D6" if row["own"] else LINE)
        page.box(28, y, 1024, 236, "#FFFCF4" if mvp else WHITE, edge)
        page.avatar(player["hero_id"], 107, y+67, 42, edge)
        page.text(178, y+43, player["name"], 31, ROSE if row["own"] else INK, 566, bold=True)
        detail = "  ·  ".join(filter(None, (player["hero"], row["info"])))
        page.text(178, y+91, detail, 23, GRAY, 601)
        if mvp:
            page.pen.rounded_rectangle((751, y+40, 841, y+86), 14, fill="#FFE6A2")
            page.text(796, y+63, "MVP", 24, "#784609", 80, "mm", True)
        color = "#965C00" if mvp else ROSE
        page.text(1020, y+40, row["label"], 23, GRAY, 172, "rm")
        page.text(1020, y+88, row["score"], 44, color, 170, "rm", True)
        page.pen.line((58, y+128, 1022, y+128), fill=edge, width=2)
        for j, (key, value) in enumerate(zip(METRICS.values(), row["values"])):
            x = 120 + 140 * j
            if j:
                page.pen.line((x-70, y+151, x-70, y+214), fill=LINE, width=2)
            page.text(x, y+160, key, 22, GRAY, 120, "mm")
            page.text(x, y+202, value, 30, INK if value != "—" else GRAY, 130, "mm", True)
    page.text(540, page.image.height-76, report.footnote, 22, GRAY, 970, "mm")
    return page


def draw_friends(font, report):
    layout = []
    y = 230
    for section, color in (("在线", "#108536"), ("离线", "#535963"), ("状态未知", GRAY)):
        group = [item for item in report.items if item[3] == section]
        if not group:
            continue
        layout.append((y, section, color, len(group), []))
        y += 64
        for offset in range(0, len(group), 4):
            row = group[offset:offset + 4]
            height = 94 + max(len(item[2]) for item in row) * 29
            layout[-1][-1].append((y, row, height))
            y += height + 16
        y += 14
    page = Canvas(font, 1280, y + 94, "", "")
    pen = page.pen
    pen.rectangle((0, 0, 1280, y + 94), fill="#F4F0F1")
    page.box(32, 32, 1216, y + 30, WHITE, "#E8EBEE")
    pen.ellipse((68, 83, 96, 99), outline=INK, width=3)
    pen.ellipse((77, 86, 87, 96), fill=INK)
    page.text(108, 91, report.title, 32, INK, 1000, "lm", True)
    pen.line((66, 135, 1214, 135), fill="#FFC7D5", width=4)
    page.text(66, 164, "好友列表", 22, GRAY, 1110)
    page.text(66, 201, report.subtitle, 23, GRAY, 1140)
    for top, section, color, count, rows in layout:
        online = section == "在线"
        pen.ellipse((70, top+16, 100, top+46), fill="#14BA22" if online else color, outline=INK, width=2)
        page.text(114, top+31, f"{section} ({count})", 28, INK, 600, "lm", True)
        for pos, row, height in rows:
            for col, (name, uid, lines, _) in enumerate(row):
                x = 66 + col*291
                page.box(x, pos, 274, height, "#F6FBF7" if online else WHITE,
                         "#BBE5C1" if online else "#EBEDF1")
                cx = x+137
                page.text(cx, pos+31, name, 24, INK if online else color, 250, "mm", True)
                page.text(cx, pos+64, uid, 20, "#8A97AC", 250, "mm")
                for n, line in enumerate(lines):
                    cy = pos+94+n*29
                    if line.startswith(("离线", "在线")):
                        pen.ellipse((cx-126, cy-7, cx-112, cy+7), fill=color)
                        page.text(cx+10, cy, line, 19, color, 226, "mm")
                    elif line.endswith("★"):
                        title = line.rstrip("★")
                        stars = len(line)-len(title)
                        page.text(cx-stars*11, cy, title, 20, color, 247-stars*22, "mm")
                        page.stars(cx+min(247-stars*22, page.face(20).getlength(title))/2-stars*11, cy, stars)
                    else:
                        page.text(cx, cy, line, 20, color if online else GRAY, 252, "mm")
    page.text(640, y+22, f"吉星派对助手  ·  {now_cst():%Y-%m-%d %H:%M:%S}", 20, GRAY, 1050, "mm")
    return page


def draw_weekly(font, report):
    page = Canvas(font, 1800, 1680, "", "")
    pen = page.pen
    pen.rectangle((0, 0, 1800, 1680), fill="#F2F4F9")
    page.box(72, 52, 1656, 184)
    pen.rounded_rectangle((72, 52, 88, 236), 8, fill="#E31A4B")
    page.text(124, 110, report.title, 49, INK, 1250, "lm", True)
    page.text(124, 185, report.subtitle, 30, GRAY, 1240)
    page.box(1408, 92, 280, 76, "#FFF2F7", "#FFCADE")
    period = "上周" if "上周" in report.title else "本周"
    page.text(1548, 130, period+"一至周日", 26, ROSE, 252, "mm", True)
    palette = [("#FC7612", "#DA540E"), ("#12B884", "#008964"),
               ("#E6B400", "#AC5406"), ("#F0464A", "#DE2026")]
    medals = [("#FFF4C7", "#ED9F10"), ("#F1F5F9", "#98A8BF"), ("#FFF0D1", "#F98240")]
    for index, (title, rows, empty) in enumerate(report.items):
        x, y = 72+844*(index%2), 272+684*(index//2)
        accent, ink = palette[index]
        page.box(x, y, 812, 652)
        pen.rounded_rectangle((x, y, x+812, y+12), 6, fill=accent)
        page.text(x+40, y+58, title, 36, INK, 560, "lm", True)
        page.text(x+776, y+60, "TOP 5 · 结算星币" if index == 2 else "TOP 5", 23, GRAY, 220, "rm")
        pen.line((x+36, y+98, x+776, y+98), fill=LINE, width=2)
        if not rows:
            page.text(x+406, y+316, empty, 27, GRAY, 700, "mm")
        for i, (name, detail, value, uid) in enumerate(rows):
            cy = y+160+i*104
            if i:
                pen.line((x+36, cy-50, x+776, cy-50), fill=LINE, width=1)
            fill, edge = medals[i] if i < 3 else ("#F7F9FC", LINE)
            pen.rounded_rectangle((x+36, cy-24, x+84, cy+24), 15, fill=fill, outline=edge, width=2)
            page.text(x+60, cy, i+1, 25, ink if not i else GRAY, 40, "mm", True)
            page.portrait(report, uid, name, x+134, cy, 32)
            page.text(x+184, cy-15, name, 28, INK, 406, "lm", True)
            page.text(x+184, cy+24, detail, 23, GRAY, 420)
            page.text(x+776, cy, value, 33, ink, 174, "rm", True)
    page.text(72, 1642, report.footnote, 23, GRAY, 1370)
    page.text(1728, 1642, "吉星派对助手", 25, ROSE, 240, "rm", True)
    return page


def render_report(report, folder, font_path=""):
    if len(report.items) > (120 if report.kind == "friends" else 100):
        raise ValueError("内容较多，改用分段文字。")
    painter = {"waiting":draw_waiting,"profile":draw_profile,"guide":draw_guide,"counts":draw_counts,"matches":draw_matches,"ranks":draw_ranks,"ranking":draw_ranking,
               "weekly":draw_weekly,"friends":draw_friends,"scores":draw_scores}
    return painter[report.kind](find_font(font_path),report).export(Path(folder))


def render_login(url, owner, command, folder, font_path="", auto=False):
    """Keep the QR's integer module grid and quiet zone intact."""
    import qrcode
    code = qrcode.QRCode(box_size=1, border=4)
    code.add_data(url)
    code.make(fit=True)
    code.box_size = max(1, 520 // (code.modules_count + 8))
    qr = code.make_image().convert("RGB")
    try:
        font = find_font(font_path)
    except OSError:
        # The accompanying message still identifies the requester and warns against sharing.
        return export_png(qr, folder)
    page = Canvas(font, 800, 1010, "星趴登录", f"仅限 {owner} 本人扫码，其他群友请勿代扫" if owner else "请使用本人账号扫码授权，勿转发二维码")
    page.box(28, 200, 744, 740)
    page.image.paste(qr, ((800-qr.width)//2, 478-qr.height//2))
    status = "登录自动检测已开启，授权成功后自动确认" if auto else "本次需在原会话手动确认登录"
    action = "如无反应，请发送" if auto else "授权完成后发送"
    page.text(400, 772, status, 28, INK, 686, "mm", True)
    page.text(400, 828, f"{action}  {command} 确认", 31, ROSE, 686, "mm", True)
    page.text(400, 890, "请在原会话内确认 · 登录可能使游戏客户端下线", 24, GRAY, 684, "mm")
    return page.export(folder)
