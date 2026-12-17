"""Locally rendered command guides and structured game reports."""
from dataclasses import dataclass
from math import ceil, cos, pi, sin
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from .poster import (ASSET_ROOT, GRAY, INK, LINE, PAPER, PINK, ROSE, WHITE,
                     Sheet, find_font, export_png)
from .query_models import METRICS, time_label


@dataclass
class Report:
    kind: str
    title: str
    subtitle: str
    items: list
    fallback: list
    footnote: str = ""


QUICK = [
    ("无需登录", "抽取与组队", [
        ("/星趴随机 2辅2c", "合作地图 + 四人阵容"),
        ("/星趴角色  ·  /星趴地图", "单独抽取"),
        ("/星趴队伍 1辅3c", "指定定位组队"),
        ("/趴等车 加入", "四人到齐提醒发车")]),
    ("绑定 UID", "玩家查询", [
        ("/UID 1234567", "绑定自己的游戏 UID"),
        ("/星趴数据  ·  /星趴查公会", "玩家资料与公会信息"),
        ("/星趴战绩  ·  /星趴历史战绩", "最近十局与归档"),
        ("/星趴评分", "最近结束的一局，回放补齐七项"),
        ("/星趴评分 1", "查战绩图中编号 1（0–9）"),
        ("/星趴手牌", "查看进行中的合作对局")]),
    ("群聊或私聊", "个人登录", [
        ("/星趴登录", "扫码自动确认，未响应加“确认”"),
        ("/星趴场次", "查看角色使用次数"),
        ("/星趴好友  ·  /星趴我的公会", "好友可在群内查，公会限私聊"),
        ("/星趴小镇 3", "私聊确认后执行三次")]),
    ("群内互动", "排行与关注", [
        ("/星趴排行  ·  /星趴总排行", "群榜与本机器人总榜"),
        ("/星趴排行 全角色", "各角色前三名"),
        ("/星趴关注  ·  /星趴群关注", "查看状态"),
        ("/趴管理", "查看本群开关")]),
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
        ("/星趴数据 [目标]  ·  /星趴手牌 [目标]", "手牌仅限公开合作局"),
        ("/星趴战绩 [目标] [0–9]", "附序号查看单局详情"),
        ("/星趴历史战绩 [目标] 页 2", "每页十局，按本地归档"),
        ("/星趴评分 [目标]", "最近结束的一局，回放补齐七项"),
        ("/星趴评分 [目标] 1", "查战绩图中编号 1（0–9）"),
        ("贡献评分 · 按队内占比计算", "输出、治疗、击杀、转账"),
        ("/星趴评分 诊断 [0–9/实时]", "私聊检查统计与回放状态")]),
    ("03", "个人账号 · 登录后使用", [
        ("/星趴登录 [确认/退出]", "扫码自动确认，可在原会话手动确认"),
        ("/星趴其他端登录 [渠道]", "以授权页实际选项为准"),
        ("/星趴场次", "更新场次和排行榜"),
        ("/星趴小镇 [1–10/确认]", "私聊，默认十次，需确认"),
        ("/星趴好友 [页码]  ·  /星趴我的公会", "好友群聊可查，公会限私聊"),
        ("/星趴好友 诊断", "私聊检查下线时间异常及字段格式")]),
    ("04", "社交与排行", [
        ("/星趴查公会 名称或ID", "搜索公会或按 ID 查询"),
        ("/趴等车 [加入/退出/列表]", "等待半小时后失效"),
        ("/星趴排行 [角色名/全角色]", "仅统计本群收录数据"),
        ("/星趴总排行 [角色名/全角色]", "本机器人全部收录数据"),
        ("/星趴关注 [UID/-UID] [页 N]", "添加、移除或查看关注"),
        ("/星趴群关注 [页 N]", "本群近期活跃用户")]),
    ("05", "管理指令", [
        ("/趴管理 [启用/关闭 指令或全部]", "本群开关"),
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
                  "目标可填 UID 或 @群友，留空查询本人" if detailed else "发送 /星趴详细帮助 查看完整用法",
                  groups, rows)


def draw_guide(font, report):
    page = Canvas(font, 1120, 270 + sum(120+60*len(g[2]) for g in report.items),
                  report.title, report.subtitle)
    for i, key in enumerate(("101", "102", "122")):
        page.avatar(key, 826+93*i, 103, 39)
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


def draw_counts(font, report):
    page = Canvas(font, 1180, 266+ceil(len(report.items)/5)*236, report.title, report.subtitle)
    for i, (key, name, count, level, stars, breakthrough) in enumerate(report.items):
        x, y = 28+(i%5)*227, 202+(i//5)*236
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


def draw_ranks(font, report):
    page = Canvas(font, 1440, 256+ceil(len(report.items)/3)*340, report.title, report.subtitle)
    for i,(key,hero,rows) in enumerate(report.items):
        x,y = 28+(i%3)*466,202+(i//3)*340
        page.box(x,y,452,324)
        page.avatar(key,x+52,y+49,27)
        page.text(x+102,y+49,hero,30,INK,324,bold=True)
        page.pen.line((x+22,y+96,x+430,y+96),fill="#FFD1DE",width=3)
        for j,(uid,name,games) in enumerate(rows):
            line = y+139+j*69
            color = ("#C43362","#3265B1","#117968")[j]
            page.pen.ellipse((x+20,line-19,x+58,line+19),fill=color)
            page.text(x+39,line,str(j+1),23,WHITE,36,"mm")
            page.text(x+77,line-12,name,23,INK,225,bold=True)
            page.text(x+77,line+16,"UID "+uid,19,GRAY,230)
            page.text(x+430,line,f"{games} 场",24,color,115,"rm",True)
        if not rows:
            page.text(x+226,y+203,"暂无场次",24,GRAY,300,"mm")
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
    columns, width, gap, pitch = 4, 432, 16, 152
    page = Canvas(font, 56 + columns * width + (columns - 1) * gap,
                  260 + ceil(len(report.items) / columns) * pitch, report.title, report.subtitle)
    for i, (name, uid, status, online) in enumerate(report.items):
        x, y = 28 + (i % columns) * (width + gap), 202 + (i // columns) * pitch
        page.box(x, y, width, pitch - gap, "#F2FBF7" if online else WHITE, "#9ADBC1" if online else LINE)
        color = "#087956" if online else GRAY
        page.text(x + 20, y + 31, f"{i + 1:02}", 24, color if online else ROSE, 53, "lm", True)
        page.text(x + 80, y + 31, name, 28, INK, width - 100, "lm", True)
        page.text(x + 80, y + 69, f"UID {uid}", 21, GRAY, width - 100)
        page.pen.ellipse((x + 49, y + 99, x + 61, y + 111), fill=color if online else "#B9C4D6")
        page.text(x + 80, y + 105, status, 24, color, width - 100, "lm", online)
    return page


def render_report(report, folder, font_path=""):
    if len(report.items) > (120 if report.kind == "friends" else 100):
        raise ValueError("内容较多，改用分段文字。")
    painter = {"guide":draw_guide,"counts":draw_counts,"matches":draw_matches,"ranks":draw_ranks,
               "friends":draw_friends,"scores":draw_scores}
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
    page = Canvas(font, 800, 956, "星趴登录", f"仅限 {owner} 本人扫码，其他群友请勿代扫" if owner else "请使用本人账号扫码授权，勿转发二维码")
    page.box(28, 200, 744, 686)
    page.image.paste(qr, ((800-qr.width)//2, 478-qr.height//2))
    action = "扫码后自动检测 · 未响应请手动确认" if auto else f"授权后发送  {command} 确认"
    page.text(400, 784, action, 31, ROSE, 686, "mm", True)
    page.text(400, 840, "请在原会话内确认 · 登录可能使游戏客户端下线", 24, GRAY, 684, "mm")
    return page.export(folder)
